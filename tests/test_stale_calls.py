"""Tests for Fix 3: stale calls expire when incident resolves/closes; poll filters by active incident."""
import pytest
from unittest.mock import patch

import backend.main as main


@pytest.fixture(autouse=True)
def reset_incident_state(monkeypatch):
    orig_active  = main._active_incident
    orig_running = main._incident_running
    orig_calls   = dict(main.calls)
    monkeypatch.setattr(main, "_persist_incident", lambda inc: None)
    monkeypatch.setattr(main, "_persist_call",     lambda call: None)
    yield
    main._active_incident  = orig_active
    main._incident_running = orig_running
    main.calls.clear()
    main.calls.update(orig_calls)


def _ringing(call_id, target, incident_id=None):
    r = {
        "call_id":     call_id,
        "target":      target,
        "status":      "ringing",
        "token":       "test-token",
        "created_at":  main._now(),
        "purpose":     "emergency_check",
        "transcript":  [],
    }
    if incident_id is not None:
        r["incident_id"] = incident_id
    return r


# ── _expire_incident_calls helper ─────────────────────────────────────────────

def test_expire_incident_calls_function_exists():
    assert callable(getattr(main, "_expire_incident_calls", None))


def test_expire_incident_calls_sets_expired():
    main.calls["c1"] = _ringing("c1", "parent", "inc-5")
    main.calls["c2"] = {**_ringing("c2", "parent", "inc-5"), "status": "active"}
    main.calls["c3"] = _ringing("c3", "parent", "inc-other")  # different incident

    main._expire_incident_calls("inc-5")

    assert main.calls["c1"]["status"] == "expired"
    assert main.calls["c2"]["status"] == "expired"
    assert main.calls["c3"]["status"] == "ringing"  # untouched


# ── poll returns null for incidents that ended ─────────────────────────────────

def test_poll_returns_null_for_incident_call_when_no_active_incident(client):
    """A ringing call with an incident_id must not surface if _active_incident is None."""
    main._active_incident  = None
    main._incident_running = False
    main.calls["c10"] = _ringing("c10", "parent", "inc-99")

    poll = client.get("/api/poll/parent").json()
    assert poll["call"] is None


def test_poll_returns_null_after_incident_close(client):
    """After incident_close(), poll/parent returns call=None."""
    inc = {"id": "inc-1", "status": "active", "timeline": [], "steps": [],
           "resolved": False, "reason": "Fall detected"}
    main._active_incident  = inc
    main._incident_running = True
    main.calls["c20"] = _ringing("c20", "parent", "inc-1")

    resp = client.post("/api/incident/close")
    assert resp.status_code == 200
    assert client.get("/api/poll/parent").json()["call"] is None


def test_poll_returns_null_for_contact_after_incident_close(client):
    """After incident_close(), contact poll also returns call=None."""
    inc = {"id": "inc-2", "status": "active", "timeline": [], "steps": [],
           "resolved": False, "reason": "Fall detected"}
    main._active_incident  = inc
    main._incident_running = True
    main.calls["c21"] = _ringing("c21", "ravi-rao", "inc-2")

    client.post("/api/incident/close")
    assert client.get("/api/poll/ravi-rao").json()["call"] is None


def test_poll_returns_null_for_wrong_incident(client):
    """A call from an older incident does not surface even if _active_incident is set."""
    inc = {"id": "inc-new", "status": "active", "timeline": [], "steps": [],
           "resolved": False, "reason": "Fall detected"}
    main._active_incident  = inc
    main._incident_running = True
    main.calls["c30"] = _ringing("c30", "parent", "inc-old")  # belongs to a different incident

    assert client.get("/api/poll/parent").json()["call"] is None


# ── checkin calls (no incident_id) still surface while fresh ──────────────────

def test_poll_surfaces_fresh_checkin_without_incident(client):
    """A ringing checkin call (no incident_id) must still surface while fresh."""
    main._active_incident  = None
    main._incident_running = False
    main.calls["c40"] = _ringing("c40", "parent")  # no incident_id

    poll = client.get("/api/poll/parent").json()
    assert poll["call"] is not None


# ── incident_close expires calls ──────────────────────────────────────────────

def test_incident_close_expires_in_progress_calls(client):
    """incident_close must expire both ringing AND active/in_progress calls."""
    inc = {"id": "inc-3", "status": "active", "timeline": [], "steps": [],
           "resolved": False, "reason": "Fall detected"}
    main._active_incident  = inc
    main._incident_running = True
    main.calls["c50"] = _ringing("c50", "parent", "inc-3")
    main.calls["c51"] = {**_ringing("c51", "ravi", "inc-3"), "status": "active"}

    client.post("/api/incident/close")
    assert main.calls["c50"]["status"] == "expired"
    assert main.calls["c51"]["status"] == "expired"
