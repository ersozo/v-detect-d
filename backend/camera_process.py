"""Per-camera subprocess — capture, detect, annotate, publish.

Each camera runs in its own OS process for CPU isolation (no GIL
contention between cameras).  Communication with the main process
happens exclusively through multiprocessing Queues:

    frame_queue    – latest annotated JPEG  (leaky, maxsize=1)
    event_queue    – latest detection event  (leaky, maxsize=1)
    control_queue  – commands from main       (unbounded)
    response_queue – one-shot replies          (maxsize=1)
"""

import logging
import multiprocessing
import os
import sys
import time
from collections import Counter, deque
from queue import Empty, Full

import cv2
import numpy as np
from image_io import VideoWriter, imwrite
from snapshots import write_snapshot
from translations import translate_label
from zone_colors import hex_to_bgr, zone_color

# ---------------------------------------------------------------------------
# Drawing helpers
# ---------------------------------------------------------------------------
BBOX_COLOR = (0, 255, 255)
ROI_COLOR = (0, 255, 0)
JPEG_QUALITY = [cv2.IMWRITE_JPEG_QUALITY, 75]
VIDEO_RETRY_S = 30  # wait before reopening a video file that failed to open
# Annotated detection frames kept so the main process can ask for the exact
# frame an alarm was decided on (it answers ~0.1–0.5 s later).
SNAPSHOT_BUFFER_S = 3.0


def _put_leaky(q: multiprocessing.Queue, item: object) -> None:
    """Put *item*, silently discarding the oldest entry if the queue is full."""
    try:
        q.get_nowait()
    except Empty:
        pass
    try:
        q.put_nowait(item)
    except Full:
        pass


def _buffered_frame(buffer, ts: float, slack: float = 0.5):
    """The ``(frame_ts, jpeg)`` entry captured at *ts* (else the nearest
    one within *slack* seconds), or None."""
    best = None
    for entry in buffer:
        dt = abs(entry[0] - ts)
        if dt == 0:
            return entry
        if dt <= slack and (best is None or dt < abs(best[0] - ts)):
            best = entry
    return best


# OpenCV's Hershey fonts only have ASCII glyphs: Turkish letters would be
# drawn as "??" on the video and in snapshots.  Overlay text only (the UI,
# events and logs keep the original text).
_OVERLAY_ASCII = str.maketrans("çÇğĞıİöÖşŞüÜâÂîÎûÛ", "cCgGiIoOsSuUaAiIuU")


def overlay_text(text: str) -> str:
    """Text safe for cv2.putText: Turkish letters mapped, other non-ASCII as '?'."""
    return str(text).translate(_OVERLAY_ASCII).encode("ascii", "replace").decode("ascii")


def _draw_roi(frame: np.ndarray, polygon: np.ndarray,
              color=None, label: str = "ROI Zone") -> None:
    if polygon is None or len(polygon) < 3:
        return
    c = color or ROI_COLOR
    overlay = frame.copy()
    cv2.fillPoly(overlay, [polygon], c)
    cv2.addWeighted(overlay, 0.2, frame, 0.8, 0, frame)
    cv2.polylines(frame, [polygon], True, c, 4)
    for pt in polygon:
        cv2.circle(frame, tuple(pt), 5, c, -1)
    cv2.putText(
        frame,
        overlay_text(label),
        (polygon[0][0] + 10, polygon[0][1] - 10),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        c,
        2,
    )


def _draw_detections(
    frame: np.ndarray,
    detections: list[dict],
    class_names: dict[int, str] | None = None,
    blur_faces: bool = False,
) -> None:
    for det in detections:
        if not det["in_roi"]:
            continue
        x1, y1, x2, y2 = det["x1"], det["y1"], det["x2"], det["y2"]

        if blur_faces:
            _blur_face_region(frame, x1, y1, x2, y2)

        cv2.rectangle(frame, (x1, y1), (x2, y2), BBOX_COLOR, 3)
        cls_id = det.get("class_id", 0)

        if class_names and cls_id in class_names:
            label = translate_label(class_names[cls_id])
        else:
            label = f"ID:{cls_id}" if cls_id != 0 else "Nesne"

        cv2.putText(
            frame,
            overlay_text(f"{label} {det['confidence']:.2f}"),
            (x1, y1 - 10),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            BBOX_COLOR,
            2,
        )


def _blur_face_region(
    frame: np.ndarray, x1: int, y1: int, x2: int, y2: int
) -> None:
    """Gaussian-blur the estimated head area (top ~22 % of the bbox)."""
    h = y2 - y1
    w = x2 - x1
    fh, fw = frame.shape[:2]

    fy1 = max(0, y1)
    fy2 = min(fh, y1 + int(h * 0.22))
    fx1 = max(0, x1)
    fx2 = min(fw, x2)

    if fy2 > fy1 and fx2 > fx1:
        roi = frame[fy1:fy2, fx1:fx2]
        ks = (max(3, (w // 7) | 1), max(3, (h // 7) | 1))
        frame[fy1:fy2, fx1:fx2] = cv2.GaussianBlur(roi, ks, 30)


# ---------------------------------------------------------------------------
# ROI / Zone helpers
# ---------------------------------------------------------------------------

def _compute_roi(roi_points: list[dict] | None):
    """Return (polygon ndarray, bbox dict) or (None, None)."""
    if not roi_points or len(roi_points) < 3:
        return None, None
    polygon = np.array(
        [[p["x"], p["y"]] for p in roi_points], dtype=np.int32
    )
    xs = [p["x"] for p in roi_points]
    ys = [p["y"] for p in roi_points]
    bbox = {"x": min(xs), "y": min(ys), "x2": max(xs), "y2": max(ys)}
    return polygon, bbox


def _compute_zones(zones: list[dict] | None):
    """Convert zone dicts into a list of (id, name, bgr_color, polygon, bbox)."""
    if not zones:
        return []
    result = []
    for z in zones:
        points = z.get("points", [])
        if len(points) < 3:
            continue
        polygon = np.array(
            [[p["x"], p["y"]] for p in points], dtype=np.int32
        )
        xs = [p["x"] for p in points]
        ys = [p["y"] for p in points]
        bbox = {"x": min(xs), "y": min(ys), "x2": max(xs), "y2": max(ys)}
        result.append((
            z.get("id") or f"zone{len(result)}",
            z.get("name", f"Zone {len(result)+1}"),
            hex_to_bgr(zone_color(z)),
            polygon,
            bbox,
        ))
    return result


def _merge_bboxes(bboxes: list[dict]) -> dict:
    """Compute the bounding box that encloses all given bboxes."""
    return {
        "x": min(b["x"] for b in bboxes),
        "y": min(b["y"] for b in bboxes),
        "x2": max(b["x2"] for b in bboxes),
        "y2": max(b["y2"] for b in bboxes),
    }


# ---------------------------------------------------------------------------
# Camera subprocess
# ---------------------------------------------------------------------------


class CameraProcess(multiprocessing.Process):
    """One instance per camera.  Fully isolated from the main process."""

    def __init__(
        self,
        camera_id: str,
        rtsp_url: str,
        model_size: str,
        confidence: float,
        frame_skip: int,
        roi: list | None,
        zones: list | None,
        blur_faces: bool,
        img_path: str,
        frame_queue: multiprocessing.Queue,
        event_queue: multiprocessing.Queue,
        control_queue: multiprocessing.Queue,
        response_queue: multiprocessing.Queue,
        stop_event: multiprocessing.Event,
        detect_classes: list[int] = [0],
        custom_model: str | None = None,
        crop_enabled: bool = False,
        crop_x: int = 0,
        crop_y: int = 0,
        crop_w: int = 0,
        crop_h: int = 0,
        rules_mode: bool = False,
        log_queue=None,  # multiprocessing.Queue for central logging (optional)
    ):
        super().__init__(daemon=True, name=f"Camera-{camera_id}")
        self.camera_id = camera_id
        self.rtsp_url = rtsp_url
        self.model_size = model_size
        self.confidence = confidence
        self.frame_skip = max(0, frame_skip)
        self.roi = roi
        self.zones = zones
        self.blur_faces = blur_faces
        self.img_path = img_path
        self.detect_classes = detect_classes
        self.custom_model = custom_model
        self.crop_enabled = crop_enabled
        self.crop_x = crop_x
        self.crop_y = crop_y
        self.crop_w = crop_w
        self.crop_h = crop_h
        # When alarm rules are active the main process decides what an alarm
        # is; it tells us via "set_alarm" so snapshots follow rule alarms
        # instead of every detection.
        self.rules_mode = rules_mode
        self.log_queue = log_queue
        self.external_alarm = False
        self.disk_full = False  # main process: only save alarm-start images
        # frame_ts values whose snapshot the main process asked for
        self.snapshot_requests: list[float] = []
        # IPC channels
        self.frame_queue = frame_queue
        self.event_queue = event_queue
        self.control_queue = control_queue
        self.response_queue = response_queue
        self.stop_event = stop_event
        self.jpeg_quality = 75
        self.data_collection = {
            "enabled": False,
            "mode": "frames",
            "interval": 5
        }
        self.video_writer = None
        self.current_session_dir = None
        self.log = None

    # ------------------------------------------------------------------
    # Main loop (runs in child process)
    # ------------------------------------------------------------------

    def run(self) -> None:
        # Ensure backend/ is importable even on Windows spawn
        sys.path.insert(
            0, os.path.dirname(os.path.abspath(__file__))
        )

        if self.log_queue is not None:
            # Everything logged in this process goes to the main process
            # (log file + log window), tagged with the camera id.
            from logging_setup import setup_child_logging
            setup_child_logging(self.log_queue, self.camera_id)
        else:
            logging.basicConfig(
                level=logging.INFO,
                format=f"[%(levelname)s] [cam:{self.camera_id}] %(message)s",
            )
        self.log = logging.getLogger(f"camera.{self.camera_id}")
        try:
            self._run_loop(self.log)
        except Exception:
            # Without this the traceback only goes to stderr, which the
            # windowed Windows build discards.  The health check restarts us.
            self.log.critical("Camera process crashed", exc_info=True)
            raise SystemExit(1) from None
        finally:
            if self.video_writer:  # an AVI without its index is unreadable
                self.video_writer.release()
                self.video_writer = None

    def _run_loop(self, log) -> None:
        from version import VERSION
        from capture import RTSPCapture
        from detector import Detector

        log.info(f"Process started (v{VERSION}) – %s", self.rtsp_url)

        # One camera per process: keep OpenCV single-threaded so N cameras do
        # not each start a full thread pool (Ultralytics used to set this).
        cv2.setNumThreads(0)

        capture = RTSPCapture(self.rtsp_url)
        capture.stop_event = self.stop_event
        model_path = self.custom_model if self.custom_model else self.model_size
        detector = Detector(model_path, self.confidence)
        class_names = detector.get_names()

        roi_polygon, roi_bbox = _compute_roi(self.roi)
        zone_data = _compute_zones(self.zones)

        def _labels():
            return {
                int(c): translate_label(class_names[c]) if c in class_names else f"ID:{c}"
                for c in self.detect_classes
            }
        class_label_cache = _labels()

        os.makedirs(self.img_path, exist_ok=True)
        # Log a failing save once, not every second
        snapshot_failed = raw_failed = False
        video_retry_at = 0.0

        if self.data_collection and self.data_collection.get("enabled"):
            self._start_new_session()

        frame_count = 0
        last_detections: list[dict] = []
        detection_active = False
        # Durations use the monotonic clock: setting the PC clock back must
        # not stop snapshots (or make the frame buffer grow).
        last_save_ts = float("-inf")
        # Capture time of the frame last_detections were found on; events
        # carry it so a snapshot can be matched to the counts exactly.
        last_detect_ts: float | None = None
        snap_buffer: deque[tuple[float, bytes]] = deque()

        while not self.stop_event.is_set():
            # --- control commands (non-blocking) ---
            prev_classes = self.detect_classes
            roi_polygon, roi_bbox, zone_data = self._process_commands(
                capture, detector, roi_polygon, roi_bbox, zone_data
            )
            if self.detect_classes is not prev_classes:
                class_label_cache = _labels()

            # --- capture ---
            frame = capture.read()
            if frame is None:
                capture.reconnect()
                continue
            frame_ts = time.time()

            # --- detect (respecting frame_skip and data_collection) ---
            # Default behavior: Disable detection when collecting data to save CPU
            is_collecting = self.data_collection.get("enabled", False) if self.data_collection else False

            should_detect = (not is_collecting) and (
                self.frame_skip == 0
                or frame_count % (self.frame_skip + 1) == 0
            )

            if is_collecting:
                last_detections = []
                detection_active = False
                last_detect_ts = None
                snap_buffer.clear()

            if should_detect:
                last_detect_ts = frame_ts
                if zone_data:
                    all_bboxes = [z[4] for z in zone_data]
                    merged_bbox = _merge_bboxes(all_bboxes) if all_bboxes else None
                    raw_dets = detector.detect(
                        frame, None, merged_bbox, self.detect_classes
                    )
                    last_detections = []
                    for det in raw_dets:
                        cx = (det["x1"] + det["x2"]) // 2
                        cy = (det["y1"] + det["y2"]) // 2
                        # A detection counts in every zone that contains its
                        # centre (zones may overlap).
                        det["zones"] = [
                            zid for zid, _n, _c, poly, _bb in zone_data
                            if cv2.pointPolygonTest(poly, (float(cx), float(cy)), False) >= 0
                        ]
                        det["in_roi"] = bool(det["zones"])
                        last_detections.append(det)
                else:
                    last_detections = detector.detect(
                        frame, roi_polygon, roi_bbox, self.detect_classes
                    )
                detection_active = any(
                    d["in_roi"] for d in last_detections
                )

            # --- annotate ---
            display = frame.copy()
            _draw_detections(display, last_detections, class_names, self.blur_faces)
            if zone_data:
                for _zid, zname, zcolor, zpoly, _zbb in zone_data:
                    _draw_roi(display, zpoly, color=zcolor, label=zname)
            else:
                _draw_roi(display, roi_polygon)

            # --- crop ---
            if self.crop_enabled and self.crop_w > 0 and self.crop_h > 0:
                fh, fw = display.shape[:2]
                x1 = max(0, min(self.crop_x, fw - 1))
                y1 = max(0, min(self.crop_y, fh - 1))
                x2 = max(x1 + 1, min(x1 + self.crop_w, fw))
                y2 = max(y1 + 1, min(y1 + self.crop_h, fh))
                display = display[y1:y2, x1:x2]

            # --- encode ---
            quality_params = [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality]
            ok, jpeg = cv2.imencode(".jpg", display, quality_params)
            if not ok:
                frame_count += 1
                continue
            frame_bytes = jpeg.tobytes()

            # Only detection frames: their boxes belong to the frame itself
            if should_detect:
                snap_buffer.append((frame_ts, frame_bytes))
            while snap_buffer and abs(frame_ts - snap_buffer[0][0]) > SNAPSHOT_BUFFER_S:
                snap_buffer.popleft()

            # --- publish (leaky queues — always latest, never backlog) ---
            detected_objs = [d for d in last_detections if d["in_roi"]]
            main_label = "Tespit"
            if detected_objs and class_names:
                cls_id = detected_objs[0].get("class_id", 0)
                main_label = translate_label(class_names.get(cls_id, "Nesne"))

            # Per-zone / per-class counts for alarm rules
            all_counts = Counter(d.get("class_id", 0) for d in detected_objs)
            zone_counts = {zid: Counter() for zid, *_ in zone_data}
            for d in detected_objs:
                for zid in d.get("zones", ()):
                    zone_counts[zid][d.get("class_id", 0)] += 1

            _put_leaky(self.frame_queue, frame_bytes)
            _put_leaky(
                self.event_queue,
                {
                    "camera_id": self.camera_id,
                    "is_detected": detection_active,
                    "count": len(detected_objs),
                    "label": main_label,
                    "timestamp": time.time(),
                    "frame_ts": last_detect_ts,
                    # False when counts are meaningless (AI paused for data
                    # collection, model failed to load) -> rules must not fire
                    "evaluated": (not is_collecting) and detector.is_ready(),
                    "model_ok": detector.is_ready(),
                    "model_error": getattr(detector, "error", None),
                    "all_counts": dict(all_counts),
                    "zone_counts": {k: dict(v) for k, v in zone_counts.items()},
                    "names": class_label_cache,
                },
            )

            # --- save captures ---
            # 1) the exact frames alarm events were decided on
            to_save = []
            for req_ts in self.snapshot_requests:
                hit = _buffered_frame(snap_buffer, req_ts)
                if hit is None:
                    log.warning("Snapshot frame %.3f no longer buffered", req_ts)
                else:
                    to_save.append(hit)
            self.snapshot_requests.clear()
            # 2) while the alarm lasts, one frame per second
            now = time.monotonic()
            snapshot_trigger = self.external_alarm if self.rules_mode else detection_active
            if snapshot_trigger and should_detect and not self.disk_full and now - last_save_ts >= 1.0:
                to_save.append((frame_ts, frame_bytes))
            if to_save:
                last_save_ts = now
            for snap_ts, data in to_save:
                saved = write_snapshot(self.img_path, snap_ts, data)
                if not saved and not snapshot_failed:
                    log.error("Could not save detection snapshot in %s", self.img_path)
                snapshot_failed = not saved

            if (self.data_collection and self.data_collection.get("enabled")
                    and self.current_session_dir and not self.disk_full):
                mode = self.data_collection.get("mode", "frames")

                if mode == "frames":
                    # Release video writer if it was active
                    if self.video_writer:
                        self.video_writer.release()
                        self.video_writer = None

                    interval = max(1, int(self.data_collection.get("interval") or 1))
                    if frame_count % interval == 0:
                        ts_ms = int(time.time() * 1000)
                        raw_path = os.path.join(self.current_session_dir, f"raw_{ts_ms}.jpg")
                        saved = imwrite(raw_path, frame)
                        if not saved and not raw_failed:
                            log.error("Could not save data collection frame: %s", raw_path)
                        raw_failed = not saved

                elif mode == "video":
                    if self.video_writer is None and time.monotonic() >= video_retry_at:
                        # Initialize VideoWriter
                        ts_ms = int(time.time() * 1000)
                        # Switch to AVI/XVID for better stability on Windows
                        v_path = os.path.join(self.current_session_dir, f"rec_{ts_ms}.avi")
                        # MJPG is widely supported on Windows without extra codecs
                        fourcc = cv2.VideoWriter_fourcc(*'MJPG')
                        h, w = frame.shape[:2]
                        # Try to get real FPS from capture, else default to 20
                        fps = capture.get_fps()
                        if fps is None or fps <= 0 or fps > 120:
                            fps = 20.0

                        self.video_writer = VideoWriter(v_path, fourcc, fps, (w, h))
                        if not self.video_writer.isOpened():
                            # Retry later instead of on every frame (log spam)
                            log.error("Failed to open VideoWriter for path: %s (retrying in %ds)",
                                      self.video_writer.target, VIDEO_RETRY_S)
                            self.video_writer = None
                            video_retry_at = time.monotonic() + VIDEO_RETRY_S
                        else:
                            via = ("" if self.video_writer.target == v_path
                                   else f" (via {self.video_writer.target})")
                            log.info("Started video recording: %s%s at %d FPS (%dx%d)",
                                     v_path, via, fps, w, h)

                    if self.video_writer:
                        self.video_writer.write(frame)
            else:
                # Collection disabled (or disk full), ensure video writer is released
                if self.video_writer:
                    log.info("Closing video recording.")
                    self.video_writer.release()
                    self.video_writer = None

            frame_count += 1

            if frame_count == 1:
                log.info("First frame captured and queued")
            elif frame_count % 300 == 0:
                log.info("Frames processed: %d", frame_count)

        capture.release()
        log.info("Process stopped")

    def _start_new_session(self):
        ts_ms = int(time.time() * 1000)
        session_name = f"session_{ts_ms}"
        self.current_session_dir = os.path.join(self.img_path, "training", session_name)
        os.makedirs(self.current_session_dir, exist_ok=True)
        if self.log:
            self.log.info("Started new data collection session: %s", self.current_session_dir)

    # ------------------------------------------------------------------
    # Control command handler
    # ------------------------------------------------------------------

    def _process_commands(self, capture, detector, roi_polygon, roi_bbox, zone_data):
        """Drain the control queue (non-blocking)."""
        try:
            while True:
                cmd = self.control_queue.get_nowait()
                action = cmd.get("cmd")

                if action == "set_roi":
                    self.roi = cmd["points"]
                    roi_polygon, roi_bbox = _compute_roi(self.roi)
                    self.zones = None
                    zone_data = []

                elif action == "clear_roi":
                    self.roi = None
                    roi_polygon, roi_bbox = None, None
                    self.zones = None
                    zone_data = []

                elif action == "set_zones":
                    self.zones = cmd["zones"]
                    zone_data = _compute_zones(self.zones)
                    self.roi = None
                    roi_polygon, roi_bbox = None, None

                elif action == "clear_zones":
                    self.zones = None
                    zone_data = []

                elif action == "update_config":
                    if "confidence" in cmd:
                        self.confidence = cmd["confidence"]
                        detector.set_confidence(cmd["confidence"])
                    if "frame_skip" in cmd:
                        self.frame_skip = max(0, cmd["frame_skip"])
                    if "blur_faces" in cmd:
                        self.blur_faces = cmd["blur_faces"]
                    if "detect_classes" in cmd:
                        self.detect_classes = cmd["detect_classes"]
                    if "crop_enabled" in cmd:
                        self.crop_enabled = cmd["crop_enabled"]
                    if "crop_x" in cmd:
                        self.crop_x = cmd["crop_x"]
                    if "crop_y" in cmd:
                        self.crop_y = cmd["crop_y"]
                    if "crop_w" in cmd:
                        self.crop_w = cmd["crop_w"]
                    if "crop_h" in cmd:
                        self.crop_h = cmd["crop_h"]
                    if "rules_mode" in cmd:
                        self.rules_mode = bool(cmd["rules_mode"])
                        if not self.rules_mode:
                            self.external_alarm = False

                elif action == "set_alarm":
                    self.external_alarm = bool(cmd.get("active", False))

                elif action == "disk_full":
                    self.disk_full = bool(cmd.get("active", False))

                elif action == "snapshot":
                    if cmd.get("frame_ts") is not None:
                        self.snapshot_requests.append(float(cmd["frame_ts"]))

                elif action == "update_quality":
                    if "quality" in cmd:
                        self.jpeg_quality = max(10, min(100, int(cmd["quality"])))

                elif action == "update_data_collection":
                    if "config" in cmd:
                        new_config = cmd["config"]
                        was_enabled = self.data_collection.get("enabled", False) if self.data_collection else False
                        is_enabled = new_config.get("enabled", False)

                        if is_enabled and not was_enabled:
                            self._start_new_session()
                        elif not is_enabled and was_enabled:
                            if self.log: self.log.info("Session ended.")
                            self.current_session_dir = None

                        self.data_collection = new_config

                elif action == "get_frame":
                    req_id = cmd.get("req_id")
                    frame = capture.read()
                    payload = None
                    if frame is not None:
                        frame = frame.copy()
                        draw = cmd.get("draw", True)
                        if draw:
                            if zone_data:
                                for _zid, zn, zc, zp, _ in zone_data:
                                    _draw_roi(frame, zp, color=zc, label=zn)
                            elif roi_polygon is not None:
                                _draw_roi(frame, roi_polygon)
                        quality_params = [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality]
                        ok, buf = cv2.imencode(".jpg", frame, quality_params)
                        if ok:
                            payload = buf.tobytes()
                    # Never block: a stale, unconsumed reply must not stall the
                    # whole camera loop.  Replies are tagged so the caller can
                    # discard ones that belong to an earlier (timed-out) request.
                    _put_leaky(self.response_queue, (req_id, payload))

        except Empty:
            pass

        return roi_polygon, roi_bbox, zone_data
