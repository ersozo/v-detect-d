"""Event-driven PLC manager with camera-state aggregation and alarm rules.

Reads detection events from *all* camera event queues, decides the alarm
state of every camera and drives the PLCs at a fixed rate (~10 Hz).

A camera's alarm state comes from one of two sources:

* **Legacy detection mode** (no alarm rules): any detection inside the
  ROI/zones raises the alarm, with a short off-delay against flicker.
* **Alarm rule mode**: a :class:`alarm_rules.RuleEngine` evaluates
  "count of class X in zone Z <op> N" rules (AND/OR), gated by
  always / anchor object / PLC trigger bit, debounced by ``hold_ms``.

Outputs per PLC: lifebit, aggregate detection bit, each camera's own bit
(``plc_outputs``) and optional per-rule bits.
"""

import asyncio
import copy
import json
import logging
import threading
import time
from queue import Empty
from typing import TYPE_CHECKING

from alarm_rules import ALL_ZONES, RuleEngine, _Debounce, rules_enabled
from plc_client import SNAP7_AVAILABLE, LifeBit, connect_plc, read_bits, update_plc

if TYPE_CHECKING:
    from event_store import EventStore

logger = logging.getLogger(__name__)

# Legacy mode: keep the alarm on this long after the last detection
OFF_DELAY_SECONDS = 0.8
# A camera that has not published any event for this long (RTSP lost,
# process hung) must not keep its last state forever.
STALE_SECONDS = 5.0
# A fault condition must persist this long before it is reported (and
# must be gone this long before it is cleared) — avoids start-up flicker.
FAULT_HOLD_SECONDS = 3.0
# A freshly started camera may take a while (RTSP connect, model load)
# before its first event; only then is "no images" a fault.
STARTUP_GRACE_SECONDS = 60.0

FAULT_NO_IMAGES = "Kameradan görüntü alınamıyor"
FAULT_MODEL = "Model yüklenemedi"
FAULT_TRIGGER = "PLC tetik biti okunamıyor"
FAULT_INTERNAL = "Alarm değerlendirilemiyor (iç hata, Log'a bakın)"

RECONNECT_SECONDS = 30.0  # between connection attempts to an unreachable PLC
# A trigger value older than this (PLC not answering) counts as unknown
TRIGGER_MAX_AGE = 2.0
ERROR_LOG_SECONDS = 30.0  # repeat an identical loop error at most this often

# Connection-relevant PLC fields; a change forces a reconnect
_CONN_KEYS = ("ip", "rack", "slot", "enabled")


def _fault_addr(o: dict | None) -> tuple | None:
    """(plc_id, db, byte, bit) of a camera output's fault bit, or None."""
    if not o or o.get("fault_byte_idx") is None or o.get("fault_bit_idx") is None:
        return None
    return (o.get("plc_id"), o.get("db_number"), int(o["fault_byte_idx"]), int(o["fault_bit_idx"]))


def _conn_params(cfg: dict | None) -> tuple | None:
    return tuple(cfg.get(k) for k in _CONN_KEYS) if cfg else None


def _own_bits(plc_id: str, cfg: dict) -> set[tuple]:
    """Bits a PLC instance itself writes: lifebit, detection, fault (in its DB)."""
    out = set()
    for name in ("lifebit", "detection", "fault"):
        byte, bit = cfg.get(f"{name}_byte"), cfg.get(f"{name}_bit")
        if byte is not None and bit is not None:
            out.add((plc_id, None, int(byte), int(bit)))
    return out


def _addr(o: dict | None) -> tuple | None:
    """(plc_id, db, byte, bit) of an output/trigger dict, or None if incomplete."""
    if not o or o.get("byte_idx") is None or o.get("bit_idx") is None:
        return None
    return (o.get("plc_id"), o.get("db_number"), int(o["byte_idx"]), int(o["bit_idx"]))


class PLCManager:
    UPDATE_HZ = 10  # PLC update frequency

    def __init__(self):
        self._running = False
        self._plcs: dict[str, object] = {}  # plc_id -> snap7 client
        self._plc_conn_cfg: dict[str, tuple] = {}  # plc_id -> conn params used
        self._lifebits: dict[str, LifeBit] = {}  # plc_id -> LifeBit
        self._config: dict = {"instances": {}, "default_plc_id": None}
        self._event_queues: dict = {}  # camera_id → mp.Queue
        self._cameras: dict[str, dict] = {}  # camera_id → full config
        self._event_store: "EventStore | None" = None
        self._alert_callback = None
        self._command_sender = None  # (camera_id, cmd_dict) -> None
        self._connection_statuses: dict[str, bool] = {}  # plc_id -> connected
        self._last_connect_attempt: dict[str, float] = {}  # To avoid rapid retries
        self._pending_clears: set[tuple] = set()  # (plc_id, db, byte, bit) to reset once
        self._known_output_bits: set[tuple] = set()

        # Per-camera runtime state
        self._last_event: dict[str, dict] = {}
        self._last_event_ts: dict[str, float] = {}
        self._last_seen_detection: dict[str, float] = {}
        self._camera_labels: dict[str, str] = {}
        self._stale_logged: set[str] = set()
        self._alert_state: dict[str, bool] = {}  # what was last reported
        self._rule_states: dict[tuple[str, str], bool] = {}  # (cam, rule) -> state
        self._engines: dict[str, tuple[str, RuleEngine]] = {}
        self._trigger_values: dict[tuple, bool] = {}  # (plc_id, db, byte, bit) -> value
        self._trigger_ts: dict[str, float] = {}  # plc_id -> when its triggers were read
        # One running connect / read-write job per PLC, so a PLC that does not
        # answer delays neither the other PLCs nor the alarm evaluation.
        self._io_tasks: dict[str, asyncio.Task] = {}
        self._eval_errors: set[str] = set()  # cameras whose evaluation raised
        self._error_logged: dict[str, float] = {}  # error text -> last logged

        # Camera fault monitoring
        self._fault_state: dict[str, bool] = {}
        self._fault_reason: dict[str, str] = {}
        self._fault_db: dict[str, _Debounce] = {}
        self._active_since: dict[str, float] = {}
        self._fault_callback = None

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    def set_config(self, config: dict) -> None:
        """Apply a PLC configuration.

        A private copy is kept: the UI edits its dict in place, and comparing
        the old with the new configuration needs both.
        """
        config = copy.deepcopy(config)
        old_instances = self._config.get("instances") or {}
        instances = config.get("instances") or {}

        for plc_id, old in old_instances.items():
            new = instances.get(plc_id)
            if new is None or any(old.get(k) != new.get(k) for k in ("ip", "rack", "slot")):
                # Gone, or another device: old addresses mean nothing there
                self._pending_clears = {c for c in self._pending_clears if c[0] != plc_id}
            else:
                self._queue_moved_bits(plc_id, old, new)
            if _conn_params(old) != _conn_params(new):
                self._last_connect_attempt.pop(plc_id, None)  # connect now

        self._config = config
        for plc_id in list(self._plcs):
            if _conn_params(instances.get(plc_id)) != self._plc_conn_cfg.get(plc_id):
                # Removed, disabled or connection parameters changed:
                # drop the old connection so we never write to the old target.
                self._drop_plc(plc_id)
        for plc_id in [p for p in self._connection_statuses if p not in instances]:
            del self._connection_statuses[plc_id]

    def _queue_moved_bits(self, plc_id: str, old: dict, new: dict) -> None:
        """Reset once the bits that V-Detect stops writing after an edit."""
        old_bits = _own_bits(plc_id, old)
        if old.get("db_number") == new.get("db_number"):
            self._pending_clears |= old_bits - _own_bits(plc_id, new)
        else:
            # Everything addressed relative to the PLC's DB moved with it
            old_bits |= {a for a in self._known_output_bits if a[0] == plc_id and a[1] is None}
            self._pending_clears |= {(plc_id, old.get("db_number"), a[2], a[3]) for a in old_bits}

    def _drop_plc(self, plc_id: str) -> None:
        client = self._plcs.pop(plc_id, None)
        self._plc_conn_cfg.pop(plc_id, None)
        self._lifebits.pop(plc_id, None)
        self._connection_statuses[plc_id] = False
        self._trigger_ts.pop(plc_id, None)
        for key in [k for k in self._trigger_values if k[0] == plc_id]:
            del self._trigger_values[key]
        # While a read/write job uses the client, that job disconnects it at
        # its end; closing it from another thread meanwhile is not safe.
        if client is not None and plc_id not in self._io_tasks:
            self._disconnect(client)

    @staticmethod
    def _disconnect(client) -> None:
        def _bg():
            try:
                client.disconnect()
            except Exception as e:
                logger.debug("PLC disconnect: %s", e)
        threading.Thread(target=_bg, daemon=True).start()

    def set_event_store(self, store: "EventStore") -> None:
        self._event_store = store

    def set_command_sender(self, sender) -> None:
        """sender(camera_id, command_dict) — used to tell cameras their alarm state."""
        self._command_sender = sender

    @staticmethod
    def _output_bits(cameras: dict) -> set[tuple]:
        """All (plc_id, db, byte, bit) outputs referenced by camera configs."""
        bits = set()
        for cam in cameras.values():
            for o in cam.get("plc_outputs") or []:
                for a in (_addr(o), _fault_addr(o)):
                    if a:
                        bits.add(a)
            for r in (cam.get("alarm_rules") or {}).get("rules", []):
                a = _addr(r.get("plc_output"))
                if a:
                    bits.add(a)
        return bits

    def set_cameras(self, cameras: dict) -> None:
        """Stores the full camera configs to allow many-to-many PLC routing.

        Outputs that disappeared (camera deleted / output unmapped) are queued
        to be written False once, so they don't stay latched in the PLC.
        """
        new_bits = self._output_bits(cameras)
        self._pending_clears |= self._known_output_bits - new_bits
        self._known_output_bits = new_bits
        self._cameras = cameras

    def set_alert_callback(self, callback) -> None:
        """Set callback(event_dict) called on every camera alarm state change."""
        self._alert_callback = callback

    def set_fault_callback(self, callback) -> None:
        """callback(camera_id, faulted: bool, reason: str|None) on fault changes."""
        self._fault_callback = callback

    def get_alarm(self, camera_id: str) -> bool:
        """Current (reported) alarm state of a camera."""
        return bool(self._alert_state.get(camera_id))

    def get_fault(self, camera_id: str) -> str | None:
        """Current fault reason of a camera, or None."""
        return self._fault_reason.get(camera_id) if self._fault_state.get(camera_id) else None

    def set_event_queues(self, queues: dict) -> None:
        self._event_queues = queues

    def get_statuses(self) -> dict[str, bool]:
        """Connection status of the enabled PLCs."""
        instances = self._config.get("instances") or {}
        return {p: ok for p, ok in self._connection_statuses.items()
                if (instances.get(p) or {}).get("enabled")}

    def camera_restarted(self, camera_id: str) -> None:
        """The user restarted a camera (settings changed): forget what the old
        process reported and give the new one the start-up grace again.

        Not for restarts after a crash: those must still show up as a fault.
        """
        for d in (self._last_event, self._last_event_ts, self._last_seen_detection,
                  self._engines, self._active_since, self._fault_db):
            d.pop(camera_id, None)
        self._stale_logged.discard(camera_id)

    def get_rule_status(self, camera_id: str) -> dict | None:
        """Live view of a camera's rule engine (for UI)."""
        entry = self._engines.get(camera_id)
        if not entry:
            return None
        engine = entry[1]
        return {
            "gate_open": engine.gate_open,
            "counts": dict(engine.last_counts),
            "rule_states": {
                rid: self._rule_states.get((camera_id, rid), False)
                for rid in engine._rule_db
            },
        }

    # ------------------------------------------------------------------
    # Evaluation (synchronous; called every tick)
    # ------------------------------------------------------------------

    def _drain_events(self) -> None:
        for camera_id, q in list(self._event_queues.items()):
            try:
                event = q.get_nowait()
            except Empty:
                continue
            except (OSError, ValueError, EOFError):
                continue  # queue closed while the camera was being stopped
            now = time.monotonic()
            self._last_event[camera_id] = event
            self._last_event_ts[camera_id] = now
            if camera_id in self._stale_logged:
                self._stale_logged.discard(camera_id)
                logger.info("Camera %s is publishing events again", camera_id)
            if event.get("is_detected"):
                self._last_seen_detection[camera_id] = now
                if event.get("label"):
                    self._camera_labels[camera_id] = event["label"]

    def _engine_for(self, camera_id: str, cam_cfg: dict) -> RuleEngine:
        ar = cam_cfg.get("alarm_rules") or {}
        key = json.dumps(ar, sort_keys=True, default=str)
        entry = self._engines.get(camera_id)
        if entry is None or entry[0] != key:
            entry = (key, RuleEngine(ar))
            self._engines[camera_id] = entry
            for k in [k for k in self._rule_states if k[0] == camera_id]:
                del self._rule_states[k]
        return entry[1]

    def _trigger_for(self, cam_cfg: dict, now: float) -> bool | None:
        gate = (cam_cfg.get("alarm_rules") or {}).get("gate") or {}
        if gate.get("mode") != "plc":
            return None
        a = _addr(gate.get("plc"))
        if not a or now - self._trigger_ts.get(a[0], float("-inf")) > TRIGGER_MAX_AGE:
            return None  # never read, or the PLC stopped answering
        return self._trigger_values.get(a)

    def _describe_violations(self, cam_cfg: dict, event: dict | None,
                             engine: RuleEngine, violated: list[str]) -> str:
        zone_names = {z.get("id"): z.get("name", "?") for z in cam_cfg.get("zones") or []}
        names = (event or {}).get("names") or {}
        parts = []
        for r in engine.rules:
            if r["id"] not in violated:
                continue
            zone = "Tüm bölgeler" if r.get("zone_id", ALL_ZONES) == ALL_ZONES \
                else zone_names.get(r.get("zone_id"), "?")
            cls = names.get(int(r["class_id"]), f"ID:{r['class_id']}")
            seen = engine.last_counts.get(r["id"], 0)
            parts.append(f"{zone}: {cls} {r['op']} {r.get('count', 0)} (görülen {seen})")
        return "; ".join(parts) or "Alarm kuralı"

    def _evaluate(self, now: float, wall: float | None = None) -> None:
        """Update every camera's alarm state and fire callbacks on change.

        *now* is a monotonic time used for all durations, so that setting the
        PC clock can neither hold nor delay an alarm; *wall* is the clock time
        written to events (default: *now*).
        """
        wall = now if wall is None else wall
        active_ids = set(self._event_queues.keys())

        for camera_id in list(active_ids | set(self._alert_state.keys())):
            try:
                self._evaluate_camera(camera_id, active_ids, now, wall)
                self._eval_errors.discard(camera_id)
            except Exception as e:
                # One camera's bad data must not stop the others.  It counts
                # as "no alarm" and is reported as a camera fault instead.
                self._log_error(f"Camera {camera_id}: alarm evaluation failed", e)
                self._last_event.pop(camera_id, None)
                self._last_seen_detection.pop(camera_id, None)
                self._report_state(camera_id, False, "detection", None, None, wall)
                for k in [k for k in self._rule_states if k[0] == camera_id]:
                    self._rule_states[k] = False
                self._eval_errors.add(camera_id)

        self._eval_errors &= active_ids
        self._evaluate_faults(now, active_ids, wall)

    def _log_error(self, what: str, e: Exception) -> None:
        """Log an error of the 10 Hz loop without flooding the log."""
        key, now = f"{what}: {e!r}", time.monotonic()
        if now - self._error_logged.get(key, float("-inf")) >= ERROR_LOG_SECONDS:
            if len(self._error_logged) > 100:
                self._error_logged.clear()
            self._error_logged[key] = now
            logger.error("%s", what, exc_info=e)

    def _evaluate_camera(self, camera_id: str, active_ids: set, now: float, wall: float) -> None:
        cam_cfg = self._cameras.get(camera_id) or {}
        message, kind, event = None, "detection", None

        if camera_id not in active_ids:
            # Camera stopped / deleted / being restarted: clear explicitly
            self._last_event.pop(camera_id, None)
            self._last_event_ts.pop(camera_id, None)
            self._last_seen_detection.pop(camera_id, None)
            self._stale_logged.discard(camera_id)
            self._engines.pop(camera_id, None)
            for k in [k for k in self._rule_states if k[0] == camera_id]:
                del self._rule_states[k]
            state = False
        else:
            event = self._last_event.get(camera_id)
            ts = self._last_event_ts.get(camera_id)
            if ts is not None and now - ts > STALE_SECONDS:
                if camera_id not in self._stale_logged:
                    self._stale_logged.add(camera_id)
                    logger.warning(
                        "Camera %s: no events for %.0fs, clearing its alarm state",
                        camera_id, STALE_SECONDS,
                    )
                event = None
                self._last_seen_detection.pop(camera_id, None)

            if rules_enabled(cam_cfg):
                kind = "rule"
                engine = self._engine_for(camera_id, cam_cfg)
                state, rule_states, violated = engine.evaluate(
                    event, self._trigger_for(cam_cfg, now), now
                )
                for rid, st in rule_states.items():
                    self._rule_states[(camera_id, rid)] = st
                if state:
                    message = self._describe_violations(cam_cfg, event, engine, violated)
            else:
                if camera_id in self._engines:
                    self._engines.pop(camera_id, None)
                    for k in [k for k in self._rule_states if k[0] == camera_id]:
                        del self._rule_states[k]
                raw = bool(event and event.get("is_detected"))
                ts_seen = self._last_seen_detection.get(camera_id, float("-inf"))
                state = raw or (now - ts_seen < OFF_DELAY_SECONDS)

        self._report_state(camera_id, state, kind, message, event, wall)

        if camera_id not in active_ids and not state:
            # Cleared and reported; forget it (its outputs are written
            # False because unknown cameras count as False).
            self._alert_state.pop(camera_id, None)

    def _report_state(self, camera_id: str, state: bool, kind: str, message: str | None,
                      event: dict | None, wall: float) -> None:
        """Store a camera's alarm state; on change notify camera, event log and UI."""
        prev = self._alert_state.get(camera_id)
        if state != prev:
            self._alert_state[camera_id] = state
            # Capture time of the frame this decision's counts come from
            snapshot_ts = (event or {}).get("frame_ts") if state else None
            if snapshot_ts is not None:
                # Save exactly that frame, so the event and its image agree
                self._send_command(camera_id, {"cmd": "snapshot", "frame_ts": snapshot_ts})
            if kind == "rule":
                # Camera saves snapshots while a rule alarm is active
                self._send_command(camera_id, {"cmd": "set_alarm", "active": state})
            is_cold_start_false = prev is None and not state
            if not is_cold_start_false:
                alert = {
                    "camera_id": camera_id,
                    "is_detected": state,
                    "timestamp": wall,
                    "count": 1 if state else 0,
                    "kind": kind,
                    "label": message or self._camera_labels.get(camera_id, "Nesne"),
                    "snapshot_ts": snapshot_ts,
                }
                # Audit trail: one row per alarm state change (not per frame)
                if self._event_store:
                    try:
                        self._event_store.log(
                            camera_id=camera_id, is_detected=state,
                            obj_count=alert["count"], timestamp=wall,
                            label=alert["label"] if state else None, kind=kind,
                            snapshot_ts=snapshot_ts,
                        )
                    except Exception as e:
                        logger.error("Event store error: %s", e)
                if self._alert_callback:
                    try:
                        self._alert_callback(alert)
                    except Exception as e:
                        logger.error("Alert callback error: %s", e)

    # ------------------------------------------------------------------
    # Camera fault monitoring
    # ------------------------------------------------------------------

    def _fault_condition(self, camera_id: str, now: float) -> str | None:
        """Raw (undebounced) fault reason of a running camera, or None."""
        cam_cfg = self._cameras.get(camera_id) or {}
        if camera_id in self._eval_errors:
            return FAULT_INTERNAL
        ts = self._last_event_ts.get(camera_id)
        if ts is None:
            started = self._active_since.get(camera_id, now)
            return FAULT_NO_IMAGES if now - started > STARTUP_GRACE_SECONDS else None
        if now - ts > STALE_SECONDS:
            return FAULT_NO_IMAGES
        last = self._last_event.get(camera_id) or {}
        if last.get("model_ok") is False:
            detail = last.get("model_error")
            return f"{FAULT_MODEL}: {detail}" if detail else FAULT_MODEL
        if rules_enabled(cam_cfg):
            gate = (cam_cfg.get("alarm_rules") or {}).get("gate") or {}
            if gate.get("mode") == "plc" and self._trigger_for(cam_cfg, now) is None:
                return FAULT_TRIGGER
        return None

    def _evaluate_faults(self, now: float, active_ids: set, wall: float) -> None:
        for camera_id in list(active_ids | set(self._fault_state)):
            if camera_id not in active_ids:
                # Stopped on purpose (or deleted): not a fault
                self._active_since.pop(camera_id, None)
                self._fault_db.pop(camera_id, None)
                reason, state = None, False
            else:
                self._active_since.setdefault(camera_id, now)
                db = self._fault_db.setdefault(camera_id, _Debounce(FAULT_HOLD_SECONDS))
                reason = self._fault_condition(camera_id, now)
                state = db.update(reason is not None, now)
                if state and reason:
                    self._fault_reason[camera_id] = reason

            prev = self._fault_state.get(camera_id, False)
            if state != prev:
                self._fault_state[camera_id] = state
                shown = self._fault_reason.get(camera_id) if state else None
                if state:
                    logger.warning("Camera %s FAULT: %s", camera_id, shown)
                else:
                    logger.info("Camera %s fault cleared", camera_id)
                if self._event_store:
                    try:
                        self._event_store.log(camera_id=camera_id, is_detected=state, obj_count=0,
                                              timestamp=wall, label=shown, kind="fault")
                    except Exception as e:
                        logger.error("Event store error: %s", e)
                if self._fault_callback:
                    try:
                        self._fault_callback(camera_id, state, shown)
                    except Exception as e:
                        logger.error("Fault callback error: %s", e)

            if camera_id not in active_ids:
                self._fault_state.pop(camera_id, None)
                self._fault_reason.pop(camera_id, None)

    def _send_command(self, camera_id: str, cmd: dict) -> None:
        if self._command_sender:
            try:
                self._command_sender(camera_id, cmd)
            except Exception as e:
                logger.debug("Command to %s failed: %s", camera_id, e)

    # ------------------------------------------------------------------
    # PLC output resolution
    # ------------------------------------------------------------------

    def _plc_io_plan(self, plc_id: str):
        """Return (aggregate_detection, outputs, trigger_addresses) for one PLC."""
        outputs: list[tuple] = []
        triggers: list[tuple] = []
        aggregate = False
        any_fault = False

        for cam_id, cam in self._cameras.items():
            cam_alarm = self._alert_state.get(cam_id, False)
            cam_fault = self._fault_state.get(cam_id, False)
            mapped = False

            for o in cam.get("plc_outputs") or []:
                if o.get("plc_id") != plc_id:
                    continue
                mapped = True
                a = _addr(o)
                if a:
                    outputs.append((a[1], a[2], a[3], cam_alarm))
                fa = _fault_addr(o)
                if fa:
                    outputs.append((fa[1], fa[2], fa[3], cam_fault))

            ar = cam.get("alarm_rules") or {}
            enabled = rules_enabled(cam)
            for r in ar.get("rules", []):
                a = _addr(r.get("plc_output"))
                if a and a[0] == plc_id:
                    mapped = True
                    val = enabled and self._rule_states.get((cam_id, r.get("id")), False)
                    outputs.append((a[1], a[2], a[3], val))

            if enabled:
                gate = ar.get("gate") or {}
                a = _addr(gate.get("plc")) if gate.get("mode") == "plc" else None
                if a and a[0] == plc_id:
                    triggers.append(a)
                    mapped = True  # this PLC drives the camera's evaluation

            if mapped and cam_alarm:
                aggregate = True
            if mapped and cam_fault:
                any_fault = True

        plc_cfg = (self._config.get("instances") or {}).get(plc_id) or {}
        if plc_cfg.get("fault_byte") is not None and plc_cfg.get("fault_bit") is not None:
            outputs.append((None, int(plc_cfg["fault_byte"]), int(plc_cfg["fault_bit"]), any_fault))

        return aggregate, outputs, triggers

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    async def run(self) -> None:
        """Long-running background task — call as ``asyncio.create_task``."""
        from version import VERSION
        self._running = True
        interval = 1.0 / self.UPDATE_HZ
        logger.info(f"Multi-PLC Manager started (v{VERSION}) (%d Hz)", self.UPDATE_HZ)
        loop = asyncio.get_running_loop()

        while self._running:
            # This task drives every alarm and PLC output: whatever goes wrong
            # in one cycle, the next one must run.
            try:
                self._drain_events()
                now = time.monotonic()
                self._evaluate(now, time.time())
                if SNAP7_AVAILABLE:
                    self._drive_plcs(loop, now)
            except Exception as e:
                self._log_error("PLC manager cycle failed", e)

            await asyncio.sleep(interval)

    def _drive_plcs(self, loop, now: float) -> None:
        """Start this cycle's job of every PLC that is not still busy."""
        for plc_id, plc_cfg in (self._config.get("instances") or {}).items():
            if not plc_cfg.get("enabled"):
                if plc_id in self._plcs:
                    self._drop_plc(plc_id)
                self._connection_statuses[plc_id] = False
                continue
            if plc_id in self._io_tasks:
                continue  # still connecting / waiting for an answer

            if plc_id in self._plcs:
                job = self._plc_cycle(loop, plc_id, plc_cfg)
            else:
                # Avoid hammering unreachable PLCs
                if now - self._last_connect_attempt.get(plc_id, float("-inf")) < RECONNECT_SECONDS:
                    continue
                self._last_connect_attempt[plc_id] = now
                job = self._connect(loop, plc_id, dict(plc_cfg))
            task = asyncio.create_task(job)
            self._io_tasks[plc_id] = task
            task.add_done_callback(lambda t, p=plc_id: self._job_done(p, t))

    def _job_done(self, plc_id: str, task: asyncio.Task) -> None:
        if self._io_tasks.get(plc_id) is task:
            del self._io_tasks[plc_id]
        if not task.cancelled() and task.exception() is not None:
            self._log_error(f"PLC {plc_id} job failed", task.exception())

    async def _plc_cycle(self, loop, plc_id: str, plc_cfg: dict) -> None:
        """Read the trigger bits and write all outputs of one PLC once."""
        client = self._plcs[plc_id]
        aggregate, outputs, triggers = self._plc_io_plan(plc_id)
        clears = [c[1:] for c in self._pending_clears if c[0] == plc_id]
        trig_addrs = [a[1:] for a in triggers]
        lifebit = self._lifebits[plc_id].toggle()

        def _write(clear_bits):
            update_plc(client, plc_cfg, lifebit, aggregate, outputs=outputs, clear_bits=clear_bits)

        def _io():
            values = read_bits(client, plc_cfg, trig_addrs) if trig_addrs else {}
            try:
                _write(clears)
            except Exception:
                if not clears:
                    raise
                # An old address may not exist in the PLC (it was a typo the
                # user has corrected): it must not block the valid outputs.
                _write([])
                for c in clears:
                    try:
                        _write([c])
                    except Exception as e:
                        logger.warning("PLC %s: old output (DB, byte, bit) %s could not be reset: %s",
                                       plc_id, c, e)
            return values

        try:
            values = await loop.run_in_executor(None, _io)
            self._pending_clears -= {(plc_id, *c) for c in clears}
            if self._plcs.get(plc_id) is client:
                for addr, v in values.items():
                    self._trigger_values[(plc_id, *addr)] = v
                self._trigger_ts[plc_id] = time.monotonic()
                self._connection_statuses[plc_id] = True
        except Exception as e:
            logger.error("PLC %s I/O error: %s", plc_id, e)
            # Drop so it reconnects; trigger values become unknown
            # (gate closed) instead of keeping a stale "1".
            if self._plcs.get(plc_id) is client:
                self._drop_plc(plc_id)
        self._io_tasks.pop(plc_id, None)  # the client is free from here on
        if self._plcs.get(plc_id) is not client:
            self._disconnect(client)  # dropped above or by set_config meanwhile

    async def _connect(self, loop, plc_id: str, cfg: dict) -> None:
        try:
            client = await loop.run_in_executor(None, lambda: connect_plc(cfg))
        except Exception as e:
            logger.error("PLC %s connection failed: %s", plc_id, e)
            client = None
        current = (self._config.get("instances") or {}).get(plc_id)
        conn = _conn_params(cfg)
        if client and self._running and _conn_params(current) == conn:
            self._plcs[plc_id] = client
            self._plc_conn_cfg[plc_id] = conn
            self._lifebits[plc_id] = LifeBit()
            self._connection_statuses[plc_id] = True
        else:
            # Failed, or config changed while connecting
            if current is not None:
                self._connection_statuses[plc_id] = False
            if client:
                self._disconnect(client)

    def stop(self) -> None:
        self._running = False
        for plc_id, client in self._plcs.items():
            if plc_id in self._io_tasks:
                continue  # in use by a worker thread; closed when the app exits
            try:
                client.disconnect()
            except Exception as e:
                logger.debug("PLC disconnect: %s", e)
        for task in list(self._io_tasks.values()):
            task.cancel()
        self._plcs.clear()
        self._plc_conn_cfg.clear()
