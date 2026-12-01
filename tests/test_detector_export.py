"""Model export: cross-process lock and completeness detection (#10)."""

import os
import threading
import time

import pytest

pytest.importorskip("ultralytics")
import detector  # noqa: E402


def test_export_is_complete(tmp_path):
    ov = tmp_path / "m_openvino_model"
    assert not detector.export_is_complete(str(ov))
    ov.mkdir()
    (ov / "m.xml").write_text("<xml/>")
    assert not detector.export_is_complete(str(ov))          # .bin missing -> interrupted
    (ov / "m.bin").write_bytes(b"\0" * 10)
    assert detector.export_is_complete(str(ov))              # legacy export accepted
    onnx = tmp_path / "m.onnx"
    onnx.write_bytes(b"")
    assert not detector.export_is_complete(str(onnx))
    detector._mark_complete(str(onnx))
    assert detector.export_is_complete(str(onnx))


def test_lock_serializes_exports(tmp_path):
    lock = str(tmp_path / "m.openvino.lock")
    active, overlaps, done = [0], [0], []

    def worker(i):
        with detector._ExportLock(lock):
            active[0] += 1
            overlaps[0] = max(overlaps[0], active[0])
            time.sleep(0.1)
            active[0] -= 1
            done.append(i)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(done) == [0, 1, 2] and overlaps[0] == 1
    assert not os.path.exists(lock)


def test_stale_lock_removed(tmp_path, monkeypatch):
    lock = tmp_path / "m.lock"
    lock.write_text("12345")
    old = time.time() - detector.EXPORT_LOCK_STALE_S - 10
    os.utime(lock, (old, old))
    with detector._ExportLock(str(lock)):
        pass
    assert not lock.exists()
