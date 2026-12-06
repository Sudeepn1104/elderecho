"""Tests for Fix 1: _wait_verdict/_wait_decision keep waiting when call is active."""
import asyncio
import pytest
from unittest.mock import patch

import backend.main as main


@pytest.fixture(autouse=True)
def reset_state():
    orig_calls     = dict(main.calls)
    orig_incidents = list(main.incidents)
    orig_running   = main._incident_running
    orig_active    = main._active_incident
    orig_task      = main._escalation_task
    main.incidents.clear()
    yield
    main.calls.clear()
    main.calls.update(orig_calls)
    main.incidents.clear()
    main.incidents.extend(orig_incidents)
    main._incident_running = orig_running
    main._active_incident  = orig_active
    main._escalation_task  = orig_task


# ── unit: _wait_verdict ───────────────────────────────────────────────────────

def test_wait_verdict_answered_call_keeps_waiting():
    """When call is active, _wait_verdict must wait past ring_timeout for the verdict."""
    async def run():
        orig_sleep = asyncio.sleep
        async def fast_sleep(n): await orig_sleep(0)

        call_id = "tv-active"
        main.calls[call_id] = {"call_id": call_id, "status": "active", "verdict": None}

        # patch.object raises AttributeError if TALK_SECONDS does not exist
        with patch("asyncio.sleep", fast_sleep), \
             patch.object(main, "TALK_SECONDS", 10):
            task = asyncio.create_task(main._wait_verdict(call_id, 2))  # ring_timeout=2

            # Exhaust more than ring_timeout ticks — old code would already return None
            for _ in range(6):
                await orig_sleep(0)

            assert not task.done(), \
                "BUG: _wait_verdict must NOT time out while call is active"

            # Arrive verdict after ring_timeout passed
            main.calls[call_id]["verdict"] = "ok"
            result = await asyncio.wait_for(task, timeout=0.5)

        assert result == "ok", f"Expected 'ok' but got {result!r}"

    asyncio.run(run())


def test_wait_verdict_unanswered_call_still_times_out():
    """An unanswered (ringing) call must still time out after ring_timeout."""
    async def run():
        orig_sleep = asyncio.sleep
        async def fast_sleep(n): await orig_sleep(0)

        call_id = "tv-ringing"
        main.calls[call_id] = {"call_id": call_id, "status": "ringing", "verdict": None}

        with patch("asyncio.sleep", fast_sleep), \
             patch.object(main, "TALK_SECONDS", 10):
            task = asyncio.create_task(main._wait_verdict(call_id, 2))

            # Exhaust ring_timeout — call never became active
            for _ in range(8):
                await orig_sleep(0)

            result = await asyncio.wait_for(task, timeout=0.5)

        assert result is None, f"Expected None for unanswered call, got {result!r}"

    asyncio.run(run())


# ── unit: _wait_decision ──────────────────────────────────────────────────────

def test_wait_decision_answered_call_keeps_waiting():
    """When call is active, _wait_decision must wait past ring_timeout for the decision."""
    async def run():
        orig_sleep = asyncio.sleep
        async def fast_sleep(n): await orig_sleep(0)

        call_id = "td-active"
        main.calls[call_id] = {"call_id": call_id, "status": "active", "decision": None}

        with patch("asyncio.sleep", fast_sleep), \
             patch.object(main, "TALK_SECONDS", 10):
            task = asyncio.create_task(main._wait_decision(call_id, 2))

            for _ in range(6):
                await orig_sleep(0)

            assert not task.done(), \
                "BUG: _wait_decision must NOT time out while call is active"

            main.calls[call_id]["decision"] = "coming"
            result = await asyncio.wait_for(task, timeout=0.5)

        assert result == "coming", f"Expected 'coming' but got {result!r}"

    asyncio.run(run())


def test_wait_decision_unanswered_call_still_times_out():
    """An unanswered (ringing) contact call must still time out after ring_timeout."""
    async def run():
        orig_sleep = asyncio.sleep
        async def fast_sleep(n): await orig_sleep(0)

        call_id = "td-ringing"
        main.calls[call_id] = {"call_id": call_id, "status": "ringing", "decision": None}

        with patch("asyncio.sleep", fast_sleep), \
             patch.object(main, "TALK_SECONDS", 10):
            task = asyncio.create_task(main._wait_decision(call_id, 2))

            for _ in range(8):
                await orig_sleep(0)

            result = await asyncio.wait_for(task, timeout=0.5)

        assert result is None, f"Expected None for unanswered call, got {result!r}"

    asyncio.run(run())


# ── integration: elder answers (already active) → verdict received late → ok ──

def test_elder_active_call_verdict_received_late_resolves_ok():
    """An already-active elder call must still resolve ok when verdict arrives after many ticks."""
    async def run():
        orig_sleep = asyncio.sleep
        async def fast_sleep(n): await orig_sleep(0)

        created_calls = []

        async def mock_hk(target, purpose, incident_id=None, **kwargs):
            call_id = f"mock-{purpose}-{len(created_calls)}"
            rec = {"call_id": call_id, "status": "active",  # call already answered
                   "verdict": None, "decision": None,
                   "incident_id": incident_id, "target": target, "purpose": purpose}
            main.calls[call_id] = rec
            created_calls.append(rec)
            return rec

        from unittest.mock import AsyncMock
        with patch("asyncio.sleep", fast_sleep), \
             patch.object(main, "TALK_SECONDS", 20), \
             patch.object(main, "CHECK_SECONDS", 2), \
             patch.object(main, "_hk_start_call", mock_hk), \
             patch.object(main, "_persist_incident", lambda i: None), \
             patch.object(main, "_persist_call", lambda c: None), \
             patch.object(main, "_twilio_notify", AsyncMock(return_value=None)):

            task = asyncio.create_task(main._escalate("Fall detected", "fall"))
            main._escalation_task = task

            # Let escalation start and reach Phase 2 (call is already active)
            for _ in range(4):
                await orig_sleep(0)

            assert created_calls, "escalation must have started a call"
            ec_id = created_calls[0]["call_id"]

            # Many more ticks pass (simulating "long" call) — task must still be running
            for _ in range(6):
                await orig_sleep(0)

            assert not task.done(), \
                "BUG: escalation task must still be running during an active call"

            # NOW set the verdict (after CHECK_SECONDS+extra ticks have passed)
            main.calls[ec_id]["verdict"] = "ok"

            try:
                await asyncio.wait_for(task, timeout=1.0)
            except asyncio.TimeoutError:
                pass

        assert main.incidents, "incident must have been created"
        inc = main.incidents[-1]  # most recently created
        assert inc.get("resolved"), "incident must be resolved"
        timeline_texts = [e.get("text", "") for e in inc.get("timeline", [])]
        assert any("okay" in t.lower() or "confirmed" in t.lower() for t in timeline_texts), \
            f"incident must resolve 'okay'; timeline: {timeline_texts}"
        assert not any("didn't answer" in t for t in timeline_texts), \
            f"must not have 'didn't answer'; timeline: {timeline_texts}"
        family_calls = [c for c in created_calls if c.get("purpose") == "family_alert"]
        assert not family_calls, f"must have no family calls; created: {created_calls}"

    asyncio.run(run())


def test_family_active_call_decision_received_late_resolves_coming():
    """Family call already active; decision 'coming' received after RING_SECONDS passes."""
    async def run():
        orig_sleep = asyncio.sleep
        async def fast_sleep(n): await orig_sleep(0)

        created_calls = []
        call_counter  = [0]

        async def mock_hk(target, purpose, incident_id=None, **kwargs):
            cid = f"mock-{purpose}-{call_counter[0]}"
            call_counter[0] += 1
            # Elder calls: immediately end (no answer) → escalate to contacts quickly
            # Contact calls: already active so decision can arrive late
            if purpose == "emergency_check":
                status = "ended"
            else:
                status = "active"
            rec = {"call_id": cid, "status": status,
                   "verdict": None, "decision": None,
                   "incident_id": incident_id, "target": target, "purpose": purpose}
            main.calls[cid] = rec
            created_calls.append(rec)
            return rec

        from unittest.mock import AsyncMock
        with patch("asyncio.sleep", fast_sleep), \
             patch.object(main, "TALK_SECONDS", 20), \
             patch.object(main, "CHECK_SECONDS", 2), \
             patch.object(main, "RING_SECONDS", 2), \
             patch.object(main, "_hk_start_call", mock_hk), \
             patch.object(main, "_persist_incident", lambda i: None), \
             patch.object(main, "_persist_call", lambda c: None), \
             patch.object(main, "_twilio_notify", AsyncMock(return_value=None)):

            task = asyncio.create_task(main._escalate("Fall detected", "fall"))
            main._escalation_task = task

            # Give enough yields for elder calls (end immediately) + first contact Phase 2 start
            for _ in range(6):
                await orig_sleep(0)

            family_calls = [c for c in created_calls if c.get("purpose") == "family_alert"]
            assert family_calls, \
                f"escalation must have reached a family call; created: {created_calls}"

            fc_id = family_calls[0]["call_id"]

            # Simulate a long call — task must still be running
            for _ in range(6):
                await orig_sleep(0)

            assert not task.done(), \
                "BUG: escalation task must still be running while family call is active"

            # Decision arrives after RING_SECONDS+extra ticks
            main.calls[fc_id]["decision"] = "coming"

            try:
                await asyncio.wait_for(task, timeout=1.0)
            except asyncio.TimeoutError:
                pass

        assert main.incidents, "incident must have been created"
        inc = main.incidents[-1]
        assert inc.get("resolved"), "incident must be resolved"
        timeline_texts = [e.get("text", "") for e in inc.get("timeline", [])]
        assert any("coming" in t.lower() for t in timeline_texts), \
            f"incident must reflect 'coming' decision; timeline: {timeline_texts}"

    asyncio.run(run())
