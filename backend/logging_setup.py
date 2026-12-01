"""Central logging for the main process and all camera processes.

Camera processes send their log records through a multiprocessing queue
(``QueueHandler``); the main process writes every record to

* a rotating log file   (``<data>/logs/vdetect.log``, 5 MB × 5),
* the console           (development runs only),
* an in-memory buffer   (last ``BUFFER_SIZE`` lines) read by the log window.

Passwords in RTSP URLs are masked before anything is written.
"""

from __future__ import annotations

import collections
import logging
import logging.handlers
import multiprocessing
import os
import re
import sys
import threading
import time

LOG_FILE_NAME = "vdetect.log"
LOG_FILE_BYTES = 5 * 1024 * 1024
LOG_FILE_COUNT = 5
BUFFER_SIZE = 5000

FILE_FORMAT = "%(asctime)s %(levelname)-7s [%(source)s] %(message)s"

# user:password@ — greedy up to the last '@' before the host so a raw '@'
# inside the password is masked too ('/' ends it: paths come after the host)
_RTSP_CRED = re.compile(r"(rtsp://[^:/@\s]+:)[^\s/]*@", re.IGNORECASE)


def mask_secrets(text: str) -> str:
    """rtsp://user:secret@host -> rtsp://user:***@host"""
    return _RTSP_CRED.sub(r"\1***@", text)


def source_of(record: logging.LogRecord) -> str:
    """Short origin key: camera id, 'PLC' or 'Sistem'."""
    cam = getattr(record, "camera_id", None)
    if cam:
        return cam
    if (record.name or "").startswith(("plc_manager", "plc_client", "backend.plc")):
        return "PLC"
    return "Sistem"


class _PrepareFilter(logging.Filter):
    """Masks secrets, freezes the message and tags the camera id."""

    def __init__(self, camera_id: str | None = None):
        super().__init__()
        self.camera_id = camera_id

    def filter(self, record: logging.LogRecord) -> bool:
        if self.camera_id and not getattr(record, "camera_id", None):
            record.camera_id = self.camera_id
        record.msg = mask_secrets(record.getMessage())
        record.args = None
        record.source = source_of(record)
        return True


class LogBuffer(logging.Handler):
    """Thread-safe ring buffer of recent records for the UI.

    The UI polls :meth:`since` with the last sequence number it has seen,
    so no Qt signals have to cross threads.
    """

    def __init__(self, capacity: int = BUFFER_SIZE):
        super().__init__()
        self._entries: collections.deque = collections.deque(maxlen=capacity)
        self._seq = 0
        self._lock2 = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry = {
                "seq": 0,
                "time": record.created,
                "level": record.levelno,
                "level_name": record.levelname,
                "source": getattr(record, "source", None) or source_of(record),
                "message": mask_secrets(record.getMessage()),
            }
            with self._lock2:
                self._seq += 1
                entry["seq"] = self._seq
                self._entries.append(entry)
        except Exception:
            self.handleError(record)

    def since(self, seq: int) -> list[dict]:
        with self._lock2:
            return [e for e in self._entries if e["seq"] > seq]

    @property
    def last_seq(self) -> int:
        with self._lock2:
            return self._seq


class _Dispatch(logging.Handler):
    """Hands records from camera processes to the main process' loggers."""

    def handle(self, record: logging.LogRecord) -> bool:
        logging.getLogger(record.name).handle(record)
        return True

    def emit(self, record):  # pragma: no cover - handle() is overridden
        pass


class MainLogging:
    """Logging state of the main process (returned by :func:`setup_main_logging`)."""

    def __init__(self, queue, buffer: LogBuffer, log_dir: str, listener, handlers):
        self.queue = queue
        self.buffer = buffer
        self.log_dir = log_dir
        self._listener = listener
        self._handlers = handlers

    @property
    def log_file(self) -> str:
        return os.path.join(self.log_dir, LOG_FILE_NAME)

    def shutdown(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None
        root = logging.getLogger()
        for h in self._handlers:
            root.removeHandler(h)
            try:
                h.flush()
                h.close()
            except Exception:
                pass
        self._handlers = []


def setup_main_logging(log_dir: str, console: bool | None = None,
                       level: int = logging.INFO) -> MainLogging:
    """Configure the root logger of the main process and start the listener."""
    os.makedirs(log_dir, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)

    prepare = _PrepareFilter()
    handlers = []
    file_handler = logging.handlers.RotatingFileHandler(
        os.path.join(log_dir, LOG_FILE_NAME), maxBytes=LOG_FILE_BYTES,
        backupCount=LOG_FILE_COUNT, encoding="utf-8",
    )
    file_handler.setFormatter(logging.Formatter(FILE_FORMAT))
    buffer = LogBuffer()
    for h in (file_handler, buffer):
        h.addFilter(prepare)
        root.addHandler(h)
        handlers.append(h)

    if console is None:
        # Windowed (frozen) Windows builds have no console
        console = not (getattr(sys, "frozen", False) and sys.platform == "win32")
    if console:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(logging.Formatter("[%(levelname)s] [%(source)s] %(message)s"))
        stream.addFilter(prepare)
        root.addHandler(stream)
        handlers.append(stream)

    queue = multiprocessing.Queue(-1)
    listener = logging.handlers.QueueListener(queue, _Dispatch())
    listener.start()
    return MainLogging(queue, buffer, log_dir, listener, handlers)


def setup_child_logging(queue, camera_id: str, level: int = logging.INFO) -> None:
    """Route all logging of a camera process to the main process."""
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)
    handler = logging.handlers.QueueHandler(queue)
    handler.addFilter(_PrepareFilter(camera_id))
    root.addHandler(handler)


def format_time(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts))
