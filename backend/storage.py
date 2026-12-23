"""Keep the capture folder from filling the disk.

* Alarm snapshots older than ``retention_days`` are deleted.
* Above ``max_disk_percent`` the oldest snapshots go first, but never those of
  the last ``PROTECTED_DAYS``: the disk may be full for other reasons, and
  that must not cost the recent alarm history.
* If the disk is still above the limit, the cameras are told to pause data
  collection and the once-per-second snapshots.  The image of each alarm start
  is still saved.

Training data (``training/``) is never deleted; the user collected it on purpose.
Only ``<camera>/detections/<YY.MM.DD>/<digits>.jpg`` files are ever touched.
"""

import logging
import os
import shutil
from datetime import date, datetime, timedelta

from snapshots import DATE_FMT

logger = logging.getLogger(__name__)

PROTECTED_DAYS = 7
CHECK_SECONDS = 60


def disk_percent(path: str) -> float:
    """How full the disk holding *path* is (0..100)."""
    usage = shutil.disk_usage(path)
    return 100.0 * (1 - usage.free / usage.total)


def snapshot_days(captures_dir: str) -> list[tuple[date, str]]:
    """(day, folder) of every snapshot day folder, oldest first."""
    found = []
    try:
        cameras = [e.path for e in os.scandir(captures_dir) if e.is_dir(follow_symlinks=False)]
    except OSError:
        return []
    for cam in cameras:
        try:
            entries = list(os.scandir(os.path.join(cam, "detections")))
        except OSError:
            continue  # no snapshots of this camera
        for e in entries:
            try:
                day = datetime.strptime(e.name, DATE_FMT).date()
            except ValueError:
                continue  # not ours
            if e.is_dir(follow_symlinks=False):
                found.append((day, e.path))
    return sorted(found)


def _delete_day(folder: str) -> int:
    """Delete the snapshots in a day folder (and the folder, if then empty)."""
    removed = 0
    for name in os.listdir(folder):
        stem, ext = os.path.splitext(name)
        if ext.lower() == ".jpg" and stem.isdigit():
            try:
                os.remove(os.path.join(folder, name))
                removed += 1
            except OSError as e:
                logger.debug("Could not delete %s: %s", name, e)
    try:
        os.rmdir(folder)
    except OSError:
        pass  # something else is in there: leave it
    return removed


def clean_up(captures_dir: str, retention_days: int, max_disk_percent: int,
             today: date | None = None) -> tuple[int, float, bool]:
    """Apply both limits (0 = limit off).

    Returns (deleted files, disk percent afterwards, still above the limit).
    """
    os.makedirs(captures_dir, exist_ok=True)
    today = today or date.today()
    days = snapshot_days(captures_dir)
    removed = 0

    if retention_days:
        cutoff = today - timedelta(days=retention_days)
        for day, folder in days:
            if day < cutoff:
                removed += _delete_day(folder)
        days = [d for d in days if d[0] >= cutoff]
        if removed:
            logger.info("Deleted %d alarm snapshots older than %d days", removed, retention_days)

    percent = disk_percent(captures_dir)
    if max_disk_percent:
        by_disk = 0
        for day, folder in days:
            if percent <= max_disk_percent or day > today - timedelta(days=PROTECTED_DAYS):
                break
            by_disk += _delete_day(folder)
            percent = disk_percent(captures_dir)
        if by_disk:
            logger.warning("Disk above %d%%: deleted the %d oldest alarm snapshots",
                           max_disk_percent, by_disk)
        removed += by_disk
    return removed, percent, bool(max_disk_percent) and percent > max_disk_percent


class StorageGuard:
    """Runs :func:`clean_up` periodically and tells cameras about a full disk."""

    def __init__(self, captures_dir: str, settings: dict, send_command, camera_ids):
        self.captures_dir = captures_dir
        self.settings = settings
        self.disk_percent: float | None = None
        self.disk_full = False
        self._send = send_command          # (camera_id, command)
        self._camera_ids = camera_ids      # () -> running camera ids

    async def check(self) -> None:
        import asyncio
        s = dict(self.settings)
        _, percent, full = await asyncio.get_running_loop().run_in_executor(
            None, clean_up, self.captures_dir, s["retention_days"], s["max_disk_percent"])
        if full != self.disk_full:
            if full:
                logger.warning("Disk %.0f%% full (limit %d%%): data collection and repeated "
                               "alarm snapshots are paused", percent, s["max_disk_percent"])
            else:
                logger.info("Disk %.0f%% full: saving resumed", percent)
        self.disk_percent, self.disk_full = percent, full
        for camera_id in self._camera_ids():  # every time: cameras may have restarted
            self._send(camera_id, {"cmd": "disk_full", "active": full})

    async def run(self) -> None:
        import asyncio
        while True:
            try:
                await self.check()
            except Exception:
                logger.exception("Storage check failed")
            await asyncio.sleep(CHECK_SECONDS)
