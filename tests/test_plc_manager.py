import asyncio
import queue
import time

import plc_manager

PLC = {"id": "p1", "name": "P", "enabled": True, "ip": "10.0.0.1", "rack": 0, "slot": 1,
       "db_number": 20, "lifebit_byte": 0, "lifebit_bit": 0, "detection_byte": 0, "detection_bit": 1}


async def wait_for(cond, timeout=1.0):
    """Disconnects happen on a background thread; poll briefly."""
    for _ in range(int(timeout / 0.02)):
        if cond():
            return True
        await asyncio.sleep(0.02)
    return cond()


def make(cameras, queues):
    pm = plc_manager.PLCManager()
    alerts, cmds = [], []
    pm.set_alert_callback(alerts.append)
    pm.set_command_sender(lambda cid, m: cmds.append(m))
    pm.set_cameras(cameras)
    pm.set_event_queues(queues)
    return pm, alerts, cmds


def test_stopped_camera_alarm_cleared():
    q = queue.Queue()
    pm, alerts, _ = make({"c1": {}}, {"c1": q})
    q.put({"is_detected": True})
    pm._drain_events(); pm._evaluate(100.0)
    pm.set_event_queues({})  # camera stopped while alarming
    pm._evaluate(100.1)
    assert [(a["camera_id"], a["is_detected"]) for a in alerts] == [("c1", True), ("c1", False)]
    assert "c1" not in pm._alert_state


def test_stale_camera_alarm_cleared():
    q = queue.Queue()
    pm, alerts, _ = make({"c1": {}}, {"c1": q})
    q.put({"is_detected": True})
    pm._drain_events()
    t0 = pm._last_event_ts["c1"]
    pm._evaluate(t0)
    pm._evaluate(t0 + 3)
    assert [a["is_detected"] for a in alerts] == [True]
    pm._evaluate(t0 + plc_manager.STALE_SECONDS + 1)
    assert [a["is_detected"] for a in alerts] == [True, False]


def test_deleted_output_queued_for_clear():
    pm, _, _ = make({"c1": {"plc_outputs": [{"plc_id": "p1", "byte_idx": 2, "bit_idx": 5}],
                            "alarm_rules": {"rules": [{"id": "r", "plc_output": {"plc_id": "p1", "byte_idx": 3, "bit_idx": 1}}]}}}, {})
    pm.set_cameras({})
    assert pm._pending_clears == {("p1", None, 2, 5), ("p1", None, 3, 1)}


RULE_CAM = {"c1": {
    "id": "c1", "zones": [{"id": "z1", "name": "Gövde"}],
    "plc_outputs": [{"plc_id": "p1", "byte_idx": 2, "bit_idx": 0}],
    "alarm_rules": {"enabled": True, "logic": "or", "hold_ms": 0,
                    "gate": {"mode": "plc", "plc": {"plc_id": "p1", "byte_idx": 4, "bit_idx": 0}},
                    "rules": [{"id": "r1", "zone_id": "z1", "class_id": 3, "op": "<", "count": 4,
                               "plc_output": {"plc_id": "p1", "byte_idx": 3, "bit_idx": 2}}]}}}
EVENT = {"evaluated": True, "zone_counts": {"z1": {3: 2}}, "all_counts": {3: 2}, "names": {3: "Vida"}}


def test_rules_with_plc_trigger_end_to_end():
    q = queue.Queue()
    pm, alerts, cmds = make(RULE_CAM, {"c1": q})
    pm.set_config({"instances": {"p1": PLC}})

    async def scenario():
        task = asyncio.create_task(pm.run())
        q.put(EVENT)
        await asyncio.sleep(0.3)
        assert "p1" in pm._plcs
        client = pm._plcs["p1"]
        await asyncio.sleep(0.2)
        assert not pm._alert_state.get("c1")           # trigger 0

        client.mem[(20, 4)] = 0b0000_0101                # trigger bit 0 = 1 (bit 2 foreign)
        for _ in range(5):
            q.put(EVENT)
            await asyncio.sleep(0.1)
        assert pm._alert_state.get("c1") is True
        assert client.mem[(20, 2)] & 1                   # camera bit
        assert client.mem[(20, 3)] & 4                   # rule bit
        assert client.mem[(20, 0)] & 2                   # aggregate detection bit
        assert "Gövde: Vida < 4 (görülen 2)" in alerts[-1]["label"]
        assert {"cmd": "set_alarm", "active": True} in cmds

        # Changing the PLC IP drops the old connection and reconnects
        pm.set_config({"instances": {"p1": dict(PLC, ip="10.0.0.2")}})
        assert await wait_for(lambda: client.ip == "DISCONNECTED")
        await asyncio.sleep(0.4)
        assert pm._plcs["p1"].ip == "10.0.0.2"
        assert pm._alert_state.get("c1") is False        # trigger unknown after reconnect

        pm._running = False
        await asyncio.sleep(0.2)
        task.cancel()

    asyncio.run(scenario())


def test_disabled_plc_disconnected():
    pm, _, _ = make({}, {})
    pm.set_config({"instances": {"p1": PLC}})

    async def scenario():
        task = asyncio.create_task(pm.run())
        await asyncio.sleep(0.3)
        client = pm._plcs["p1"]
        pm.set_config({"instances": {"p1": dict(PLC, enabled=False)}})
        assert "p1" not in pm._plcs
        assert await wait_for(lambda: client.ip == "DISCONNECTED")
        pm._running = False
        await asyncio.sleep(0.2)
        task.cancel()

    asyncio.run(scenario())


class FakeStore:
    def __init__(self):
        self.rows = []

    def log(self, **kw):
        self.rows.append(kw)


def test_event_store_logs_state_changes_only():
    q = queue.Queue()
    pm, _, _ = make({"c1": {}}, {"c1": q})
    store = FakeStore()
    pm.set_event_store(store)
    for detected in [False, False, True, True, True, False]:
        q.put({"is_detected": detected, "label": "Insan"})
        pm._drain_events()
        pm._evaluate(time.monotonic() + (plc_manager.OFF_DELAY_SECONDS + 0.1 if not detected else 0))
    assert [r["is_detected"] for r in store.rows] == [True, False]
    assert store.rows[0]["label"] == "Insan" and store.rows[0]["kind"] == "detection"


# ---------------------------------------------------------------------------
# Camera fault monitoring
# ---------------------------------------------------------------------------

FAULT_CAM = {"c1": {"id": "c1", "plc_outputs": [
    {"plc_id": "p1", "byte_idx": 2, "bit_idx": 0, "fault_byte_idx": 2, "fault_bit_idx": 1}]}}
FAULT_PLC = {"instances": {"p1": dict(PLC, fault_byte=5, fault_bit=0)}}


def _fault_mgr(cams=FAULT_CAM):
    q = queue.Queue()
    pm, _, _ = make(cams, {"c1": q})
    pm.set_config(FAULT_PLC)
    faults, store = [], FakeStore()
    pm.set_fault_callback(lambda cid, f, r: faults.append((cid, f, r)))
    pm.set_event_store(store)
    return pm, q, faults, store


def _feed(pm, q, event):
    q.put(event)
    pm._drain_events()


def _outputs(pm):
    return {(b, bit): v for (_db, b, bit, v) in pm._plc_io_plan("p1")[1]}


def test_startup_grace_then_no_images_fault():
    pm, q, faults, _ = _fault_mgr()
    t0 = time.monotonic()
    pm._evaluate(t0)
    pm._evaluate(t0 + plc_manager.STARTUP_GRACE_SECONDS - 1)
    assert faults == []                                     # still starting up
    pm._evaluate(t0 + plc_manager.STARTUP_GRACE_SECONDS + 1)
    pm._evaluate(t0 + plc_manager.STARTUP_GRACE_SECONDS + 1 + plc_manager.FAULT_HOLD_SECONDS)
    assert faults == [("c1", True, plc_manager.FAULT_NO_IMAGES)]


def test_stale_fault_raised_and_cleared_with_bits():
    pm, q, faults, store = _fault_mgr()
    _feed(pm, q, {"is_detected": False, "model_ok": True})
    t = pm._last_event_ts["c1"]
    pm._evaluate(t)
    assert _outputs(pm)[(2, 1)] is False and _outputs(pm)[(5, 0)] is False

    stale = t + plc_manager.STALE_SECONDS + 1
    pm._evaluate(stale)
    assert faults == []                                     # must persist FAULT_HOLD
    pm._evaluate(stale + plc_manager.FAULT_HOLD_SECONDS)
    assert faults == [("c1", True, plc_manager.FAULT_NO_IMAGES)]
    assert pm.get_fault("c1") == plc_manager.FAULT_NO_IMAGES
    assert _outputs(pm)[(2, 1)] is True                     # camera fault bit
    assert _outputs(pm)[(5, 0)] is True                     # PLC aggregate fault bit
    assert store.rows[-1]["kind"] == "fault" and store.rows[-1]["is_detected"] is True

    # Images come back -> cleared after hold
    _feed(pm, q, {"is_detected": False, "model_ok": True})
    t2 = pm._last_event_ts["c1"]
    pm._evaluate(t2)
    pm._evaluate(t2 + plc_manager.FAULT_HOLD_SECONDS)
    # keep the event fresh for the second evaluation
    _feed(pm, q, {"is_detected": False, "model_ok": True})
    pm._last_event_ts["c1"] = t2 + plc_manager.FAULT_HOLD_SECONDS
    pm._evaluate(t2 + plc_manager.FAULT_HOLD_SECONDS)
    assert faults[-1] == ("c1", False, None)
    assert _outputs(pm)[(2, 1)] is False and _outputs(pm)[(5, 0)] is False


def test_model_not_loaded_is_fault():
    pm, q, faults, _ = _fault_mgr()
    _feed(pm, q, {"is_detected": False, "model_ok": False, "evaluated": False})
    t = pm._last_event_ts["c1"]
    pm._evaluate(t)
    pm._last_event_ts["c1"] = t + plc_manager.FAULT_HOLD_SECONDS
    pm._evaluate(t + plc_manager.FAULT_HOLD_SECONDS)
    assert faults == [("c1", True, plc_manager.FAULT_MODEL)]


def test_model_fault_carries_reason():
    pm, q, faults, _ = _fault_mgr()
    _feed(pm, q, {"is_detected": False, "model_ok": False, "evaluated": False,
                  "model_error": "Model dosyası bulunamadı: 'best'"})
    t = pm._last_event_ts["c1"]
    pm._evaluate(t)
    pm._last_event_ts["c1"] = t + plc_manager.FAULT_HOLD_SECONDS
    pm._evaluate(t + plc_manager.FAULT_HOLD_SECONDS)
    assert faults == [("c1", True, f"{plc_manager.FAULT_MODEL}: Model dosyası bulunamadı: 'best'")]


def test_unreadable_trigger_is_fault():
    cams = {"c1": dict(RULE_CAM["c1"])}
    pm, q, faults, _ = _fault_mgr(cams)
    _feed(pm, q, dict(EVENT, model_ok=True))
    t = pm._last_event_ts["c1"]
    pm._evaluate(t)                                         # trigger never read
    pm._last_event_ts["c1"] = t + plc_manager.FAULT_HOLD_SECONDS
    pm._evaluate(t + plc_manager.FAULT_HOLD_SECONDS)
    assert faults == [("c1", True, plc_manager.FAULT_TRIGGER)]


def test_data_collection_is_not_fault():
    pm, q, faults, _ = _fault_mgr()
    _feed(pm, q, {"is_detected": False, "model_ok": True, "evaluated": False})
    t = pm._last_event_ts["c1"]
    pm._evaluate(t)
    pm._last_event_ts["c1"] = t + 10
    pm._evaluate(t + 10)
    assert faults == []


def test_stopped_camera_fault_cleared():
    pm, q, faults, _ = _fault_mgr()
    t0 = time.monotonic()
    pm._evaluate(t0)
    late = t0 + plc_manager.STARTUP_GRACE_SECONDS + 1
    pm._evaluate(late)
    pm._evaluate(late + plc_manager.FAULT_HOLD_SECONDS)
    assert faults[-1][1] is True
    pm.set_event_queues({})                                 # user stopped the camera
    pm._evaluate(late + plc_manager.FAULT_HOLD_SECONDS + 0.1)
    assert faults[-1] == ("c1", False, None)
    assert pm.get_fault("c1") is None


def test_removed_fault_bits_cleared_once():
    pm, _, _, _ = _fault_mgr()
    pm.set_config({"instances": {"p1": dict(PLC)}})         # aggregate fault bit removed
    pm.set_cameras({"c1": {"plc_outputs": [{"plc_id": "p1", "byte_idx": 2, "bit_idx": 0}]}})
    assert ("p1", None, 5, 0) in pm._pending_clears
    assert ("p1", None, 2, 1) in pm._pending_clears


def test_alarm_snapshot_is_the_frame_it_was_decided_on():
    q = queue.Queue()
    pm, alerts, cmds = make({"c1": {}}, {"c1": q})
    store = FakeStore()
    pm.set_event_store(store)
    t0 = time.monotonic()

    def step(detected, frame_ts, dt):
        q.put({"is_detected": detected, "frame_ts": frame_ts})
        pm._drain_events(); pm._evaluate(t0 + dt)

    step(False, 99.5, 0)
    step(True, 100.04, 0.1)
    assert {"cmd": "snapshot", "frame_ts": 100.04} in cmds
    assert alerts[-1]["snapshot_ts"] == 100.04 and store.rows[-1]["snapshot_ts"] == 100.04
    # still on: no further request; off: none either
    step(True, 100.2, 0.2)
    step(False, 101.0, 0.2 + plc_manager.OFF_DELAY_SECONDS + 0.1)
    assert store.rows[-1]["is_detected"] is False and store.rows[-1]["snapshot_ts"] is None
    assert [c for c in cmds if c.get("cmd") == "snapshot"] == [{"cmd": "snapshot", "frame_ts": 100.04}]


def test_rule_alarm_snapshot_matches_reported_count():
    q = queue.Queue()
    cam = {"c1": dict(RULE_CAM["c1"], alarm_rules=dict(RULE_CAM["c1"]["alarm_rules"],
                                                      gate={"mode": "always"}))}
    pm, alerts, cmds = make(cam, {"c1": q})
    q.put(dict(EVENT, frame_ts=200.25))
    pm._drain_events(); pm._evaluate(200.3)
    assert "(görülen 2)" in alerts[-1]["label"] and alerts[-1]["snapshot_ts"] == 200.25
    assert cmds.index({"cmd": "snapshot", "frame_ts": 200.25}) < cmds.index({"cmd": "set_alarm", "active": True})
