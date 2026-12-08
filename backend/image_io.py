"""Image and video file writing that works with any path on every OS.

``cv2.imwrite`` on Windows cannot open paths with non-ASCII characters
(e.g. a camera named "Gövde Hattı" or a Turkish user folder) and fails
silently by returning False.  Ultralytics used to monkey-patch cv2 with a
Unicode-safe version on import; since the app no longer imports it, we
encode in memory and let numpy write the bytes (Python's Unicode file API).

``cv2.VideoWriter`` has the same problem but cannot be redirected to an
in-memory buffer, so :class:`VideoWriter` gives it an ASCII path instead:
the folder's 8.3 short name, or else an ASCII staging folder from which the
finished file is moved to its real place.
"""

import logging
import os
import shutil
import sys
import tempfile
import threading
import uuid

import cv2
import numpy as np

logger = logging.getLogger(__name__)


def imwrite(path: str, img: np.ndarray, params: list[int] | None = None) -> bool:
    """Write *img* to *path* (format from the extension). True on success."""
    ext = os.path.splitext(path)[1] or ".jpg"
    try:
        ok, buf = cv2.imencode(ext, img, params or [])
        if not ok:
            return False
        buf.tofile(path)
        return True
    except (cv2.error, OSError, ValueError) as e:
        logger.debug("imwrite %s failed: %s", path, e)
        return False


# ----------------------------------------------------------------------
# Video
# ----------------------------------------------------------------------

STAGING_SUFFIX = ".target"  # sidecar next to a staged video: its destination


def _short_path(folder: str) -> str | None:
    """Windows 8.3 short form of an existing folder (None if unavailable)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(folder, buf, len(buf))
        return buf.value if 0 < n < len(buf) else None
    except Exception:
        return None


def _staging_candidates() -> list[str]:
    candidates = [os.path.join(tempfile.gettempdir(), "vdetect-video")]
    if os.environ.get("ProgramData"):
        candidates.append(os.path.join(os.environ["ProgramData"], "V-Detect", "video-staging"))
    return [d for d in candidates if d.isascii()]


def staging_dir() -> str | None:
    """An ASCII folder for videos whose real folder has no ASCII form."""
    for d in _staging_candidates():
        try:
            os.makedirs(d, exist_ok=True)
            return d
        except OSError:
            continue
    return None


def _move_staged(src: str) -> bool:
    """Move a staged video to the destination in its sidecar; True on success."""
    sidecar = src + STAGING_SUFFIX
    try:
        with open(sidecar, encoding="utf-8") as f:
            dst = f.read().strip()
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        os.remove(sidecar)
        logger.info("Video moved to %s", dst)
        return True
    except OSError as e:
        logger.error("Could not move staged video %s: %s", src, e)
        return False


def recover_staged_videos() -> int:
    """Finish moves that a stopped process could not (call once at start-up)."""
    moved = 0
    for d in _staging_candidates():
        if os.path.isdir(d):
            moved += _recover_dir(d)
    return moved


def _recover_dir(d: str) -> int:
    moved = 0
    for f in os.listdir(d):
        if f.endswith(STAGING_SUFFIX):
            src = os.path.join(d, f[: -len(STAGING_SUFFIX)])
            if os.path.exists(src):
                moved += _move_staged(src)
            else:
                try:
                    os.remove(os.path.join(d, f))
                except OSError:
                    pass
    return moved


class VideoWriter:
    """``cv2.VideoWriter`` for any *path* (see the module docstring).

    *ascii_only* says whether OpenCV needs an ASCII path; default: on Windows.
    """

    def __init__(self, path: str, fourcc: int, fps: float, size: tuple[int, int],
                 ascii_only: bool | None = None):
        self.path = path
        self.staged: str | None = None
        self.mover: threading.Thread | None = None
        if ascii_only is None:
            ascii_only = sys.platform == "win32"
        target = path
        if ascii_only and not path.isascii():
            folder, name = os.path.split(path)
            short = _short_path(folder)
            if short and short.isascii():
                target = os.path.join(short, name)
            else:
                stage = staging_dir()
                if stage is not None:
                    target = os.path.join(stage, f"{uuid.uuid4().hex[:8]}_{name}")
                    try:
                        with open(target + STAGING_SUFFIX, "w", encoding="utf-8") as f:
                            f.write(path)
                        self.staged = target
                    except OSError as e:
                        logger.error("Could not prepare video staging %s: %s", target, e)
                        target = path
        self.target = target
        self._writer = cv2.VideoWriter(target, fourcc, fps, size)
        if not self._writer.isOpened() and self.staged:
            for p in (self.staged + STAGING_SUFFIX, self.staged):
                try:
                    os.remove(p)
                except OSError:
                    pass
            self.staged = None

    def isOpened(self) -> bool:
        return self._writer.isOpened()

    def write(self, frame: np.ndarray) -> None:
        self._writer.write(frame)

    def release(self) -> None:
        """Close the file; a staged video is moved in the background.

        The mover is not a daemon thread, so the process waits for it before
        exiting; if the process is killed anyway, :func:`recover_staged_videos`
        finishes the move on the next start.
        """
        self._writer.release()
        if self.staged and os.path.exists(self.staged):
            self.mover = threading.Thread(target=_move_staged, args=(self.staged,),
                                          name="video-move")
            self.mover.start()
        self.staged = None
