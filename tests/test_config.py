import json
import os

import pytest

import config


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CAMERAS_DB_FILE", str(tmp_path / "cameras_db.json"))
    monkeypatch.setattr(config, "PLCS_DB_FILE", str(tmp_path / "plcs_db.json"))
    return tmp_path


CAM = {"id": "cam_1", "name": "A", "ip": "1.2.3.4", "password": "x"}


def test_round_trip(cfg_dir):
    config.save_cameras({"cam_1": dict(CAM)})
    assert list(config.load_cameras()) == ["cam_1"]


def test_truncated_file_recovered_from_backup(cfg_dir):
    config.save_cameras({"cam_1": dict(CAM)})
    config.save_cameras({"cam_1": dict(CAM)})  # creates .bak
    (cfg_dir / "cameras_db.json").write_text('{"cam_1": {"id": ')
    assert list(config.load_cameras()) == ["cam_1"]


def test_unreadable_file_moved_aside_not_lost(cfg_dir):
    (cfg_dir / "cameras_db.json").write_text("garbage")
    assert config.load_cameras() == {}
    assert any("corrupt" in f for f in os.listdir(cfg_dir))


def test_invalid_record_skipped_and_original_kept(cfg_dir):
    (cfg_dir / "cameras_db.json").write_text(json.dumps({"cam_1": CAM, "bad": {"id": "bad"}}))
    assert list(config.load_cameras()) == ["cam_1"]
    assert any(".invalid-" in f for f in os.listdir(cfg_dir))


def test_zone_ids_assigned_on_load(cfg_dir):
    zones = [{"name": "A", "points": []}]
    config.save_cameras({"c": dict(CAM, id="c", zones=zones)})
    assert config.load_cameras()["c"]["zones"][0]["id"].startswith("z_")


def test_plc_config_round_trip(cfg_dir):
    data = {"instances": {"p1": {"id": "p1", "name": "P"}}, "default_plc_id": "p1"}
    config.save_plc_config(data)
    assert config.load_plc_config()["instances"]["p1"]["db_number"] == 20
