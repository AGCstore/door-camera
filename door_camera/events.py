"""Event handling: log to file, snapshot to disk, persist to SQLite, with cooldown."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import cv2
import numpy as np

from .recognizer import Detection
from .store import EventStore

logger = logging.getLogger("door_camera")


class EventLogger:
    """Records sightings with a per-identity cooldown so we don't spam every frame."""

    def __init__(
        self,
        snapshot_dir: Path,
        store: EventStore,
        cooldown_seconds: float = 30.0,
        snapshot_known: bool = False,
    ):
        self.snapshot_dir = Path(snapshot_dir)
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        self.store = store
        self.cooldown = cooldown_seconds
        self.snapshot_known = snapshot_known
        self._last_seen: dict[str, float] = {}

    def _should_emit(self, key: str) -> bool:
        now = time.monotonic()
        last = self._last_seen.get(key, 0.0)
        if now - last < self.cooldown:
            return False
        self._last_seen[key] = now
        return True

    def handle(self, detections: list[Detection], frame_bgr: np.ndarray, trigger: str | None = None) -> None:
        for det in detections:
            key = det.name or "__unknown__"
            if not self._should_emit(key):
                continue
            label = det.name or "unknown"
            ts = time.strftime("%Y%m%d-%H%M%S")
            snapshot_rel: str | None = None
            if det.name is None or self.snapshot_known:
                fname = f"{ts}_{label}.jpg"
                cv2.imwrite(str(self.snapshot_dir / fname), frame_bgr)
                snapshot_rel = fname
            logger.info("sighting name=%s trigger=%s snapshot=%s", label, trigger, snapshot_rel)
            self.store.add(
                kind="sighting",
                name=label,
                snapshot_path=snapshot_rel,
                detail=trigger or "",
            )
