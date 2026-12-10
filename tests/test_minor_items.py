"""Validation helpers, tolerant PLC loading, capture folder rename, autostart."""

import json
import os
import sys

import pytest

import config
from models import CameraConfig, PLCInstance
from process_manager import ProcessManager, capture_folder_name


# --- validation ----------------------------------------------------------------

def test_plc_instance_ranges():
    PLCInstance(id="p", name="P", lifebit_bit=7, detection_bit=0)
    for bad in ({"lifebit_bit": 8}, {"detection_bit": -1}, {"db_number": 0}, {"rack": 9}, {"fault_bit": 8}):
        with pytest.raises(Exception):
            PLCInstance(id="p", name="P", **bad)


def test_camera_confidence_range():
    with pytest.raises(Exception):
        CameraConfig(id="c", name="n", ip="1.2.3.4", confidence=1.5)


def test_format_validation_error_is_turkish():
    pytest.importorskip("PySide6")
    from desktop.ui.forms.validation import format_validation_error
    with pytest.raises(Exception) as exc:
        PLCInstance(id="p", name="P", lifebit_bit=9)
    assert format_validation_error(exc.value) == "Lifebit Bit: en fazla 7 olmalı"


def test_parse_class_ids():
    pytest.importorskip("PySide6")
    from desktop.ui.forms.camera_form import parse_class_ids
    assert parse_class_ids(" 7, 0 ,2;2") == [0, 2, 7]
    with pytest.raises(ValueError, match="geçersiz: kisi"):
        parse_class_ids("0,kisi")
    with pytest.raises(ValueError, match="En az bir"):
        parse_class_ids("  ")
    assert parse_class_ids("", allow_empty=True) == []


def test_load_plc_config_skips_only_invalid_instance(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "PLCS_DB_FILE", str(tmp_path / "plcs_db.json"))
    (tmp_path / "plcs_db.json").write_text(json.dumps({
        "instances": {"ok": {"id": "ok", "name": "Hat"}, "bad": {"id": "bad", "name": "X", "lifebit_bit": 12}},
        "default_plc_id": "bad",
    }))
    cfg = config.load_plc_config()
    assert list(cfg["instances"]) == ["ok"] and cfg["default_plc_id"] == "ok"
    assert any(".invalid-" in f for f in os.listdir(tmp_path))


# --- capture folder rename -----------------------------------------------------------

def test_rename_capture_dir(tmp_path):
    pm = ProcessManager(img_path=str(tmp_path))
    old = tmp_path / capture_folder_name("Hat 1")
    (old / "detections").mkdir(parents=True)
    assert pm.rename_capture_dir("Hat 1", "Hat 1/Yeni")
    assert not old.exists() and (tmp_path / "Hat 1_Yeni" / "detections").is_dir()


def test_rename_capture_dir_never_merges(tmp_path):
    pm = ProcessManager(img_path=str(tmp_path))
    (tmp_path / "A").mkdir()
    (tmp_path / "B").mkdir()
    assert not pm.rename_capture_dir("A", "B")
    assert (tmp_path / "A").is_dir()


# --- autostart ---------------------------------------------------------------------------

from desktop import autostart  # noqa: E402


def test_launch_command_prefers_appimage(monkeypatch):
    monkeypatch.setenv("APPIMAGE", "/opt/apps/V Detect.AppImage")
    assert autostart.launch_command() == ["/opt/apps/V Detect.AppImage", "--fullscreen"]


def test_launch_command_dev(monkeypatch):
    monkeypatch.delenv("APPIMAGE", raising=False)
    argv = autostart.launch_command()
    assert argv[0] == sys.executable and argv[1].endswith(os.path.join("desktop", "main.py"))


def test_install_linux_writes_absolute_exec(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = autostart.install_linux("/opt/apps/V Detect.AppImage")
    text = open(path).read()
    assert path == str(tmp_path / "autostart" / "vdetect.desktop")
    assert 'Exec="/opt/apps/V Detect.AppImage" --fullscreen' in text
    assert "Path=/opt/apps" in text


def test_windows_shortcut_script_quotes():
    script = autostart.windows_shortcut_script(r"C:\Users\o'z\Startup\V-Detect.lnk",
                                               [r"C:\Program Files\V-Detect\VDetect.exe", "--fullscreen"])
    assert r"CreateShortcut('C:\Users\o''z\Startup\V-Detect.lnk')" in script
    assert r"$s.TargetPath = 'C:\Program Files\V-Detect\VDetect.exe'" in script
    assert "$s.Arguments = '--fullscreen'" in script
    assert r"$s.WorkingDirectory = 'C:\Program Files\V-Detect'" in script


def test_install_menu_writes_windowed_entry_and_icon(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart.sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    appdir = tmp_path / "mnt"
    appdir.mkdir()
    (appdir / "vdetect.png").write_bytes(b"PNG")
    monkeypatch.setenv("APPDIR", str(appdir))
    monkeypatch.setenv("APPIMAGE", "/opt/apps/V Detect.AppImage")

    path, icon = autostart.install_menu()
    text = open(path).read()
    assert path == str(tmp_path / "share" / "applications" / "vdetect.desktop")
    assert 'Exec="/opt/apps/V Detect.AppImage"\n' in text          # windowed: no --fullscreen
    assert "Icon=vdetect" in text and "Categories=" in text
    assert "X-GNOME-Autostart-enabled" not in text
    assert icon == str(tmp_path / "share" / "icons" / "hicolor" / "256x256" / "apps" / "vdetect.png")
    assert open(icon, "rb").read() == b"PNG"

    assert autostart.remove_menu() == path
    assert not os.path.exists(path) and not os.path.exists(icon)
    assert autostart.remove_menu() is None


def test_install_menu_without_icon(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart.sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.delenv("APPDIR", raising=False)
    monkeypatch.setattr(autostart, "ROOT", str(tmp_path / "no-build"))
    path, icon = autostart.install_menu("/opt/V-Detect.AppImage")
    assert icon is None and os.path.isfile(path)


def test_install_menu_linux_only(monkeypatch):
    monkeypatch.setattr(autostart.sys, "platform", "win32")
    with pytest.raises(RuntimeError):
        autostart.install_menu()
