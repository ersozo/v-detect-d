"""Per-camera alarm rules: "count of class X in zone Z <op> N".

Pure logic, no Qt / PLC / OpenCV dependencies.  The camera process sends
per-zone, per-class detection counts with every event; the PLC manager feeds
those events into one :class:`RuleEngine` per camera.

Config shape (``camera["alarm_rules"]``)::

    {
      "enabled": true,
      "logic": "and" | "or",          # how rule results are combined
      "hold_ms": 1000,                # condition must persist this long
      "gate": {                       # when are rules evaluated at all?
        "mode": "always" | "anchor" | "plc",
        # anchor: a reference object must be visible
        "zone_id": "*", "class_id": 0, "min_count": 1,
        # plc: level-triggered bit (evaluate while it is 1)
        "plc": {"plc_id": "...", "db_number": null, "byte_idx": 0, "bit_idx": 0}
      },
      "rules": [
        {"id": "r1", "zone_id": "z1" | "*", "class_id": 3, "op": "<", "count": 4,
         "plc_output": null | {"plc_id": "...", "db_number": null, "byte_idx": 1, "bit_idx": 0}}
      ]
    }
"""

from __future__ import annotations

import operator

ALL_ZONES = "*"

OPS = {
    "<": operator.lt,
    "<=": operator.le,
    "==": operator.eq,
    "!=": operator.ne,
    ">=": operator.ge,
    ">": operator.gt,
}

OP_LABELS = {
    "<": "az ise (<)",
    "<=": "az veya eşit ise (≤)",
    "==": "eşit ise (=)",
    "!=": "eşit değil ise (≠)",
    ">=": "fazla veya eşit ise (≥)",
    ">": "fazla ise (>)",
}

GATE_MODES = ("always", "anchor", "plc")

# An anchor object that disappears for a frame or two (detector flicker) must
# not reset the rule timers; the gate stays open this long after last seen.
ANCHOR_OFF_DELAY = 0.5


def prune_zone_rules(alarm_rules: dict | None, zone_ids) -> tuple[dict | None, int, bool]:
    """Drop the rules that use one of the deleted *zone_ids*.

    An anchor gate on a deleted zone falls back to all zones (the anchor
    class still has to be seen).  If no rule is left the rule set is
    switched off, i.e. back to "any detection in the zones = alarm".
    Returns ``(new alarm_rules, removed rule count, gate changed)``.
    """
    zone_ids = set(zone_ids or ()) - {ALL_ZONES, None, ""}  # "all zones" is never deleted
    if not alarm_rules or not zone_ids:
        return alarm_rules, 0, False
    ar = dict(alarm_rules)
    rules = list(ar.get("rules") or [])
    kept = [r for r in rules if r.get("zone_id") not in zone_ids]
    ar["rules"] = kept
    gate = dict(ar.get("gate") or {})
    gate_changed = gate.get("zone_id") in zone_ids
    if gate_changed:
        gate["zone_id"] = ALL_ZONES
        ar["gate"] = gate
    if not kept:
        ar["enabled"] = False
    return ar, len(rules) - len(kept), gate_changed


def rules_enabled(cam_cfg: dict) -> bool:
    ar = cam_cfg.get("alarm_rules") or {}
    return bool(ar.get("enabled")) and bool(ar.get("rules"))


def effective_detect_classes(cam_cfg: dict) -> list[int]:
    """Classes the detector must report: user classes + rule/anchor classes."""
    classes = {int(c) for c in (cam_cfg.get("detect_classes") or [])}
    if rules_enabled(cam_cfg):
        ar = cam_cfg["alarm_rules"]
        for r in ar.get("rules", []):
            if r.get("class_id") is not None:
                classes.add(int(r["class_id"]))
        gate = ar.get("gate") or {}
        if gate.get("mode") == "anchor" and gate.get("class_id") is not None:
            classes.add(int(gate["class_id"]))
    return sorted(classes)


def count_in(event: dict | None, zone_id: str, class_id: int) -> int | None:
    """Number of detections of *class_id* in *zone_id* (``*`` = all zones).

    Returns None if the zone does not exist on the camera (e.g. deleted):
    such a rule must not be evaluated, otherwise "< N" would always fire.
    """
    if not event:
        return 0
    if zone_id in (None, "", ALL_ZONES):
        src = event.get("all_counts") or {}
    else:
        zones = event.get("zone_counts") or {}
        if zone_id not in zones:
            return None
        src = zones[zone_id] or {}
    return int(src.get(int(class_id), 0))


class _Debounce:
    """A boolean that only changes after the raw value persisted *hold* s."""

    def __init__(self, hold: float):
        self.hold = hold
        self.state = False
        self._pending_since: float | None = None

    def update(self, raw: bool, now: float) -> bool:
        if raw == self.state:
            self._pending_since = None
        else:
            if self._pending_since is None:
                self._pending_since = now
            if now - self._pending_since >= self.hold:
                self.state = raw
                self._pending_since = None
        return self.state

    def reset(self) -> None:
        self.state = False
        self._pending_since = None


class RuleEngine:
    """Evaluates one camera's rule set over a stream of count events."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        hold = max(0, int(cfg.get("hold_ms", 1000))) / 1000.0
        self.logic = "or" if cfg.get("logic") == "or" else "and"
        self.gate = cfg.get("gate") or {"mode": "always"}
        self.rules = [
            r for r in cfg.get("rules", [])
            if r.get("op") in OPS and r.get("id") and r.get("class_id") is not None
        ]
        self._rule_db = {r["id"]: _Debounce(hold) for r in self.rules}
        self._alarm_db = _Debounce(hold)
        self._anchor_last_seen: float | None = None
        self.last_counts: dict[str, int] = {}
        self.gate_open = False

    # ------------------------------------------------------------------
    def _gate(self, event: dict | None, trigger: bool | None, now: float) -> bool:
        # No usable detections (no event, stale camera, data collection
        # pausing AI, model not loaded) -> never evaluate.
        if not event or not event.get("evaluated", True):
            self._anchor_last_seen = None
            return False

        mode = self.gate.get("mode", "always")
        if mode == "plc":
            return bool(trigger)
        if mode == "anchor":
            n = count_in(
                event,
                self.gate.get("zone_id", ALL_ZONES),
                int(self.gate.get("class_id", 0)),
            )
            seen = n is not None and n >= max(1, int(self.gate.get("min_count", 1)))
            if seen:
                self._anchor_last_seen = now
                return True
            return (
                self._anchor_last_seen is not None
                and now - self._anchor_last_seen < ANCHOR_OFF_DELAY
            )
        return True

    def evaluate(
        self, event: dict | None, trigger: bool | None, now: float
    ) -> tuple[bool, dict[str, bool], list[str]]:
        """Return ``(camera_alarm, {rule_id: state}, [currently violated rule ids])``."""
        self.gate_open = self._gate(event, trigger, now)
        if not self.gate_open or not self.rules:
            for db in self._rule_db.values():
                db.reset()
            self._alarm_db.reset()
            return False, {rid: False for rid in self._rule_db}, []

        raw: dict[str, bool] = {}
        for r in self.rules:
            c = count_in(event, r.get("zone_id", ALL_ZONES), int(r["class_id"]))
            self.last_counts[r["id"]] = c
            # Unknown zone -> rule cannot be satisfied (never raises an alarm)
            raw[r["id"]] = c is not None and OPS[r["op"]](c, int(r.get("count", 0)))

        rule_states = {rid: self._rule_db[rid].update(v, now) for rid, v in raw.items()}
        combined = all(raw.values()) if self.logic == "and" else any(raw.values())
        alarm = self._alarm_db.update(combined, now)
        violated = [rid for rid, v in raw.items() if v]
        return alarm, rule_states, violated
