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
