"""
Regression tests that lock in current behaviour before any structural changes.

Covers:
- Full escalation order: elder×2 → each contact×2 → ambulance
- Elder answers OK → no contacts called
- First contact says 'coming' → no ambulance
- Leg pain → request_family_call tool sets verdict=family_requested
- Chest-pain red flag / safe path set the right verdicts
- Double simulate_fall → 409
- /api/poll never returns calls without a token
- /api/poll returns calls that have a token
- _config_for_call for every purpose × language (12 combinations)
- Device (fall trigger) endpoints: 200 when idle, 409 when running
"""
import asyncio
import uuid
import pytest
from unittest.mock import patch

import backend.main as main


# ── State reset around every test ────────────────────────────────────────────

@pytest.fixture(autouse=True)
def reset_state():
    orig_running   = main._incident_running
    orig_active    = main._active_incident
    orig_calls     = dict(main.calls)
    orig_incidents = list(main.incidents)
    yield
    main._incident_running = orig_running
    main._active_incident  = orig_active
    main.calls.clear()
    main.calls.update(orig_calls)
    main.incidents.clear()
    main.incidents.extend(orig_incidents)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _fake_record(target, purpose, incident_id=None, attempt=1):
    cid = str(uuid.uuid4())
    rec = {
        "call_id": cid, "id": cid, "purpose": purpose, "target": target,
        "incident_id": incident_id, "attempt": attempt,
        "status": "ringing", "verdict": None, "decision": None,
        "token": "tok", "room_name": "room",
        "created_at": main._now(), "transcript": [], "context": {}, "lang": "en",
    }
    main.calls[cid] = rec
    return rec


# ── Escalation order ──────────────────────────────────────────────────────────

def test_escalation_full_no_answer_order():
    """
    When nobody answers: elder attempt-1, elder attempt-2, then each contact
    attempt-1 and attempt-2 (in profile order), then ambulance last.
    """
    call_log = []

    async def fake_start(target, purpose, incident_id=None, attempt=1):
        call_log.append((target, purpose, attempt))
        return _fake_record(target, purpose, incident_id, attempt)

    async def no_verdict(call_id, timeout):
        return None

    async def no_decision(call_id, timeout):
        return None

    with patch.object(main, "_hk_start_call", new=fake_start), \
         patch.object(main, "_wait_verdict",   new=no_verdict), \
         patch.object(main, "_wait_decision",  new=no_decision):
        asyncio.run(main._escalate("Fall detected", "fall"))

    # elder: exactly 2 emergency_check attempts, attempt numbers 1 and 2
    ec = [(t, p, a) for t, p, a in call_log if p == "emergency_check"]
    assert ec == [
        ("parent", "emergency_check", 1),
        ("parent", "emergency_check", 2),
    ], f"elder attempts wrong: {ec}"

    # each contact in profile order gets exactly 2 family_alert attempts
    contacts = [c for c in main.PROFILE["contacts"] if c["id"] != "ambulance"]
    for c in contacts:
        alerts = [(t, p, a) for t, p, a in call_log if p == "family_alert" and t == c["id"]]
        assert alerts == [
            (c["id"], "family_alert", 1),
            (c["id"], "family_alert", 2),
        ], f"contact {c['id']} alerts wrong: {alerts}"

    # family_alert calls happen in profile order
    fa_targets = [t for t, p, _ in call_log if p == "family_alert"]
    expected = [cid for c in contacts for cid in (c["id"], c["id"])]
    assert fa_targets == expected, f"contact order wrong: {fa_targets}"

    # ambulance is the very last call
    assert call_log[-1] == ("ambulance", "ambulance", 1), f"last call: {call_log[-1]}"


def test_escalation_elder_ok_stops_at_first_check():
    """Elder answers ok on attempt 1 → incident resolves, no contacts or ambulance called."""
    call_log = []

    async def fake_start(target, purpose, incident_id=None, attempt=1):
        call_log.append((target, purpose, attempt))
        return _fake_record(target, purpose, incident_id, attempt)

    async def elder_ok(call_id, timeout):
        return "ok"

    async def no_decision(call_id, timeout):
        return None

    with patch.object(main, "_hk_start_call", new=fake_start), \
         patch.object(main, "_wait_verdict",   new=elder_ok), \
         patch.object(main, "_wait_decision",  new=no_decision):
        asyncio.run(main._escalate("Fall detected", "fall"))

    assert call_log == [("parent", "emergency_check", 1)], \
        f"only elder check-1 expected, got {call_log}"
    inc = main.incidents[-1]
    assert inc["resolved"] is True
    assert "okay" in inc["outcome"].lower()


def test_escalation_first_contact_coming_no_ambulance():
    """First contact says 'coming' → incident resolved, ambulance NOT called."""
    call_log = []

    async def fake_start(target, purpose, incident_id=None, attempt=1):
        call_log.append((target, purpose, attempt))
        return _fake_record(target, purpose, incident_id, attempt)

    async def no_verdict(call_id, timeout):
        return None

    async def first_contact_coming(call_id, timeout):
        c = main.calls.get(call_id, {})
        if c.get("purpose") == "family_alert":
            return "coming"
        return None

    with patch.object(main, "_hk_start_call", new=fake_start), \
         patch.object(main, "_wait_verdict",   new=no_verdict), \
         patch.object(main, "_wait_decision",  new=first_contact_coming):
        asyncio.run(main._escalate("Fall detected", "fall"))

    assert all(p != "ambulance" for _, p, _ in call_log), \
        f"ambulance called but contact said coming: {call_log}"
    inc = main.incidents[-1]
    assert inc["resolved"] is True
    assert "coming" in inc["outcome"].lower()


# ── Leg pain → request_family_call ───────────────────────────────────────────

def test_leg_pain_request_family_call_sets_verdict(client):
    """request_family_call tool must set verdict=family_requested and log statement."""
    cid, inc_id = str(uuid.uuid4()), str(uuid.uuid4())
    inc = {
        "id": inc_id, "reason": "Fall detected", "source": "fall",
        "started_at": main._now(), "steps": [], "timeline": [],
        "step": "emergency_check_1", "step_at": main._now(),
        "status": "active", "resolved": False, "outcome": None,
        "ended_at": None, "summary": None,
    }
    main.incidents.append(inc)
    main.calls[cid] = {
        "call_id": cid, "id": cid, "purpose": "emergency_check",
        "target": "parent", "incident_id": inc_id,
        "status": "ringing", "verdict": None, "decision": None,
    }

    resp = client.post(
        f"/tools/{cid}/request_family_call",
        json={"reason": "leg pain, difficulty standing"},
        headers={"Authorization": f"Bearer {main.TOOL_SECRET}"},
    )
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert main.calls[cid]["verdict"] == "family_requested"
    assert any("leg pain" in s["text"] for s in inc["steps"]), \
        f"leg-pain statement not in steps: {[s['text'] for s in inc['steps']]}"


# ── Chest-pain verdicts ───────────────────────────────────────────────────────

def test_chest_pain_red_flag_sets_verdict(client):
    """report_chest_pain(red_flag=True) → verdict='chest_pain_red', 'ambulance' in steps."""
    cid, inc_id = str(uuid.uuid4()), str(uuid.uuid4())
    inc = {
        "id": inc_id, "reason": "Fall detected", "source": "fall",
        "started_at": main._now(), "steps": [], "timeline": [],
        "step": "chest_pain_check", "step_at": main._now(),
        "status": "active", "resolved": False, "outcome": None,
        "ended_at": None, "summary": None,
    }
    main.incidents.append(inc)
    main.calls[cid] = {
        "call_id": cid, "id": cid, "purpose": "chest_pain_check",
        "target": "parent", "incident_id": inc_id,
        "status": "ringing", "verdict": None, "decision": None,
    }

    resp = client.post(
        f"/tools/{cid}/report_chest_pain",
        json={"red_flag": True, "answers": "spreading: yes; sweating: yes; sudden: yes"},
        headers={"Authorization": f"Bearer {main.TOOL_SECRET}"},
    )
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert main.calls[cid]["verdict"] == "chest_pain_red"
    assert any("ambulance" in s["text"].lower() for s in inc["steps"]), \
        f"'ambulance' not logged: {[s['text'] for s in inc['steps']]}"


def test_chest_pain_safe_sets_verdict(client):
    """report_chest_pain(red_flag=False) → verdict='chest_pain_safe'."""
    cid = str(uuid.uuid4())
    main.calls[cid] = {
        "call_id": cid, "id": cid, "purpose": "chest_pain_check",
        "target": "parent", "incident_id": None,
        "status": "ringing", "verdict": None, "decision": None,
    }
    resp = client.post(
        f"/tools/{cid}/report_chest_pain",
        json={"red_flag": False, "answers": "no; no; no"},
        headers={"Authorization": f"Bearer {main.TOOL_SECRET}"},
    )
    assert resp.status_code == 200
    assert main.calls[cid]["verdict"] == "chest_pain_safe"


# ── Double fall → 409 ─────────────────────────────────────────────────────────

def test_double_fall_returns_409(client):
    """Both fall endpoints return 409 when an incident is already running."""
    main._incident_running = True
    assert client.post("/api/incident/simulate_fall").status_code == 409
    assert client.post("/api/demo/fall").status_code == 409


# ── poll: token guarantee ─────────────────────────────────────────────────────

def test_poll_no_token_call_not_returned(client):
    """/api/poll must not return a ringing call that has no token yet."""
    cid = str(uuid.uuid4())
    main.calls[cid] = {
        "call_id": cid, "id": cid, "purpose": "emergency_check",
        "target": "parent", "status": "ringing",
        "token": None, "created_at": main._now(), "context": {},
    }
    body = client.get("/api/poll/parent").json()
    assert body["call"] is None, f"expected null call, got {body['call']}"


def test_poll_with_valid_token_returns_call(client):
    """/api/poll returns a ringing call that has a valid token."""
    cid = str(uuid.uuid4())
    main.calls[cid] = {
        "call_id": cid, "id": cid, "purpose": "emergency_check",
        "target": "parent", "status": "ringing",
        "token": "valid-tok", "room_name": "room-abc",
        "created_at": main._now(), "context": {},
    }
    body = client.get("/api/poll/parent").json()
    assert body["call"] is not None
    assert body["call"]["token"] == "valid-tok"


# ── /voice/config for every purpose × language ───────────────────────────────

PURPOSES = [
    "checkin", "emergency_check", "chest_pain_check",
    "family_alert", "ambulance", "family_message",
]


@pytest.mark.parametrize("purpose,lang", [
    (p, l) for p in PURPOSES for l in ("kn", "en")
])
def test_config_all_purposes_and_languages(purpose, lang):
    """`_config_for_call` returns valid llm_config + system_prompt + stt_config."""
    call = {
        "call_id": str(uuid.uuid4()),
        "purpose": purpose,
        "lang": lang,
        "attempt": 1,
        "target": "ravi" if purpose in ("family_alert", "ambulance", "family_message") else "parent",
        "incident_id": None,
    }
    cfg = main._config_for_call(call)
    for key in ("llm_config", "system_prompt", "stt_config"):
        assert key in cfg, f"{key} missing for purpose={purpose} lang={lang}"


# ── Device (fall trigger) endpoints ──────────────────────────────────────────

def test_device_fall_200_when_idle(client):
    """/api/demo/fall returns 200 and ok=True when no incident is running."""
    main._incident_running = False

    async def noop(reason, source):
        pass

    with patch.object(main, "_escalate", new=noop):
        resp = client.post("/api/demo/fall")
    assert resp.status_code == 200
    assert resp.json().get("ok") is True


def test_device_simulate_fall_200_when_idle(client):
    """/api/incident/simulate_fall returns 200 and ok=True when no incident is running."""
    main._incident_running = False

    async def noop(reason, source):
        pass

    with patch.object(main, "_escalate", new=noop):
        resp = client.post("/api/incident/simulate_fall")
    assert resp.status_code == 200
    assert resp.json().get("ok") is True


def test_device_both_endpoints_409_when_incident_running(client):
    """Both fall endpoints return 409 when _incident_running is True."""
    main._incident_running = True
    assert client.post("/api/demo/fall").status_code == 409
    assert client.post("/api/incident/simulate_fall").status_code == 409
