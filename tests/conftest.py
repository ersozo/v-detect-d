"""Shared test setup.

* Puts the project root and backend/ on sys.path (the app imports backend
  modules both as ``backend.x`` and as top-level ``x``).
* Points the data directory to a temp folder *before* config is imported.
* Installs an in-memory fake of python-snap7 so PLC logic can be tested
  without hardware.
"""

import os
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "backend")]
os.environ["VSAFE_DATA_DIR"] = tempfile.mkdtemp(prefix="vdetect-test-")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class FakePLC:
    """Minimal snap7.client.Client stand-in backed by a dict of bytes."""

    instances: list = []

    def __init__(self):
        self.mem: dict[tuple[int, int], int] = {}
        self.ip = None
        FakePLC.instances.append(self)

    def connect(self, ip, rack, slot):
        self.ip = ip

    def get_connected(self):
        return self.ip is not None

    def db_read(self, db, start, size):
        return bytearray([self.mem.get((db, start), 0)])

    def db_write(self, db, start, data):
        self.mem[(db, start)] = data[0]

    def disconnect(self):
        self.ip = "DISCONNECTED"

    def destroy(self):
        pass


def _set_bool(ba, byte, bit, val):
    if val:
        ba[byte] |= 1 << bit
    else:
        ba[byte] &= ~(1 << bit) & 0xFF


_snap7 = types.ModuleType("snap7")
_snap7.util = types.SimpleNamespace(set_bool=_set_bool)
_snap7.client = types.SimpleNamespace(Client=FakePLC)
sys.modules["snap7"] = _snap7
sys.modules["snap7.util"] = _snap7.util
