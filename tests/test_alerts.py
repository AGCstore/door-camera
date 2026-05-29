from door_camera.alerts import AlertConfig, Notifier


def test_disabled_when_no_destination():
    n = Notifier(AlertConfig.from_dict({}))
    assert n.cfg.enabled is False
    n.notify("ring", "hi")  # no-op, must not raise


def test_webhook_alert_dispatched(monkeypatch):
    sent = []
    monkeypatch.setattr(
        "door_camera.alerts.requests.post",
        lambda url, json, timeout: sent.append((url, json)),
    )
    n = Notifier(AlertConfig.from_dict({"webhook_url": "http://hook", "throttle_seconds": 0}))
    n.notify("unknown", "Unknown person seen.")
    n._q.join()
    assert len(sent) == 1
    assert sent[0][0] == "http://hook"
    assert "Unknown person" in sent[0][1]["text"]


def test_event_type_filtering(monkeypatch):
    sent = []
    monkeypatch.setattr(
        "door_camera.alerts.requests.post",
        lambda url, json, timeout: sent.append(json),
    )
    n = Notifier(AlertConfig.from_dict({
        "webhook_url": "http://hook", "on_ring": False, "throttle_seconds": 0,
    }))
    n.notify("ring", "ring!")     # disabled -> dropped
    n.notify("unknown", "face!")  # enabled
    n._q.join()
    assert len(sent) == 1
    assert "face!" in sent[0]["text"]


def test_throttle_suppresses_duplicates(monkeypatch):
    sent = []
    monkeypatch.setattr(
        "door_camera.alerts.requests.post",
        lambda url, json, timeout: sent.append(json),
    )
    n = Notifier(AlertConfig.from_dict({"webhook_url": "http://hook", "throttle_seconds": 300}))
    n.notify("unknown", "a", throttle_key="k")
    n.notify("unknown", "b", throttle_key="k")  # throttled
    n._q.join()
    assert len(sent) == 1


def test_unlock_denied_always_alerts(monkeypatch):
    sent = []
    monkeypatch.setattr(
        "door_camera.alerts.requests.post",
        lambda url, json, timeout: sent.append(json),
    )
    n = Notifier(AlertConfig.from_dict({
        "webhook_url": "http://hook", "on_ring": False, "on_unknown": False,
        "on_unlock": False, "throttle_seconds": 0,
    }))
    n.notify("unlock_denied", "bad token")
    n._q.join()
    assert len(sent) == 1
