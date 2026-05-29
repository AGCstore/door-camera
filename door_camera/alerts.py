"""Staff notifications.

Fires real-time alerts to a webhook (Slack-compatible) and/or email when the
doorbell rings, an unknown face is seen, or the door is unlocked. For a coin
shop the unknown-face and unlock alerts are the ones that matter most.

Design notes:
- Delivery happens on a background thread so a slow/unreachable endpoint can
  never stall the recognition pipeline.
- Failures are logged, never raised, so alerting can't crash the camera.
- A per-key throttle prevents a lingering visitor from spamming the channel.
"""

from __future__ import annotations

import logging
import queue
import smtplib
import threading
import time
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any

import requests

logger = logging.getLogger("door_camera.alerts")


@dataclass
class AlertConfig:
    webhook_url: str | None = None
    on_ring: bool = True
    on_unknown: bool = True
    on_unlock: bool = True
    throttle_seconds: float = 60.0
    email: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "AlertConfig":
        return cls(
            webhook_url=(d.get("webhook_url") or None),
            on_ring=d.get("on_ring", True),
            on_unknown=d.get("on_unknown", True),
            on_unlock=d.get("on_unlock", True),
            throttle_seconds=float(d.get("throttle_seconds", 60.0)),
            email=d.get("email", {}) or {},
        )

    @property
    def enabled(self) -> bool:
        return bool(self.webhook_url) or bool(self.email.get("to"))


class Notifier:
    """Background alert dispatcher. Call :meth:`notify`; it never blocks long."""

    def __init__(self, config: AlertConfig, timeout: float = 5.0):
        self.cfg = config
        self.timeout = timeout
        self._q: queue.Queue[tuple[str, str]] = queue.Queue(maxsize=100)
        self._last: dict[str, float] = {}
        self._worker: threading.Thread | None = None
        if self.cfg.enabled:
            self._worker = threading.Thread(target=self._run, name="alerts", daemon=True)
            self._worker.start()

    def _throttled(self, key: str) -> bool:
        now = time.monotonic()
        last = self._last.get(key, 0.0)
        if now - last < self.cfg.throttle_seconds:
            return True
        self._last[key] = now
        return False

    def notify(self, event_kind: str, message: str, *, throttle_key: str | None = None) -> None:
        """Queue an alert if this event type is enabled and not throttled."""
        if not self.cfg.enabled:
            return
        wants = {
            "ring": self.cfg.on_ring,
            "motion": self.cfg.on_ring,
            "unknown": self.cfg.on_unknown,
            "unlock": self.cfg.on_unlock,
            "unlock_denied": True,  # security-relevant: always alert
        }
        if not wants.get(event_kind, True):
            return
        if self._throttled(throttle_key or f"{event_kind}:{message}"):
            return
        try:
            self._q.put_nowait((event_kind, message))
        except queue.Full:
            logger.warning("alert queue full; dropping %s alert", event_kind)

    def _run(self) -> None:
        while True:
            kind, message = self._q.get()
            try:
                self._dispatch(kind, message)
            except Exception:  # noqa: BLE001 - alerting must never crash the app
                logger.exception("failed to send %s alert", kind)
            finally:
                self._q.task_done()

    def _dispatch(self, kind: str, message: str) -> None:
        text = f"[door-camera] {message}"
        if self.cfg.webhook_url:
            requests.post(self.cfg.webhook_url, json={"text": text}, timeout=self.timeout)
        if self.cfg.email.get("to"):
            self._send_email(subject=f"door-camera: {kind}", body=message)

    def _send_email(self, subject: str, body: str) -> None:
        e = self.cfg.email
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = e.get("from", e.get("username", "door-camera@localhost"))
        to = e["to"]
        msg["To"] = ", ".join(to) if isinstance(to, list) else to
        msg.set_content(body)
        host = e.get("host", "localhost")
        port = int(e.get("port", 587))
        with smtplib.SMTP(host, port, timeout=self.timeout) as s:
            if e.get("starttls", True):
                s.starttls()
            if e.get("username"):
                s.login(e["username"], e.get("password", ""))
            s.send_message(msg)
