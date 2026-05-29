# Door Camera — Recommended Purchase List

Hardware to deploy the DoorBird facial-recognition door camera (PR #1) at
Atlanta Gold & Coin. Prices are rough US street estimates (Atlanta, May 2026) —
ballpark for budgeting, not quotes.

## Essential

| # | Item | Why | Qty | Est. each |
|---|------|-----|-----|-----------|
| 1 | **DoorBird D1101V** (surface-mount IP video doorbell) | The camera the app is built around — RTSP + BHA-API (`monitor`/`open-door`) | 1 | $400–550 |
| 2 | **PoE+ injector or 5-port PoE switch** (e.g. TP-Link TL-SG1005P) | Powers + wires the DoorBird and compute host on one wired segment | 1 | $40–60 |
| 3 | **Raspberry Pi 5 (8GB) kit** — board + active cooler + 27W USB-C PSU | Runs `run.py` in events mode (HOG); README targets the Pi | 1 | $120–160 |
| 4 | **NVMe SSD + M.2 HAT (256GB)** *or* high-endurance 128GB microSD | Holds `events.db` + snapshots; SSD preferred for write longevity | 1 | $35–60 |
| 5 | **Cat6 cabling / keystones** | DoorBird → switch → host, all wired per the design | as needed | $20–40 |

**Minimal viable build = items 1–5 (~$615–870).**

## Recommended (reliability + the actual door)

| # | Item | Why | Qty | Est. each |
|---|------|-----|-----|-----------|
| 6 | **UPS** (e.g. APC BE600M1, ~600VA) | Keeps doorbell + recognition + door control alive through outages | 1 | $70–90 |
| 7 | **Electric door strike or maglock + 12/24V supply** | `/api/unlock` relay needs something to actually release; sized + installed by a locksmith/electrician | 1 | $80–250 + install |
| 8 | **Mini PC (Intel N100)** — *alternative to #3* | Choose instead of the Pi for continuous-mode 24/7 or CNN detection (better low-light accuracy) | 1 | $150–230 |

## Kiosk / "every wired screen"

| # | Item | Why | Qty | Est. each |
|---|------|-----|-----|-----------|
| 9 | **Display(s)** for the dashboard (reuse existing TVs/monitors) | Flask dashboard renders in any browser via `chromium --kiosk` | per screen | varies |
| 10 | **Raspberry Pi Zero 2 W + PSU** per screen | Only if a display lacks a built-in browser; points at `http://door-camera.local:8080` | per screen | $20–30 |

## Optional / nice-to-have

- Larger PoE switch if driving several kiosk Pis off the same wired LAN.
- A second DoorBird (back / loading door) — app supports multiple sources with minor config.

## Before you buy

DoorBird is baked into the code. If you already run a different IP camera
platform (Hikvision / Reolink / UniFi), the app falls back to any RTSP URL in
**continuous mode** — but you'd lose the ring/motion event triggers and the
one-click unlock. Confirm the DoorBird choice before ordering.

## Security note (this site specifically)

The unlock endpoint physically opens a door at a bullion dealer. Before going
live: set a mandatory `unlock_token`, bind the dashboard to the camera VLAN
only, and put a reverse proxy (Caddy/nginx) with basic-auth + TLS in front of
the Flask app. There is also an unlock-auth bug in the current PR (#1) that
should be fixed first.
