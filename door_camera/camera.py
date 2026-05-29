"""Video capture wrapper. Supports webcam index or RTSP/HTTP URL for IP cams.

Robust against dropped streams: an IP camera (DoorBird, PoE cam) will hiccup,
reboot, or briefly lose the network. ``frames()`` transparently reopens the
source with exponential backoff instead of silently ending the loop.
"""

from __future__ import annotations

import logging
import time

from .config import env_redacted

logger = logging.getLogger("door_camera.camera")


class Camera:
    def __init__(
        self,
        source: str | int = 0,
        *,
        reconnect: bool = True,
        max_backoff: float = 30.0,
        open_timeout: float = 20.0,
    ):
        # Allow passing "0" or "1" as a string from CLI.
        if isinstance(source, str) and source.isdigit():
            source = int(source)
        self.source = source
        self.reconnect = reconnect
        self.max_backoff = max_backoff
        self.open_timeout = open_timeout
        self._cap = None

    @property
    def safe_source(self) -> str:
        """Source string with any embedded credentials redacted, for logging."""
        return env_redacted(str(self.source))

    def _open(self):
        import cv2

        cap = cv2.VideoCapture(self.source)
        # Keep latency low on RTSP: don't let frames pile up in the buffer.
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:  # noqa: BLE001 - not all backends support this
            pass
        return cap

    def __enter__(self) -> "Camera":
        deadline = time.monotonic() + self.open_timeout
        backoff = 1.0
        while True:
            self._cap = self._open()
            if self._cap is not None and self._cap.isOpened():
                return self
            if self._cap is not None:
                self._cap.release()
                self._cap = None
            if not self.reconnect or time.monotonic() > deadline:
                raise RuntimeError(f"could not open video source: {self.safe_source}")
            logger.warning("source %s not open; retrying in %.1fs", self.safe_source, backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2, self.max_backoff)

    def __exit__(self, *exc) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def frames(self):
        """Yield BGR frames, reconnecting on stream loss if ``reconnect`` is set."""
        assert self._cap is not None, "use Camera as a context manager"
        backoff = 1.0
        while True:
            ok, frame = self._cap.read()
            if ok:
                backoff = 1.0
                yield frame
                continue
            # Stream ended or dropped.
            if not self.reconnect:
                return
            logger.warning("source %s read failed; reconnecting in %.1fs", self.safe_source, backoff)
            self._cap.release()
            time.sleep(backoff)
            backoff = min(backoff * 2, self.max_backoff)
            self._cap = self._open()
