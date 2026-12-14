"""Camera subprocess logic, run in-process with fake capture/detector."""

import asyncio
import multiprocessing as mp
import os
import queue
import sys
import threading
import time
import types

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("cv2")

import camera_process  # noqa: E402
import process_manager  # noqa: E402


class FakeCap:
    n = 0

    def __init__(self, url=None):
        pass

    def read(self):
        FakeCap.n += 1
        return np.full((100, 100, 3), FakeCap.n % 255, np.uint8)

    def reconnect(self):
        pass

    def release(self):
        pass

    def get_fps(self):
        return 25.0


class FakeDetector:
    def __init__(self, *a):
        pass

    def get_names(self):
        return {0: "person", 3: "car"}

    def is_ready(self):
        return True

    def set_confidence(self, c):
        pass

    def detect(self, frame, poly, bbox, classes):
        # class 3: one only in zone A, two in the A∩B overlap; class 0 outside zones
        boxes = [(10, 10, 20, 20, 3), (40, 40, 50, 50, 3), (42, 42, 48, 48, 3), (85, 85, 95, 95, 0)]
        return [{"x1": a, "y1": b, "x2": c, "y2": d, "confidence": 0.9, "in_roi": True, "class_id": k}
                for a, b, c, d, k in boxes if k in classes]


def _square(x0, y0, x1, y1):
    return [{"x": x0, "y": y0}, {"x": x1, "y": y0}, {"x": x1, "y": y1}, {"x": x0, "y": y1}]


def test_zone_class_counts_with_overlap(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "capture", types.SimpleNamespace(RTSPCapture=FakeCap))
    monkeypatch.setitem(sys.modules, "detector", types.SimpleNamespace(Detector=FakeDetector))
    zones = [{"id": "A", "name": "A", "points": _square(0, 0, 60, 60)},
             {"id": "B", "name": "B", "points": _square(30, 30, 70, 70)}]
    fq, eq, cq, rq = queue.Queue(1), queue.Queue(1), queue.Queue(), queue.Queue(1)
    stop = threading.Event()
    p = camera_process.CameraProcess(
        "c1", "rtsp://x", "n", 0.5, 0, None, zones, False, str(tmp_path),
        fq, eq, cq, rq, stop, detect_classes=[0, 3], rules_mode=True,
    )
    t = threading.Thread(target=p.run, daemon=True)
    t.start()
    try:
        ev = eq.get(timeout=5)
    finally:
        stop.set()
        t.join(5)

    assert ev["all_counts"] == {3: 3}
    assert ev["zone_counts"]["A"] == {3: 3}
    assert ev["zone_counts"]["B"] == {3: 2}
    assert ev["evaluated"] is True
    assert ev["names"].get(3) and ev["names"].get(0)
    # rules mode: no snapshots unless the main process reports a rule alarm
    assert not os.path.exists(os.path.join(str(tmp_path), "detections"))


def test_snapshot_request_saves_the_exact_event_frame(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "capture", types.SimpleNamespace(RTSPCapture=FakeCap))
    monkeypatch.setitem(sys.modules, "detector", types.SimpleNamespace(Detector=FakeDetector))
    fq, eq, cq, rq = queue.Queue(1), queue.Queue(1), queue.Queue(), queue.Queue(1)
    stop = threading.Event()
    p = camera_process.CameraProcess(
        "c1", "rtsp://x", "n", 0.5, 2, None, None, False, str(tmp_path),
        fq, eq, cq, rq, stop, detect_classes=[3], rules_mode=True,
    )
    t = threading.Thread(target=p.run, daemon=True)
    t.start()
    try:
        ev = eq.get(timeout=5)
        assert ev["frame_ts"] is not None
        time.sleep(0.2)   # later frames arrive meanwhile (frame_skip=2)
        cq.put({"cmd": "snapshot", "frame_ts": ev["frame_ts"]})
        from snapshots import snapshot_path
        path = snapshot_path(str(tmp_path), ev["frame_ts"])
        for _ in range(100):
            if os.path.exists(path):
                break
            time.sleep(0.02)
    finally:
        stop.set()
        t.join(5)

    assert os.path.exists(path)
    # only the requested frame (rules mode, no alarm active)
    assert os.listdir(os.path.dirname(path)) == [os.path.basename(path)]
    img = camera_process.cv2.imread(path)
    assert img is not None and img.shape[:2] == (100, 100)


def test_buffered_frame_lookup():
    buf = [(10.0, b"a"), (10.1, b"b"), (10.2, b"c")]
    assert camera_process._buffered_frame(buf, 10.1) == (10.1, b"b")
    assert camera_process._buffered_frame(buf, 10.17) == (10.2, b"c")
    assert camera_process._buffered_frame(buf, 12.0) is None


def _bare_proc(resp_q, ctrl_q):
    p = camera_process.CameraProcess.__new__(camera_process.CameraProcess)
    p.control_queue, p.response_queue, p.jpeg_quality = ctrl_q, resp_q, 75
    return p


def test_get_frame_never_blocks_on_full_response_queue():
    resp_q, ctrl_q = mp.Queue(maxsize=1), mp.Queue()
    proc = _bare_proc(resp_q, ctrl_q)
    ctrl_q.put({"cmd": "get_frame", "req_id": 1})
    ctrl_q.put({"cmd": "get_frame", "req_id": 2})
    time.sleep(0.2)
    done = threading.Event()
    threading.Thread(
        target=lambda: (proc._process_commands(FakeCap(), None, None, None, []), done.set()),
        daemon=True,
    ).start()
    assert done.wait(3), "camera loop blocked on response_queue.put()"


def test_request_frame_discards_stale_reply():
    resp_q, ctrl_q = mp.Queue(maxsize=1), mp.Queue()
    proc = _bare_proc(resp_q, ctrl_q)
    pm = process_manager.ProcessManager(img_path="unused")
    pm.response_queues["c"], pm.control_queues["c"] = resp_q, ctrl_q

    stop = threading.Event()

    def responder():
        while not stop.is_set():
            proc._process_commands(FakeCap(), None, None, None, [])
            time.sleep(0.02)

    threading.Thread(target=responder, daemon=True).start()
    camera_process._put_leaky(resp_q, (999, b"STALE"))
    try:
        buf = asyncio.run(pm.request_frame("c", draw=False, timeout=3))
    finally:
        stop.set()
    assert buf and buf != b"STALE" and buf[:2] == b"\xff\xd8"  # JPEG


def test_request_frame_unknown_camera():
    pm = process_manager.ProcessManager(img_path="unused")
    assert asyncio.run(pm.request_frame("nope")) is None


def test_compute_zones_uses_zone_color_as_bgr():
    sq = [{"x": 0, "y": 0}, {"x": 9, "y": 0}, {"x": 9, "y": 9}]
    zones = [{"id": "a", "name": "A", "points": sq, "color": "#EF4444"},
             {"id": "b", "name": "B", "points": sq, "severity": "danger"},  # legacy
             {"id": "c", "name": "C", "points": sq}]
    colors = [z[2] for z in camera_process._compute_zones(zones)]
    assert colors == [(0x44, 0x44, 0xEF), (0x44, 0x44, 0xEF), (0x81, 0xB9, 0x10)]


def test_overlay_text_is_ascii():
    assert camera_process.overlay_text("Gövde Kapağı İç Şase") == "Govde Kapagi Ic Sase"
    assert camera_process.overlay_text("Otobüs 0.91") == "Otobus 0.91"
    assert camera_process.overlay_text("Zone €") == "Zone ?"
