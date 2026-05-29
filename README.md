# door-camera

Facial-recognition front-end for a **DoorBird** IP doorbell, with auto-discovery
enrollment from your photo library and a LAN dashboard you can throw onto every
wired screen in the house.

## What it does

```
┌──────────────────────┐                         ┌──────────────────────┐
│  DoorBird            │  RTSP video             │  run.py              │
│  (PoE / wired LAN)   │ ──────────────────────▶ │   capture            │
│                      │                         │   detect & encode    │
│                      │  monitor.cgi events     │   match (128-d ENN)  │
│                      │ ──────────────────────▶ │   log + snapshot     │
│                      │                         │                      │
│                      │  open-door.cgi          │                      │
│                      │ ◀────────────────────── │                      │
└──────────────────────┘                         └──────────┬───────────┘
                                                            │
                                  Flask dashboard on :8080  │
                                                            ▼
                              ┌──────────┐ ┌──────────┐ ┌──────────┐
                              │  TV / kiosk wall-screens (any browser) │
                              └──────────┘ └──────────┘ └──────────┘
```

- **Events-driven** by default: idle until DoorBird reports a ring or motion,
  then process an 8-second window of frames. Cheap on CPU, so a Raspberry Pi
  works fine.
- **Continuous mode** also available (for a generic webcam without DoorBird).
- **Multi-camera**: run several cameras at once (e.g. a front DoorBird in
  events mode plus a back/loading-dock camera in continuous mode).
- **Dashboard**: live MJPEG per camera, recent events with snapshots, 24h
  counters, one-click unlock, `/healthz` probe. Works on any browser on the
  LAN, including kiosk mode.
- **Alerts**: real-time staff notifications (Slack-style webhook and/or email)
  on rings, unknown faces, and unlocks.
- **Auto-enrollment**: point at `~/Pictures` and let the system cluster faces
  for you instead of picking photos one-by-one.
- **Self-maintaining**: encodings rebuild automatically when photos change;
  old events/snapshots are pruned on a retention schedule; logs rotate.

## How recognition works

1. **Detect** (HOG, optional CNN) finds face bounding boxes in each frame.
2. **Landmarks** locates 68 facial keypoints; the face is rotated/cropped to a canonical pose.
3. **Encode** runs a ResNet-derived CNN that maps the aligned face to a 128-dimensional vector.
4. **Match** by Euclidean distance to the enrolled embeddings; the closest one wins if it's
   under `tolerance` (default 0.6). Otherwise the face is logged as `unknown`.

The 128-d vectors live in `encodings.pkl`. The original photos live in
`known_faces/<name>/`. No images leave your network.

## Install

`face_recognition` requires `dlib`, which needs CMake + a C++ toolchain.

macOS:
```bash
brew install cmake
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Debian / Ubuntu / Raspberry Pi OS:
```bash
sudo apt-get install -y build-essential cmake libopenblas-dev liblapack-dev libx11-dev
pip install -r requirements.txt
```

## Configure

```bash
cp config.example.json config.json
$EDITOR config.json
```

Cameras are a list — each entry has a `name`, a `mode`, and either a
`doorbird` block or a plain `source` (webcam index or RTSP URL):

```json
"cameras": [
  {"name": "front", "mode": "events",
   "doorbird": {"host": "192.168.1.50", "user": "ggg0001", "password": "..."}},
  {"name": "loading-dock", "mode": "continuous",
   "source": "rtsp://192.168.1.60:554/stream1"}
]
```

If a camera's RTSP stream needs credentials, embed them in the URL
(`rtsp://USER:PASS@host/stream`) in your private `config.json` — keep them out
of any committed example.

Key fields:

| field | meaning |
| --- | --- |
| `cameras[].mode` | `"events"` (DoorBird ring/motion triggers recognition) or `"continuous"` |
| `cameras[].doorbird` | LAN IP + BHA-API credentials (required for `events` mode) |
| `cameras[].source` | webcam index or RTSP/HTTP URL (for `continuous` mode) |
| `recognition.tolerance` | 0.6 default; lower is stricter |
| `recognition.event_window_seconds` | how long to recognize after a ring (default 8s) |
| `server.port` | dashboard port (default 8080) |
| `server.unlock_token` | shared secret required to call `/api/unlock` |
| `server.require_token_for_unlock` | default `true`; refuses to start a door-opener without a token |
| `server.rate_limit_per_minute` | max unlock attempts per client IP (default 6) |
| `alerts.webhook_url` | Slack-style incoming webhook for notifications |
| `alerts.email` | SMTP settings for email alerts |
| `retention.event_days` / `snapshot_days` | how long to keep events / snapshots (default 30) |

A **legacy** single-camera config (top-level `mode` / `doorbird` / `camera`)
is still accepted and normalized into a one-entry `cameras` list.

### Secrets via environment

To keep credentials out of `config.json`, set them in the environment instead;
env always wins:

| variable | overrides |
| --- | --- |
| `DOORBIRD_PASSWORD` | DoorBird password (all DoorBird cameras) |
| `DOORBIRD_HOST` | first DoorBird host |
| `DOOR_CAMERA_UNLOCK_TOKEN` | `server.unlock_token` |
| `DOOR_CAMERA_ALERT_WEBHOOK` | `alerts.webhook_url` |

## Enroll faces

Three ways. Pick whichever fits the data you have:

**1. Auto-discover from a photo library** (easiest — no manual selection):
```bash
python enroll.py --discover ~/Pictures
```
Walks the directory, encodes every face it finds, and groups similar-looking
faces into `known_faces/cluster_000/`, `known_faces/cluster_001/`, etc.
Rename each folder to the person's name, then:
```bash
python enroll.py --rebuild
```

**2. Auto-search from one reference photo:**
```bash
python enroll.py --search photos/me.jpg --in ~/Pictures --name agc
```
Finds every photo in `~/Pictures` containing the person from `me.jpg` and
enrolls them all under `agc`.

**3. Manual:**
```bash
python enroll.py --name alice photos/alice1.jpg photos/alice2.jpg
```

Multiple photos per person (varied lighting, angles, expressions) materially
improves real-world accuracy.

## Run

```bash
python run.py
```

That starts:
- video capture from DoorBird (or `camera.source`),
- face recognition,
- the SQLite event store at `events.db`,
- the dashboard at `http://<this-host>:8080`.

Useful flags:
```bash
python run.py --no-server         # headless: no dashboard
python run.py --no-display        # no local OpenCV preview window
python run.py --rebuild           # force-rebuild encodings.pkl on startup
python run.py --config other.json # use a different config file
```

(The mode is per-camera in `config.json`, so there's no longer a global
`--mode` flag.)

## Testing

The pure-Python pieces (config, store, faces cache logic, alerts, server
auth/rate-limiting, retention) have a pytest suite that runs without the heavy
`dlib`/OpenCV stack:

```bash
pip install -r requirements-dev.txt
pytest
```

## Multi-screen kiosk setup

Each wired display just needs a browser pointed at the dashboard URL. On
Raspberry Pi / Linux:

```bash
chromium-browser --kiosk --noerrdialogs --disable-infobars \
  --check-for-update-interval=31536000 \
  http://door-camera.local:8080
```

The page is a single self-refreshing view; no per-screen state.

## Alerts

Set `alerts.webhook_url` to a Slack-compatible incoming webhook and/or fill in
`alerts.email` to notify staff in real time. Alerts fire on doorbell rings,
unknown faces, unlocks, and **denied** unlock attempts (always sent). A
per-event throttle (`alerts.throttle_seconds`, default 60s) keeps a lingering
visitor from spamming the channel. Delivery is on a background thread, so a
slow endpoint never stalls recognition.

## Retention

A 24/7 camera fills disk over time. The retention sweeper (hourly) deletes
events older than `retention.event_days` from the database and removes snapshot
files older than `retention.snapshot_days`. Set either to `0` to disable.

## Outputs

| path | what |
| --- | --- |
| `events.db` | SQLite store (WAL mode) of sightings, rings, motion, unlocks, and denied unlocks |
| `snapshots/YYYYMMDD-HHMMSS_<cam>_<name>.jpg` | per-event saved frame |
| `door_camera.log` | rotating structured log (5×5 MB) |
| `encodings.pkl` | cached face embeddings + source signature |

## Layout

```
door_camera/
    config.py           # load + validate config, env-var secrets, legacy normalize
    camera.py           # cv2.VideoCapture wrapper w/ auto-reconnect + cred redaction
    doorbird.py         # DoorBird BHA-API client (snapshot, monitor, open-door)
    discover.py         # photo-library face discovery + greedy clustering
    faces.py            # FaceDatabase: load/build/match + auto-rebuild on change
    recognizer.py       # per-frame detect + identify pipeline (fail-safe)
    events.py           # cooldown, snapshot-to-disk, persist to SQLite, alert hook
    store.py            # SQLite event store (WAL, retention prune)
    worker.py           # per-camera capture + recognition thread
    alerts.py           # background webhook/email notifier
    retention.py        # periodic event + snapshot pruning
    server.py           # Flask app: dashboard + JSON API + MJPEG + hardened unlock
    templates/index.html
tests/                  # pytest suite (no dlib/OpenCV required)
enroll.py               # manual / --discover / --search / --rebuild
run.py                  # main entrypoint (multi-camera orchestrator)
config.example.json     # copy to config.json
known_faces/            # one subfolder per person
```

## Security notes

This guards the door of a coin/bullion dealer, so the unlock path is treated
as the sensitive surface:

- **Unlock is auth-gated and audited.** `/api/unlock` requires `unlock_token`
  (constant-time comparison), is rate-limited per client IP, and every
  attempt — granted, denied, or rate-limited — is logged with the source IP
  and written to the event store. Denied attempts also fire an alert.
- **Fail-closed by default.** If a camera can open the door, the service
  refuses to start without an `unlock_token`. Set
  `server.require_token_for_unlock=false` only if you deliberately want it open.
- **Secrets stay out of the repo.** DoorBird/unlock/webhook credentials can be
  supplied via environment variables; `config.json` is `.gitignore`d.
- **Served by waitress** (a production WSGI server) rather than the Werkzeug
  dev server.
- **Still LAN-only.** There is no user-account system or built-in TLS. Keep it
  on a trusted/camera VLAN and put a reverse proxy (Caddy/nginx) with
  basic-auth + HTTPS in front if you need more. Do **not** port-forward it.
