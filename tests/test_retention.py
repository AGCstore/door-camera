import time

from door_camera import retention


class FakeStore:
    def __init__(self):
        self.pruned_days = None

    def prune(self, older_than_days):
        self.pruned_days = older_than_days
        return 3


def test_sweep_prunes_events_and_old_snapshots(tmp_path):
    store = FakeStore()
    snaps = tmp_path / "snapshots"
    snaps.mkdir()

    old = snaps / "old.jpg"
    old.write_bytes(b"x")
    new = snaps / "new.jpg"
    new.write_bytes(b"y")

    # Backdate old.jpg by 40 days.
    forty_days_ago = time.time() - 40 * 86400
    import os
    os.utime(old, (forty_days_ago, forty_days_ago))

    events_deleted, snaps_deleted = retention.sweep(
        store, snaps, event_days=30, snapshot_days=30
    )

    assert events_deleted == 3
    assert store.pruned_days == 30
    assert snaps_deleted == 1
    assert not old.exists()
    assert new.exists()


def test_sweep_noop_when_disabled(tmp_path):
    store = FakeStore()
    snaps = tmp_path / "snapshots"
    snaps.mkdir()
    (snaps / "a.jpg").write_bytes(b"x")
    events_deleted, snaps_deleted = retention.sweep(
        store, snaps, event_days=0, snapshot_days=0
    )
    assert events_deleted == 0
    assert snaps_deleted == 0
    assert store.pruned_days is None
