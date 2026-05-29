"""Flask dashboard server.

Routes:
    GET  /                   dashboard HTML (auto-refreshing, kiosk-friendly)
    GET  /healthz            liveness/readiness probe (JSON)
    GET  /api/events         JSON feed of recent events
    GET  /api/stats          24h counters
    GET  /api/identities     list of enrolled names
    GET  /api/cameras        names of active camera streams
    GET  /stream.mjpg[?cam=] live MJPEG of the latest annotated frame
    GET  /snapshots/<file>   serves saved snapshot images
    POST /api/unlock         manual door unlock (DoorBird relay 1) — auth-gated

Security hardening (Atlanta Gold & Coin):
- /api/unlock requires a constant-time token check and is rate-limited per IP.
- Every unlock attempt — allowed or denied — is logged with the source IP and
  persisted to the event store for audit.
- Served by waitress (a production WSGI server) when available.
"""

from __future__ import annotations

import hmac
import logging
import threading
import time
from collections import defaultdict, deque
from dataclasses import asdict
from pathlib import Path
from typing import Callable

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

    @property
    def age(self) -> float | None:
        with self._lock:
            return None if self._ts == 0.0 else time.time() - self._ts

    def latest_jpeg(self) -> bytes | None:
        import cv2

        with self._lock:
            frame = None if self._frame is None else self._frame.copy()
        if frame is None:
            return None
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return buf.tobytes() if ok else None


class _RateLimiter:
    """Tiny fixed-window per-key limiter for the unlock endpoint."""

    def __init__(self, max_per_minute: int):
        self.max = max_per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self.max <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > 60.0:
                q.popleft()
            if len(q) >= self.max:
                return False
            q.append(now)
            return True


def create_app(
    store,
    snapshot_dir: Path,
    known_faces_dir: Path,
    frame_buses: dict[str, FrameBus],
    on_unlock: Callable[[], None] | None = None,
    unlock_token: str | None = None,
    notifier=None,
    rate_limit_per_minute: int = 6,
) -> Flask:
    app = Flask(__name__, template_folder=str(Path(__file__).parent / "templates"))
    snapshot_dir = Path(snapshot_dir)
    known_faces_dir = Path(known_faces_dir)
    limiter = _RateLimiter(rate_limit_per_minute)
    default_cam = next(iter(frame_buses), None)

    def _bus_for(cam: str | None) -> FrameBus | None:
        return frame_buses.get(cam) if cam else (frame_buses.get(default_cam) if default_cam else None)

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/healthz")
    def healthz():
        ages = {name: bus.age for name, bus in frame_buses.items()}
        return jsonify({"ok": True, "cameras": list(frame_buses), "frame_age_s": ages})

    @app.get("/api/events")
    def api_events():
        try:
            limit = int(request.args.get("limit", 50))
        except ValueError:
            limit = 50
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

    @app.get("/api/cameras")
    def api_cameras():
        return jsonify(list(frame_buses))

    @app.get("/snapshots/<path:filename>")
    def snapshot(filename: str):
        return send_from_directory(snapshot_dir, filename)

    @app.get("/stream.mjpg")
    def stream():
        bus = _bus_for(request.args.get("cam"))
        if bus is None:
            return jsonify({"error": "no such camera"}), 404
        boundary = "frame"

        def gen():
            while True:
                jpg = bus.latest_jpeg()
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
        src = request.remote_addr or "?"

        if not limiter.allow(src):
            logger.warning("unlock rate-limited from %s", src)
            store.add(kind="unlock_denied", detail=f"rate-limited ip={src}")
            return jsonify({"error": "rate limited"}), 429

        # Token check. Read from header first, then JSON body. Constant-time
        # comparison so the endpoint can't be probed by timing.
        if unlock_token:
            supplied = request.headers.get("X-Unlock-Token")
            if supplied is None and request.is_json:
                supplied = (request.get_json(silent=True) or {}).get("token")
            if not supplied or not hmac.compare_digest(str(supplied), str(unlock_token)):
                logger.warning("unlock DENIED (bad token) from %s", src)
                store.add(kind="unlock_denied", detail=f"bad token ip={src}")
                if notifier is not None:
                    notifier.notify("unlock_denied", f"Door unlock DENIED (bad token) from {src}.")
                return jsonify({"error": "unauthorized"}), 401

        if on_unlock is None:
            return jsonify({"error": "unlock not configured"}), 501
        try:
            on_unlock()
        except Exception as exc:  # noqa: BLE001
            logger.exception("unlock failed")
            store.add(kind="unlock_denied", detail=f"relay error ip={src}: {exc}")
            return jsonify({"error": str(exc)}), 500

        logger.warning("unlock GRANTED from %s", src)
        store.add(kind="unlock", detail=f"manual via dashboard ip={src}")
        if notifier is not None:
            notifier.notify("unlock", f"Door unlocked from dashboard ({src}).")
        return jsonify({"ok": True})

    return app


def serve_in_thread(app: Flask, host: str, port: int) -> threading.Thread:
    def _run() -> None:
        try:
            from waitress import serve

            # Production WSGI server. Threads handle the long-lived MJPEG
            # streams plus concurrent dashboard/API requests.
            serve(app, host=host, port=port, threads=8, _quiet=True)
        except ImportError:
            logger.warning("waitress not installed; falling back to Werkzeug dev server")
            app.run(host=host, port=port, threaded=True, use_reloader=False)

    t = threading.Thread(target=_run, name="dashboard-server", daemon=True)
    t.start()
    return t
