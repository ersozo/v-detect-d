import os
from datetime import datetime

from snapshots import find_snapshot


def _touch(folder, ts):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{int(ts)}.jpg")
    open(path, "wb").close()
    return path


def _day(ts):
    return datetime.fromtimestamp(ts).strftime("%y.%m.%d")


def test_nearest_within_tolerance(tmp_path):
    ts = 1_780_000_000.4
    d = tmp_path / "detections" / _day(ts)
    _touch(d, ts - 4)
    near = _touch(d, ts + 1)
    assert find_snapshot(str(tmp_path), ts) == near


def test_none_outside_tolerance(tmp_path):
    ts = 1_780_000_000
    _touch(tmp_path / "detections" / _day(ts), ts + 30)
    assert find_snapshot(str(tmp_path), ts) is None


def test_across_midnight(tmp_path):
    midnight = datetime(2026, 12, 2, 0, 0, 0).timestamp()
    after = _touch(tmp_path / "detections" / _day(midnight + 1), midnight + 1)
    assert find_snapshot(str(tmp_path), midnight - 1) == after


def test_legacy_flat_layout(tmp_path):
    ts = 1_780_000_000
    p = _touch(tmp_path, ts)
    assert find_snapshot(str(tmp_path), ts + 0.6) == p


def test_write_and_locate_exact_frame(tmp_path):
    from snapshots import snapshot_path, write_snapshot
    ts = 1_780_000_000.123456
    p = write_snapshot(str(tmp_path), ts, b"jpeg")
    assert p == snapshot_path(str(tmp_path), ts)
    assert os.path.basename(p) == "1780000000123.jpg"
    assert open(p, "rb").read() == b"jpeg"
    # the same frame is not written twice
    assert write_snapshot(str(tmp_path), ts, b"other") == p
    assert open(p, "rb").read() == b"jpeg"
    assert not [n for n in os.listdir(os.path.dirname(p)) if n.endswith(".tmp")]


def test_nearest_understands_millisecond_names(tmp_path):
    from snapshots import write_snapshot
    ts = 1_780_000_000.0
    write_snapshot(str(tmp_path), ts + 0.9, b"a")
    near = write_snapshot(str(tmp_path), ts + 0.2, b"b")
    _touch(str(tmp_path / "detections" / _day(ts)), ts - 2)  # old whole-second name
    assert find_snapshot(str(tmp_path), ts) == near
