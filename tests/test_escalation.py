"""Tests for escalation endpoints and double-fall guard."""
import uuid
from unittest.mock import AsyncMock, patch, MagicMock
import pytest

import backend.main as main


@pytest.fixture(autouse=True)
def reset_incident_state():
    """Restore global incident state after each test."""
    orig_running  = main._incident_running
    orig_active   = main._active_incident
    orig_calls    = dict(main.calls)
    orig_incidents = list(main.incidents)
    yield
    main._incident_running = orig_running
    main._active_incident  = orig_active
    main.calls.clear()
    main.calls.update(orig_calls)
    main.incidents.clear()
    main.incidents.extend(orig_incidents)


@pytest.fixture
def mock_hk():
    """Replace _hk_start_call with a coroutine that returns a fake ringing record."""
    async def fake_start(target, purpose, incident_id=None, attempt=1):
        cid = str(uuid.uuid4())
        rec = {
            "call_id": cid, "id": cid,
            "purpose": purpose, "target": target,
            "incident_id": incident_id, "attempt": attempt,
            "status": "ringing", "verdict": "ok", "decision": None,
            "token": "fake-token", "room_name": "fake-room",
            "created_at": main._now(), "transcript": [], "context": {},
            "lang": "en",
        }
        main.calls[cid] = rec
        return rec

    with patch.object(main, "_hk_start_call", side_effect=fake_start):
        yield


# ── simulate_fall ─────────────────────────────────────────────────────────────

def test_simulate_fall_returns_200(client, mock_hk):
    main._incident_running = False
    resp = client.post("/api/incident/simulate_fall")
    assert resp.status_code == 200
    assert resp.json().get("ok") is True


def test_simulate_fall_while_running_returns_409(client):
    """Second trigger while incident is active must be rejected with 409."""
    main._incident_running = True
    resp = client.post("/api/incident/simulate_fall")
    assert resp.status_code == 409


def test_demo_fall_while_running_returns_409(client):
    main._incident_running = True
    resp = client.post("/api/demo/fall")
    assert resp.status_code == 409


# ── poll token guarantee ──────────────────────────────────────────────────────

def test_hk_start_call_record_has_token(mock_hk):
    """After _hk_start_call succeeds the record must carry a token so poll can deliver it."""
    import asyncio
    rec = asyncio.get_event_loop().run_until_complete(
        main._hk_start_call("parent", "checkin")
    )
    assert rec["token"], "_hk_start_call must return a record with a non-empty token"
    assert rec["status"] == "ringing"


# ── tool endpoint validation ──────────────────────────────────────────────────

def test_report_status_invalid_level_returns_json_error(client):
    cid = str(uuid.uuid4())
    main.calls[cid] = {
        "call_id": cid, "id": cid, "purpose": "emergency_check",
        "target": "parent", "status": "ringing", "verdict": None,
    }
    resp = client.post(f"/tools/{cid}/report_status",
                       json={"level": "badinput", "reason": "test"},
                       headers={"Authorization": f"Bearer {main.TOOL_SECRET}"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "invalid level" in body["error"].lower()


def test_report_status_missing_call_returns_json_error(client):
    resp = client.post("/tools/nonexistent/report_status",
                       json={"level": "ok", "reason": "test"},
                       headers={"Authorization": f"Bearer {main.TOOL_SECRET}"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False


def test_set_language_invalid_lang_returns_json_error(client):
    cid = str(uuid.uuid4())
    main.calls[cid] = {
        "call_id": cid, "id": cid, "purpose": "checkin",
        "target": "parent", "status": "ringing",
    }
    resp = client.post(f"/tools/{cid}/set_language",
                       json={"language": "fr"},
                       headers={"Authorization": f"Bearer {main.TOOL_SECRET}"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "kn" in body["error"] or "en" in body["error"]
