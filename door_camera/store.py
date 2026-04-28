"""SQLite-backed event store. Holds sightings, doorbell rings, and unlocks.

Single file, no migrations framework — schema is created on first open.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            REAL    NOT NULL,             -- unix epoch seconds
    kind          TEXT    NOT NULL,             -- 'sighting' | 'ring' | 'motion' | 'unlock'
    name          TEXT,                         -- recognized identity (nullable)
    snapshot_path TEXT,                         -- relative path under snapshots/
    detail        TEXT                          -- free-form JSON / text
);
CREATE INDEX IF NOT EXISTS events_ts_idx ON events(ts DESC);
CREATE INDEX IF NOT EXISTS events_kind_idx ON events(kind);
"""


@dataclass
class Event:
    id: int
    ts: float
    kind: str
    name: str | None
    snapshot_path: str | None
    detail: str | None


class EventStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.executescript(SCHEMA)

    def add(
        self,
        kind: str,
        name: str | None = None,
        snapshot_path: str | None = None,
        detail: str | None = None,
    ) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO events(ts, kind, name, snapshot_path, detail) VALUES (?, ?, ?, ?, ?)",
                (time.time(), kind, name, snapshot_path, detail),
            )
            return int(cur.lastrowid)

    def recent(self, limit: int = 50, kind: str | None = None) -> list[Event]:
        sql = "SELECT * FROM events"
        params: tuple = ()
        if kind:
            sql += " WHERE kind = ?"
            params = (kind,)
        sql += " ORDER BY ts DESC LIMIT ?"
        params = params + (limit,)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [Event(**dict(r)) for r in rows]

    def stats_24h(self) -> dict[str, int]:
        cutoff = time.time() - 24 * 3600
        with self._lock:
            rows = self._conn.execute(
                "SELECT kind, COUNT(*) AS c FROM events WHERE ts >= ? GROUP BY kind",
                (cutoff,),
            ).fetchall()
        return {r["kind"]: int(r["c"]) for r in rows}
