"""Loading, encoding, and matching of known faces."""

from __future__ import annotations

import logging
import pickle
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

logger = logging.getLogger("door_camera.faces")

_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
_CACHE_VERSION = 2


@dataclass
class KnownFace:
    name: str
    encoding: np.ndarray


@dataclass
class _CacheBlob:
    version: int
    signature: str
    faces: list[KnownFace] = field(default_factory=list)


class FaceDatabase:
    """A simple on-disk store of known face encodings.

    Layout on disk:
        known_faces/
            alice/
                photo1.jpg
            bob/
                photo.png
        encodings.pkl   (cached encodings + a signature of the source images)

    The cache records a signature of every enrolled image (path + size + mtime).
    ``load_or_build`` rebuilds automatically when that signature changes, so
    adding or replacing photos takes effect on the next start without needing a
    manual ``--rebuild``.
    """

    def __init__(self, known_faces_dir: Path, cache_path: Path | None = None):
        self.known_faces_dir = Path(known_faces_dir)
        self.cache_path = cache_path or self.known_faces_dir.parent / "encodings.pkl"
        self.faces: list[KnownFace] = []

    # --- source signature ------------------------------------------------

    def _iter_images(self):
        if not self.known_faces_dir.exists():
            return
        for person_dir in sorted(self.known_faces_dir.iterdir()):
            if not person_dir.is_dir():
                continue
            for img_path in sorted(person_dir.iterdir()):
                if img_path.suffix.lower() in _IMAGE_SUFFIXES:
                    yield person_dir.name, img_path

    def signature(self) -> str:
        """A stable fingerprint of all enrolled images (name, size, mtime)."""
        import hashlib

        h = hashlib.sha256()
        for name, img in self._iter_images():
            try:
                st = img.stat()
            except OSError:
                continue
            h.update(f"{name}/{img.name}:{st.st_size}:{int(st.st_mtime)}\n".encode())
        return h.hexdigest()

    # --- build / load ----------------------------------------------------

    def build(self) -> None:
        """Encode every image in known_faces_dir and persist to the cache."""
        import face_recognition

        self.faces = []
        if not self.known_faces_dir.exists():
            self.known_faces_dir.mkdir(parents=True, exist_ok=True)

        for name, img_path in self._iter_images():
            image = face_recognition.load_image_file(str(img_path))
            encodings = face_recognition.face_encodings(image)
            if not encodings:
                logger.warning("no face found in %s, skipping", img_path)
                continue
            self.faces.append(KnownFace(name=name, encoding=encodings[0]))

        blob = _CacheBlob(version=_CACHE_VERSION, signature=self.signature(), faces=self.faces)
        with self.cache_path.open("wb") as f:
            pickle.dump(blob, f)
        logger.info("built %d face encoding(s) -> %s", len(self.faces), self.cache_path)

    def load(self) -> bool:
        """Load cached encodings if present and still current. Returns success."""
        if not self.cache_path.exists():
            return False
        try:
            with self.cache_path.open("rb") as f:
                blob = pickle.load(f)
        except (pickle.UnpicklingError, EOFError, AttributeError) as exc:
            logger.warning("encodings cache unreadable (%s); will rebuild", exc)
            return False
        if not isinstance(blob, _CacheBlob) or blob.version != _CACHE_VERSION:
            logger.info("encodings cache is an old format; will rebuild")
            return False
        if blob.signature != self.signature():
            logger.info("enrolled photos changed since last build; will rebuild")
            return False
        self.faces = blob.faces
        return True

    def load_or_build(self) -> None:
        if not self.load():
            self.build()

    # --- matching --------------------------------------------------------

    def identify(self, encoding: np.ndarray, tolerance: float = 0.6) -> str | None:
        """Return the name of the closest match within tolerance, else None."""
        if not self.faces:
            return None
        import face_recognition

        known_encodings = np.array([f.encoding for f in self.faces])
        distances = face_recognition.face_distance(known_encodings, encoding)
        best_idx = int(np.argmin(distances))
        if distances[best_idx] <= tolerance:
            return self.faces[best_idx].name
        return None
