"""SQLite-backed event store for the alarm audit trail.

One row is written per *state change* of a camera (alarm or fault on / off),
with a label describing what triggered it.  Columns are class-neutral:
``is_detected`` = the alarm/fault became active (1) or cleared (0),
``obj_count`` = number of objects involved, ``kind`` = detection / rule / fault,
``snapshot_ts`` = capture time of the frame the alarm was decided on (names
its snapshot file).  Rows older than the retention period are deleted at
start-up and once a day.
"""

import logging
import os
import sqlite3
import threading
import time

logger = logging.getLogger(__name__)

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id   TEXT    NOT NULL,
    is_detected INTEGER NOT NULL DEFAULT 0,
    obj_count   INTEGER NOT NULL DEFAULT 0,
    timestamp   REAL    NOT NULL,
    label       TEXT,
    kind        TEXT,
    snapshot_ts REAL
);
"""

RETENTION_DAYS = 90
_CREATE_INDEX = """
CREATE INDEX IF NOT EXISTS idx_events_camera_ts
    ON events (camera_id, timestamp);
"""


class EventStore:
    """Thread-safe SQLite event logger."""

    def __init__(self, db_path: str, retention_days: int = RETENTION_DAYS):
        self._db_path = db_path
        self._retention_days = retention_days
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._last_prune = time.monotonic()
        try:
            self._init_db()
        except sqlite3.DatabaseError as e:
            if isinstance(e, sqlite3.OperationalError):
                raise  # locked / disk full / no permission: the file may be fine
            # Damaged file (e.g. power loss).  The event history must not keep
            # cameras and PLCs from starting: set it aside and begin a new one.
            logger.error("Event database %s is damaged (%s); starting a new one", self._db_path, e)
            self._set_aside()
            self._init_db()

    def _set_aside(self) -> None:
        self.close()
        tag = time.strftime("corrupt-%Y%m%d-%H%M%S")
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(self._db_path + suffix):
                os.replace(self._db_path + suffix, f"{self._db_path}.{tag}{suffix}")

    def _init_db(self) -> None:
        os.makedirs(os.path.dirname(self._db_path) or ".", exist_ok=True)
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute(_CREATE_TABLE)
        self._conn.execute(_CREATE_INDEX)
        # Migrate older databases
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(events)")}
        # Early versions only detected people; use class-neutral names
        for old, new in (("person_detected", "is_detected"), ("person_count", "obj_count")):
            if old in cols and new not in cols:
                self._conn.execute(f"ALTER TABLE events RENAME COLUMN {old} TO {new}")
                logger.info("Event store: renamed column %s -> %s", old, new)
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(events)")}
        # Columns introduced later
        for col, typ in (("label", "TEXT"), ("kind", "TEXT"), ("snapshot_ts", "REAL")):
            if col not in cols:
                self._conn.execute(f"ALTER TABLE events ADD COLUMN {col} {typ}")
        self._conn.commit()
        self.prune()
        logger.info("Event store ready: %s", self._db_path)

    def prune(self) -> int:
        """Delete rows older than the retention period. Returns rows removed."""
        if not self._retention_days:
            return 0
        cutoff = time.time() - self._retention_days * 86400
        with self._lock:
            self._last_prune = time.monotonic()
            cur = self._conn.execute("DELETE FROM events WHERE timestamp < ?", (cutoff,))
            self._conn.commit()
        if cur.rowcount:
            logger.info("Pruned %d events older than %d days", cur.rowcount, self._retention_days)
        return cur.rowcount

    def log(self, camera_id: str, is_detected: bool, obj_count: int,
            timestamp: float | None = None, label: str | None = None,
            kind: str | None = None, snapshot_ts: float | None = None) -> None:
        ts = timestamp or time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO events "
                "(camera_id, is_detected, obj_count, timestamp, label, kind, snapshot_ts) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (camera_id, int(is_detected), obj_count, ts, label, kind, snapshot_ts),
            )
            self._conn.commit()
        if time.monotonic() - self._last_prune > 86400:
            self.prune()  # the app may run for months without a restart

    def query(
        self,
        camera_id: str | None = None,
        from_ts: float | None = None,
        to_ts: float | None = None,
        limit: int = 100,
        offset: int = 0,
        only_detected: bool = False,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list = []

        if camera_id:
            clauses.append("camera_id = ?")
            params.append(camera_id)
        if from_ts is not None:
            clauses.append("timestamp >= ?")
            params.append(from_ts)
        if to_ts is not None:
            clauses.append("timestamp <= ?")
            params.append(to_ts)

        if only_detected:
            clauses.append("is_detected = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT id, camera_id, is_detected, obj_count, timestamp, label, kind, snapshot_ts "
            f"FROM events {where} ORDER BY timestamp DESC LIMIT ? OFFSET ?"
        )
        with self._lock:
            rows = self._conn.execute(sql, params + [limit, offset]).fetchall()

        return [
            {
                "id": r[0],
                "camera_id": r[1],
                "is_detected": bool(r[2]),
                "obj_count": r[3],
                "timestamp": r[4],
                "label": r[5],
                "kind": r[6],
                "snapshot_ts": r[7],
            }
            for r in rows
        ]

    def count(
        self,
        camera_id: str | None = None,
        from_ts: float | None = None,
        to_ts: float | None = None,
    ) -> int:
        clauses: list[str] = []
        params: list = []

        if camera_id:
            clauses.append("camera_id = ?")
            params.append(camera_id)
        if from_ts is not None:
            clauses.append("timestamp >= ?")
            params.append(from_ts)
        if to_ts is not None:
            clauses.append("timestamp <= ?")
            params.append(to_ts)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT COUNT(*) FROM events {where}"

        with self._lock:
            cursor = self._conn.execute(sql, params)
            return cursor.fetchone()[0]

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None
