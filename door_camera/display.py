"""Optional on-screen overlay for live debugging."""

from __future__ import annotations

import cv2
import numpy as np

from .recognizer import Detection


def draw(frame_bgr: np.ndarray, detections: list[Detection]) -> np.ndarray:
    out = frame_bgr.copy()
    for det in detections:
        top, right, bottom, left = det.box
        known = det.name is not None
        color = (0, 200, 0) if known else (0, 0, 255)
        label = det.name or "unknown"
        cv2.rectangle(out, (left, top), (right, bottom), color, 2)
        cv2.rectangle(out, (left, bottom - 22), (right, bottom), color, cv2.FILLED)
        cv2.putText(
            out,
            label,
            (left + 6, bottom - 6),
            cv2.FONT_HERSHEY_DUPLEX,
            0.6,
            (255, 255, 255),
            1,
        )
    return out
