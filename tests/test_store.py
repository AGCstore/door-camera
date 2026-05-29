import time

from door_camera.store import EventStore


def test_add_and_recent(tmp_path):
    s = EventStore(tmp_path / "e.db")
    s.add(kind="sighting", name="alice", camera="front")
    s.add(kind="ring", detail="doorbell:H", camera="front")
    rows = s.recent(limit=10)
    assert len(rows) == 2
    assert rows[0].kind == "ring"  # most recent first
    assert rows[1].name == "alice"
    assert rows[1].camera == "front"


def test_recent_filter_and_limit_clamp(tmp_path):
    s = EventStore(tmp_path / "e.db")
    for _ in range(5):
        s.add(kind="sighting", name="bob")
    s.add(kind="unlock", detail="x")
    assert len(s.recent(kind="sighting")) == 5
    # limit is clamped to >=1
    assert len(s.recent(limit=0)) == 1


def test_stats_24h(tmp_path):
    s = EventStore(tmp_path / "e.db")
    s.add(kind="sighting", name="a")
    s.add(kind="sighting", name="b")
    s.add(kind="unlock")
    stats = s.stats_24h()
    assert stats["sighting"] == 2
    assert stats["unlock"] == 1


def test_prune_removes_old_events(tmp_path):
    s = EventStore(tmp_path / "e.db")
    s.add(kind="sighting", name="old")
    # Backdate the row to 40 days ago.
    with s._lock, s._conn:
        s._conn.execute("UPDATE events SET ts = ?", (time.time() - 40 * 86400,))
    s.add(kind="sighting", name="new")
    removed = s.prune(older_than_days=30)
    assert removed == 1
    rows = s.recent()
    assert len(rows) == 1
    assert rows[0].name == "new"


def test_snapshot_paths_before(tmp_path):
    s = EventStore(tmp_path / "e.db")
    s.add(kind="sighting", name="x", snapshot_path="a.jpg")
    with s._lock, s._conn:
        s._conn.execute("UPDATE events SET ts = ?", (time.time() - 100,))
    paths = s.snapshot_paths_before(time.time() - 10)
    assert paths == ["a.jpg"]
