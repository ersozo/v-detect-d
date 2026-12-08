import pytest

from alarm_rules import RuleEngine, effective_detect_classes, prune_zone_rules
from models import CameraConfig

BASE = {"enabled": True, "logic": "and", "hold_ms": 1000, "gate": {"mode": "always"},
        "rules": [{"id": "r1", "zone_id": "z1", "class_id": 3, "op": "<", "count": 4}]}


def ev(counts, evaluated=True, zone="z1"):
    return {"evaluated": evaluated, "zone_counts": {zone: counts}, "all_counts": counts}


def test_hold_time_debounce():
    e = RuleEngine(BASE)
    assert e.evaluate(ev({3: 2}), None, 0.0)[0] is False
    assert e.evaluate(ev({3: 2}), None, 0.9)[0] is False
    assert e.evaluate(ev({3: 2}), None, 1.0)[0] is True
    assert e.evaluate(ev({3: 4}), None, 1.2)[0] is True   # brief OK doesn't clear
    assert e.evaluate(ev({3: 4}), None, 2.3)[0] is False


def test_short_violation_ignored():
    e = RuleEngine(BASE)
    e.evaluate(ev({3: 2}), None, 0)
    e.evaluate(ev({3: 4}), None, 0.5)
    assert e.evaluate(ev({3: 2}), None, 1.2)[0] is False


TWO = [{"id": "a", "zone_id": "*", "class_id": 3, "op": "<", "count": 4},
       {"id": "b", "zone_id": "*", "class_id": 5, "op": "<", "count": 2}]


def test_and_vs_or():
    one_missing = ev({3: 2, 5: 2})
    assert RuleEngine(dict(BASE, rules=TWO, hold_ms=0)).evaluate(one_missing, None, 0)[0] is False
    alarm, states, violated = RuleEngine(dict(BASE, rules=TWO, logic="or", hold_ms=0)).evaluate(one_missing, None, 0)
    assert alarm is True and states == {"a": True, "b": False} and violated == ["a"]


@pytest.mark.parametrize("op,n,c,expected", [
    ("<", 4, 3, True), ("<=", 4, 4, True), ("==", 4, 4, True),
    ("!=", 4, 4, False), (">=", 4, 3, False), (">", 4, 5, True),
])
def test_operators(op, n, c, expected):
    e = RuleEngine(dict(BASE, hold_ms=0, rules=[{"id": "x", "zone_id": "z1", "class_id": 3, "op": op, "count": n}]))
    assert e.evaluate(ev({3: c}), None, 0)[0] is expected


def test_anchor_gate():
    e = RuleEngine(dict(BASE, hold_ms=0, gate={"mode": "anchor", "zone_id": "z1", "class_id": 0, "min_count": 1}))
    assert e.evaluate(ev({}), None, 0)[0] is False             # empty line
    assert e.evaluate(ev({0: 1, 3: 1}), None, 1)[0] is True    # part present, screws missing
    assert e.evaluate(ev({3: 1}), None, 1.3)[0] is True        # anchor flicker tolerated
    assert e.evaluate(ev({3: 1}), None, 2.0)[0] is False       # part gone


def test_plc_gate():
    e = RuleEngine(dict(BASE, hold_ms=0, gate={"mode": "plc", "plc": {"plc_id": "p", "byte_idx": 0, "bit_idx": 0}}))
    assert e.evaluate(ev({3: 0}), False, 0)[0] is False
    assert e.evaluate(ev({3: 0}), None, 0)[0] is False   # unknown (PLC offline)
    assert e.evaluate(ev({3: 0}), True, 0)[0] is True


def test_not_evaluated_never_alarms():
    assert RuleEngine(dict(BASE, hold_ms=0)).evaluate(ev({3: 0}, evaluated=False), None, 0)[0] is False


def test_unknown_zone_never_alarms():
    e = RuleEngine(dict(BASE, hold_ms=0))
    alarm, _, _ = e.evaluate(ev({3: 0}, zone="other"), None, 0)
    assert alarm is False and e.last_counts["r1"] is None


def test_effective_detect_classes():
    cam = {"detect_classes": [0], "alarm_rules": dict(
        BASE, rules=TWO, gate={"mode": "anchor", "class_id": 7})}
    assert effective_detect_classes(cam) == [0, 3, 5, 7]
    assert effective_detect_classes({"detect_classes": [0], "alarm_rules": dict(BASE, enabled=False)}) == [0]


def test_model_validation():
    with pytest.raises(Exception):
        CameraConfig(id="c", name="n", ip="1", alarm_rules={"enabled": True, "rules": [{"id": "r", "class_id": 1, "op": "~"}]})
    with pytest.raises(Exception):
        CameraConfig(id="c", name="n", ip="1", plc_outputs=[{"plc_id": "p", "byte_idx": 0, "bit_idx": 8}])


def test_prune_zone_rules():
    ar = {"enabled": True, "logic": "or", "hold_ms": 1000,
          "gate": {"mode": "anchor", "zone_id": "z1", "class_id": 0, "min_count": 1},
          "rules": [{"id": "a", "zone_id": "z1", "class_id": 3, "op": "<", "count": 4},
                    {"id": "b", "zone_id": "z2", "class_id": 5, "op": "<", "count": 2},
                    {"id": "c", "zone_id": "*", "class_id": 1, "op": ">", "count": 0}]}
    new, n, gate = prune_zone_rules(ar, {"z1"})
    assert n == 1 and gate and [r["id"] for r in new["rules"]] == ["b", "c"]
    assert new["gate"]["zone_id"] == "*" and new["gate"]["class_id"] == 0 and new["enabled"]
    assert ar["rules"][0]["id"] == "a" and ar["gate"]["zone_id"] == "z1"   # input untouched

    new, n, gate = prune_zone_rules(ar, {"z1", "z2", "*"})               # "*" is not a zone
    assert n == 2 and [r["id"] for r in new["rules"]] == ["c"]

    only = dict(ar, rules=[ar["rules"][1]], gate={"mode": "always"})
    new, n, gate = prune_zone_rules(only, {"z2"})
    assert n == 1 and not gate and new["rules"] == [] and new["enabled"] is False

    assert prune_zone_rules(ar, {"z9"})[1:] == (0, False)
    assert prune_zone_rules(None, {"z1"}) == (None, 0, False)
