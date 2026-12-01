"""Locate the detection snapshot that belongs to an alarm event.

Snapshots are written by the camera process as
``<camera dir>/detections/<YY.MM.DD>/<unix seconds>.jpg`` using *its own*
clock, while alarm events are time-stamped by the main process a little
earlier or later.  So instead of an exact filename match we pick the
snapshot closest in time, within a tolerance.
"""

import os
from datetime import datetime

DATE_FMT = "%y.%m.%d"


def _candidates(folder: str):
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        stem, ext = os.path.splitext(name)
        if ext.lower() == ".jpg" and stem.isdigit():
            yield int(stem), os.path.join(folder, name)


def find_snapshot(camera_dir: str, ts: float, tolerance: float = 5.0) -> str | None:
    """Path of the snapshot nearest to *ts* (±*tolerance* s), or None."""
    days = {
        datetime.fromtimestamp(ts - tolerance).strftime(DATE_FMT),
        datetime.fromtimestamp(ts).strftime(DATE_FMT),
        datetime.fromtimestamp(ts + tolerance).strftime(DATE_FMT),
    }
    folders = [os.path.join(camera_dir, "detections", d) for d in sorted(days)]
    folders.append(camera_dir)  # legacy layout: files directly in camera dir

    best, best_dt = None, None
    for folder in folders:
        for file_ts, path in _candidates(folder):
            dt = abs(file_ts - ts)
            if dt <= tolerance and (best_dt is None or dt < best_dt):
                best, best_dt = path, dt
    return best
