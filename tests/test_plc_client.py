import pytest

import plc_client
from conftest import FakePLC

CFG = {"id": "p1", "db_number": 20, "lifebit_byte": 0, "lifebit_bit": 0,
       "detection_byte": 0, "detection_bit": 1}


def test_read_modify_write_preserves_foreign_bits():
    c = FakePLC()
    c.mem[(20, 0)] = 0b1111_0000
    plc_client.update_plc(c, CFG, True, False)
    assert c.mem[(20, 0)] == 0b1111_0001
    plc_client.update_plc(c, CFG, False, True)
    assert c.mem[(20, 0)] == 0b1111_0010


def test_invalid_bit_rejected():
    with pytest.raises(ValueError):
        plc_client.update_plc(FakePLC(), dict(CFG, detection_bit=9), True, True)


def test_clear_bits_and_outputs():
    c = FakePLC()
    c.mem[(20, 3)] = 0b0000_0100
    c.mem[(20, 2)] = 0b0010_0000
    plc_client.update_plc(c, CFG, True, False,
                          outputs=[(None, 2, 5, False), (7, 1, 3, True)],
                          clear_bits=[(None, 3, 2)])
    assert c.mem[(20, 3)] == 0
    assert c.mem[(20, 2)] == 0
    assert c.mem[(7, 1)] == 0b0000_1000  # explicit DB


def test_same_bit_true_wins():
    c = FakePLC()
    plc_client.update_plc(c, CFG, False, False,
                          outputs=[(None, 4, 0, True), (None, 4, 0, False)])
    assert c.mem[(20, 4)] & 1


def test_read_bits():
    c = FakePLC()
    c.mem[(20, 4)] = 0b0000_0101
    vals = plc_client.read_bits(c, CFG, [(None, 4, 0), (None, 4, 1), (None, 4, 2)])
    assert vals == {(None, 4, 0): True, (None, 4, 1): False, (None, 4, 2): True}
