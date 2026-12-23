"""RTSP frame capture with automatic reconnection.

Decoupled from detection — this module only reads frames.
"""

import logging
import os
import threading
import time

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# Force TCP for RTSP stability (avoids UDP packet loss & SETUP 500 errors)
os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"


class RTSPCapture:
    """cv2.VideoCapture wrapper with a background reader thread.

    The reader thread decodes every frame as soon as it arrives and keeps
    only the newest one, so:

    * the processing loop always gets the *latest* frame (no FFmpeg buffer
      latency when inference is slower than the camera), and
    * each frame is handed out at most once (``read`` waits for a new one),
      so a loop that keeps up (e.g. video recording, AI paused) sees every
      frame at the camera's real rate.
    """

    RECONNECT_DELAY = 2.0
    READ_TIMEOUT = 5.0  # no new frame for this long -> treat as disconnected
    OPEN_TIMEOUT = 15.0  # an unreachable camera (OpenCV default: 30 s)

    def __init__(self, url: str):
        self.url = url
        self._cap: cv2.VideoCapture | None = None
        self._cond = threading.Condition()
        self._frame: np.ndarray | None = None
        self._seq = 0           # incremented for every decoded frame
        self._last_read_seq = 0
        self._failed = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Set by the owner to end the reconnect pause early when it is stopping
        self.stop_event = None
        self._connect()

    # ------------------------------------------------------------------
    def _connect(self) -> None:
        self._stop_reader()
        if self._cap is not None:
            self._cap.release()

        # With the read timeout a silent stream ends cap.read() by itself, so
        # the reader thread can be joined instead of being abandoned.
        self._cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG, [
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, int(self.OPEN_TIMEOUT * 1000),
            cv2.CAP_PROP_READ_TIMEOUT_MSEC, int(self.READ_TIMEOUT * 1000),
        ])
        self._cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        with self._cond:
            self._frame = None
            self._failed = False
            self._last_read_seq = self._seq

        if self._cap.isOpened():
            logger.info("Connected: %s", self.url)
            self._stop = threading.Event()
            self._thread = threading.Thread(
                target=self._reader, args=(self._cap, self._stop),
                name="rtsp-reader", daemon=True,
            )
            self._thread.start()
        else:
            logger.warning("Failed to connect: %s", self.url)

    def _reader(self, cap, stop: threading.Event) -> None:
        while not stop.is_set():
            ret, frame = cap.read()
            with self._cond:
                if stop.is_set():
                    return  # abandoned: must not touch the new connection's state
                if not ret or frame is None:
                    self._failed = True
                    self._cond.notify_all()
                    return
                self._frame = frame
                self._seq += 1
                self._cond.notify_all()

    def _stop_reader(self) -> None:
        if self._thread is not None:
            self._stop.set()
            self._thread.join(timeout=self.READ_TIMEOUT + 1.0)
            if self._thread.is_alive():
                # Stuck inside cap.read(); releasing the capture underneath it
                # would be unsafe, so abandon this capture object instead.
                logger.warning("Reader thread did not stop; abandoning capture")
                self._cap = None
            self._thread = None

    # ------------------------------------------------------------------
    def read(self, timeout: float | None = None) -> np.ndarray | None:
        """Return the newest frame not returned before, waiting for one.

        Returns None if the stream failed or no new frame arrived within
        *timeout* (caller should then ``reconnect()``).
        """
        if self._thread is None:
            return None
        timeout = self.READ_TIMEOUT if timeout is None else timeout
        with self._cond:
            ok = self._cond.wait_for(
                lambda: self._seq != self._last_read_seq or self._failed,
                timeout=timeout,
            )
            if not ok or self._seq == self._last_read_seq:
                return None
            self._last_read_seq = self._seq
            return self._frame

    def reconnect(self) -> None:
        logger.info("Reconnecting to %s ...", self.url)
        self._stop_reader()
        if self.stop_event is None:
            time.sleep(self.RECONNECT_DELAY)
        elif self.stop_event.wait(self.RECONNECT_DELAY):
            return  # stopping: don't start another (slow) connection attempt
        self._connect()

    def release(self) -> None:
        self._stop_reader()
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def get_fps(self) -> float:
        if self._cap:
            return self._cap.get(cv2.CAP_PROP_FPS)
        return 0.0

    @staticmethod
    def test_connection(url: str, timeout: float = 5.0) -> dict:
        """Try opening the RTSP URL and return status + stream info."""
        cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        deadline = time.time() + timeout
        opened = cap.isOpened()
        frame_ok = False
        width, height, fps = 0, 0, 0.0

        if opened:
            while time.time() < deadline:
                ret, frame = cap.read()
                if ret and frame is not None:
                    height, width = frame.shape[:2]
                    fps = cap.get(cv2.CAP_PROP_FPS)
                    frame_ok = True
                    break

        cap.release()
        return {
            "reachable": opened and frame_ok,
            "opened": opened,
            "frame_received": frame_ok,
            "width": width,
            "height": height,
            "fps": round(fps, 1),
        }
