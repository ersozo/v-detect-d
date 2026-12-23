"""Process lifecycle manager for camera subprocesses.

Creates / stops / monitors one CameraProcess per camera.
Exposes the IPC queues so the main process can read frames and events.
"""

import asyncio
import logging
import os
import multiprocessing
import re
import threading
from queue import Empty

from alarm_rules import effective_detect_classes, rules_enabled
from camera_process import CameraProcess
from image_io import recover_staged_videos

logger = logging.getLogger(__name__)


def capture_folder_name(camera_name: str) -> str:
    """Folder name used for a camera's captures (file-system safe)."""
    return re.sub(r'[^\w\-_\. ]', '_', camera_name or "Unnamed")


class ProcessManager:
    def __init__(self, img_path: str, log_queue=None):
        self.img_path = img_path
        self.log_queue = log_queue  # camera processes log through this queue
        self.processes: dict[str, CameraProcess] = {}
        self.frame_queues: dict[str, multiprocessing.Queue] = {}
        self.event_queues: dict[str, multiprocessing.Queue] = {}
        self.control_queues: dict[str, multiprocessing.Queue] = {}
        self.response_queues: dict[str, multiprocessing.Queue] = {}
        self.stop_events: dict[str, multiprocessing.Event] = {}
        self._camera_configs: dict[str, dict] = {}
        # Cameras that should run but whose process could not be started
        self._retry_start: dict[str, dict] = {}
        self._req_counter = 0
        # Videos a stopped camera could not move out of the ASCII staging
        # folder (Windows, non-ASCII capture path): finish them now.
        threading.Thread(target=recover_staged_videos, name="video-recover", daemon=True).start()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def try_start_camera(self, camera_config: dict) -> bool:
        """Like :meth:`start_camera`, but a failure (disk, memory, ...) is
        logged and retried by the health check instead of raised."""
        try:
            self.start_camera(camera_config)
            return True
        except Exception:
            logger.exception("Camera %s could not be started, will retry", camera_config.get("id"))
            self._retry_start[camera_config["id"]] = camera_config
            return False

    def start_camera(self, camera_config: dict) -> None:
        camera_id = camera_config["id"]
        self._retry_start.pop(camera_id, None)

        if camera_id in self.processes:
            self.stop_camera(camera_id)

        frame_q = multiprocessing.Queue(maxsize=1)
        event_q = multiprocessing.Queue(maxsize=1)
        control_q: multiprocessing.Queue = multiprocessing.Queue()
        response_q = multiprocessing.Queue(maxsize=1)
        stop_e = multiprocessing.Event()

        # Sanitized name for directory
        safe_name = capture_folder_name(camera_config.get("name", "Unnamed"))

        old_folder_name = f"{camera_id}_{safe_name}"
        old_cam_captures = os.path.join(self.img_path, old_folder_name)
        new_cam_captures = os.path.join(self.img_path, safe_name)

        # Migration logic
        if os.path.exists(old_cam_captures) and not os.path.exists(new_cam_captures):
            try:
                os.rename(old_cam_captures, new_cam_captures)
                logger.info("Folder migrated: %s -> %s", old_folder_name, safe_name)
            except Exception as e:
                logger.warning("Could not migrate folder: %s", e)
        elif not os.path.exists(new_cam_captures):
            # Also check old-old fallback if any
            old_fallback = os.path.join(self.img_path, camera_id)
            if os.path.exists(old_fallback):
                try: os.rename(old_fallback, new_cam_captures)
                except: pass

        cam_captures = new_cam_captures
        os.makedirs(cam_captures, exist_ok=True)

        proc = CameraProcess(
            camera_id=camera_id,
            rtsp_url=camera_config["url"],
            model_size=camera_config.get("model_size", "n"),
            confidence=camera_config.get("confidence", 0.5),
            frame_skip=camera_config.get("frame_skip", 0),
            roi=camera_config.get("roi"),
            zones=camera_config.get("zones"),
            blur_faces=camera_config.get("blur_faces", False),
            img_path=cam_captures,
            frame_queue=frame_q,
            event_queue=event_q,
            control_queue=control_q,
            response_queue=response_q,
            stop_event=stop_e,
            detect_classes=effective_detect_classes(camera_config),
            rules_mode=rules_enabled(camera_config),
            log_queue=self.log_queue,
            custom_model=camera_config.get("custom_model"),
            crop_enabled=camera_config.get("crop_enabled", False),
            crop_x=camera_config.get("crop_x", 0),
            crop_y=camera_config.get("crop_y", 0),
            crop_w=camera_config.get("crop_w", 0),
            crop_h=camera_config.get("crop_h", 0),
        )

        # Initialize data collection state from config
        dc_cfg = camera_config.get("data_collection")
        if dc_cfg is not None:
            if hasattr(dc_cfg, 'model_dump'): dc_cfg = dc_cfg.model_dump()
            elif hasattr(dc_cfg, 'dict'): dc_cfg = dc_cfg.dict()
            proc.data_collection = dc_cfg

        proc.start()

        self.processes[camera_id] = proc
        self.frame_queues[camera_id] = frame_q
        self.event_queues[camera_id] = event_q
        self.control_queues[camera_id] = control_q
        self.response_queues[camera_id] = response_q
        self.stop_events[camera_id] = stop_e
        self._camera_configs[camera_id] = camera_config

        logger.info(
            "Camera process started: %s (PID %s)", camera_id, proc.pid
        )

    def stop_camera(self, camera_id: str) -> None:
        self._retry_start.pop(camera_id, None)
        if camera_id not in self.processes:
            return

        # Signal stop
        if camera_id in self.stop_events:
            self.stop_events[camera_id].set()

        proc = self.processes.pop(camera_id)
        # Faster join for better UI responsiveness on exit
        proc.join(timeout=1.0)
        if proc.is_alive():
            proc.terminate()
            proc.join(timeout=0.5)

        # Explicitly close queues to avoid deadlocks/leaks
        for attr in ("frame_queues", "event_queues", "control_queues", "response_queues", "stop_events"):
            q_map = getattr(self, attr)
            if camera_id in q_map:
                obj = q_map.pop(camera_id)
                # Close Queue if applicable
                if hasattr(obj, 'close'):
                    try: obj.close()
                    except: pass
                if hasattr(obj, 'cancel_join_thread'):
                    try: obj.cancel_join_thread()
                    except: pass

        self._camera_configs.pop(camera_id, None)
        logger.info("Camera process stopped: %s", camera_id)

    def get_capture_dir(self, camera_id: str, config: dict | None = None) -> str:
        """Capture directory of a camera (named after the camera).

        Uses the running process' config, else *config* (e.g. for a stopped
        camera), else falls back to a folder named by id.
        """
        config = self._camera_configs.get(camera_id) or config
        if not config:
            return os.path.join(self.img_path, camera_id)

        return os.path.join(self.img_path, capture_folder_name(config.get("name", "Unnamed")))

    def rename_capture_dir(self, old_name: str, new_name: str) -> bool:
        """Move a camera's capture folder after a rename. Returns True if moved.

        Leaves everything as is if the new folder already exists (never
        merges or overwrites existing captures).
        """
        old_dir = os.path.join(self.img_path, capture_folder_name(old_name))
        new_dir = os.path.join(self.img_path, capture_folder_name(new_name))
        if old_dir == new_dir or not os.path.isdir(old_dir):
            return False
        if os.path.exists(new_dir):
            logger.warning("Capture folder %s already exists; keeping %s as is", new_dir, old_dir)
            return False
        try:
            os.rename(old_dir, new_dir)
            logger.info("Capture folder renamed: %s -> %s", old_dir, new_dir)
            return True
        except OSError as e:
            logger.warning("Could not rename capture folder: %s", e)
            return False

    def stop_all(self) -> None:
        """Stops all managed camera processes in parallel for faster shutdown."""
        pids = list(self.processes.keys())
        # 1. Signal all to stop immediately
        for camera_id in pids:
            if camera_id in self.stop_events:
                self.stop_events[camera_id].set()
        
        # 2. Join them with a collective timeout
        for camera_id in pids:
            self.stop_camera(camera_id)

    # ------------------------------------------------------------------
    # Commands → camera process
    # ------------------------------------------------------------------

    def send_command(self, camera_id: str, command: dict) -> None:
        q = self.control_queues.get(camera_id)
        if q is not None:
            try:
                q.put(command)
            except (OSError, ValueError):
                pass  # queue closed (camera stopping)

    def push_runtime_config(self, camera_config: dict) -> None:
        """Hot-apply settings that don't need a process restart."""
        camera_id = camera_config["id"]
        if camera_id in self._camera_configs:
            self._camera_configs[camera_id] = camera_config
        self.send_command(camera_id, {
            "cmd": "update_config",
            "confidence": camera_config.get("confidence", 0.5),
            "frame_skip": camera_config.get("frame_skip", 0),
            "blur_faces": camera_config.get("blur_faces", False),
            "detect_classes": effective_detect_classes(camera_config),
            "rules_mode": rules_enabled(camera_config),
            "crop_enabled": camera_config.get("crop_enabled", False),
            "crop_x": camera_config.get("crop_x", 0),
            "crop_y": camera_config.get("crop_y", 0),
            "crop_w": camera_config.get("crop_w", 0),
            "crop_h": camera_config.get("crop_h", 0),
        })

    async def request_frame(
        self, camera_id: str, draw: bool = True, timeout: float = 5.0
    ) -> bytes | None:
        """Ask the camera process for a single JPEG frame.

        Each request carries a unique id; replies left over from earlier
        timed-out requests are discarded instead of being returned.
        """
        q = self.response_queues.get(camera_id)
        if q is None or camera_id not in self.control_queues:
            return None

        # Drop any stale replies before issuing a new request
        while True:
            try:
                q.get_nowait()
            except Empty:
                break
            except (OSError, ValueError):
                return None

        self._req_counter += 1
        req_id = self._req_counter
        self.send_command(camera_id, {"cmd": "get_frame", "draw": draw, "req_id": req_id})

        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout

        def _wait(remaining: float):
            try:
                return q.get(timeout=remaining)
            except Empty:
                return None
            except (OSError, ValueError):  # queue closed (camera stopped)
                return None

        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return None
            reply = await loop.run_in_executor(None, _wait, remaining)
            if reply is None:
                return None
            reply_id, payload = reply
            if reply_id == req_id:
                return payload
            # otherwise: stale reply from an older request — keep waiting

    # ------------------------------------------------------------------
    # Health monitoring (self-healing)
    # ------------------------------------------------------------------

    async def health_check_loop(
        self, on_restart=None
    ) -> None:
        """Restart dead camera processes.

        *on_restart(camera_id)* is an optional async callback fired after
        a process is restarted so the caller can re-wire frame pumps etc.
        """
        while True:
            for camera_id in list(self.processes) + list(self._retry_start):
                try:
                    if self._restart_if_dead(camera_id) and on_restart is not None:
                        await on_restart(camera_id)
                except Exception:
                    # Never let one camera end the supervision of the others
                    logger.exception("Health check of camera %s failed", camera_id)
            await asyncio.sleep(10)

    def _restart_if_dead(self, camera_id: str) -> bool:
        proc = self.processes.get(camera_id)
        if proc is None:
            config = self._retry_start.get(camera_id)
        elif proc.is_alive():
            return False
        else:
            config = self._camera_configs.get(camera_id)
            logger.warning("Camera %s died (exit=%s), restarting …", camera_id, proc.exitcode)
        if config is None:
            return False
        self.stop_camera(camera_id)
        return self.try_start_camera(config)
