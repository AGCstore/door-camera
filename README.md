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
- **Dashboard**: live MJPEG, recent events with snapshots, 24h counters,
  one-click unlock. Works on any browser on the LAN, including kiosk mode.
- **Auto-enrollment**: point at `~/Pictures` and let the system cluster faces
  for you instead of picking photos one-by-one.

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
$EDITOR config.json   # set doorbird.host / user / password
```

Key fields:

| field | meaning |
| --- | --- |
| `mode` | `"events"` (DoorBird ring/motion triggers recognition) or `"continuous"` |
| `doorbird.host/user/password` | LAN IP and BHA-API credentials of the DoorBird |
| `recognition.tolerance` | 0.6 default; lower is stricter |
| `recognition.event_window_seconds` | how long to recognize after a ring (default 8s) |
| `server.port` | dashboard port (default 8080) |
| `server.unlock_token` | optional shared secret required to call `/api/unlock` |

If you don't have a DoorBird yet, omit the `doorbird` block and `mode` falls
back to `continuous` against `camera.source` (webcam index or any RTSP URL).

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
python run.py --mode continuous   # bypass DoorBird events for a webcam
python run.py --no-server         # headless: no dashboard
python run.py --no-display        # no local OpenCV preview window
python run.py --rebuild           # rebuild encodings.pkl on startup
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

## Outputs

| path | what |
| --- | --- |
| `events.db` | SQLite store of every sighting, ring, motion, and unlock |
| `snapshots/YYYYMMDD-HHMMSS_<name>.jpg` | per-event saved frame |
| `door_camera.log` | structured log lines |
| `encodings.pkl` | cached face embeddings |

## Layout

```
door_camera/
    camera.py           # cv2.VideoCapture wrapper (webcam idx or RTSP URL)
    doorbird.py         # DoorBird BHA-API client (snapshot, monitor, open-door)
    discover.py         # photo-library face discovery + greedy clustering
    faces.py            # FaceDatabase: load/build/match enrolled faces
    recognizer.py       # per-frame detect + identify pipeline
    events.py           # cooldown, snapshot-to-disk, persist to SQLite
    store.py            # SQLite event store
    server.py           # Flask app: dashboard + JSON API + MJPEG stream
    templates/index.html
enroll.py               # manual / --discover / --search / --rebuild
run.py                  # main entrypoint
config.example.json     # copy to config.json, fill in DoorBird creds
known_faces/            # one subfolder per person
```

## Security notes

- Keep this on a trusted LAN. The dashboard does **not** include user accounts
  or HTTPS — it's the same trust level as your DoorBird itself.
- The `/api/unlock` endpoint is the only one with side-effects on the physical
  door. Set `server.unlock_token` if anyone untrusted is on your network, and
  don't port-forward this service.
- DoorBird credentials are stored in `config.json`, which `.gitignore`s by
  default.
