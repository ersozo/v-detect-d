"""Siemens S7 PLC communication via snap7."""

import logging

logger = logging.getLogger(__name__)

try:
    import snap7
    import snap7.util

    SNAP7_AVAILABLE = True
except ImportError:
    SNAP7_AVAILABLE = False


def snap7_version() -> str | None:
    """Installed python-snap7 version (for the log), or None if missing."""
    if not SNAP7_AVAILABLE:
        return None
    try:
        from importlib.metadata import version

        return version("python-snap7")
    except Exception:
        return getattr(snap7, "__version__", "unknown")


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
        logger.info("PLC connected: %s (python-snap7 %s)", config["ip"], snap7_version())
        return plc
    except Exception as e:
        logger.error("PLC connection error: %s", e)
        return None




def update_plc(
    plc,
    config: dict,
    lifebit_value: bool,
    detection_active: bool,
    outputs: list[tuple] | None = None,
    clear_bits: list[tuple] | None = None,
):
    """Write lifebit + aggregate detection status + output bits to the PLC.

    *outputs* is a list of ``(db, byte, bit, value)`` (db None = PLC's DB);
    the caller resolves camera and rule outputs into it.  *clear_bits* is a
    list of ``(db, byte, bit)`` to reset once (unmapped outputs).

    Bits are grouped by (DB, byte index).  Each affected byte is read from the
    PLC first and only the bits owned by V-Detect are modified, so bits in the
    same byte that belong to the PLC program are preserved (read-modify-write).
    """
    global_db = config["db_number"]
    bit_values: dict[tuple[int, int], dict[int, bool]] = {}  # (db, byte) -> {bit: value}

    def set_bit(db, byte_idx, bit_idx, value):
        if not (0 <= int(bit_idx) <= 7):
            raise ValueError(f"Invalid bit index {bit_idx} (must be 0-7)")
        if int(byte_idx) < 0:
            raise ValueError(f"Invalid byte index {byte_idx}")
        db = global_db if db is None else db
        bit_values.setdefault((int(db), int(byte_idx)), {})[int(bit_idx)] = bool(value)

    # 0. Outputs that were unmapped/deleted: reset once.  Written first so a
    #    still-active mapping of the same address below takes precedence.
    for db, byte_idx, bit_idx in clear_bits or []:
        set_bit(db, byte_idx, bit_idx, False)

    # 1. Main signals (global DB)
    set_bit(global_db, config["lifebit_byte"], config["lifebit_bit"], lifebit_value)
    set_bit(global_db, config["detection_byte"], config["detection_bit"], detection_active)

    # 2. Camera / rule outputs.  If the same bit is targeted twice, True wins
    #    (an alarm must never be masked by another mapping).
    for db, byte_idx, bit_idx, value in outputs or []:
        key = (int(global_db if db is None else db), int(byte_idx))
        prev = bit_values.get(key, {}).get(int(bit_idx), False)
        set_bit(db, byte_idx, bit_idx, bool(value) or prev)

    # 3. Read-modify-write each affected (DB, byte)
    for (db, byte_idx), bits in bit_values.items():
        data = bytearray(plc.db_read(db, byte_idx, 1))
        for bit_idx, value in bits.items():
            snap7.util.set_bool(data, 0, bit_idx, value)
        plc.db_write(db, byte_idx, data)


def read_bits(plc, config: dict, addresses: list[tuple]) -> dict[tuple, bool]:
    """Read ``(db, byte, bit)`` addresses (db None = PLC's DB).

    Returns ``{(db, byte, bit): value}`` keyed by the *given* tuples.
    """
    global_db = config["db_number"]
    cache: dict[tuple[int, int], int] = {}
    result: dict[tuple, bool] = {}
    for addr in addresses:
        db, byte_idx, bit_idx = addr
        key = (int(global_db if db is None else db), int(byte_idx))
        if key not in cache:
            cache[key] = plc.db_read(key[0], key[1], 1)[0]
        result[addr] = bool((cache[key] >> int(bit_idx)) & 1)
    return result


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
