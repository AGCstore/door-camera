"""Video capture wrapper. Supports webcam index or RTSP/HTTP URL for IP cams."""

from __future__ import annotations

import cv2


class Camera:
    def __init__(self, source: str | int = 0):
        # Allow passing "0" or "1" as a string from CLI.
        if isinstance(source, str) and source.isdigit():
            source = int(source)
        self.source = source
        self._cap: cv2.VideoCapture | None = None

    def __enter__(self) -> "Camera":
        self._cap = cv2.VideoCapture(self.source)
        if not self._cap.isOpened():
            raise RuntimeError(f"could not open video source: {self.source!r}")
        return self

    def __exit__(self, *exc) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def frames(self):
        """Generator yielding BGR frames until the stream ends or is interrupted."""
        assert self._cap is not None, "use Camera as a context manager"
        while True:
            ok, frame = self._cap.read()
            if not ok:
                return
            yield frame
