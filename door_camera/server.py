"""Flask dashboard server.

Routes:
    GET /                   dashboard HTML (auto-refreshing, kiosk-friendly)
    GET /api/events         JSON feed of recent events
    GET /api/stats          24h counters
    GET /api/identities     list of enrolled names
    GET /stream.mjpg        live MJPEG of the latest annotated frame
    GET /snapshots/<file>   serves saved snapshot images
    POST /api/unlock        manual door unlock (DoorBird relay 1) — auth-gated
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from flask import Flask, Response, jsonify, render_template, request, send_from_directory

logger = logging.getLogger("door_camera.server")


class FrameBus:
    """Thread-safe holder for the most recent annotated frame."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._ts: float = 0.0

    def publish(self, frame_bgr: np.ndarray) -> None:
        with self._lock:
            self._frame = frame_bgr
            self._ts = time.time()

    def latest_jpeg(self) -> bytes | None:
        with self._lock:
            frame = None if self._frame is None else self._frame.copy()
        if frame is None:
            return None
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return buf.tobytes() if ok else None


def create_app(
    store,
    snapshot_dir: Path,
    known_faces_dir: Path,
    frame_bus: FrameBus,
    on_unlock: Callable[[], None] | None = None,
    unlock_token: str | None = None,
) -> Flask:
    app = Flask(__name__, template_folder=str(Path(__file__).parent / "templates"))
    snapshot_dir = Path(snapshot_dir)
    known_faces_dir = Path(known_faces_dir)

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/events")
    def api_events():
        limit = int(request.args.get("limit", 50))
        kind = request.args.get("kind") or None
        events = store.recent(limit=limit, kind=kind)
        return jsonify([asdict(e) for e in events])

    @app.get("/api/stats")
    def api_stats():
        return jsonify(store.stats_24h())

    @app.get("/api/identities")
    def api_identities():
        if not known_faces_dir.exists():
            return jsonify([])
        names = sorted(p.name for p in known_faces_dir.iterdir() if p.is_dir())
        return jsonify(names)

    @app.get("/snapshots/<path:filename>")
    def snapshot(filename: str):
        return send_from_directory(snapshot_dir, filename)

    @app.get("/stream.mjpg")
    def stream():
        boundary = "frame"

        def gen():
            while True:
                jpg = frame_bus.latest_jpeg()
                if jpg is not None:
                    yield (
                        b"--" + boundary.encode() + b"\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        b"Content-Length: " + str(len(jpg)).encode() + b"\r\n\r\n"
                        + jpg + b"\r\n"
                    )
                time.sleep(0.1)  # ~10 fps to the dashboard is plenty

        return Response(gen(), mimetype=f"multipart/x-mixed-replace; boundary={boundary}")

    @app.post("/api/unlock")
    def api_unlock():
        # Token is a tiny safety net; the real protection is keeping this
        # service on a trusted LAN. Do NOT expose to the public internet.
        if unlock_token:
            supplied = request.headers.get("X-Unlock-Token") or request.json.get("token") if request.is_json else None
            if supplied != unlock_token:
                return jsonify({"error": "unauthorized"}), 401
        if on_unlock is None:
            return jsonify({"error": "unlock not configured"}), 501
        try:
            on_unlock()
        except Exception as exc:  # noqa: BLE001
            logger.exception("unlock failed")
            return jsonify({"error": str(exc)}), 500
        store.add(kind="unlock", detail="manual via dashboard")
        return jsonify({"ok": True})

    return app


def serve_in_thread(app: Flask, host: str, port: int) -> threading.Thread:
    def _run() -> None:
        # Werkzeug's dev server is fine for LAN home use; switch to gunicorn
        # if you need it hardened. threaded=True so the MJPEG stream doesn't
        # block other requests.
        app.run(host=host, port=port, threaded=True, use_reloader=False)

    t = threading.Thread(target=_run, name="dashboard-server", daemon=True)
    t.start()
    return t
