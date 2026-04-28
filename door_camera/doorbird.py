"""Minimal DoorBird HTTP/RTSP client.

DoorBird publishes a documented LAN API ("BHA-API"). The endpoints we use:

    GET  /bha-api/image.cgi          ->  current JPEG snapshot
    GET  /bha-api/monitor.cgi?ring=doorbell,motionsensor
                                     ->  multipart/x-mixed-replace event stream
    GET  /bha-api/open-door.cgi?r=1  ->  pulse relay 1 (open the door)
    GET  /bha-api/light-on.cgi       ->  turn the IR/visible light on
    GET  /bha-api/info.cgi           ->  device info JSON

RTSP video is also available at:

    rtsp://<user>:<pass>@<host>/mpeg/media.amp

We keep authentication simple (HTTP Basic). All endpoints are LAN-only by
design; do not expose the device directly to the public internet.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable, Iterator

import requests
from requests.auth import HTTPBasicAuth

logger = logging.getLogger("door_camera.doorbird")


@dataclass(frozen=True)
class DoorBirdConfig:
    host: str
    user: str
    password: str
    scheme: str = "http"  # most DoorBird firmware uses http on LAN

    @property
    def base(self) -> str:
        return f"{self.scheme}://{self.host}/bha-api"

    @property
    def rtsp_url(self) -> str:
        return f"rtsp://{self.user}:{self.password}@{self.host}/mpeg/media.amp"


@dataclass
class DoorBirdEvent:
    """An event from monitor.cgi.

    kind is one of: "doorbell", "motionsensor", "input1" (etc).
    state is "H" (active/pressed) or "L" (inactive/released).
    """

    kind: str
    state: str


class DoorBird:
    def __init__(self, config: DoorBirdConfig, timeout: float = 5.0):
        self.cfg = config
        self.timeout = timeout
        self._auth = HTTPBasicAuth(config.user, config.password)

    # --- one-shot calls -------------------------------------------------

    def snapshot(self) -> bytes:
        """Fetch the current JPEG frame as bytes."""
        r = requests.get(f"{self.cfg.base}/image.cgi", auth=self._auth, timeout=self.timeout)
        r.raise_for_status()
        return r.content

    def info(self) -> dict:
        r = requests.get(f"{self.cfg.base}/info.cgi", auth=self._auth, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def open_door(self, relay: int = 1) -> None:
        """Pulse the door relay. Use with care."""
        r = requests.get(
            f"{self.cfg.base}/open-door.cgi",
            params={"r": relay},
            auth=self._auth,
            timeout=self.timeout,
        )
        r.raise_for_status()
        logger.warning("relay %d pulsed (door opened)", relay)

    def light_on(self) -> None:
        r = requests.get(f"{self.cfg.base}/light-on.cgi", auth=self._auth, timeout=self.timeout)
        r.raise_for_status()

    # --- event stream ---------------------------------------------------

    def monitor(self, kinds: tuple[str, ...] = ("doorbell", "motionsensor")) -> Iterator[DoorBirdEvent]:
        """Long-poll the monitor stream and yield DoorBirdEvent values.

        DoorBird streams text fragments inside a multipart/x-mixed-replace
        envelope. Each fragment looks like:

            doorbell:H
            doorbell:L
            motionsensor:H

        We don't strictly parse multipart boundaries; we just scan every line
        in the streamed body for "<kind>:<state>" tokens.
        """
        url = f"{self.cfg.base}/monitor.cgi"
        params = {"ring": ",".join(kinds)}
        with requests.get(url, params=params, auth=self._auth, stream=True, timeout=None) as r:
            r.raise_for_status()
            for raw in r.iter_lines(decode_unicode=True):
                if not raw:
                    continue
                line = raw.strip()
                if ":" not in line:
                    continue
                kind, _, state = line.partition(":")
                kind = kind.strip()
                state = state.strip()
                if kind in kinds and state in {"H", "L"}:
                    yield DoorBirdEvent(kind=kind, state=state)

    def monitor_in_thread(
        self,
        on_event: Callable[[DoorBirdEvent], None],
        kinds: tuple[str, ...] = ("doorbell", "motionsensor"),
    ) -> threading.Thread:
        """Run monitor() in a daemon thread, reconnecting on errors."""

        def _run() -> None:
            import time

            backoff = 1.0
            while True:
                try:
                    for event in self.monitor(kinds=kinds):
                        backoff = 1.0
                        on_event(event)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("monitor stream error: %s; retrying in %.1fs", exc, backoff)
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 30.0)

        t = threading.Thread(target=_run, name="doorbird-monitor", daemon=True)
        t.start()
        return t
