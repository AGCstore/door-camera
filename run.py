"""Door camera entrypoint.

Pulls together: DoorBird (or generic) capture, face recognition, event
storage, and the dashboard server. Runs in two modes:

    --mode events      (default for DoorBird) Idle most of the time; recognize
                       a few seconds of frames every time the doorbell rings
                       or motion fires. Cheap on CPU.

    --mode continuous  Process every Nth frame around the clock. Use this for
                       a generic webcam without DoorBird events.
"""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import threading
import time
from pathlib import Path

import cv2

from door_camera.camera import Camera
from door_camera.display import draw
from door_camera.doorbird import DoorBird, DoorBirdConfig, DoorBirdEvent
from door_camera.events import EventLogger
from door_camera.faces import FaceDatabase
from door_camera.recognizer import Recognizer
from door_camera.server import FrameBus, create_app, serve_in_thread
from door_camera.store import EventStore


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="DoorBird-aware facial recognition door camera.")
    p.add_argument("--config", type=Path, default=Path("config.json"))
    p.add_argument("--mode", choices=("events", "continuous"), default=None,
                   help="Override the mode in config.json.")
    p.add_argument("--rebuild", action="store_true",
                   help="Rebuild the face encodings cache before starting.")
    p.add_argument("--no-server", action="store_true", help="Don't run the dashboard.")
    p.add_argument("--no-display", action="store_true", help="Don't open a local OpenCV window.")
    return p.parse_args()


def load_config(path: Path) -> dict:
    if not path.exists():
        print(f"error: config file {path} not found. Copy config.example.json to config.json.")
        sys.exit(2)
    return json.loads(path.read_text())


def configure_logging(log_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[logging.FileHandler(log_file), logging.StreamHandler(sys.stdout)],
    )


def process_window(
    cam: Camera,
    recognizer: Recognizer,
    events: EventLogger,
    frame_bus: FrameBus,
    duration_s: float,
    every: int,
    trigger: str,
) -> None:
    """Pull frames from `cam` for `duration_s` seconds, recognizing every Nth."""
    end = time.monotonic() + duration_s
    last_dets = []
    for i, frame in enumerate(cam.frames()):
        if time.monotonic() > end:
            return
        if i % max(1, every) == 0:
            last_dets = recognizer.detect(frame)
            if last_dets:
                events.handle(last_dets, frame, trigger=trigger)
        frame_bus.publish(draw(frame, last_dets))


def main() -> int:
    args = parse_args()
    cfg = load_config(args.config)
    paths = cfg.get("paths", {})
    snapshot_dir = Path(paths.get("snapshots", "snapshots"))
    known_faces_dir = Path(paths.get("known_faces", "known_faces"))
    db_path = Path(paths.get("database", "events.db"))
    log_path = Path(paths.get("log", "door_camera.log"))

    configure_logging(log_path)
    log = logging.getLogger("door_camera")

    db = FaceDatabase(known_faces_dir)
    if args.rebuild:
        db.build()
    else:
        db.load_or_build()
    log.info("loaded %d known face encoding(s)", len(db.faces))

    rec_cfg = cfg.get("recognition", {})
    recognizer = Recognizer(
        db,
        downscale=rec_cfg.get("downscale", 0.25),
        tolerance=rec_cfg.get("tolerance", 0.6),
    )
    store = EventStore(db_path)
    events = EventLogger(
        snapshot_dir,
        store,
        cooldown_seconds=rec_cfg.get("cooldown_seconds", 30),
        snapshot_known=rec_cfg.get("snapshot_known", False),
    )

    # --- DoorBird (optional) ---------------------------------------------
    # If --mode continuous is forced AND the user supplied a generic camera
    # source, prefer that — useful for laptop-webcam smoke tests against a
    # config.json that still has placeholder DoorBird credentials.
    db_cfg = cfg.get("doorbird")
    cam_source = cfg.get("camera", {}).get("source", 0)
    doorbird = None
    source: str | int
    use_doorbird = (
        db_cfg
        and db_cfg.get("host")
        and not db_cfg.get("password", "").startswith("REPLACE_")
        and args.mode != "continuous"
    )
    if use_doorbird:
        doorbird = DoorBird(DoorBirdConfig(
            host=db_cfg["host"],
            user=db_cfg["user"],
            password=db_cfg["password"],
            scheme=db_cfg.get("scheme", "http"),
        ))
        source = doorbird.cfg.rtsp_url
        log.info("using DoorBird at %s", db_cfg["host"])
    else:
        source = cam_source
        log.info("using generic camera source %r", source)

    mode = args.mode or cfg.get("mode", "events" if doorbird else "continuous")
    every = rec_cfg.get("every", 2)

    # --- dashboard server ------------------------------------------------
    frame_bus = FrameBus()
    server_thread = None
    if not args.no_server:
        srv_cfg = cfg.get("server", {})
        on_unlock = doorbird.open_door if doorbird else None
        app = create_app(
            store=store,
            snapshot_dir=snapshot_dir,
            known_faces_dir=known_faces_dir,
            frame_bus=frame_bus,
            on_unlock=on_unlock,
            unlock_token=srv_cfg.get("unlock_token") or None,
        )
        server_thread = serve_in_thread(
            app,
            host=srv_cfg.get("host", "0.0.0.0"),
            port=int(srv_cfg.get("port", 8080)),
        )
        log.info("dashboard on http://%s:%s", srv_cfg.get("host", "0.0.0.0"), srv_cfg.get("port", 8080))

    # --- DoorBird event subscriber (only in events mode) -----------------
    pending_trigger: dict[str, str] = {}
    pending_lock = threading.Lock()

    if doorbird and mode == "events":
        def on_event(ev: DoorBirdEvent) -> None:
            if ev.state != "H":  # only trigger on the rising edge
                return
            log.info("doorbird event %s", ev.kind)
            store.add(kind="ring" if ev.kind == "doorbell" else "motion",
                      detail=f"{ev.kind}:{ev.state}")
            with pending_lock:
                pending_trigger["trigger"] = ev.kind
        doorbird.monitor_in_thread(on_event)

    # --- shutdown handling -----------------------------------------------
    stop = {"flag": False}
    signal.signal(signal.SIGINT, lambda *_: stop.update(flag=True))

    # --- main loop -------------------------------------------------------
    try:
        if mode == "continuous":
            with Camera(source) as cam:
                last_dets = []
                for i, frame in enumerate(cam.frames()):
                    if stop["flag"]:
                        break
                    if i % max(1, every) == 0:
                        last_dets = recognizer.detect(frame)
                        if last_dets:
                            events.handle(last_dets, frame, trigger="continuous")
                    annotated = draw(frame, last_dets)
                    frame_bus.publish(annotated)
                    if not args.no_display:
                        cv2.imshow("door-camera", annotated)
                        if cv2.waitKey(1) & 0xFF == ord("q"):
                            break
        else:  # events mode
            window_s = float(rec_cfg.get("event_window_seconds", 8))
            log.info("events mode: idle until DoorBird ring/motion (window=%.1fs)", window_s)
            while not stop["flag"]:
                with pending_lock:
                    trig = pending_trigger.pop("trigger", None)
                if trig is None:
                    time.sleep(0.2)
                    continue
                log.info("processing %.1fs window for trigger=%s", window_s, trig)
                with Camera(source) as cam:
                    process_window(cam, recognizer, events, frame_bus, window_s, every, trig)
    finally:
        if not args.no_display:
            cv2.destroyAllWindows()

    log.info("shutting down")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
