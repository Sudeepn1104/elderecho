"""Failing test for Fix 2: SOS escalation must not log 'didn't respond — escalating to contacts'."""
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


def test_sos_no_didnt_respond_escalating_log():
    """SOS timeline must NOT contain 'didn't respond — escalating to contacts'."""
    async def run():
        orig_sleep = asyncio.sleep
        async def fast_sleep(n): await orig_sleep(0)

        created_calls = []

        async def mock_hk(target, purpose, incident_id=None, **kwargs):
            cid = f"sos2-{purpose}-{len(created_calls)}"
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

        bad = [t for t in timeline_texts if "didn't respond" in t.lower() and "escalat" in t.lower()]
        assert not bad, (
            f"SOS timeline must NOT contain 'didn't respond — escalating'; got: {bad}\n"
            f"Full timeline: {timeline_texts}"
        )

    asyncio.run(run())
