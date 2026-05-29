"""Tests for the encodings cache-invalidation logic.

These avoid the dlib/face_recognition dependency by exercising signature() and
load()/build() with build monkeypatched to skip the heavy encoding step.
"""

import pickle

from door_camera import faces
from door_camera.faces import FaceDatabase, _CacheBlob


def _make_photo(dirpath, person, name):
    pd = dirpath / person
    pd.mkdir(parents=True, exist_ok=True)
    f = pd / name
    f.write_bytes(b"not-a-real-jpeg")
    return f


def test_signature_changes_when_photo_added(tmp_path):
    kf = tmp_path / "known_faces"
    _make_photo(kf, "alice", "1.jpg")
    db = FaceDatabase(kf)
    sig1 = db.signature()
    _make_photo(kf, "alice", "2.jpg")
    sig2 = db.signature()
    assert sig1 != sig2


def test_load_rejects_stale_cache(tmp_path):
    kf = tmp_path / "known_faces"
    _make_photo(kf, "alice", "1.jpg")
    db = FaceDatabase(kf)
    # Write a cache blob with the *current* signature -> load() accepts it.
    blob = _CacheBlob(version=faces._CACHE_VERSION, signature=db.signature(), faces=[])
    db.cache_path.write_bytes(pickle.dumps(blob))
    assert db.load() is True

    # Change the source photos -> signature drifts -> load() rejects.
    _make_photo(kf, "alice", "2.jpg")
    assert db.load() is False


def test_load_rejects_old_version(tmp_path):
    kf = tmp_path / "known_faces"
    _make_photo(kf, "alice", "1.jpg")
    db = FaceDatabase(kf)
    blob = _CacheBlob(version=0, signature=db.signature(), faces=[])
    db.cache_path.write_bytes(pickle.dumps(blob))
    assert db.load() is False


def test_load_rejects_corrupt_cache(tmp_path):
    kf = tmp_path / "known_faces"
    _make_photo(kf, "alice", "1.jpg")
    db = FaceDatabase(kf)
    db.cache_path.write_bytes(b"garbage-not-a-pickle")
    assert db.load() is False


def test_load_or_build_rebuilds_when_stale(tmp_path, monkeypatch):
    kf = tmp_path / "known_faces"
    _make_photo(kf, "alice", "1.jpg")
    db = FaceDatabase(kf)

    built = {"count": 0}

    def fake_build():
        built["count"] += 1
        blob = _CacheBlob(version=faces._CACHE_VERSION, signature=db.signature(), faces=[])
        db.cache_path.write_bytes(pickle.dumps(blob))

    monkeypatch.setattr(db, "build", fake_build)
    db.load_or_build()  # no cache -> build
    assert built["count"] == 1
    db.load_or_build()  # fresh cache -> no rebuild
    assert built["count"] == 1
    _make_photo(kf, "alice", "2.jpg")
    db.load_or_build()  # photos changed -> rebuild
    assert built["count"] == 2
