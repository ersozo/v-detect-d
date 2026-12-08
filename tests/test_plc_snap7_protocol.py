"""plc_client against the real python-snap7 3.x client and its S7 server.

conftest.py replaces ``snap7`` with an in-memory fake for the rest of the
suite. Here the real package is loaded next to it, and plc_client talks the
actual S7 protocol (ISO-on-TCP, PDU negotiation, read/write var) to the
pure-Python server on localhost. This proves the library API we rely on, not
a real CPU: field-test with a physical PLC before bumping the version.
"""

import importlib
import socket
import sys

import pytest

import plc_client


def _load_real_snap7():
    fakes = {k: v for k, v in sys.modules.items() if k == "snap7" or k.startswith("snap7.")}
    for k in fakes:
        del sys.modules[k]
    try:
        real = importlib.import_module("snap7")
        importlib.import_module("snap7.util")
        importlib.import_module("snap7.client")
        server = importlib.import_module("snap7.server")
        typ = importlib.import_module("snap7.type")
        return real, server, typ
    except ImportError:
        return None, None, None
    finally:
        for k in [k for k in sys.modules if k == "snap7" or k.startswith("snap7.")]:
            del sys.modules[k]
        sys.modules.update(fakes)


snap7, snap7_server, snap7_type = _load_real_snap7()
pytestmark = pytest.mark.skipif(
    snap7 is None or not hasattr(snap7_server, "Server"),
    reason="python-snap7 3.x not installed",
)

DB = 20
OTHER_DB = 7
CFG = {"enabled": True, "ip": "127.0.0.1", "rack": 0, "slot": 1, "db_number": DB,
       "lifebit_byte": 0, "lifebit_bit": 0, "detection_byte": 0, "detection_bit": 1}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def plc(monkeypatch):
    """(server memory, connected client, port) with DB20 and DB7 of 8 bytes."""
    port = _free_port()
    mem = {DB: bytearray(8), OTHER_DB: bytearray(8)}
    srv = snap7_server.Server(log=False)
    for db, data in mem.items():
        srv.register_area(snap7_type.SrvArea.DB, db, data)
    srv.start(tcp_port=port)

    # Port 102 needs root; route plc_client's connect() to the test port.
    class Client(snap7.client.Client):
        def connect(self, address, rack, slot, tcp_port=102):
            return super().connect(address, rack, slot, tcp_port=port)

    monkeypatch.setattr(plc_client, "snap7", snap7)
    monkeypatch.setattr(snap7.client, "Client", Client)
    client = plc_client.connect_plc(CFG)
    assert client is not None and client.get_connected()
    try:
        yield mem, client, port
    finally:
        client.disconnect()
        srv.stop()
        srv.destroy()


def test_update_plc_read_modify_write(plc):
    mem, client, _ = plc
    mem[DB][0] = 0b1111_0000  # bits owned by the PLC program
    mem[DB][3] = 0b0000_0100
    plc_client.update_plc(client, CFG, True, True,
                          outputs=[(None, 2, 5, True), (OTHER_DB, 1, 3, True)],
                          clear_bits=[(None, 3, 2)])
    assert mem[DB][0] == 0b1111_0011
    assert mem[DB][2] == 0b0010_0000
    assert mem[DB][3] == 0
    assert mem[OTHER_DB][1] == 0b0000_1000

    plc_client.update_plc(client, CFG, False, False)
    assert mem[DB][0] == 0b1111_0000


def test_read_bits(plc):
    mem, client, _ = plc
    mem[DB][5] = 0b1000_0001
    mem[OTHER_DB][2] = 0b0000_0010
    got = plc_client.read_bits(client, CFG, [(None, 5, 0), (None, 5, 7), (None, 5, 3), (OTHER_DB, 2, 1)])
    assert got == {(None, 5, 0): True, (None, 5, 7): True, (None, 5, 3): False, (OTHER_DB, 2, 1): True}


def test_check_connection(plc):
    assert plc_client.check_connection(CFG)


def test_unreachable_plc_returns_none(monkeypatch):
    monkeypatch.setattr(plc_client, "snap7", snap7)
    port = _free_port()  # nothing listens here

    class Client(snap7.client.Client):
        def connect(self, address, rack, slot, tcp_port=102):
            return super().connect(address, rack, slot, tcp_port=port)

    monkeypatch.setattr(snap7.client, "Client", Client)
    assert plc_client.connect_plc(CFG) is None
    assert not plc_client.check_connection(CFG)


def test_io_on_unknown_db_raises(plc):
    """plc_manager drops and reconnects on any I/O exception."""
    _, client, _ = plc
    with pytest.raises(Exception):
        plc_client.update_plc(client, dict(CFG, db_number=99), True, True)


def test_snap7_version_reported(monkeypatch):
    monkeypatch.setattr(plc_client, "snap7", snap7)
    assert plc_client.snap7_version().startswith("3.")
