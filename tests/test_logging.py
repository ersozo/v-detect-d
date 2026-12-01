"""Central logging: masking, child-process records, file, buffer, log window."""

import logging
import multiprocessing as mp
import time

import pytest

import logging_setup
from logging_setup import mask_secrets, setup_child_logging, setup_main_logging


def _child(queue):
    """Runs in a spawned process, like a camera process does."""
    setup_child_logging(queue, "cam_7")
    logging.getLogger("capture").warning("Failed to connect: rtsp://admin:S3cr3t!@10.0.0.5:554/s1")
    logging.getLogger("camera.cam_7").info("First frame captured and queued")


@pytest.fixture
def main_logging(tmp_path):
    root = logging.getLogger()
    saved = (list(root.handlers), root.level)
    ml = setup_main_logging(str(tmp_path / "logs"), console=False)
    yield ml
    ml.shutdown()
    for h in list(root.handlers):
        root.removeHandler(h)
    for h in saved[0]:
        root.addHandler(h)
    root.setLevel(saved[1])


def _wait(pred, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


def test_mask_secrets():
    assert mask_secrets("rtsp://admin:p@ss@10.0.0.5:554/x") == "rtsp://admin:***@10.0.0.5:554/x"
    assert mask_secrets("rtsp://10.0.0.5/x") == "rtsp://10.0.0.5/x"
    assert mask_secrets("RTSP://u:x@h") == "RTSP://u:***@h"


def test_main_process_records(main_logging):
    logging.getLogger("plc_manager").error("PLC %s I/O error: %s", "p1", "timeout")
    logging.getLogger("config").info("Loaded %d cameras", 2)
    logging.getLogger("config").debug("hidden")
    entries = main_logging.buffer.since(0)
    assert [(e["source"], e["level_name"], e["message"]) for e in entries] == [
        ("PLC", "ERROR", "PLC p1 I/O error: timeout"),
        ("Sistem", "INFO", "Loaded 2 cameras"),
    ]
    for h in logging.getLogger().handlers:
        h.flush()
    text = open(main_logging.log_file, encoding="utf-8").read()
    assert "[PLC] PLC p1 I/O error: timeout" in text


def test_records_from_spawned_camera_process(main_logging):
    p = mp.get_context("spawn").Process(target=_child, args=(main_logging.queue,))
    p.start()
    p.join(60)
    assert p.exitcode == 0
    assert _wait(lambda: len([e for e in main_logging.buffer.since(0) if e["source"] == "cam_7"]) == 2)
    cam = [e for e in main_logging.buffer.since(0) if e["source"] == "cam_7"]
    assert cam[0]["message"] == "Failed to connect: rtsp://admin:***@10.0.0.5:554/s1"
    assert cam[0]["level_name"] == "WARNING"
    for h in logging.getLogger().handlers:
        h.flush()
    text = open(main_logging.log_file, encoding="utf-8").read()
    assert "S3cr3t" not in text and "[cam_7] First frame captured" in text


def test_buffer_is_bounded():
    buf = logging_setup.LogBuffer(capacity=3)
    for i in range(5):
        buf.handle(logging.makeLogRecord({"msg": f"m{i}", "levelno": 20, "levelname": "INFO"}))
    assert [e["message"] for e in buf.since(0)] == ["m2", "m3", "m4"]
    assert [e["message"] for e in buf.since(4)] == ["m4"]


def test_log_window_filters(main_logging):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from desktop.core.app_state import AppState
    from desktop.ui.log_window import LogWindow

    saved = (AppState.logging, AppState.cameras)
    AppState.logging, AppState.cameras = main_logging, {"cam_7": {"name": "Hat 7"}}
    try:
        rec = logging.makeLogRecord({"name": "capture", "msg": "Reconnecting to rtsp://a:b@h ...",
                                     "levelno": logging.INFO, "levelname": "INFO", "camera_id": "cam_7"})
        logging.getLogger("capture").handle(rec)
        logging.getLogger("plc_manager").error("PLC p1 I/O error")
        w = LogWindow()
        w.refresh()
        text = w.view.toPlainText()
        assert "[Hat 7] Reconnecting to rtsp://a:***@h ..." in text and "[PLC] PLC p1 I/O error" in text

        w.level_combo.setCurrentIndex(w.level_combo.findData(logging.ERROR))
        assert "Reconnecting" not in w.view.toPlainText() and "I/O error" in w.view.toPlainText()

        w.level_combo.setCurrentIndex(w.level_combo.findData(logging.INFO))
        w.source_combo.setCurrentIndex(w.source_combo.findData("cam_7"))
        assert "Reconnecting" in w.view.toPlainText() and "I/O error" not in w.view.toPlainText()

        w.source_combo.setCurrentIndex(0)
        w.search_input.setText("plc p1")
        assert w.view.toPlainText().strip().endswith("PLC p1 I/O error")

        w.search_input.clear()
        w.clear_view()
        logging.getLogger("config").warning("new line")
        w.refresh()
        assert w.view.toPlainText().strip().endswith("new line")
        w.close()
        app.processEvents()
    finally:
        AppState.logging, AppState.cameras = saved
