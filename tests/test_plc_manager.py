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
        pm._evaluate(time.time() + (plc_manager.OFF_DELAY_SECONDS + 0.1 if not detected else 0))
    assert [r["is_detected"] for r in store.rows] == [True, False]
    assert store.rows[0]["label"] == "Insan" and store.rows[0]["kind"] == "detection"
