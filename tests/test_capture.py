"""RTSPCapture reader thread: latest frame only, each frame at most once."""

import threading
import time

import pytest

np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")

import capture  # noqa: E402


class FakeVideoCapture:
    """Produces numbered frames every *interval* seconds; fails after *limit*."""

    interval = 0.01
    limit = None

    def __init__(self, url, backend=None, params=None):
        self.n = 0
        self.opened = True

    def set(self, *a):
        pass

    def isOpened(self):
        return self.opened

    def read(self):
        time.sleep(self.interval)
        if self.limit is not None and self.n >= self.limit:
            return False, None
        self.n += 1
        return True, np.full((2, 2, 3), self.n % 256, np.uint8)

    def get(self, prop):
        return 25.0

    def release(self):
        self.opened = False


@pytest.fixture
def fake_cv(monkeypatch):
    monkeypatch.setattr(capture.cv2, "VideoCapture", FakeVideoCapture)
    monkeypatch.setattr(capture.RTSPCapture, "RECONNECT_DELAY", 0.0)
    FakeVideoCapture.interval, FakeVideoCapture.limit = 0.01, None
    yield
    FakeVideoCapture.limit = None


def test_each_frame_returned_at_most_once(fake_cv):
    cap = capture.RTSPCapture("rtsp://x")
    seen = [int(cap.read()[0, 0, 0]) for _ in range(20)]
    cap.release()
    assert seen == sorted(seen) and len(set(seen)) == 20     # strictly increasing


def test_fast_consumer_gets_every_frame(fake_cv):
    """Video recording case: loop keeps up -> no frames skipped."""
    FakeVideoCapture.interval = 0.02
    cap = capture.RTSPCapture("rtsp://x")
    seen = [int(cap.read()[0, 0, 0]) for _ in range(15)]
    cap.release()
    assert seen == list(range(seen[0], seen[0] + 15))


def test_slow_consumer_gets_latest_frame(fake_cv):
    """Inference slower than camera -> newest frame, no backlog."""
    cap = capture.RTSPCapture("rtsp://x")
    cap.read()
    time.sleep(0.2)                      # ~20 frames arrive meanwhile
    latest = int(cap.read()[0, 0, 0])
    produced = cap._seq
    cap.release()
    assert produced - latest <= 1


def test_stream_failure_then_reconnect(fake_cv):
    FakeVideoCapture.limit = 3
    cap = capture.RTSPCapture("rtsp://x")
    frames = [cap.read(timeout=1) for _ in range(4)]
    assert all(f is not None for f in frames[:1]) and frames[-1] is None
    FakeVideoCapture.limit = None
    cap.reconnect()
    assert cap.read(timeout=1) is not None
    cap.release()


def test_timeout_returns_none(fake_cv):
    FakeVideoCapture.interval = 0.5
    cap = capture.RTSPCapture("rtsp://x")
    t0 = time.time()
    assert cap.read(timeout=0.1) is None
    assert time.time() - t0 < 0.4
    cap.release()


def test_not_opened_returns_none(fake_cv, monkeypatch):
    monkeypatch.setattr(FakeVideoCapture, "isOpened", lambda self: False)
    cap = capture.RTSPCapture("rtsp://x")
    assert cap.read(timeout=0.1) is None
    cap.release()
    assert threading.active_count() >= 1
