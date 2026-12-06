"""Tests for /api/device/event (and the /api/device/fall backward-compat alias)."""
import pytest
from unittest.mock import patch

import backend.main as main


@pytest.fixture(autouse=True)
def reset_state():
    orig_running = main._incident_running
    yield
    main._incident_running = orig_running


def _key_header(key=None):
    return {"X-Device-Key": key if key is not None else main.DEVICE_KEY}


# ── /api/device/event — happy paths ──────────────────────────────────────────

def test_event_fall_returns_200(client):
    """type=fall → 200 ok=True source=pendant."""
    main._incident_running = False
    async def noop(reason, source): pass
    with patch.object(main, "_escalate", new=noop):
        resp = client.post("/api/device/event", json={"type": "fall"}, headers=_key_header())
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["source"] == "pendant"
    assert body["type"] == "fall"


def test_event_sos_returns_200(client):
    """type=sos → 200 ok=True source=sos."""
    main._incident_running = False
    async def noop(reason, source): pass
    with patch.object(main, "_escalate", new=noop):
        resp = client.post("/api/device/event", json={"type": "sos"}, headers=_key_header())
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["source"] == "sos"
    assert body["type"] == "sos"


def test_event_ok_returns_200_no_escalation(client):
    """type=ok → 200 ok=True with no escalation triggered."""
    captured = []
    async def capture(reason, source): captured.append(source)
    with patch.object(main, "_escalate", new=capture):
        resp = client.post("/api/device/event", json={"type": "ok"}, headers=_key_header())
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert captured == [], "type=ok must not trigger _escalate"


def test_event_fall_triggers_pendant_source(client):
    """type=fall passes source='pendant' to _escalate."""
    main._incident_running = False
    captured = []
    async def capture(reason, source): captured.append(source)
    with patch.object(main, "_escalate", new=capture):
        client.post("/api/device/event", json={"type": "fall"}, headers=_key_header())
    assert captured == ["pendant"]


def test_event_sos_triggers_sos_source(client):
    """type=sos passes source='sos' to _escalate."""
    main._incident_running = False
    captured = []
    async def capture(reason, source): captured.append(source)
    with patch.object(main, "_escalate", new=capture):
        client.post("/api/device/event", json={"type": "sos"}, headers=_key_header())
    assert captured == ["sos"]


def test_event_sos_reason_contains_sos(client):
    """type=sos uses an SOS reason string, not 'Fall detected'."""
    main._incident_running = False
    reasons = []
    async def capture(reason, source): reasons.append(reason)
    with patch.object(main, "_escalate", new=capture):
        client.post("/api/device/event", json={"type": "sos"}, headers=_key_header())
    assert reasons and "SOS" in reasons[0]


# ── /api/device/event — validation ───────────────────────────────────────────

def test_event_unknown_type_returns_400(client):
    """Unknown type → 400."""
    resp = client.post("/api/device/event", json={"type": "bleep"}, headers=_key_header())
    assert resp.status_code == 400


def test_event_missing_type_returns_400(client):
    """Missing type field → 400."""
    resp = client.post("/api/device/event", json={}, headers=_key_header())
    assert resp.status_code == 400


# ── /api/device/event — auth ──────────────────────────────────────────────────

def test_event_wrong_key_returns_403(client):
    resp = client.post("/api/device/event", json={"type": "fall"}, headers=_key_header("wrong"))
    assert resp.status_code == 403


def test_event_missing_key_header_returns_403(client):
    resp = client.post("/api/device/event", json={"type": "fall"})
    assert resp.status_code == 403


def test_event_no_key_configured_returns_503(client, monkeypatch):
    monkeypatch.setattr(main, "DEVICE_KEY", "")
    resp = client.post("/api/device/event", json={"type": "fall"}, headers=_key_header(""))
    assert resp.status_code == 503


# ── /api/device/event — conflict ──────────────────────────────────────────────

def test_event_fall_409_when_incident_running(client):
    main._incident_running = True
    resp = client.post("/api/device/event", json={"type": "fall"}, headers=_key_header())
    assert resp.status_code == 409


def test_event_sos_409_when_incident_running(client):
    main._incident_running = True
    resp = client.post("/api/device/event", json={"type": "sos"}, headers=_key_header())
    assert resp.status_code == 409


def test_event_ok_200_even_when_incident_running(client):
    """type=ok (heartbeat) always succeeds regardless of incident state."""
    main._incident_running = True
    resp = client.post("/api/device/event", json={"type": "ok"}, headers=_key_header())
    assert resp.status_code == 200


# ── /api/device/fall alias — still works ─────────────────────────────────────

def test_device_fall_alias_correct_key_returns_200(client):
    """/api/device/fall alias: correct key + no incident → 200 ok=True source=pendant."""
    main._incident_running = False
    async def noop(reason, source): pass
    with patch.object(main, "_escalate", new=noop):
        resp = client.post("/api/device/fall", headers=_key_header())
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["source"] == "pendant"


def test_device_fall_alias_triggers_pendant_source(client):
    main._incident_running = False
    captured = []
    async def capture(reason, source): captured.append(source)
    with patch.object(main, "_escalate", new=capture):
        client.post("/api/device/fall", headers=_key_header())
    assert captured == ["pendant"]


def test_device_fall_alias_wrong_key_returns_403(client):
    resp = client.post("/api/device/fall", headers=_key_header("wrong"))
    assert resp.status_code == 403


def test_device_fall_alias_missing_key_returns_403(client):
    resp = client.post("/api/device/fall")
    assert resp.status_code == 403


def test_device_fall_alias_no_key_configured_returns_503(client, monkeypatch):
    monkeypatch.setattr(main, "DEVICE_KEY", "")
    resp = client.post("/api/device/fall", headers=_key_header(""))
    assert resp.status_code == 503


def test_device_fall_alias_409_when_incident_running(client):
    main._incident_running = True
    resp = client.post("/api/device/fall", headers=_key_header())
    assert resp.status_code == 409


# ── Fix 10a: X-Device-Secret header accepted as alias for X-Device-Key ───────

def test_event_x_device_secret_header_accepted(client):
    """X-Device-Secret is a backward-compat alias for X-Device-Key."""
    main._incident_running = False
    async def noop(reason, source): pass
    with patch.object(main, "_escalate", new=noop):
        resp = client.post(
            "/api/device/event", json={"type": "fall"},
            headers={"X-Device-Secret": main.DEVICE_KEY},
        )
    assert resp.status_code == 200


def test_device_fall_alias_x_device_secret_accepted(client):
    """/api/device/fall also accepts X-Device-Secret."""
    main._incident_running = False
    async def noop(reason, source): pass
    with patch.object(main, "_escalate", new=noop):
        resp = client.post("/api/device/fall", headers={"X-Device-Secret": main.DEVICE_KEY})
    assert resp.status_code == 200


# ── Fix 10b: type=ok closes active incident ───────────────────────────────────

def test_event_ok_closes_active_incident(client, monkeypatch):
    """type=ok must close the active incident (elder pressed OK on pendant)."""
    monkeypatch.setattr(main, "_persist_incident", lambda inc: None)
    monkeypatch.setattr(main, "_persist_call",     lambda call: None)
    main._active_incident  = {"id": "inc-ok-1", "status": "active",
                               "timeline": [], "steps": []}
    main._incident_running = True
    resp = client.post(
        "/api/device/event", json={"type": "ok"},
        headers={"X-Device-Key": main.DEVICE_KEY},
    )
    assert resp.status_code == 200
    assert main._active_incident is None
    assert main._incident_running is False


def test_event_ok_no_incident_still_200(client):
    """type=ok when no active incident still returns 200."""
    main._active_incident  = None
    main._incident_running = False
    resp = client.post(
        "/api/device/event", json={"type": "ok"},
        headers={"X-Device-Key": main.DEVICE_KEY},
    )
    assert resp.status_code == 200


# ── Demo endpoints still work (no regression) ────────────────────────────────

def test_demo_fall_still_works_after_device_endpoint(client):
    """/api/demo/fall must still return 200 (device endpoint must not shadow it)."""
    main._incident_running = False
    async def noop(reason, source): pass
    with patch.object(main, "_escalate", new=noop):
        resp = client.post("/api/demo/fall")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
