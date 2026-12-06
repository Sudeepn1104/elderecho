"""Failing tests for Fix 3: /api/checkin 409 + /api/poll priority."""
import pytest
from fastapi.testclient import TestClient

import backend.main as main

client = TestClient(main.app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    monkeypatch.setattr(main, "_persist_incident", lambda i: None)
    monkeypatch.setattr(main, "_persist_call",     lambda c: None)
    orig_running = main._incident_running
    orig_active  = main._active_incident
    orig_calls   = dict(main.calls)
    yield
    main._incident_running = orig_running
    main._active_incident  = orig_active
    main.calls.clear()
    main.calls.update(orig_calls)


def test_checkin_returns_409_during_emergency():
    """POST /api/checkin must return 409 while an incident is active."""
    main._incident_running = True
    r = client.post("/api/checkin")
    assert r.status_code == 409, f"Expected 409, got {r.status_code}: {r.text}"
    body = r.json()
    assert "emergency" in str(body).lower() or "progress" in str(body).lower(), (
        f"Response must mention emergency/progress; got {body}"
    )


def test_checkin_allowed_when_no_emergency():
    """POST /api/checkin must NOT return 409 when no incident is running."""
    main._incident_running = False
    # Will fail 500 (no HEYKOALA key) but NOT 409
    r = client.post("/api/checkin")
    assert r.status_code != 409, f"Should not return 409 when idle; got {r.status_code}"


def test_poll_prefers_emergency_check_over_checkin():
    """/api/poll must return the emergency_check call when both a checkin and
    emergency_check are ringing for the same target."""
    import datetime, uuid
    now = datetime.datetime.utcnow().isoformat() + "Z"
    inc_id = str(uuid.uuid4())
    main._active_incident = {"id": inc_id, "reason": "Fall detected"}

    checkin_id = "poll-ci-001"
    emergency_id = "poll-ec-001"

    main.calls[checkin_id] = {
        "call_id": checkin_id, "target": "parent", "purpose": "checkin",
        "status": "ringing", "token": "tok-ci", "created_at": now,
        "incident_id": None,
    }
    main.calls[emergency_id] = {
        "call_id": emergency_id, "target": "parent", "purpose": "emergency_check",
        "status": "ringing", "token": "tok-ec", "created_at": now,
        "incident_id": inc_id,
    }

    r = client.get("/api/poll/parent")
    assert r.status_code == 200
    data = r.json()
    call = data.get("call")
    assert call is not None, "Must return a ringing call"
    assert call.get("purpose") == "emergency_check", (
        f"Must prefer emergency_check over checkin; got purpose={call.get('purpose')!r}"
    )
