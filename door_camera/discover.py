"""Auto-discover faces in a photo library.

Two modes:

1. cluster_directory(root)
   Walks a directory of photos, encodes every face it finds, then groups
   the encodings by similarity using a simple greedy clusterer (no sklearn
   dependency). Returns a dict {cluster_id: [(image_path, box, encoding), ...]}.

2. find_matching(reference_encoding, root)
   Walks a directory of photos and returns every image that contains a face
   matching the reference encoding within tolerance.

The clusterer uses face_recognition's recommended distance threshold (0.6)
by default. Lower = stricter (fewer false merges, more singleton clusters).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import face_recognition
import numpy as np

logger = logging.getLogger("door_camera.discover")

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def _walk_images(root: Path) -> Iterator[Path]:
    for p in root.rglob("*"):
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
            yield p


def _encode_image(path: Path) -> list[tuple[tuple[int, int, int, int], np.ndarray]]:
    try:
        image = face_recognition.load_image_file(str(path))
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not load %s: %s", path, exc)
        return []
    boxes = face_recognition.face_locations(image)
    if not boxes:
        return []
    encs = face_recognition.face_encodings(image, boxes)
    return list(zip(boxes, encs))


def cluster_directory(
    root: Path, tolerance: float = 0.5
) -> dict[int, list[tuple[Path, tuple[int, int, int, int], np.ndarray]]]:
    """Greedy nearest-centroid clustering of every face under `root`.

    Lower `tolerance` = stricter (more clusters). 0.5 is a sensible default
    for clustering (vs. 0.6 for live recognition) because we'd rather
    over-split and let the user merge folders than under-split.
    """
    centroids: list[np.ndarray] = []
    counts: list[int] = []
    clusters: dict[int, list[tuple[Path, tuple[int, int, int, int], np.ndarray]]] = {}

    total_imgs = 0
    total_faces = 0
    for path in _walk_images(root):
        total_imgs += 1
        for box, enc in _encode_image(path):
            total_faces += 1
            if centroids:
                dists = np.linalg.norm(np.array(centroids) - enc, axis=1)
                best = int(np.argmin(dists))
                if dists[best] <= tolerance:
                    # running mean update
                    counts[best] += 1
                    centroids[best] += (enc - centroids[best]) / counts[best]
                    clusters[best].append((path, box, enc))
                    continue
            # new cluster
            cid = len(centroids)
            centroids.append(enc.copy())
            counts.append(1)
            clusters[cid] = [(path, box, enc)]

    logger.info(
        "scanned %d images, found %d faces in %d cluster(s)",
        total_imgs,
        total_faces,
        len(clusters),
    )
    return clusters


def find_matching(
    reference: np.ndarray, root: Path, tolerance: float = 0.55
) -> list[tuple[Path, tuple[int, int, int, int], np.ndarray]]:
    """Return every (image, box, encoding) under `root` whose face matches reference."""
    out: list[tuple[Path, tuple[int, int, int, int], np.ndarray]] = []
    for path in _walk_images(root):
        for box, enc in _encode_image(path):
            if np.linalg.norm(reference - enc) <= tolerance:
                out.append((path, box, enc))
                break  # one match per image is enough
    return out
