"""Event handling: log to file, snapshot to disk, persist to SQLite, with cooldown."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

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
        notifier=None,
    ):
        self.snapshot_dir = Path(snapshot_dir)
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        self.store = store
        self.cooldown = cooldown_seconds
        self.snapshot_known = snapshot_known
        self.notifier = notifier
        self._last_seen: dict[str, float] = {}
        self._lock = threading.Lock()  # multiple camera threads share this logger

    def _should_emit(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            last = self._last_seen.get(key, 0.0)
            if now - last < self.cooldown:
                return False
            self._last_seen[key] = now
            return True

    def handle(
        self,
        detections: list[Detection],
        frame_bgr: np.ndarray,
        trigger: str | None = None,
        camera: str | None = None,
    ) -> None:
        import cv2

        for det in detections:
            # Cooldown is per camera + identity so two doors don't suppress each other.
            key = f"{camera or '-'}::{det.name or '__unknown__'}"
            if not self._should_emit(key):
                continue
            label = det.name or "unknown"
            ts = time.strftime("%Y%m%d-%H%M%S")
            snapshot_rel: str | None = None
            if det.name is None or self.snapshot_known:
                prefix = f"{camera}_" if camera else ""
                fname = f"{ts}_{prefix}{label}.jpg"
                cv2.imwrite(str(self.snapshot_dir / fname), frame_bgr)
                snapshot_rel = fname
            logger.info(
                "sighting camera=%s name=%s trigger=%s snapshot=%s",
                camera, label, trigger, snapshot_rel,
            )
            self.store.add(
                kind="sighting",
                name=label,
                snapshot_path=snapshot_rel,
                detail=trigger or "",
                camera=camera,
            )
            if det.name is None and self.notifier is not None:
                where = f" at {camera}" if camera else ""
                self.notifier.notify(
                    "unknown",
                    f"Unknown person seen{where}.",
                    throttle_key=f"unknown:{camera}",
                )
