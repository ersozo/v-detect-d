"""Configuration persistence for cameras and PLC."""

import json
import logging
import os
import shutil
import tempfile
import time
import uuid

logger = logging.getLogger(__name__)

import sys

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BACKEND_DIR)

# Production-safe Data Directory strategy
if os.environ.get("VSAFE_DATA_DIR"):
    DATA_DIR = os.environ.get("VSAFE_DATA_DIR")
elif getattr(sys, 'frozen', False):
    # If running as a frozen executable (PyInstaller)
    if os.name == 'nt': # Windows
        DATA_DIR = os.path.join(os.environ.get('APPDATA', 'C:/Temp'), 'VDetect')
    else: # Linux
        DATA_DIR = os.path.expanduser('~/.local/share/v-detect')
else:
    # Development mode: local data/ folder
    DATA_DIR = os.path.join(ROOT_DIR, "data")

os.makedirs(DATA_DIR, exist_ok=True)

MODELS_DIR = os.path.join(DATA_DIR, "models")
os.makedirs(MODELS_DIR, exist_ok=True)

# Path for bundled models (read-only fallbacks)
BUNDLED_MODELS_DIR = None
if getattr(sys, 'frozen', False):
    # PyInstaller temporary path for bundled assets
    BUNDLED_MODELS_DIR = os.path.join(sys._MEIPASS, "data", "models")

# Path for static files (remains in backend)
BASE_DIR = BACKEND_DIR

CAMERAS_DB_FILE = os.path.join(DATA_DIR, "cameras_db.json")
PLC_CONFIG_FILE = os.path.join(DATA_DIR, "plc_config.json")
PLCS_DB_FILE = os.path.join(DATA_DIR, "plcs_db.json")
CAPTURES_DIR = os.path.join(DATA_DIR, "captures")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
EVENTS_DB_PATH = os.path.join(DATA_DIR, "events.db")
LOGS_DIR = os.path.join(DATA_DIR, "logs")

# --- Safe JSON persistence helpers ---
def _atomic_write_json(path: str, data) -> None:
    """Write JSON atomically: temp file + fsync + os.replace.

    The previous good version is kept as ``<path>.bak`` so a crash or power
    loss during the write can never leave the only copy truncated.
    """
    directory = os.path.dirname(path) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(path):
            shutil.copy2(path, path + ".bak")
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def _read_json_with_backup(path: str):
    """Return parsed JSON from *path*, falling back to ``<path>.bak``.

    If neither can be parsed, the broken file is moved aside (never deleted)
    and ``None`` is returned.
    """
    for candidate in (path, path + ".bak"):
        if not os.path.exists(candidate):
            continue
        try:
            with open(candidate, "r", encoding="utf-8") as f:
                data = json.load(f)
            if candidate != path:
                logger.warning("Primary file %s unreadable, recovered from backup", path)
            return data
        except Exception as e:
            logger.error("Cannot parse %s: %s", candidate, e)

    if os.path.exists(path):
        _preserve_copy(path, "corrupt")
        # Move aside so the next save does not silently replace evidence
        try:
            os.replace(path, f"{path}.unreadable")
        except OSError:
            pass
    return None


def _preserve_copy(path: str, tag: str) -> None:
    """Keep a timestamped copy of *path* for manual recovery."""
    try:
        dst = f"{path}.{tag}-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(path, dst)
        logger.error("A copy of %s was saved as %s", path, dst)
    except OSError as e:
        logger.error("Could not back up %s: %s", path, e)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def normalize_zones(zones: list | None) -> None:
    """In place: give every zone a stable id (alarm rules reference zones by
    id) and a colour (migrating the obsolete, colour-only ``severity``)."""
    from backend.zone_colors import migrate_zone_color
    for z in zones or []:
        if isinstance(z, dict):
            if not z.get("id"):
                z["id"] = new_id("z")
            migrate_zone_color(z)


# The UI sets this to tell the user that a change was not stored
_save_error_handler = None


def set_save_error_handler(handler) -> None:
    """handler(message) is called when a configuration file cannot be written."""
    global _save_error_handler
    _save_error_handler = handler


def _save_failed(path: str, e: Exception) -> None:
    logger.error("Error saving %s: %s", path, e)
    if _save_error_handler:
        _save_error_handler(f"{path}\n{e}")


# --- Camera config ---
def load_cameras() -> dict[str, dict]:
    from backend.models import CameraConfig
    if not os.path.exists(CAMERAS_DB_FILE) and not os.path.exists(CAMERAS_DB_FILE + ".bak"):
        logger.info("No cameras database found, starting fresh")
        return {}

    data = _read_json_with_backup(CAMERAS_DB_FILE)
    if not isinstance(data, dict):
        logger.error("Cameras database could not be loaded; starting with no cameras")
        return {}

    cameras: dict[str, dict] = {}
    invalid = 0
    for cam_id, cam_data in data.items():
        try:
            normalize_zones(cam_data.get("zones"))
            # Validate and apply defaults via Pydantic
            cfg = CameraConfig(**cam_data)
            dump = cfg.model_dump()
            dump["url"] = cfg.get_rtsp_url()
            cameras[cam_id] = dump
        except Exception as e:
            invalid += 1
            logger.error("Skipping invalid camera '%s': %s", cam_id, e)

    if invalid and os.path.exists(CAMERAS_DB_FILE):
        # The next save would drop the invalid entries; keep the original.
        _preserve_copy(CAMERAS_DB_FILE, "invalid")

    logger.info("Loaded %d cameras from database", len(cameras))
    return cameras


def save_cameras(cameras: dict[str, dict]) -> None:
    try:
        data = {}
        for cam_id, cam_data in cameras.items():
            data[cam_id] = {k: v for k, v in cam_data.items() if k != "url"}

        _atomic_write_json(CAMERAS_DB_FILE, data)
        logger.info("Saved %d cameras to database", len(cameras))
    except Exception as e:
        _save_failed(CAMERAS_DB_FILE, e)


# --- PLC config (Multi-PLC support) ---
def load_plc_config() -> dict:
    """Loads the multi-PLC database. Validates via PLCConfig model."""
    from backend.models import PLCConfig
    if not os.path.exists(PLCS_DB_FILE) and not os.path.exists(PLCS_DB_FILE + ".bak"):
        return PLCConfig().model_dump()

    from backend.models import PLCInstance
    data = _read_json_with_backup(PLCS_DB_FILE)
    if not isinstance(data, dict):
        return PLCConfig().model_dump()

    # Validate each PLC separately so one bad entry doesn't drop all PLCs
    instances, invalid = {}, 0
    for plc_id, inst in (data.get("instances") or {}).items():
        try:
            instances[plc_id] = PLCInstance(**inst).model_dump()
        except Exception as e:
            invalid += 1
            logger.error("Skipping invalid PLC '%s': %s", plc_id, e)
    if invalid and os.path.exists(PLCS_DB_FILE):
        _preserve_copy(PLCS_DB_FILE, "invalid")

    default_id = data.get("default_plc_id")
    if default_id not in instances:
        default_id = next(iter(instances), None)
    return PLCConfig(instances=instances, default_plc_id=default_id).model_dump()


def save_plc_config(config: dict) -> dict:
    """Saves the multi-PLC database."""
    try:
        _atomic_write_json(PLCS_DB_FILE, config)
        logger.info("PLC database saved")
    except Exception as e:
        _save_failed(PLCS_DB_FILE, e)
    return config


# --- Application settings ---
def load_settings() -> dict:
    from backend.models import AppSettings
    if not os.path.exists(SETTINGS_FILE) and not os.path.exists(SETTINGS_FILE + ".bak"):
        return AppSettings().model_dump()
    data = _read_json_with_backup(SETTINGS_FILE)
    try:
        return AppSettings(**data).model_dump()
    except Exception as e:
        # These limits delete files: never replace unreadable ones by defaults
        logger.error("Invalid settings, automatic clean-up is off: %s", e)
        return AppSettings(retention_days=0, max_disk_percent=0).model_dump()


def save_settings(settings: dict) -> None:
    try:
        _atomic_write_json(SETTINGS_FILE, settings)
        logger.info("Settings saved: %s", settings)
    except Exception as e:
        _save_failed(SETTINGS_FILE, e)
