"""Per-frame face detection + recognition pipeline."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import face_recognition
import numpy as np

from .faces import FaceDatabase


@dataclass
class Detection:
    name: str | None  # None means unknown
    # Bounding box in original-frame coordinates: (top, right, bottom, left).
    box: tuple[int, int, int, int]


class Recognizer:
    """Detects faces in a frame and matches them against a FaceDatabase.

    The frame is downscaled before detection for speed; bounding boxes are
    rescaled back to the original frame coordinates before being returned.
    """

    def __init__(self, db: FaceDatabase, downscale: float = 0.25, tolerance: float = 0.6):
        if not 0 < downscale <= 1:
            raise ValueError("downscale must be in (0, 1]")
        self.db = db
        self.downscale = downscale
        self.tolerance = tolerance

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        small = cv2.resize(frame_bgr, (0, 0), fx=self.downscale, fy=self.downscale)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)

        boxes = face_recognition.face_locations(rgb)
        if not boxes:
            return []
        encodings = face_recognition.face_encodings(rgb, boxes)

        scale = 1.0 / self.downscale
        results: list[Detection] = []
        for (top, right, bottom, left), enc in zip(boxes, encodings):
            name = self.db.identify(enc, tolerance=self.tolerance)
            box = (
                int(top * scale),
                int(right * scale),
                int(bottom * scale),
                int(left * scale),
            )
            results.append(Detection(name=name, box=box))
        return results
