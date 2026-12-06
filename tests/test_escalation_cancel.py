"""Tests for Fix A: escalation task stored and cancelled on incident close."""
import asyncio
import pytest
from unittest.mock import patch, AsyncMock

import backend.main as main


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    monkeypatch.setattr(main, "_persist_incident", lambda i: None)
    monkeypatch.setattr(main, "_persist_call",     lambda c: None)
    orig_running = main._incident_running
    orig_active  = main._active_incident
    yield
    main._incident_running = orig_running
    main._active_incident  = orig_active
    # Clean up any dangling task
    task = getattr(main, "_escalation_task", None)
    if task and not task.done():
        task.cancel()


# ── mechanism: task is stored ─────────────────────────────────────────────────

def test_simulate_fall_stores_escalation_task(client):
    """simulate_fall must store the asyncio.Task in _escalation_task."""
    main._incident_running = False
    main._active_incident  = None

    async def slow(reason, source):
        await asyncio.sleep(1000)

    with patch.object(main, "_escalate", slow):
        resp = client.post("/api/incident/simulate_fall")

    assert resp.status_code == 200
    assert main._escalation_task is not None          # AttributeError before Fix A


def test_demo_fall_stores_escalation_task(client):
    """demo_fall must also store the task."""
    main._incident_running = False
    main._active_incident  = None

    async def slow(reason, source):
        await asyncio.sleep(1000)

    with patch.object(main, "_escalate", slow):
        resp = client.post("/api/demo/fall")

    assert resp.status_code == 200
    assert main._escalation_task is not None


def test_device_fall_stores_escalation_task(client):
    """/api/device/event type=fall must store the task."""
    main._incident_running = False
    main._active_incident  = None

    async def slow(reason, source):
        await asyncio.sleep(1000)

    with patch.object(main, "_escalate", slow):
        resp = client.post(
            "/api/device/event", json={"type": "fall"},
            headers={"X-Device-Key": main.DEVICE_KEY},
        )

    assert resp.status_code == 200
    assert main._escalation_task is not None


# ── mechanism: task is cancelled on close ────────────────────────────────────

def test_incident_close_cancels_escalation_task(client):
    """incident_close must cancel and clear _escalation_task."""
    main._incident_running = False
    main._active_incident  = None

    async def slow(reason, source):
        await asyncio.sleep(1000)

    with patch.object(main, "_escalate", slow):
        client.post("/api/incident/simulate_fall")

    task = main._escalation_task          # AttributeError before Fix A
    assert task is not None

    client.post("/api/incident/close")

    assert main._escalation_task is None  # cleared
    assert task.done()                    # cancelled or finished


def test_device_ok_cancels_escalation_task(client):
    """type=ok (elder pressed pendant OK) must also cancel _escalation_task."""
    main._incident_running = False
    main._active_incident  = None

    async def slow(reason, source):
        await asyncio.sleep(1000)

    with patch.object(main, "_escalate", slow):
        client.post("/api/incident/simulate_fall")

    task = main._escalation_task
    assert task is not None

    client.post(
        "/api/device/event", json={"type": "ok"},
        headers={"X-Device-Key": main.DEVICE_KEY},
    )

    assert task.done(), "escalation task must be done after type=ok"


# ── behaviour: no new calls or timeline entries after close ───────────────────

def test_close_stops_escalation_no_new_calls():
    """After close, no Calling/ambulance entries appear in the incident timeline."""

    async def run():
        main._incident_running = False
        main._active_incident  = None
        main._escalation_task  = None  # AttributeError before Fix A

        calls_made = []

        async def mock_hk(target, purpose, incident_id=None, **kwargs):
            call_id = f"mock-{len(calls_made)}"
            calls_made.append((target, purpose))
            main.calls[call_id] = {
                "call_id": call_id, "status": "ringing",
                "target": target, "purpose": purpose, "incident_id": incident_id,
            }
            return {"call_id": call_id, "token": "tok", "room_name": "r"}

        async def slow_verdict(call_id, timeout):
            await asyncio.sleep(1000)
            return None

        async def slow_decision(call_id, timeout):
            await asyncio.sleep(1000)
            return None

        with patch.object(main, "_hk_start_call",   mock_hk), \
             patch.object(main, "_wait_verdict",     slow_verdict), \
             patch.object(main, "_wait_decision",    slow_decision), \
             patch.object(main, "_persist_incident", lambda i: None), \
             patch.object(main, "_persist_call",     lambda c: None), \
             patch.object(main, "_twilio_notify",    AsyncMock(return_value=None)):

            # Start escalation
            task = asyncio.create_task(main._escalate("Fall detected", "fall"))
            main._escalation_task = task  # would be set by route handler after Fix A

            # Yield so _escalate starts and blocks on first await
            await asyncio.sleep(0)
            await asyncio.sleep(0)

            assert main._active_incident is not None, "_escalate must set _active_incident"
            inc = main._active_incident

            calls_at_close     = len(calls_made)
            timeline_at_close  = len(inc.get("timeline", []))

            # Simulate incident_close behaviour
            at = "2026-01-01T00:00:00Z"
            main._expire_incident_calls(inc["id"])
            inc["status"]    = "resolved"
            inc["resolved"]  = True
            inc["ended_at"]  = at
            inc["outcome"]   = "manually_closed"
            inc["timeline"].append({"at": at, "text": "Manually closed by operator"})
            main._active_incident  = None
            main._incident_running = False
            task.cancel()
            main._escalation_task  = None

            # Let cancellation propagate
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=0.5)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass

        # No new calls after close
        new_calls = calls_made[calls_at_close:]
        assert new_calls == [], f"Calls created after close: {new_calls}"

        # No Calling / ambulance entries after the close entry in timeline
        timeline_after = inc["timeline"][timeline_at_close + 1:]
        bad = [e for e in timeline_after
               if "Calling" in e.get("text", "")
               or "ambulance" in e.get("text", "").lower()]
        assert not bad, f"Unexpected timeline entries after close: {bad}"

        # Clean up mock calls
        for k in list(main.calls.keys()):
            if k.startswith("mock-"):
                del main.calls[k]

    asyncio.run(run())
