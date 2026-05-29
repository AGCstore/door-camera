import json

import pytest

from door_camera.config import ConfigError, env_redacted, load_config


def _write(tmp_path, cfg):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(cfg))
    return p


def test_legacy_single_camera_is_normalized(tmp_path):
    p = _write(tmp_path, {
        "mode": "events",
        "doorbird": {"host": "1.2.3.4", "user": "u", "password": "pw"},
        "server": {"unlock_token": "secret"},
    })
    cfg = load_config(p)
    assert len(cfg["cameras"]) == 1
    assert cfg["cameras"][0]["name"] == "front"
    assert cfg["cameras"][0]["doorbird"]["host"] == "1.2.3.4"


def test_missing_unlock_token_with_doorbird_is_rejected(tmp_path):
    p = _write(tmp_path, {
        "cameras": [{"name": "front", "mode": "events",
                     "doorbird": {"host": "1.2.3.4", "user": "u", "password": "pw"}}],
        "server": {},
    })
    with pytest.raises(ConfigError, match="unlock_token"):
        load_config(p)


def test_opt_out_of_unlock_token(tmp_path):
    p = _write(tmp_path, {
        "cameras": [{"name": "front", "mode": "events",
                     "doorbird": {"host": "1.2.3.4", "user": "u", "password": "pw"}}],
        "server": {"require_token_for_unlock": False},
    })
    cfg = load_config(p)  # should not raise
    assert cfg["server"]["require_token_for_unlock"] is False


def test_env_overrides_password_and_token(tmp_path, monkeypatch):
    monkeypatch.setenv("DOORBIRD_PASSWORD", "from-env")
    monkeypatch.setenv("DOOR_CAMERA_UNLOCK_TOKEN", "tok-env")
    p = _write(tmp_path, {
        "cameras": [{"name": "front", "mode": "events",
                     "doorbird": {"host": "1.2.3.4", "user": "u", "password": "REPLACE_ME"}}],
        "server": {},
    })
    cfg = load_config(p)
    assert cfg["cameras"][0]["doorbird"]["password"] == "from-env"
    assert cfg["server"]["unlock_token"] == "tok-env"


def test_events_mode_without_doorbird_rejected(tmp_path):
    p = _write(tmp_path, {
        "cameras": [{"name": "x", "mode": "events", "source": "rtsp://h/s"}],
    })
    with pytest.raises(ConfigError, match="events"):
        load_config(p)


def test_duplicate_camera_names_rejected(tmp_path):
    p = _write(tmp_path, {
        "cameras": [
            {"name": "a", "source": 0},
            {"name": "a", "source": 1},
        ],
    })
    with pytest.raises(ConfigError, match="duplicate"):
        load_config(p)


def test_bad_tolerance_rejected(tmp_path):
    p = _write(tmp_path, {
        "cameras": [{"name": "a", "source": 0}],
        "recognition": {"tolerance": 5},
    })
    with pytest.raises(ConfigError, match="tolerance"):
        load_config(p)


def test_env_redacted_hides_rtsp_credentials():
    assert env_redacted("rtsp://user:pass@10.0.0.5/stream") == "rtsp://***:***@10.0.0.5/stream"
    assert env_redacted("0") == "0"
    assert env_redacted("rtsp://10.0.0.5/stream") == "rtsp://10.0.0.5/stream"
