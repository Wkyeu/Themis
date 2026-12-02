"""SQLite log of every state change. Source for testing and the usage chart."""
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS state_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    seat_id   TEXT NOT NULL,
    old_state TEXT NOT NULL,
    new_state TEXT NOT NULL,
    ts        REAL NOT NULL,
    reason    TEXT NOT NULL,
    source    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_log_seat_ts ON state_log(seat_id, ts);
"""

COLUMNS = ("id", "seat_id", "old_state", "new_state", "ts", "reason", "source")


class StateLog:
    def __init__(self, path: str):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.executescript(SCHEMA)

    def add(self, seat_id, old, new, ts, reason, source):
        with self._lock:
            self._conn.execute(
                "INSERT INTO state_log (seat_id, old_state, new_state, ts, reason, source) VALUES (?,?,?,?,?,?)",
                (seat_id, old, new, ts, reason, source),
            )
            self._conn.commit()

    def recent(self, limit=200, seat_id=None):
        q = "SELECT * FROM state_log"
        args = []
        if seat_id:
            q += " WHERE seat_id = ?"
            args.append(seat_id)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self._conn.execute(q, args).fetchall()
        return [dict(zip(COLUMNS, r)) for r in rows]

    def all(self):
        with self._lock:
            rows = self._conn.execute("SELECT * FROM state_log ORDER BY id").fetchall()
        return [dict(zip(COLUMNS, r)) for r in rows]
