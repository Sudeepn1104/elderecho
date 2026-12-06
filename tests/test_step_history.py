"""Tests for Fix 2: incident step_history + dashboard chip uses timeline."""
from pathlib import Path
import asyncio
from unittest.mock import patch, AsyncMock

import pytest
import backend.main as main

WEB = Path(__file__).parent.parent / "web"


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    monkeypatch.setattr(main, "_persist_incident", lambda i: None)
    monkeypatch.setattr(main, "_persist_call",     lambda c: None)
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


import pytest


# ── backend: step_history is populated ───────────────────────────────────────

def test_incident_has_step_history_after_escalation():
    """Every step key set during escalation must appear in inc['step_history']."""
    async def run():
        orig_sleep = asyncio.sleep
        async def fast_sleep(n): await orig_sleep(0)

        main._incident_running = False
        main._active_incident  = None
        main._escalation_task  = None

        created_calls = []
        async def mock_hk(target, purpose, incident_id=None, **kwargs):
            call_id = f"sh-{purpose}-{len(created_calls)}"
            rec = {"call_id": call_id, "status": "ringing", "verdict": None,
                   "decision": None, "incident_id": incident_id,
                   "target": target, "purpose": purpose}
            main.calls[call_id] = rec
            created_calls.append(rec)
            return rec

        with patch("asyncio.sleep", fast_sleep), \
             patch.object(main, "TALK_SECONDS", 10), \
             patch.object(main, "CHECK_SECONDS", 2), \
             patch.object(main, "_hk_start_call", mock_hk), \
             patch.object(main, "_twilio_notify", AsyncMock(return_value=None)):

            task = asyncio.create_task(main._escalate("Fall detected", "fall"))
            main._escalation_task = task

            # Let emergency_check_1 start
            for _ in range(3):
                await orig_sleep(0)

            assert main._active_incident is not None
            inc = main._active_incident

            # incident must have step_history (Fails before Fix 2)
            assert "step_history" in inc, \
                "incident must have 'step_history' key; fix the backend to track visited steps"

            ec_calls = [c for c in created_calls if "emergency_check" in c.get("purpose", "")]
            if ec_calls:
                main.calls[ec_calls[0]["call_id"]]["verdict"] = "ok"
                main.calls[ec_calls[0]["call_id"]]["status"] = "active"

            try:
                await asyncio.wait_for(task, timeout=0.5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass

            assert "emergency_check_1" in inc.get("step_history", []), \
                f"step_history must include 'emergency_check_1'; got {inc.get('step_history')}"

        for c in created_calls:
            main.calls.pop(c["call_id"], None)
        main.incidents.clear()

    asyncio.run(run())


def test_step_history_only_records_steps_that_ran():
    """step_history must not contain steps that were skipped."""
    async def run():
        orig_sleep = asyncio.sleep
        async def fast_sleep(n): await orig_sleep(0)

        main._incident_running = False
        main._active_incident  = None
        main._escalation_task  = None

        created_calls = []
        async def mock_hk(target, purpose, incident_id=None, **kwargs):
            call_id = f"sh2-{purpose}-{len(created_calls)}"
            rec = {"call_id": call_id, "status": "active", "verdict": None,
                   "decision": None, "incident_id": incident_id}
            main.calls[call_id] = rec
            created_calls.append(rec)
            return rec

        with patch("asyncio.sleep", fast_sleep), \
             patch.object(main, "TALK_SECONDS", 10), \
             patch.object(main, "CHECK_SECONDS", 2), \
             patch.object(main, "_hk_start_call", mock_hk), \
             patch.object(main, "_twilio_notify", AsyncMock(return_value=None)):

            task = asyncio.create_task(main._escalate("Fall detected", "fall"))
            main._escalation_task = task

            for _ in range(3):
                await orig_sleep(0)

            assert main._active_incident is not None
            inc = main._active_incident

            # Elder answers on first attempt → resolve immediately
            if created_calls:
                main.calls[created_calls[0]["call_id"]]["verdict"] = "ok"

            try:
                await asyncio.wait_for(task, timeout=0.5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass

            sh = inc.get("step_history", [])
            # emergency_check_2 must NOT be in history (elder resolved on attempt 1)
            assert "emergency_check_2" not in sh, \
                f"emergency_check_2 must NOT appear in step_history when elder resolved on attempt 1; got {sh}"

        for c in created_calls:
            main.calls.pop(c["call_id"], None)
        main.incidents.clear()

    asyncio.run(run())


# ── frontend: dashboard renderLadder uses step_history ───────────────────────

def test_dashboard_uses_step_history_for_done_chips():
    """dashboard.html renderLadder must use step_history, not just position."""
    html = (WEB / "dashboard.html").read_text(encoding="utf-8")
    assert "step_history" in html, \
        "dashboard.html must use inc.step_history to determine done step chips"


def test_dashboard_no_simple_position_done():
    """dashboard.html must not mark chips done purely by position (i < idx)."""
    html = (WEB / "dashboard.html").read_text(encoding="utf-8")
    assert "i < idx" not in html, \
        "dashboard.html must not use simple position-based (i < idx) done detection"
