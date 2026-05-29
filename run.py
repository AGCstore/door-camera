"""Door camera entrypoint.

Pulls together: per-camera capture + recognition workers, event storage,
alerting, retention, and the dashboard server. Each camera in config.json runs
its own worker, either:

    mode "events"      Idle most of the time; recognize a few seconds of frames
                       every time a DoorBird ring/motion fires. Cheap on CPU.

    mode "continuous"  Process every Nth frame around the clock. Use this for a
                       generic webcam or PoE camera without DoorBird events.

A legacy single-camera config (top-level doorbird/camera/mode) still works; it
is normalized into a one-entry camera list at load time.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from door_camera import retention
from door_camera.alerts import AlertConfig, Notifier
from door_camera.config import ConfigError, load_config
from door_camera.doorbird import DoorBird, DoorBirdConfig
from door_camera.events import EventLogger
from door_camera.faces import FaceDatabase
from door_camera.recognizer import Recognizer
from door_camera.server import FrameBus, create_app, serve_in_thread
from door_camera.store import EventStore
from door_camera.worker import CameraWorker


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="DoorBird-aware facial recognition door camera.")
    p.add_argument("--config", type=Path, default=Path("config.json"))
    p.add_argument("--rebuild", action="store_true",
                   help="Rebuild the face encodings cache before starting.")
    p.add_argument("--no-server", action="store_true", help="Don't run the dashboard.")
    p.add_argument("--no-display", action="store_true", help="Don't open a local OpenCV window.")
    return p.parse_args()


def configure_logging(log_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    handlers = [
        RotatingFileHandler(log_file, maxBytes=5_000_000, backupCount=5),
        logging.StreamHandler(sys.stdout),
    ]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=handlers,
    )


def _build_doorbird(db_cfg: dict) -> DoorBird:
    return DoorBird(DoorBirdConfig(
        host=db_cfg["host"],
        user=db_cfg["user"],
        password=db_cfg["password"],
        scheme=db_cfg.get("scheme", "http"),
    ))


def main() -> int:
    args = parse_args()
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    paths = cfg["paths"]
    snapshot_dir = Path(paths.get("snapshots", "snapshots"))
    known_faces_dir = Path(paths.get("known_faces", "known_faces"))
    db_path = Path(paths.get("database", "events.db"))
    log_path = Path(paths.get("log", "door_camera.log"))

    configure_logging(log_path)
    log = logging.getLogger("door_camera")

    # --- face database ---------------------------------------------------
    facedb = FaceDatabase(known_faces_dir)
    if args.rebuild:
        facedb.build()
    else:
        facedb.load_or_build()
    log.info("loaded %d known face encoding(s)", len(facedb.faces))

    rec_cfg = cfg["recognition"]
    recognizer = Recognizer(
        facedb,
        downscale=rec_cfg.get("downscale", 0.25),
        tolerance=rec_cfg.get("tolerance", 0.6),
    )
    store = EventStore(db_path)

    # --- alerting --------------------------------------------------------
    notifier = Notifier(AlertConfig.from_dict(cfg["alerts"]))
    if notifier.cfg.enabled:
        log.info("alerts enabled (webhook=%s email=%s)",
                 bool(notifier.cfg.webhook_url), bool(notifier.cfg.email.get("to")))

    events = EventLogger(
        snapshot_dir,
        store,
        cooldown_seconds=rec_cfg.get("cooldown_seconds", 30),
        snapshot_known=rec_cfg.get("snapshot_known", False),
        notifier=notifier,
    )

    # --- build a worker per configured camera ----------------------------
    every = rec_cfg.get("every", 2)
    window_s = float(rec_cfg.get("event_window_seconds", 8))
    workers: list[CameraWorker] = []
    frame_buses: dict[str, FrameBus] = {}
    unlock_doorbird: DoorBird | None = None

    for cam in cfg["cameras"]:
        name = cam["name"]
        mode = cam.get("mode", "continuous")
        doorbird = _build_doorbird(cam["doorbird"]) if cam.get("doorbird") else None
        if doorbird and unlock_doorbird is None:
            unlock_doorbird = doorbird  # dashboard unlock targets the first DoorBird
        bus = FrameBus()
        frame_buses[name] = bus
        worker = CameraWorker(
            name=name,
            mode=mode,
            recognizer=recognizer,
            events=events,
            frame_bus=bus,
            every=every,
            event_window_seconds=window_s,
            source=cam.get("source"),
            doorbird=doorbird,
            notifier=notifier,
            store=store,
        )
        workers.append(worker)
        log.info("camera %r: mode=%s source=%s", name, mode,
                 "doorbird" if doorbird else cam.get("source"))

    # --- dashboard server ------------------------------------------------
    if not args.no_server:
        srv_cfg = cfg["server"]
        app = create_app(
            store=store,
            snapshot_dir=snapshot_dir,
            known_faces_dir=known_faces_dir,
            frame_buses=frame_buses,
            on_unlock=unlock_doorbird.open_door if unlock_doorbird else None,
            unlock_token=srv_cfg.get("unlock_token") or None,
            notifier=notifier,
            rate_limit_per_minute=int(srv_cfg.get("rate_limit_per_minute", 6)),
        )
        host = srv_cfg.get("host", "0.0.0.0")
        port = int(srv_cfg.get("port", 8080))
        serve_in_thread(app, host=host, port=port)
        log.info("dashboard on http://%s:%s", host, port)

    # --- retention sweeper ----------------------------------------------
    stop = {"flag": False}
    ret_cfg = cfg["retention"]
    retention.run_in_thread(
        store, snapshot_dir,
        event_days=float(ret_cfg.get("event_days", 30)),
        snapshot_days=float(ret_cfg.get("snapshot_days", 30)),
        stop_flag=stop,
    )

    # --- start workers ---------------------------------------------------
    signal.signal(signal.SIGINT, lambda *_: stop.update(flag=True))
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))
    for w in workers:
        w.start()
    log.info("started %d camera worker(s)", len(workers))

    # Optional local preview of the first camera (kept on the main thread —
    # OpenCV's GUI isn't thread-safe). The dashboard is the primary UI.
    show = not args.no_display
    default_bus = next(iter(frame_buses.values()), None)
    try:
        while not stop["flag"]:
            if show and default_bus is not None:
                import cv2

                jpg = default_bus.latest_jpeg()
                if jpg is not None:
                    import numpy as np

                    frame = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
                    cv2.imshow("door-camera", frame)
                    if cv2.waitKey(1) & 0xFF == ord("q"):
                        break
                else:
                    time.sleep(0.1)
            else:
                time.sleep(0.5)
    finally:
        stop["flag"] = True
        for w in workers:
            w.stop()
        if show:
            try:
                import cv2

                cv2.destroyAllWindows()
            except Exception:  # noqa: BLE001
                pass
        store.close()
        log.info("shutting down")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
