"""CameraWorker recovers when the camera process gets new queues (#6)."""

import multiprocessing as mp
import time

import pytest

pytest.importorskip("PySide6")
cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from PySide6.QtWidgets import QApplication  # noqa: E402


def _jpeg(v):
    return cv2.imencode(".jpg", np.full((4, 4, 3), v, np.uint8))[1].tobytes()


def test_worker_follows_restarted_queue():
    app = QApplication.instance() or QApplication([])
    from desktop.ui.camera_widget import CameraWorker

    queues = {"c": mp.Queue(maxsize=1)}
    worker = CameraWorker("c", lambda: queues.get("c"))
    got = []
    worker.new_frame.connect(lambda img, cid: got.append(img.pixel(0, 0)))
    worker.start()

    def pump(pred, timeout=3.0):
        end = time.time() + timeout
        while time.time() < end and not pred():
            app.processEvents()
            time.sleep(0.02)
        return pred()

    try:
        queues["c"].put(_jpeg(10))
        assert pump(lambda: len(got) >= 1)

        # Simulate a restart: old queue closed, new queue registered
        old = queues.pop("c")
        old.close()
        time.sleep(0.3)
        queues["c"] = mp.Queue(maxsize=1)
        queues["c"].put(_jpeg(200))
        assert pump(lambda: len(got) >= 2), "worker did not pick up the new queue"
    finally:
        worker.stop()
