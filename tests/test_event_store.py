import sqlite3
import time

from event_store import EventStore


def test_label_kind_and_only_detected(tmp_path):
    es = EventStore(str(tmp_path / "e.db"))
    es.log("c1", True, 1, timestamp=100, label="Gövde: Vida < 4 (görülen 2)", kind="rule")
    es.log("c1", False, 0, timestamp=101, kind="rule")
    rows = es.query(only_detected=True, limit=10)
    assert len(rows) == 1 and rows[0]["label"].startswith("Gövde") and rows[0]["kind"] == "rule"
    assert len(es.query(limit=10)) == 2
    es.close()


def test_migrates_old_schema(tmp_path):
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, camera_id TEXT NOT NULL,"
                " is_detected INTEGER NOT NULL DEFAULT 0, obj_count INTEGER NOT NULL DEFAULT 0,"
                " timestamp REAL NOT NULL)")
    con.execute("INSERT INTO events (camera_id, is_detected, obj_count, timestamp) VALUES ('c', 1, 1, ?)",
                (time.time(),))
    con.commit(); con.close()
    es = EventStore(str(db))
    es.log("c", True, 1, label="x", kind="detection")
    rows = es.query(only_detected=True)
    assert len(rows) == 2 and rows[0]["label"] == "x" and rows[1]["label"] is None
    es.close()


def test_prunes_old_rows(tmp_path):
    db = str(tmp_path / "p.db")
    es = EventStore(db, retention_days=90)
    es.log("c", True, 1, timestamp=time.time() - 91 * 86400)
    es.log("c", True, 1, timestamp=time.time())
    assert es.prune() == 1
    assert es.count() == 1
    es.close()


def test_renames_legacy_person_columns(tmp_path):
    """Early databases used person_* columns; they are renamed to class-neutral names."""
    db = tmp_path / "legacy.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, camera_id TEXT NOT NULL,"
                " person_detected INTEGER NOT NULL DEFAULT 0, person_count INTEGER NOT NULL DEFAULT 0,"
                " timestamp REAL NOT NULL)")
    con.execute("INSERT INTO events (camera_id, person_detected, person_count, timestamp) VALUES ('c', 1, 3, ?)",
                (time.time(),))
    con.commit(); con.close()

    es = EventStore(str(db))
    cols = {r[1] for r in es._conn.execute("PRAGMA table_info(events)")}
    assert {"is_detected", "obj_count", "label", "kind"} <= cols
    assert not {"person_detected", "person_count"} & cols
    es.log("c", True, 2, label="Vida", kind="rule")
    rows = es.query(only_detected=True)
    assert [r["obj_count"] for r in rows] == [2, 3]     # old row kept
    es.close()


def test_snapshot_ts_round_trip_and_migration(tmp_path):
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, camera_id TEXT NOT NULL,"
                " is_detected INTEGER NOT NULL DEFAULT 0, obj_count INTEGER NOT NULL DEFAULT 0,"
                " timestamp REAL NOT NULL, label TEXT, kind TEXT)")
    con.execute("INSERT INTO events (camera_id, is_detected, timestamp) VALUES ('c', 1, ?)", (time.time(),))
    con.commit(); con.close()
    es = EventStore(str(db))
    snap = 1_780_000_000.123456
    es.log("c", True, 1, timestamp=time.time() + 1, kind="rule", snapshot_ts=snap)
    rows = es.query(only_detected=True)
    assert rows[0]["snapshot_ts"] == snap          # exact: names the snapshot file
    assert rows[1]["snapshot_ts"] is None          # older row
    es.close()
