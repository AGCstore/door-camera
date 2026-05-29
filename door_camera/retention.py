"""Disk + database retention.

A camera running 24/7 will otherwise grow ``events.db`` and the ``snapshots/``
folder without bound. This prunes both on a schedule:

- events older than ``event_days`` are deleted from the store;
- snapshot files older than ``snapshot_days`` are removed from disk.

Snapshots are matched by file mtime so orphaned files (e.g. from a crash before
the DB row was written) are also reclaimed.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

logger = logging.getLogger("door_camera.retention")


def sweep(store, snapshot_dir: Path, event_days: float, snapshot_days: float) -> tuple[int, int]:
    """Run one prune pass. Returns (events_deleted, snapshots_deleted)."""
    events_deleted = 0
    if event_days and event_days > 0:
        events_deleted = store.prune(older_than_days=event_days)

    snaps_deleted = 0
    if snapshot_days and snapshot_days > 0 and Path(snapshot_dir).exists():
        cutoff = time.time() - snapshot_days * 86400
        for f in Path(snapshot_dir).glob("*.jpg"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    snaps_deleted += 1
            except OSError:
                continue

    if events_deleted or snaps_deleted:
        logger.info("retention: pruned %d event(s), %d snapshot(s)", events_deleted, snaps_deleted)
    return events_deleted, snaps_deleted


def run_in_thread(
    store,
    snapshot_dir: Path,
    event_days: float,
    snapshot_days: float,
    interval_seconds: float = 3600.0,
    stop_flag: dict | None = None,
) -> threading.Thread:
    """Sweep once at startup, then every ``interval_seconds``."""

    def _run() -> None:
        while True:
            try:
                sweep(store, snapshot_dir, event_days, snapshot_days)
            except Exception:  # noqa: BLE001 - retention must never crash the app
                logger.exception("retention sweep failed")
            # Sleep in small increments so shutdown is responsive.
            slept = 0.0
            while slept < interval_seconds:
                if stop_flag and stop_flag.get("flag"):
                    return
                time.sleep(min(1.0, interval_seconds - slept))
                slept += 1.0

    t = threading.Thread(target=_run, name="retention", daemon=True)
    t.start()
    return t
