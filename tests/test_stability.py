"""Regression tests for long-running / failure situations (audit 2026-12)."""

import asyncio
import os
import queue
import sys
import threading
import time
import types

import pytest

import capture
import plc_manager
import process_manager
from conftest import FakePLC
from event_store import EventStore
from logging_setup import mask_secrets
from models import CameraConfig

PLC = {"id": "p1", "name": "P", "enabled": True, "ip": "10.0.0.1", "rack": 0, "slot": 1,
       "db_number": 20, "lifebit_byte": 0, "lifebit_bit": 0, "detection_byte": 0, "detection_bit": 1}


def run_manager(pm, scenario):
    async def main():
        task = asyncio.create_task(pm.run())
        try:
            await scenario(task)
        finally:
            pm.stop()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    asyncio.run(main())


# --- PLC manager -------------------------------------------------------------

def test_editing_plcs_while_io_runs_does_not_kill_the_loop(monkeypatch):
    """The UI edits its config dict in place, also while a PLC is being read."""
    read = FakePLC.db_read
    monkeypatch.setattr(FakePLC, "db_read", lambda self, *a: (time.sleep(0.02), read(self, *a))[1])
    cfg = {"instances": {"p1": dict(PLC)}}
    pm = plc_manager.PLCManager()
    pm.set_config(cfg)

    async def scenario(task):
        await asyncio.sleep(0.3)
        for i in range(15):
            cfg["instances"][f"n{i}"] = dict(PLC, enabled=False)
            await asyncio.sleep(0.03)
        assert not task.done()
    run_manager(pm, scenario)


def test_bad_event_of_one_camera_does_not_stop_the_others():
    good, bad = queue.Queue(), queue.Queue()
    pm = plc_manager.PLCManager()
    alerts, faults = [], []
    pm.set_alert_callback(lambda a: alerts.append((a["camera_id"], a["is_detected"])))
    pm.set_fault_callback(lambda *a: faults.append(a))
    pm.set_cameras({"bad": {}, "good": {}})
    pm.set_event_queues({"bad": bad, "good": good})

    async def scenario(task):
        bad.put({"is_detected": True})
        await asyncio.sleep(0.25)
        assert alerts == [("bad", True)]
        bad.put("not an event")
        await asyncio.sleep(0.25)
        good.put({"is_detected": True})
        await asyncio.sleep(0.25)
        assert not task.done()
        assert alerts[1:] == [("bad", False), ("good", True)]   # cleared, not latched
    run_manager(pm, scenario)


def test_camera_that_cannot_be_evaluated_is_a_fault(monkeypatch):
    pm = plc_manager.PLCManager()
    faults = []
    pm.set_fault_callback(lambda *a: faults.append(a))
    pm.set_event_queues({"c": queue.Queue()})
    monkeypatch.setattr(pm, "_evaluate_camera", lambda *a: 1 / 0)
    pm._evaluate(100.0)
    pm._evaluate(100.0 + plc_manager.FAULT_HOLD_SECONDS)
    assert faults == [("c", True, plc_manager.FAULT_INTERNAL)]


def test_unresponsive_plc_does_not_delay_the_others(monkeypatch):
    read, write, writes = FakePLC.db_read, FakePLC.db_write, []

    def slow_read(self, *a):
        if self.ip == "slow":
            time.sleep(1.0)
        return read(self, *a)

    def counted_write(self, *a):
        if self.ip == "ok":
            writes.append(time.monotonic())
        return write(self, *a)

    monkeypatch.setattr(FakePLC, "db_read", slow_read)
    monkeypatch.setattr(FakePLC, "db_write", counted_write)
    pm = plc_manager.PLCManager()
    pm.set_config({"instances": {"a": dict(PLC, ip="slow"), "b": dict(PLC, ip="ok")}})

    async def scenario(task):
        await asyncio.sleep(2.0)
        assert max(b - a for a, b in zip(writes, writes[1:])) < 0.6
        assert len(writes) >= 8
    run_manager(pm, scenario)


def test_trigger_of_unresponsive_plc_becomes_unknown():
    pm = plc_manager.PLCManager()
    cam = {"alarm_rules": {"gate": {"mode": "plc", "plc": {"plc_id": "p1", "byte_idx": 4, "bit_idx": 0}}}}
    pm._trigger_values[("p1", None, 4, 0)] = True
    pm._trigger_ts["p1"] = 100.0
    assert pm._trigger_for(cam, 100.5) is True
    assert pm._trigger_for(cam, 100.0 + plc_manager.TRIGGER_MAX_AGE + 0.1) is None


def test_corrected_output_address_does_not_block_the_plc(monkeypatch):
    """The old, non-existent address is reset "once" - which can never succeed."""
    read = FakePLC.db_read

    def limited(self, db, start, size):
        if start >= 100:
            raise RuntimeError("Address out of range")
        return read(self, db, start, size)

    monkeypatch.setattr(FakePLC, "db_read", limited)
    pm = plc_manager.PLCManager()
    pm.set_config({"instances": {"p1": PLC}})
    pm.set_cameras({"c": {"plc_outputs": [{"plc_id": "p1", "byte_idx": 500, "bit_idx": 0}]}})
    pm.set_cameras({"c": {"plc_outputs": [{"plc_id": "p1", "byte_idx": 5, "bit_idx": 0}]}})
    assert pm._pending_clears

    async def scenario(task):
        await asyncio.sleep(0.6)
        assert pm.get_statuses() == {"p1": True} and not pm._pending_clears
    run_manager(pm, scenario)


def test_moved_plc_bits_are_reset_although_ui_edits_in_place():
    cfg = {"instances": {"p1": dict(PLC, fault_byte=5, fault_bit=0)}}
    pm = plc_manager.PLCManager()
    pm.set_config(cfg)
    cfg["instances"]["p1"] = dict(PLC, detection_bit=3)     # fault removed, detection moved
    pm.set_config(cfg)
    assert pm._pending_clears == {("p1", None, 5, 0), ("p1", None, 0, 1)}


def test_db_change_resets_bits_in_the_old_db_but_never_in_another_plc():
    pm = plc_manager.PLCManager()
    pm.set_config({"instances": {"p1": PLC}})
    pm.set_cameras({"c": {"plc_outputs": [{"plc_id": "p1", "byte_idx": 2, "bit_idx": 5}]}})
    pm.set_config({"instances": {"p1": dict(PLC, db_number=30)}})
    assert ("p1", 20, 2, 5) in pm._pending_clears and ("p1", 20, 0, 1) in pm._pending_clears
    pm.set_config({"instances": {"p1": dict(PLC, db_number=30, ip="10.0.0.9")}})
    assert not pm._pending_clears


def test_corrected_ip_connects_immediately(monkeypatch):
    def connect(self, ip, rack, slot):
        if ip == "bad":
            raise RuntimeError("unreachable")
        self.ip = ip

    monkeypatch.setattr(FakePLC, "connect", connect)
    pm = plc_manager.PLCManager()
    pm.set_config({"instances": {"p1": dict(PLC, ip="bad")}})

    async def scenario(task):
        await asyncio.sleep(0.3)
        assert pm.get_statuses() == {"p1": False}
        pm.set_config({"instances": {"p1": PLC}})
        await asyncio.sleep(0.4)
        assert pm.get_statuses() == {"p1": True}
        pm.set_config({"instances": {}})
        assert pm.get_statuses() == {}                      # deleted PLC is not "offline"
    run_manager(pm, scenario)


@pytest.mark.parametrize("jump", [-3600, 3600])
def test_clock_change_does_not_hold_the_alarm(monkeypatch, jump):
    q = queue.Queue()
    pm = plc_manager.PLCManager()
    pm.set_cameras({"c": {}})
    pm.set_event_queues({"c": q})
    real = time.time

    async def scenario(task):
        q.put({"is_detected": True})
        await asyncio.sleep(0.25)
        assert pm.get_alarm("c")
        monkeypatch.setattr(time, "time", lambda: real() + jump)
        for _ in range(12):
            q.put({"is_detected": False})
            await asyncio.sleep(0.1)
        assert not pm.get_alarm("c")
    run_manager(pm, scenario)


def test_user_restart_gets_startup_grace():
    q = queue.Queue()
    pm = plc_manager.PLCManager()
    faults = []
    pm.set_fault_callback(lambda *a: faults.append(a))
    pm.set_cameras({"c": {}})
    pm.set_event_queues({"c": q})
    q.put({"is_detected": False, "model_ok": True})
    pm._drain_events()
    t = pm._last_event_ts["c"]
    pm._evaluate(t)
    pm.camera_restarted("c")
    pm._evaluate(t + 1)
    pm._evaluate(t + 20)                                    # connecting, loading the model
    pm._evaluate(t + 20 + plc_manager.FAULT_HOLD_SECONDS)
    assert faults == []


# --- Camera process ----------------------------------------------------------

def _camera(tmp_path, monkeypatch, cap_cls, det_cls, **kw):
    import camera_process
    monkeypatch.setitem(sys.modules, "capture", types.SimpleNamespace(RTSPCapture=cap_cls))
    monkeypatch.setitem(sys.modules, "detector", types.SimpleNamespace(Detector=det_cls))
    return camera_process.CameraProcess(
        "c1", "rtsp://x", "n", 0.5, 0, None, None, False, str(tmp_path), queue.Queue(1),
        queue.Queue(1), queue.Queue(), queue.Queue(1), threading.Event(), **kw)


def test_camera_crash_reason_is_logged(tmp_path, monkeypatch, caplog):
    from test_camera_process import FakeCap, FakeDetector

    class Broken(FakeDetector):
        def detect(self, *a):
            raise RuntimeError("inference exploded")

    p = _camera(tmp_path, monkeypatch, FakeCap, Broken)
    with caplog.at_level("CRITICAL"), pytest.raises(SystemExit) as e:
        p.run()
    assert e.value.code == 1 and "inference exploded" in caplog.text


def test_frame_buffer_stays_small_when_the_clock_is_set_back(tmp_path, monkeypatch):
    import camera_process
    from test_camera_process import FakeCap, FakeDetector
    sizes, real, t0 = [], time.time, time.time()

    class Buffer(camera_process.deque):
        def append(self, x):
            super().append(x)
            sizes.append(len(self))

    monkeypatch.setattr(camera_process, "deque", Buffer)
    p = _camera(tmp_path, monkeypatch, FakeCap, FakeDetector, detect_classes=[3], rules_mode=True)
    t = threading.Thread(target=p.run, daemon=True)
    t.start()
    try:
        time.sleep(0.5)
        # Frozen + set back: only the entries at the new time may remain
        monkeypatch.setattr(time, "time", lambda: t0 - 3600)
        time.sleep(0.2)
        before = len(sizes)
        monkeypatch.setattr(time, "time", lambda: real() - 7200)
        time.sleep(0.3)
    finally:
        p.stop_event.set()
        t.join(5)
    assert min(sizes[before:]) <= 2                         # old frames were dropped


def test_reconnect_pause_ends_when_stopping(monkeypatch):
    from test_capture import FakeVideoCapture
    monkeypatch.setattr(capture.cv2, "VideoCapture", FakeVideoCapture)
    cap = capture.RTSPCapture("rtsp://x")
    cap.stop_event = threading.Event()
    cap.stop_event.set()
    t0 = time.monotonic()
    cap.reconnect()
    assert time.monotonic() - t0 < 1.0 and cap.read(timeout=0.1) is None
    cap.release()


def test_abandoned_reader_does_not_break_the_new_connection(monkeypatch):
    release = threading.Event()

    class Cap:
        first = True

        def __init__(self, *a):
            self.stuck, Cap.first = Cap.first, False

        def set(self, *a): pass
        def isOpened(self): return True
        def release(self): pass

        def read(self):
            if self.stuck:
                release.wait()
                return False, None
            time.sleep(0.01)
            return True, b"frame"

    monkeypatch.setattr(capture.cv2, "VideoCapture", Cap)
    monkeypatch.setattr(capture.RTSPCapture, "READ_TIMEOUT", -0.9)   # join gives up quickly
    monkeypatch.setattr(capture.RTSPCapture, "RECONNECT_DELAY", 0.0)
    cap = capture.RTSPCapture("rtsp://x")
    cap.reconnect()
    release.set()                                           # the old read() returns only now
    time.sleep(0.1)
    assert not cap._failed and cap.read(timeout=1) == b"frame"
    cap._stop.set()


# --- Process manager ---------------------------------------------------------

def test_health_check_survives_a_failing_restart(monkeypatch):
    pm = process_manager.ProcessManager(img_path="unused")
    dead = types.SimpleNamespace(is_alive=lambda: False, exitcode=1, join=lambda timeout=None: None)
    started, fail = [], {"on": True}

    def start(cfg):
        if fail["on"]:
            raise OSError("out of memory")
        pm._retry_start.pop(cfg["id"], None)
        started.append(cfg["id"])

    monkeypatch.setattr(pm, "start_camera", start)
    pm.processes["c"], pm._camera_configs["c"] = dead, {"id": "c"}
    assert pm._restart_if_dead("c") is False
    fail["on"] = False
    assert pm._restart_if_dead("c") is True and started == ["c"]     # not forgotten
    assert pm._restart_if_dead("c") is False

    pm._retry_start["d"] = {"id": "d"}
    pm.stop_camera("d")                                     # user stopped it: no retry
    assert "d" not in pm._retry_start


# --- Storage / config --------------------------------------------------------

def test_damaged_event_db_is_set_aside(tmp_path):
    db = tmp_path / "events.db"
    db.write_bytes(b"garbage" * 1000)
    es = EventStore(str(db))
    es.log("c", True, 1)
    assert es.count() == 1
    es.close()
    kept = [f for f in os.listdir(tmp_path) if ".corrupt-" in f]
    assert len(kept) == 1 and (tmp_path / kept[0]).read_bytes().startswith(b"garbage")


def test_events_are_pruned_while_running(tmp_path):
    es = EventStore(str(tmp_path / "e.db"), retention_days=90)
    es.log("c", True, 1, timestamp=time.time() - 91 * 86400)
    assert es.count() == 1
    es._last_prune -= 90000
    es.log("c", True, 1)
    assert es.count() == 1
    es.close()


def test_password_with_slash():
    from urllib.parse import unquote, urlsplit
    url = CameraConfig(id="c", name="n", ip="10.0.0.5", password="a/b@c#1").get_rtsp_url()
    assert urlsplit(url).hostname == "10.0.0.5" and unquote(urlsplit(url).password) == "a/b@c#1"
    assert mask_secrets(url) == "rtsp://admin:***@10.0.0.5:554"


def test_failed_save_is_reported(monkeypatch, tmp_path):
    import config
    messages = []
    monkeypatch.setattr(config, "CAMERAS_DB_FILE", str(tmp_path / "missing" / "cameras_db.json"))
    monkeypatch.setattr(config, "_save_error_handler", messages.append)
    config.save_cameras({})
    assert len(messages) == 1


# --- UI ----------------------------------------------------------------------

def test_busy_ui_does_not_pile_up_frames():
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QObject, Slot
    from PySide6.QtWidgets import QApplication
    from test_camera_worker import _jpeg
    app = QApplication.instance() or QApplication([])
    from desktop.ui.camera_widget import CameraWorker

    class Source:
        def get(self, timeout):
            time.sleep(0.005)
            return _jpeg(10)

    class Receiver(QObject):
        count = 0

        @Slot(object, str)
        def frame(self, _img, _cid):
            self.count += 1

    src, rx = Source(), Receiver()
    worker = CameraWorker("c", lambda: src)
    worker.new_frame.connect(rx.frame)
    worker.start()
    try:
        time.sleep(0.5)                                     # UI thread busy
        app.processEvents()
        assert 1 <= rx.count <= 3
        end = time.time() + 2                               # and the feed goes on
        while time.time() < end and rx.count < 10:
            app.processEvents()
            time.sleep(0.005)
        assert rx.count >= 10
    finally:
        worker.stop()


def test_single_instance_lock(tmp_path):
    pytest.importorskip("PySide6")
    import subprocess
    from desktop.main import acquire_single_instance
    lock = acquire_single_instance(str(tmp_path))
    assert lock is not None
    code = ("import sys; from desktop.main import acquire_single_instance as a;"
            "sys.exit(0 if a(sys.argv[1]) is None else 1)")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    run = lambda: subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=root).returncode  # noqa: E731
    assert run() == 0                                       # refused while we hold it
    lock.unlock()
    assert run() == 1
