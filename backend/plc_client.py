"""Siemens S7 PLC communication via snap7."""

import logging

logger = logging.getLogger(__name__)

try:
    import snap7
    import snap7.util

    SNAP7_AVAILABLE = True
except ImportError:
    SNAP7_AVAILABLE = False


class LifeBit:
    """Toggles a boolean each cycle to signal the PLC that the system is alive."""

    def __init__(self):
        self.state = False

    def toggle(self) -> bool:
        self.state = not self.state
        return self.state


def connect_plc(config: dict):
    """Return a connected snap7 Client, or None on failure."""
    if not SNAP7_AVAILABLE:
        logger.debug("snap7 not installed — PLC disabled")
        return None
    if not config.get("enabled"):
        return None
    try:
        plc = snap7.client.Client()
        plc.connect(config["ip"], config["rack"], config["slot"])
        logger.info("PLC connected: %s", config["ip"])
        return plc
    except Exception as e:
        logger.error("PLC connection error: %s", e)
        return None




def update_plc(
    plc,
    config: dict,
    lifebit_value: bool,
    detection_active: bool,
    camera_states: dict[str, bool] | None = None,
    cameras_cfg: dict[str, dict] | None = None,
    clear_bits: list[tuple] | None = None,
):
    """Write lifebit + aggregate detection status + per-camera bits to the PLC.

    Bits are grouped by (DB, byte index).  Each affected byte is read from the
    PLC first and only the bits owned by V-Detect are modified, so bits in the
    same byte that belong to the PLC program are preserved (read-modify-write).
    """
    global_db = config["db_number"]
    plc_id = config.get("id")
    bit_values: dict[tuple[int, int], dict[int, bool]] = {}  # (db, byte) -> {bit: value}

    def set_bit(db, byte_idx, bit_idx, value):
        if not (0 <= int(bit_idx) <= 7):
            raise ValueError(f"Invalid bit index {bit_idx} (must be 0-7)")
        if int(byte_idx) < 0:
            raise ValueError(f"Invalid byte index {byte_idx}")
        bit_values.setdefault((int(db), int(byte_idx)), {})[int(bit_idx)] = bool(value)

    # 0. Outputs that were unmapped/deleted: reset once.  Written first so a
    #    still-active mapping of the same address below takes precedence.
    for db, byte_idx, bit_idx in clear_bits or []:
        set_bit(db if db is not None else global_db, byte_idx, bit_idx, False)

    # 1. Main signals (global DB)
    set_bit(global_db, config["lifebit_byte"], config["lifebit_bit"], lifebit_value)
    set_bit(global_db, config["detection_byte"], config["detection_bit"], detection_active)

    # 2. Per-camera signals from Camera config (Many-to-Many explicit outputs)
    # Cameras without a known state (stopped, never seen) are written as False
    # so their bit can never stay latched at a stale True.
    camera_states = camera_states or {}
    if cameras_cfg:
        for cam_id, cam_data in cameras_cfg.items():
            val = camera_states.get(cam_id, False)
            outputs = cam_data.get("plc_outputs") or []
            for out in outputs:
                if out.get("plc_id") == plc_id:
                    target_db = out.get("db_number") or global_db
                    byte_idx = out.get("byte_idx")
                    bit_idx = out.get("bit_idx")
                    
                    if byte_idx is not None and bit_idx is not None:
                        set_bit(target_db, byte_idx, bit_idx, val)

    # 3. Read-modify-write each affected (DB, byte)
    for (db, byte_idx), bits in bit_values.items():
        data = bytearray(plc.db_read(db, byte_idx, 1))
        for bit_idx, value in bits.items():
            snap7.util.set_bool(data, 0, bit_idx, value)
        plc.db_write(db, byte_idx, data)


def check_connection(config: dict) -> bool:
    """Quick connectivity check — returns True if the PLC is reachable."""
    if not SNAP7_AVAILABLE:
        return False
    try:
        plc = snap7.client.Client()
        plc.connect(config["ip"], config["rack"], config["slot"])
        ok = plc.get_connected()
        plc.disconnect()
        plc.destroy()
        return ok
    except Exception:
        return False
