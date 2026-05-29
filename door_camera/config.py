"""Configuration loading, validation, and environment-variable overrides.

Hardened for an Atlanta Gold & Coin deployment:

- Secrets (DoorBird password, unlock token, alert webhook) can be supplied via
  environment variables instead of living in plaintext in config.json. Env
  always wins over the file.
- The config is validated up front with clear error messages, so the service
  fails fast on a typo instead of halfway through startup.
- A legacy single-camera config (top-level ``doorbird`` / ``camera`` / ``mode``)
  is normalized into the multi-camera ``cameras`` list so old configs keep
  working.

Environment overrides:
    DOORBIRD_PASSWORD       -> cameras[*].doorbird.password (all doorbird cams)
    DOORBIRD_HOST           -> first doorbird camera host
    DOOR_CAMERA_UNLOCK_TOKEN-> server.unlock_token
    DOOR_CAMERA_ALERT_WEBHOOK-> alerts.webhook_url
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    """Raised when config.json is missing required fields or is malformed."""


# Sentinel passwords from the example file that must never reach production.
_PLACEHOLDER_SECRETS = {"", "REPLACE_ME"}


def _is_placeholder(value: str | None) -> bool:
    return value is None or value in _PLACEHOLDER_SECRETS or value.startswith("REPLACE_")


def load_config(path: Path) -> dict[str, Any]:
    """Load, env-override, normalize, and validate the config file."""
    path = Path(path)
    if not path.exists():
        raise ConfigError(
            f"config file {path} not found. Copy config.example.json to config.json."
        )
    try:
        cfg = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(cfg, dict):
        raise ConfigError(f"{path} must contain a JSON object at the top level.")

    cfg = normalize(cfg)
    apply_env_overrides(cfg)
    validate(cfg)
    return cfg


def normalize(cfg: dict[str, Any]) -> dict[str, Any]:
    """Fold a legacy single-camera config into the ``cameras`` list form."""
    cfg = dict(cfg)
    if "cameras" not in cfg:
        cam: dict[str, Any] = {"name": "front"}
        if cfg.get("doorbird") and cfg["doorbird"].get("host"):
            cam["mode"] = cfg.get("mode", "events")
            cam["doorbird"] = cfg["doorbird"]
        else:
            cam["mode"] = cfg.get("mode", "continuous")
            cam["source"] = cfg.get("camera", {}).get("source", 0)
        cfg["cameras"] = [cam]
    # Defaults for optional sections.
    cfg.setdefault("recognition", {})
    cfg.setdefault("server", {})
    cfg.setdefault("alerts", {})
    cfg.setdefault("retention", {})
    cfg.setdefault("paths", {})
    return cfg


def apply_env_overrides(cfg: dict[str, Any]) -> None:
    pw = os.environ.get("DOORBIRD_PASSWORD")
    host = os.environ.get("DOORBIRD_HOST")
    first_doorbird = True
    for cam in cfg.get("cameras", []):
        db = cam.get("doorbird")
        if not db:
            continue
        if pw:
            db["password"] = pw
        if host and first_doorbird:
            db["host"] = host
        first_doorbird = False

    token = os.environ.get("DOOR_CAMERA_UNLOCK_TOKEN")
    if token:
        cfg["server"]["unlock_token"] = token

    webhook = os.environ.get("DOOR_CAMERA_ALERT_WEBHOOK")
    if webhook:
        cfg["alerts"]["webhook_url"] = webhook


def validate(cfg: dict[str, Any]) -> None:
    cameras = cfg.get("cameras")
    if not isinstance(cameras, list) or not cameras:
        raise ConfigError("config must define at least one camera in 'cameras'.")

    names: set[str] = set()
    has_unlockable = False
    for i, cam in enumerate(cameras):
        if not isinstance(cam, dict):
            raise ConfigError(f"cameras[{i}] must be an object.")
        name = cam.get("name")
        if not name or not isinstance(name, str):
            raise ConfigError(f"cameras[{i}] is missing a string 'name'.")
        if name in names:
            raise ConfigError(f"duplicate camera name {name!r}.")
        names.add(name)

        mode = cam.get("mode", "continuous")
        if mode not in ("events", "continuous"):
            raise ConfigError(f"camera {name!r}: mode must be 'events' or 'continuous'.")

        db = cam.get("doorbird")
        if db:
            for field in ("host", "user", "password"):
                if not db.get(field):
                    raise ConfigError(f"camera {name!r}: doorbird.{field} is required.")
            has_unlockable = True
        elif cam.get("source") is None:
            raise ConfigError(
                f"camera {name!r}: needs either a 'doorbird' block or a 'source'."
            )
        if mode == "events" and not db:
            raise ConfigError(
                f"camera {name!r}: mode 'events' requires a DoorBird (no event source otherwise)."
            )

    tol = cfg["recognition"].get("tolerance", 0.6)
    if not isinstance(tol, (int, float)) or not 0 < tol <= 1.0:
        raise ConfigError("recognition.tolerance must be a number in (0, 1].")

    # Security: if the door can be opened, an unlock token is mandatory unless
    # explicitly waived. A bullion dealer should never run unlock wide open.
    server = cfg["server"]
    require = server.get("require_token_for_unlock", True)
    token = server.get("unlock_token") or None
    if has_unlockable and require and _is_placeholder(token):
        raise ConfigError(
            "server.unlock_token is required because a DoorBird can open the door. "
            "Set server.unlock_token (or env DOOR_CAMERA_UNLOCK_TOKEN), or set "
            "server.require_token_for_unlock=false to explicitly opt out."
        )


def env_redacted(value: str) -> str:
    """Redact credentials embedded in an RTSP URL for safe logging."""
    if "://" not in value or "@" not in value:
        return value
    scheme, _, rest = value.partition("://")
    _creds, _, host = rest.rpartition("@")
    return f"{scheme}://***:***@{host}"
