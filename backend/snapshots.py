"""Write and locate the detection snapshots that belong to alarm events.

Snapshots are written by the camera process as
``<camera dir>/detections/<YY.MM.DD>/<unix milliseconds>.jpg``, named after
the capture time of the frame they show.  Every detection event carries
that time (``frame_ts``), and an alarm event stores it as ``snapshot_ts``,
so the event list opens exactly the frame whose counts it reports.

Older events have no ``snapshot_ts`` and older snapshots are named in whole
seconds; for those :func:`find_snapshot` picks the file closest in time.
"""

import os
from datetime import datetime

DATE_FMT = "%y.%m.%d"


# Stems longer than this are milliseconds (seconds stay 10 digits until 2286)
_MS_DIGITS = 12


def snapshot_path(camera_dir: str, ts: float) -> str:
    """Where the snapshot of the frame captured at *ts* is (to be) stored."""
    day = datetime.fromtimestamp(ts).strftime(DATE_FMT)
    return os.path.join(camera_dir, "detections", day, f"{int(ts * 1000)}.jpg")


def write_snapshot(camera_dir: str, ts: float, jpeg: bytes) -> str | None:
    """Store the JPEG of the frame captured at *ts*; path, or None on failure.

    A frame that already has a snapshot is not written again.
    """
    path = snapshot_path(camera_dir, ts)
    if os.path.exists(path):
        return path
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(jpeg)
        os.replace(tmp, path)  # never expose a half-written file
    except OSError:
        return None
    return path


def _candidates(folder: str):
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        stem, ext = os.path.splitext(name)
        if ext.lower() == ".jpg" and stem.isdigit():
            ts = int(stem) / 1000 if len(stem) >= _MS_DIGITS else int(stem)
            yield ts, os.path.join(folder, name)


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
