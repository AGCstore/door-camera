"""SQLite-backed event store. Holds sightings, doorbell rings, and unlocks.

Single file, no migrations framework — schema is created on first open.
WAL mode + a busy timeout keep concurrent readers (dashboard) and writers
(recognition + event threads) from stepping on each other.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("door_camera.store")

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            REAL    NOT NULL,             -- unix epoch seconds
    kind          TEXT    NOT NULL,             -- 'sighting'|'ring'|'motion'|'unlock'|'unlock_denied'
    name          TEXT,                         -- recognized identity (nullable)
    snapshot_path TEXT,                         -- relative path under snapshots/
    detail        TEXT,                         -- free-form JSON / text
    camera        TEXT                          -- camera name (nullable for legacy rows)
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
    camera: str | None = None


class EventStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(SCHEMA)
        self._ensure_column("camera", "TEXT")

    def _ensure_column(self, name: str, decl: str) -> None:
        """Add a column if an older database predates it (lightweight migration)."""
        with self._lock:
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(events)")}
            if name not in cols:
                with self._conn:
                    self._conn.execute(f"ALTER TABLE events ADD COLUMN {name} {decl}")

    def add(
        self,
        kind: str,
        name: str | None = None,
        snapshot_path: str | None = None,
        detail: str | None = None,
        camera: str | None = None,
    ) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO events(ts, kind, name, snapshot_path, detail, camera) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (time.time(), kind, name, snapshot_path, detail, camera),
            )
            return int(cur.lastrowid)

    def recent(self, limit: int = 50, kind: str | None = None) -> list[Event]:
        limit = max(1, min(int(limit), 500))  # clamp to avoid unbounded queries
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

    def snapshot_paths_before(self, cutoff_ts: float) -> list[str]:
        """Snapshot paths for events older than cutoff (for file cleanup)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT snapshot_path FROM events WHERE ts < ? AND snapshot_path IS NOT NULL",
                (cutoff_ts,),
            ).fetchall()
        return [r["snapshot_path"] for r in rows]

    def prune(self, older_than_days: float) -> int:
        """Delete events older than the cutoff. Returns rows removed."""
        cutoff = time.time() - older_than_days * 86400
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM events WHERE ts < ?", (cutoff,))
            return cur.rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()
