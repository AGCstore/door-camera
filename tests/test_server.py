import pytest

from door_camera.server import FrameBus, create_app


class FakeStore:
    def __init__(self):
        self.added = []

    def add(self, **kw):
        self.added.append(kw)
        return len(self.added)

    def recent(self, limit=50, kind=None):
        return []

    def stats_24h(self):
        return {}

    def kinds(self):
        return [a["kind"] for a in self.added]


def make_app(tmp_path, token=None, on_unlock=None, rate=6):
    store = FakeStore()
    calls = {"unlock": 0}

    def _unlock():
        calls["unlock"] += 1
        if on_unlock:
            on_unlock()

    app = create_app(
        store=store,
        snapshot_dir=tmp_path,
        known_faces_dir=tmp_path,
        frame_buses={"front": FrameBus()},
        on_unlock=_unlock,
        unlock_token=token,
        rate_limit_per_minute=rate,
    )
    app.config.update(TESTING=True)
    return app, store, calls


def test_healthz(tmp_path):
    app, _, _ = make_app(tmp_path)
    r = app.test_client().get("/healthz")
    assert r.status_code == 200
    assert r.get_json()["ok"] is True
    assert "front" in r.get_json()["cameras"]


def test_unlock_with_header_token_succeeds(tmp_path):
    # Regression: the old code only honored the header when the body was JSON.
    app, store, calls = make_app(tmp_path, token="s3cret")
    c = app.test_client()
    r = c.post("/api/unlock", headers={"X-Unlock-Token": "s3cret"})
    assert r.status_code == 200
    assert calls["unlock"] == 1
    assert "unlock" in store.kinds()


def test_unlock_with_json_token_succeeds(tmp_path):
    app, store, calls = make_app(tmp_path, token="s3cret")
    r = app.test_client().post("/api/unlock", json={"token": "s3cret"})
    assert r.status_code == 200
    assert calls["unlock"] == 1


def test_unlock_with_bad_token_denied_and_audited(tmp_path):
    app, store, calls = make_app(tmp_path, token="s3cret")
    r = app.test_client().post("/api/unlock", headers={"X-Unlock-Token": "wrong"})
    assert r.status_code == 401
    assert calls["unlock"] == 0          # relay never pulsed
    assert "unlock_denied" in store.kinds()


def test_unlock_without_token_when_none_required(tmp_path):
    app, store, calls = make_app(tmp_path, token=None)
    r = app.test_client().post("/api/unlock")
    assert r.status_code == 200
    assert calls["unlock"] == 1


def test_unlock_rate_limited(tmp_path):
    app, store, calls = make_app(tmp_path, token=None, rate=2)
    c = app.test_client()
    assert c.post("/api/unlock").status_code == 200
    assert c.post("/api/unlock").status_code == 200
    r = c.post("/api/unlock")
    assert r.status_code == 429
    assert "unlock_denied" in store.kinds()


def test_unknown_camera_stream_404(tmp_path):
    app, _, _ = make_app(tmp_path)
    r = app.test_client().get("/stream.mjpg?cam=nope")
    assert r.status_code == 404


def test_api_events_bad_limit_does_not_crash(tmp_path):
    app, _, _ = make_app(tmp_path)
    r = app.test_client().get("/api/events?limit=abc")
    assert r.status_code == 200
