"""Image file writing that works with any path on every OS.

``cv2.imwrite`` on Windows cannot open paths with non-ASCII characters
(e.g. a camera named "Gövde Hattı" or a Turkish user folder) and fails
silently by returning False.  Ultralytics used to monkey-patch cv2 with a
Unicode-safe version on import; since the app no longer imports it, we
encode in memory and let numpy write the bytes (Python's Unicode file API).
"""

import logging
import os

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
