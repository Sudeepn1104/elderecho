"""Failing tests for Fix 4: SOS skips elder calls and goes straight to contacts."""
import asyncio
import pytest
from unittest.mock import patch, AsyncMock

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


def test_sos_skips_elder_calls():
    """SOS source must skip emergency_check calls and go directly to family contacts."""
    async def run():
        orig_sleep = asyncio.sleep
        async def fast_sleep(n): await orig_sleep(0)

        created_calls = []
        call_counter  = [0]

        async def mock_hk(target, purpose, incident_id=None, **kwargs):
            cid = f"mock-{purpose}-{call_counter[0]}"
            call_counter[0] += 1
            rec = {"call_id": cid, "status": "active",
                   "verdict": None, "decision": None,
                   "incident_id": incident_id, "target": target, "purpose": purpose}
            main.calls[cid] = rec
            created_calls.append(rec)
            return rec

        with patch("asyncio.sleep", fast_sleep), \
             patch.object(main, "TALK_SECONDS", 10), \
             patch.object(main, "CHECK_SECONDS", 2), \
             patch.object(main, "_hk_start_call", mock_hk), \
             patch.object(main, "_persist_incident", lambda i: None), \
             patch.object(main, "_persist_call",     lambda c: None), \
             patch.object(main, "_twilio_notify", AsyncMock(return_value=None)):

            task = asyncio.create_task(main._escalate("SOS triggered", "sos"))
            main._escalation_task = task

            # Give escalation enough ticks to start calling contacts
            for _ in range(6):
                await orig_sleep(0)

            # Set decision on first family call if any
            family_calls = [c for c in created_calls if c.get("purpose") == "family_alert"]
            if family_calls:
                main.calls[family_calls[0]["call_id"]]["decision"] = "coming"

            try:
                await asyncio.wait_for(task, timeout=1.0)
            except asyncio.TimeoutError:
                pass

        elder_calls = [c for c in created_calls if c.get("purpose") == "emergency_check"]
        assert not elder_calls, (
            f"SOS must NOT create emergency_check calls; got: {elder_calls}"
        )

        assert main.incidents, "Incident must have been created"
        inc = main.incidents[-1]
        timeline_texts = [e.get("text", "") for e in inc.get("timeline", [])]
        assert any("sos" in t.lower() for t in timeline_texts), (
            f"Timeline must mention SOS; got: {timeline_texts}"
        )
        assert not any("asking" in t.lower() and "/2)" in t for t in timeline_texts), (
            f"Timeline must not have 'Asking X (N/2)' entries for SOS; got: {timeline_texts}"
        )

    asyncio.run(run())


def test_sos_timeline_has_sos_step():
    """SOS incident timeline must include a 'SOS pressed' or similar message."""
    async def run():
        orig_sleep = asyncio.sleep
        async def fast_sleep(n): await orig_sleep(0)

        created_calls = []

        async def mock_hk(target, purpose, incident_id=None, **kwargs):
            cid = f"sos-{purpose}-{len(created_calls)}"
            rec = {"call_id": cid, "status": "ended",
                   "verdict": None, "decision": None,
                   "incident_id": incident_id, "target": target, "purpose": purpose}
            main.calls[cid] = rec
            created_calls.append(rec)
            return rec

        with patch("asyncio.sleep", fast_sleep), \
             patch.object(main, "TALK_SECONDS", 2), \
             patch.object(main, "CHECK_SECONDS", 2), \
             patch.object(main, "RING_SECONDS", 2), \
             patch.object(main, "_hk_start_call", mock_hk), \
             patch.object(main, "_persist_incident", lambda i: None), \
             patch.object(main, "_persist_call",     lambda c: None), \
             patch.object(main, "_twilio_notify", AsyncMock(return_value=None)):

            task = asyncio.create_task(main._escalate("SOS triggered", "sos"))
            main._escalation_task = task
            try:
                await asyncio.wait_for(task, timeout=2.0)
            except asyncio.TimeoutError:
                pass

        assert main.incidents, "Incident must have been created"
        inc = main.incidents[-1]
        timeline_texts = [e.get("text", "") for e in inc.get("timeline", [])]
        assert any("sos" in t.lower() for t in timeline_texts), (
            f"Timeline must mention SOS; got: {timeline_texts}"
        )

    asyncio.run(run())
