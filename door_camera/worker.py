"""Per-camera capture + recognition worker.

Each configured camera runs in its own daemon thread so a coin shop can watch
the front DoorBird (event-driven) and a back/loading-dock camera (continuous)
at the same time. Workers share the read-only Recognizer and the thread-safe
EventStore / EventLogger; each publishes annotated frames to its own FrameBus.
"""

from __future__ import annotations

import logging
import threading
import time

from .camera import Camera
from .display import draw
from .doorbird import DoorBird, DoorBirdConfig, DoorBirdEvent
from .events import EventLogger
from .recognizer import Recognizer
from .server import FrameBus

logger = logging.getLogger("door_camera.worker")


class CameraWorker:
    def __init__(
        self,
        *,
        name: str,
        mode: str,
        recognizer: Recognizer,
        events: EventLogger,
        frame_bus: FrameBus,
        every: int = 2,
        event_window_seconds: float = 8.0,
        source=None,
        doorbird: DoorBird | None = None,
        notifier=None,
        store=None,
    ):
        self.name = name
        self.mode = mode
        self.recognizer = recognizer
        self.events = events
        self.frame_bus = frame_bus
        self.every = max(1, every)
        self.window_s = event_window_seconds
        self.doorbird = doorbird
        self.notifier = notifier
        self.store = store
        self.source = doorbird.cfg.rtsp_url if doorbird else source
        self._stop = threading.Event()
        self._pending = threading.Event()
        self._trigger = "ring"

    def stop(self) -> None:
        self._stop.set()
        self._pending.set()  # wake an idle events-mode worker so it can exit

    # --- per-frame work --------------------------------------------------

    def _process_window(self, cam: Camera, duration_s: float, trigger: str) -> None:
        end = time.monotonic() + duration_s
        last_dets = []
        for i, frame in enumerate(cam.frames()):
            if self._stop.is_set() or time.monotonic() > end:
                return
            if i % self.every == 0:
                last_dets = self.recognizer.detect(frame)
                if last_dets:
                    self.events.handle(last_dets, frame, trigger=trigger, camera=self.name)
            self.frame_bus.publish(draw(frame, last_dets))

    # --- run loops -------------------------------------------------------

    def _run_continuous(self) -> None:
        while not self._stop.is_set():
            try:
                with Camera(self.source) as cam:
                    last_dets = []
                    for i, frame in enumerate(cam.frames()):
                        if self._stop.is_set():
                            return
                        if i % self.every == 0:
                            last_dets = self.recognizer.detect(frame)
                            if last_dets:
                                self.events.handle(last_dets, frame, trigger="continuous", camera=self.name)
                        self.frame_bus.publish(draw(frame, last_dets))
            except Exception:  # noqa: BLE001 - keep the worker alive across failures
                logger.exception("camera %s loop error; restarting in 5s", self.name)
                self._stop.wait(5.0)

    def _on_doorbird_event(self, ev: DoorBirdEvent) -> None:
        if ev.state != "H":  # rising edge only
            return
        kind = "ring" if ev.kind == "doorbell" else "motion"
        logger.info("camera %s doorbird event %s", self.name, ev.kind)
        if self.store is not None:
            self.store.add(kind=kind, detail=f"{ev.kind}:{ev.state}", camera=self.name)
        if self.notifier is not None:
            label = "Doorbell rang" if kind == "ring" else "Motion detected"
            self.notifier.notify(kind, f"{label} at {self.name}.", throttle_key=f"{kind}:{self.name}")
        self._trigger = ev.kind
        self._pending.set()

    def _run_events(self) -> None:
        assert self.doorbird is not None
        self.doorbird.monitor_in_thread(self._on_doorbird_event)
        logger.info("camera %s: events mode, idle until ring/motion", self.name)
        while not self._stop.is_set():
            if not self._pending.wait(timeout=0.5):
                continue
            self._pending.clear()
            if self._stop.is_set():
                return
            try:
                with Camera(self.source) as cam:
                    self._process_window(cam, self.window_s, self._trigger)
            except Exception:  # noqa: BLE001
                logger.exception("camera %s window error", self.name)

    def run(self) -> None:
        if self.mode == "events":
            self._run_events()
        else:
            self._run_continuous()

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run, name=f"cam-{self.name}", daemon=True)
        t.start()
        return t
