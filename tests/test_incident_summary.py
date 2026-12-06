"""Failing test for Fix 6: incident_close() sets incident['summary']."""
import pytest
from fastapi.testclient import TestClient

import backend.main as main

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    monkeypatch.setattr(main, "_persist_incident", lambda i: None)
    orig_running = main._incident_running
    orig_active  = main._active_incident
    orig_task    = main._escalation_task
    orig_incs    = list(main.incidents)
    yield
    main._incident_running = orig_running
    main._active_incident  = orig_active
    main._escalation_task  = orig_task
    main.incidents.clear()
    main.incidents.extend(orig_incs)


def test_incident_close_sets_summary():
    """POST /api/incident/close must set inc['summary'] so /api/summary never returns null."""
    import uuid
    inc_id = str(uuid.uuid4())
    inc = {
        "id":         inc_id,
        "reason":     "Fall detected",
        "started_at": "2026-01-01T10:00:00Z",
        "steps":      [{"time": "2026-01-01T10:00:00Z", "text": "Fall detected (demo trigger)"}],
        "timeline":   [],
        "resolved":   False,
        "summary":    None,
        "outcome":    None,
        "ended_at":   None,
        "status":     "active",
    }
    main.incidents.append(inc)
    main._active_incident  = inc
    main._incident_running = True

    r = client.post("/api/incident/close")
    assert r.status_code == 200

    assert inc.get("summary"), (
        "incident_close() must set inc['summary']; got None/empty"
    )


def test_summary_endpoint_never_null_after_close():
    """GET /api/summary must not return null after an incident is manually closed."""
    import uuid
    inc_id = str(uuid.uuid4())
    inc = {
        "id":         inc_id,
        "reason":     "Fall detected",
        "started_at": "2026-01-01T10:00:00Z",
        "steps":      [{"time": "2026-01-01T10:00:00Z", "text": "Fall detected (demo trigger)"}],
        "timeline":   [],
        "resolved":   False,
        "summary":    None,
        "outcome":    None,
        "ended_at":   None,
        "status":     "active",
    }
    main.incidents.append(inc)
    main._active_incident  = inc
    main._incident_running = True

    client.post("/api/incident/close")

    r = client.get("/api/summary")
    assert r.status_code == 200
    body = r.json()
    summary = body.get("summary", "")
    assert summary and summary != "Incident resolved.", (
        f"summary must be a real string after close; got: {summary!r}"
    )
