"""Loading, encoding, and matching of known faces."""

from __future__ import annotations

import pickle
from dataclasses import dataclass
from pathlib import Path

import face_recognition
import numpy as np


@dataclass
class KnownFace:
    name: str
    encoding: np.ndarray


class FaceDatabase:
    """A simple on-disk store of known face encodings.

    Layout on disk:
        known_faces/
            alice/
                photo1.jpg
                photo2.jpg
            bob/
                photo.png
        encodings.pkl   (cached encodings, regenerated when source images change)
    """

    def __init__(self, known_faces_dir: Path, cache_path: Path | None = None):
        self.known_faces_dir = Path(known_faces_dir)
        self.cache_path = cache_path or self.known_faces_dir.parent / "encodings.pkl"
        self.faces: list[KnownFace] = []

    def build(self) -> None:
        """Encode every image in known_faces_dir and persist to the cache."""
        self.faces = []
        if not self.known_faces_dir.exists():
            self.known_faces_dir.mkdir(parents=True, exist_ok=True)
            return

        for person_dir in sorted(self.known_faces_dir.iterdir()):
            if not person_dir.is_dir():
                continue
            name = person_dir.name
            for img_path in sorted(person_dir.iterdir()):
                if img_path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
                    continue
                image = face_recognition.load_image_file(str(img_path))
                encodings = face_recognition.face_encodings(image)
                if not encodings:
                    print(f"[warn] no face found in {img_path}, skipping")
                    continue
                self.faces.append(KnownFace(name=name, encoding=encodings[0]))

        with self.cache_path.open("wb") as f:
            pickle.dump(self.faces, f)

    def load(self) -> bool:
        """Load cached encodings. Returns True if cache was usable."""
        if not self.cache_path.exists():
            return False
        with self.cache_path.open("rb") as f:
            self.faces = pickle.load(f)
        return True

    def load_or_build(self) -> None:
        if not self.load():
            self.build()

    def identify(self, encoding: np.ndarray, tolerance: float = 0.6) -> str | None:
        """Return the name of the closest match within tolerance, else None."""
        if not self.faces:
            return None
        known_encodings = np.array([f.encoding for f in self.faces])
        distances = face_recognition.face_distance(known_encodings, encoding)
        best_idx = int(np.argmin(distances))
        if distances[best_idx] <= tolerance:
            return self.faces[best_idx].name
        return None
