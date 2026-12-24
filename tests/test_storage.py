"""Snapshot retention and disk limit; these delete files, so be strict."""

import asyncio
import os
import threading
import time
from datetime import date

import pytest

import storage

TODAY = date(2026, 12, 23)


@pytest.fixture
def caps(tmp_path):
    def add(cam, day, name="1780000000000.jpg", sub="detections"):
        p = tmp_path / cam / sub / day / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
        return p
    return tmp_path, add


def _disk(monkeypatch, tmp_path, start, per_file):
    """Fake disk that gets emptier with every deleted snapshot."""
    total = len(list(tmp_path.rglob("*.jpg")))
    monkeypatch.setattr(storage, "disk_percent",
                        lambda p: start - per_file * (total - len(list(tmp_path.rglob("*.jpg")))))


def test_retention_deletes_only_old_snapshots(caps, monkeypatch):
    root, add = caps
    old, edge, new = add("A", "26.09.23"), add("A", "26.09.24"), add("B", "26.12.23")
    keep = [add("A", "26.01.01", "notes.txt"), add("A", "26.01.01", "raw_1.jpg"),
            add("A", "backup"), add("A", "session_1", sub="training")]
    _disk(monkeypatch, root, 50, 0)
    assert storage.clean_up(str(root), 90, 90, TODAY) == (1, 50, False)
    assert not old.parent.exists() and edge.exists() and new.exists()
    assert all(p.exists() for p in keep)


def test_disk_limit_deletes_oldest_until_below(caps, monkeypatch):
    root, add = caps
    a, b, c = add("B", "26.12.01"), add("A", "26.12.02"), add("A", "26.12.03")
    _disk(monkeypatch, root, 94, 2.5)
    removed, percent, full = storage.clean_up(str(root), 0, 90, TODAY)
    assert (removed, percent, full) == (2, 89, False)
    assert not a.exists() and not b.exists() and c.exists()


def test_disk_limit_keeps_the_last_week(caps, monkeypatch):
    """Disk filled by something else: deleting would not help."""
    root, add = caps
    old, recent, training = add("A", "26.12.16"), add("A", "26.12.17"), add("A", "s", sub="training")
    _disk(monkeypatch, root, 99, 0)
    assert storage.clean_up(str(root), 90, 90, TODAY) == (1, 99, True)
    assert not old.exists() and recent.exists() and training.exists()


def test_limits_off(caps, monkeypatch):
    root, add = caps
    p = add("A", "20.01.01")
    _disk(monkeypatch, root, 99, 0)
    assert storage.clean_up(str(root), 0, 0, TODAY) == (0, 99, False) and p.exists()


def test_guard_tells_cameras(tmp_path, monkeypatch):
    sent = []
    g = storage.StorageGuard(str(tmp_path), {"retention_days": 90, "max_disk_percent": 90},
                             lambda cid, c: sent.append((cid, c)), lambda: ["c1"])
    monkeypatch.setattr(storage, "disk_percent", lambda p: 95.0)
    asyncio.run(g.check())
    assert g.disk_full and sent == [("c1", {"cmd": "disk_full", "active": True})]
    monkeypatch.setattr(storage, "disk_percent", lambda p: 80.0)
    asyncio.run(g.check())
    assert not g.disk_full and sent[-1][1]["active"] is False


def test_full_disk_still_saves_the_alarm_start_image(tmp_path, monkeypatch):
    from test_camera_process import FakeCap, FakeDetector
    from test_stability import _camera
    p = _camera(tmp_path, monkeypatch, FakeCap, FakeDetector, detect_classes=[3], rules_mode=True)
    p.control_queue.put({"cmd": "disk_full", "active": True})
    p.control_queue.put({"cmd": "set_alarm", "active": True})
    t = threading.Thread(target=p.run, daemon=True)
    t.start()
    try:
        ts = p.event_queue.get(timeout=5)["frame_ts"]
        time.sleep(0.3)
        assert not os.path.exists(tmp_path / "detections")
        p.control_queue.put({"cmd": "snapshot", "frame_ts": ts})
        time.sleep(0.5)
    finally:
        p.stop_event.set()
        t.join(5)
    assert len(list((tmp_path / "detections").rglob("*.jpg"))) == 1


def test_settings_round_trip_and_unreadable(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    assert config.load_settings() == {"retention_days": 90, "max_disk_percent": 90}
    config.save_settings({"retention_days": 30, "max_disk_percent": 80})
    assert config.load_settings() == {"retention_days": 30, "max_disk_percent": 80}
    (tmp_path / "settings.json").write_text("garbage")
    assert config.load_settings() == {"retention_days": 0, "max_disk_percent": 0}


def test_storage_dialog_and_esc_confirmation(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication([])
    import backend.config as bcfg
    from desktop.core.app_state import AppState
    from desktop.ui.forms.storage_form import StorageFormDialog
    from desktop.ui.main_window import MainWindow
    monkeypatch.setattr(bcfg, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    AppState.init()
    monkeypatch.setattr(AppState, "cameras", {})
    monkeypatch.setattr(AppState.storage, "settings", AppState.storage.settings)

    d = StorageFormDialog()
    d.days_spin.setValue(45)
    d.disk_spin.setValue(0)
    d.save()
    assert bcfg.load_settings() == {"retention_days": 45, "max_disk_percent": 0}
    assert AppState.storage.settings["retention_days"] == 45

    answers = [QMessageBox.No, QMessageBox.Yes]
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: answers.pop(0)))
    w = MainWindow()
    try:
        w.show()
        app.processEvents()
        QTest.keyClick(w, Qt.Key_Escape)
        assert w.isVisible()
        QTest.keyClick(w, Qt.Key_Escape)
        assert not w.isVisible() and answers == []
    finally:
        w.status_timer.stop()
        bcfg.set_save_error_handler(None)
        w.deleteLater()


def test_storage_dialog_texts_follow_the_values(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QToolTip
    app = QApplication.instance() or QApplication([])
    from desktop.core.app_state import AppState
    from desktop.ui.forms.storage_form import StorageFormDialog
    from desktop.ui.info_button import InfoButton
    AppState.init()
    monkeypatch.setattr(AppState.storage, "settings", {"retention_days": 90, "max_disk_percent": 90})

    monkeypatch.setattr(AppState.storage, "disk_percent", None)  # opened before the first check
    d = StorageFormDialog()
    assert "Ölçülüyor" in d.usage_label.text() and not d.usage_bar.exceeded()

    monkeypatch.setattr(AppState.storage, "disk_percent", 62.0)
    d = StorageFormDialog()
    assert "%62" in d.usage_label.text() and "%90" in d.usage_label.text()
    assert "90 günden" in d.retention_hint.text() and "kalıcı" in d.retention_hint.text()
    d.days_spin.setValue(0)
    assert "silinmez" in d.retention_hint.text()
    d.disk_spin.setValue(50)
    assert d.usage_bar.exceeded() and "aşıldı" in d.usage_label.text()
    d.disk_spin.setValue(0)
    assert not d.usage_bar.exceeded() and "kapalı" in d.usage_label.text()

    d.show()
    app.processEvents()
    try:
        d.findChildren(InfoButton)[1].click()  # touch screens have no hover
        assert "Son 7 gün korunur" in QToolTip.text()
    finally:
        QToolTip.hideText()
        d.close()
