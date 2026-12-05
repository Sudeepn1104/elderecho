import asyncio
import json
import logging
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# ── config ────────────────────────────────────────────────────────────────────
HEYKOALA_BASE_URL  = os.getenv("HEYKOALA_BASE_URL", "").rstrip("/")
HEYKOALA_API_KEY   = os.getenv("HEYKOALA_API_KEY", "")
PUBLIC_BASE_URL    = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
TOOL_SECRET        = os.getenv("TOOL_SECRET", "elderecho-secret-123")
CHECK_SECONDS      = int(os.getenv("CHECK_SECONDS", "25"))
RING_SECONDS       = int(os.getenv("RING_SECONDS", "15"))

# ── profile ───────────────────────────────────────────────────────────────────
with open(Path(__file__).parent / "profile.json") as _f:
    PROFILE = json.load(_f)

# ── in-memory state ───────────────────────────────────────────────────────────
calls: dict = {}     # call_id → record
incidents: list = [] # chronological
_active_incident = None
_incident_running = False

# ── app ───────────────────────────────────────────────────────────────────────
app = FastAPI(title="ElderEcho")


# ── helpers ───────────────────────────────────────────────────────────────────

def _now():
    return datetime.now(timezone.utc).isoformat()


def _base_config():
    """Working STT + LLM config reused for every call."""
    return {
        "model_type": "standard",
        "background_sound": False,
        "thinking_sound": False,
        "stt_config": {
            "provider": "sarvam",
            "config": {"model": "saarika:v2.5", "language": "kn-IN"},
        },
        "llm_config": {
            "provider": "openrouter",
            "config": {
                "model": "anthropic/claude-haiku-5.5",
                "api_key": OPENROUTER_API_KEY,
                "reasoning_effort": "low",
            },
        },
    }


def _tool(name, description, call_id, path, params):
    return {
        "name": name,
        "description": description,
        "method": "POST",
        "url": f"{PUBLIC_BASE_URL}/tools/{call_id}/{path}",
        "headers": {"Authorization": f"Bearer {TOOL_SECRET}"},
        "parameters": params,
    }


def _config_for_call(call):
    purpose  = call.get("purpose", "checkin")
    call_id  = call["call_id"]
    p        = PROFILE
    cfg      = _base_config()

    if purpose == "checkin":
        cfg.update({
            "system_prompt": (
                "You are ElderEcho, a warm companion for an elderly woman you call Amma. "
                "Speak simple Kannada by default; if she speaks English, reply in English. "
                "Short sentences, one question at a time."
            ),
            "first_message": "ನಮಸ್ಕಾರ ಅಮ್ಮಾ, ಹೇಗಿದ್ದೀರಾ?",
        })

    elif purpose == "emergency_check":
        attempt = call.get("attempt", 1)
        report_tool = _tool(
            "report_status",
            "Report whether Amma is okay or needs emergency help.",
            call_id, "report_status",
            [
                {"name": "level",  "type": "string", "description": "ok or emergency", "required": True,  "location": "body"},
                {"name": "reason", "type": "string", "description": "Brief summary of what she said", "required": False, "location": "body"},
            ],
        )
        if attempt == 1:
            cfg.update({
                "system_prompt": (
                    f"You are ElderEcho. Urgent wellness check on {p['name']} (Amma), age {p['age']}. "
                    "Ask her: 'Are you okay? What happened?' Listen carefully. "
                    "Then ask: 'Do you need help?' "
                    "When you understand her situation, call report_status with level 'ok' or 'emergency' "
                    "and briefly describe what she told you as the reason. "
                    "Speak only Kannada. Short sentences."
                ),
                "first_message": "ಅಮ್ಮಾ, ನೀವು ಸರಿ ಇದ್ದೀರಾ? ಏನಾಯಿತು?",
                "tools": [report_tool],
            })
        else:
            cfg.update({
                "system_prompt": (
                    f"You are ElderEcho. Second urgent check on {p['name']} (Amma), age {p['age']}. "
                    "Speak very simply. Ask if she can hear you and say anything at all. "
                    "If she responds and seems okay, call report_status level 'ok'. "
                    "If no clear response or she sounds distressed, call report_status level 'emergency'. "
                    "Speak only Kannada. Very short sentences."
                ),
                "first_message": "ಅಮ್ಮಾ, ನನ್ನ ಮಾತು ಕೇಳಿಸುತ್ತಿದೆಯೇ? ಏನಾದರೂ ಹೇಳಿ.",
                "tools": [report_tool],
            })

    elif purpose == "family_alert":
        incident = next((i for i in incidents if i["id"] == call.get("incident_id")), None)
        reason   = incident["reason"] if incident else "An incident"
        contact  = next((c for c in p["contacts"] if c["id"] == call.get("target")), {})
        relation = contact.get("relation", "family member")
        amma_stmt = (incident or {}).get("amma_statement", "")
        amma_part = f" Amma said: '{amma_stmt}'." if amma_stmt else ""
        cfg.update({
            "system_prompt": (
                "You are ElderEcho, a home safety assistant. Speak English. "
                f"{reason} has been detected for {p['name']} (Amma), age {p['age']}, "
                f"at {p['address']}.{amma_part} "
                "Explain what happened in 2 sentences. "
                "Then ask: 'Are you able to come help, or should I call an ambulance?' "
                "When you have a clear answer, call record_decision."
            ),
            "first_message": (
                f"Hello, this is ElderEcho calling about {p['name']}, your {relation}. "
                f"{reason} has been detected.{amma_part} "
                "Are you able to come, or should I call an ambulance?"
            ),
            "tools": [_tool(
                "record_decision",
                "Record the contact's decision on how to handle the emergency.",
                call_id, "record_decision",
                [{"name": "decision", "type": "string",
                  "description": "call_ambulance, coming, or handled",
                  "required": True, "location": "body"}],
            )],
        })

    elif purpose == "ambulance":
        incident  = next((i for i in incidents if i["id"] == call.get("incident_id")), None)
        reason    = incident["reason"] if incident else "An incident"
        allergies = ", ".join(p["allergies"]) if p["allergies"] else "none"
        amma_stmt = (incident or {}).get("amma_statement", "")
        amma_part = f" Amma reported: '{amma_stmt}'." if amma_stmt else ""
        cfg.update({
            "system_prompt": (
                "You are ElderEcho. SIMULATED AMBULANCE CALL — not a real dispatch. "
                "Read the patient summary clearly and completely, then end the call."
            ),
            "first_message": (
                f"SIMULATED AMBULANCE DISPATCH. "
                f"Patient: {p['name']}. Age: {p['age']}. Address: {p['address']}. "
                f"Situation: {reason}.{amma_part} "
                f"Medical conditions: {', '.join(p['conditions'])}. "
                f"Current medication: {p['medicine']}. "
                f"Allergies: {allergies}. "
                f"This is a simulation."
            ),
        })

    return cfg


# ── HeyKoala call management ──────────────────────────────────────────────────

async def _hk_start_call(target, purpose, incident_id=None, attempt=1):
    call_id = str(uuid.uuid4())

    if target == "parent":
        pname = PROFILE["call_name"]
    else:
        contact = next((c for c in PROFILE["contacts"] if c["id"] == target), None)
        pname = contact["name"] if contact else target.capitalize()

    # Build context for family_alert calls so contact page can show the reason
    context = {}
    if incident_id:
        inc = next((i for i in incidents if i["id"] == incident_id), None)
        if inc:
            context = {
                "incident_id": incident_id,
                "message": f"{inc['reason']} detected. Please respond.",
            }

    record = {
        "call_id":     call_id,
        "id":          call_id,  # alias used by contact.html
        "purpose":     purpose,
        "target":      target,
        "incident_id": incident_id,
        "attempt":     attempt,
        "status":      "ringing",
        "verdict":     None,
        "decision":    None,
        "token":       None,
        "room_name":   None,
        "created_at":  _now(),
        "transcript":  [],
        "context":     context,
    }
    calls[call_id] = record

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{HEYKOALA_BASE_URL}/webCall",
            json={
                "participant_name":          pname,
                "participant_identity":       target,
                "metadata":                  {"call_id": call_id, "purpose": purpose, "target": target},
                "webhook_url":               f"{PUBLIC_BASE_URL}/voice/config",
                "noise_cancellation":         True,
                "noise_cancellation_provider": "krisp_viva",
                "noise_cancellation_level":   75,
            },
            headers={"X-API-Key": HEYKOALA_API_KEY},
        )
        resp.raise_for_status()

    data = resp.json()
    record["token"]     = data["token"]
    record["room_name"] = data["room_name"]
    logger.info("Call %s started: purpose=%s target=%s", call_id[:8], purpose, target)
    return record


async def _wait_verdict(call_id, timeout):
    for _ in range(timeout):
        c = calls.get(call_id, {})
        if c.get("verdict"):
            return c["verdict"]
        if c.get("status") == "ended":
            return None
        await asyncio.sleep(1)
    return None


async def _wait_decision(call_id, timeout):
    for _ in range(timeout):
        c = calls.get(call_id, {})
        if c.get("decision"):
            return c["decision"]
        if c.get("status") in ("ended", "declined"):
            return None
        await asyncio.sleep(1)
    return None


# ── escalation engine ─────────────────────────────────────────────────────────

async def _escalate(reason, source):
    global _active_incident, _incident_running

    if _incident_running:
        logger.warning("Incident already running, ignoring: %s", reason)
        return
    _incident_running = True

    incident_id = str(uuid.uuid4())
    inc = {
        "id":         incident_id,
        "reason":     reason,
        "source":     source,
        "started_at": _now(),
        "steps":      [],
        "timeline":   [],
        "step":       "detected",
        "step_at":    _now(),
        "status":     "active",
        "resolved":   False,
        "outcome":    None,
        "ended_at":   None,
        "summary":    None,
    }
    incidents.append(inc)
    _active_incident = inc

    def step(text, simulated=False):
        at = _now()
        inc["steps"].append({"time": at, "text": text})
        inc["timeline"].append({"at": at, "text": text, "simulated": simulated})
        logger.info("[%s] %s", incident_id[:8], text)

    def resolve(outcome):
        inc["resolved"]  = True
        inc["status"]    = "resolved"
        inc["outcome"]   = outcome
        inc["ended_at"]  = _now()
        inc["summary"]   = (
            f"[{inc['started_at']}] {inc['reason']} | "
            + "; ".join(s["text"] for s in inc["steps"])
            + f" | outcome: {outcome}"
        )
        step(f"Resolved: {outcome}")

    step(f"Fall detected (source={source})")

    # Contact call sequence: (id, display_name, max_attempts)
    CONTACT_SEQUENCE = [
        ("ravi",   "Ravi",   2),
        ("suresh", "Suresh", 1),
        ("priya",  "Priya",  1),
    ]

    try:
        # (a+b) Ask Amma — two attempts
        for attempt in (1, 2):
            inc["step"] = f"emergency_check_{attempt}"
            inc["step_at"] = _now()
            step(f"Asking Amma (attempt {attempt}/2)")
            call = await _hk_start_call("parent", "emergency_check", incident_id, attempt=attempt)
            verdict = await _wait_verdict(call["call_id"], CHECK_SECONDS)
            if verdict == "ok":
                resolve("Amma confirmed she is okay")
                return
            if attempt == 1:
                step("Amma didn't answer clearly (attempt 1)")
            else:
                step("Amma didn't answer clearly — escalating to contacts")

        # (c-e) Contact escalation
        skip_to_ambulance = False
        for cid, cname, max_attempts in CONTACT_SEQUENCE:
            if skip_to_ambulance:
                break
            for attempt in range(1, max_attempts + 1):
                inc["step"] = f"contact:{cid}:{attempt}"
                inc["step_at"] = _now()
                label = (
                    f"Calling {cname} (attempt {attempt}/{max_attempts})"
                    if max_attempts > 1 else f"Calling {cname}"
                )
                step(label)
                try:
                    call = await _hk_start_call(cid, "family_alert", incident_id, attempt=attempt)
                    decision = await _wait_decision(call["call_id"], RING_SECONDS)
                    if decision == "call_ambulance":
                        step(f"{cname} requested ambulance")
                        skip_to_ambulance = True
                        break
                    elif decision == "coming":
                        resolve(f"{cname} is coming")
                        return
                    elif decision == "handled":
                        resolve(f"{cname} handled the situation")
                        return
                    else:
                        no_ans = f"{cname} didn't answer"
                        if max_attempts > 1 and attempt < max_attempts:
                            no_ans += f" (attempt {attempt})"
                        step(no_ans)
                except Exception as e:
                    step(f"Alert {cname} error: {e}")

        # (f) Ambulance
        inc["step"] = "ambulance"
        inc["step_at"] = _now()
        step("Calling ambulance (SIMULATED)", simulated=True)
        try:
            await _hk_start_call("ambulance", "ambulance", incident_id)
        except Exception as e:
            step(f"Ambulance call error: {e}")
        resolve("Ambulance dispatched (simulated)")

    except Exception as e:
        step(f"Unexpected error: {e}")
        if not inc.get("resolved"):
            resolve("Error during escalation")
    finally:
        _incident_running = False
        _active_incident  = None


# ── routes ────────────────────────────────────────────────────────────────────

@app.post("/api/call/start")
async def api_call_start():
    if not HEYKOALA_API_KEY:
        raise HTTPException(500, "HEYKOALA_API_KEY not configured")
    if not PUBLIC_BASE_URL:
        raise HTTPException(500, "PUBLIC_BASE_URL not configured")
    record = await _hk_start_call("parent", "checkin")
    return {"token": record["token"], "room_name": record["room_name"], "call_id": record["call_id"]}


@app.post("/api/checkin")
async def api_checkin():
    """Dashboard 'Start check-in' button alias."""
    if not HEYKOALA_API_KEY or not PUBLIC_BASE_URL:
        raise HTTPException(500, "HEYKOALA_API_KEY or PUBLIC_BASE_URL not configured")
    record = await _hk_start_call("parent", "checkin")
    return {"ok": True, "token": record["token"], "room_name": record["room_name"], "call_id": record["call_id"]}


@app.post("/voice/config")
async def voice_config(request: Request):
    body = await request.json()
    logger.info("voice/config: %s", body)
    call_id = (body.get("metadata") or {}).get("call_id")
    call = calls.get(call_id) if call_id else None
    if call is None:
        call = {"call_id": call_id or "unknown", "purpose": "checkin"}
    return _config_for_call(call)


@app.post("/voice/events")
async def voice_events(request: Request):
    body = await request.json()
    logger.info("voice/events: %s", body)
    return {"ok": True}


# ── tool callbacks ────────────────────────────────────────────────────────────

def _require_tool_auth(request: Request):
    if request.headers.get("Authorization") != f"Bearer {TOOL_SECRET}":
        raise HTTPException(403, "Forbidden")


@app.post("/tools/{call_id}/report_status")
async def tool_report_status(call_id: str, request: Request):
    _require_tool_auth(request)
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    body   = await request.json()
    level  = body.get("level", "")
    reason = body.get("reason", "")
    calls[call_id]["verdict"] = level
    # Persist what Amma said for use in family/ambulance briefings
    inc_id = calls[call_id].get("incident_id")
    if inc_id and reason:
        inc = next((i for i in incidents if i["id"] == inc_id), None)
        if inc:
            inc["amma_statement"] = reason
    logger.info("report_status call=%s level=%s reason=%s", call_id[:8], level, reason)
    return {"ok": True}


@app.post("/tools/{call_id}/record_decision")
async def tool_record_decision(call_id: str, request: Request):
    _require_tool_auth(request)
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    body     = await request.json()
    decision = body.get("decision", "")
    calls[call_id]["decision"] = decision
    logger.info("record_decision call=%s decision=%s", call_id[:8], decision)
    return {"ok": True}


# ── call lifecycle ────────────────────────────────────────────────────────────

@app.get("/api/poll/{who}")
async def poll(who: str):
    target_calls = [c for c in calls.values() if c["target"] == who]
    ringing = [c for c in target_calls if c["status"] == "ringing"]

    # Latest call for this target regardless of status (used by contact.html after answering)
    latest_any = max(target_calls, key=lambda c: c["created_at"], default=None)
    latest_safe = None
    if latest_any:
        latest_safe = {k: v for k, v in latest_any.items() if k not in ("token", "transcript")}

    if not ringing:
        return {"who": who, "call": None, "latest": latest_safe}

    latest = max(ringing, key=lambda c: c["created_at"])
    call_data = {
        "id":      latest["call_id"],   # contact.html uses .id
        "call_id": latest["call_id"],   # home.html uses .call_id
        "token":   latest["token"],
        "purpose": latest["purpose"],
        "context": latest.get("context", {}),
    }
    return {"who": who, "call": call_data, "latest": latest_safe}


@app.post("/api/calls/{call_id}/joined")
async def call_joined(call_id: str):
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    calls[call_id]["status"] = "active"
    return {"ok": True}


@app.post("/api/calls/{call_id}/ended")
async def call_ended(call_id: str):
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    calls[call_id]["status"] = "ended"
    return {"ok": True}


@app.post("/api/calls/{call_id}/declined")
async def call_declined(call_id: str):
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    calls[call_id]["status"] = "declined"
    return {"ok": True}


@app.post("/api/calls/{call_id}/decision")
async def call_decision(call_id: str, request: Request):
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    body = await request.json()
    calls[call_id]["decision"] = body.get("decision")
    return {"ok": True}


@app.post("/api/calls/{call_id}/transcript")
async def call_transcript(call_id: str, request: Request):
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    body = await request.json()
    calls[call_id]["transcript"].append({
        "at":      _now(),
        "speaker": body.get("speaker"),
        "text":    body.get("text", ""),
        "id":      body.get("id"),
    })
    return {"ok": True}


@app.get("/api/transcript")
async def get_transcript():
    """Return the most recent call's transcript for the dashboard."""
    active = [c for c in calls.values() if c["status"] in ("active", "ringing")]
    if active:
        c = max(active, key=lambda x: x["created_at"])
        return {"who": c["target"], "call_id": c["call_id"], "status": c["status"], "lines": c.get("transcript", [])}
    with_lines = [c for c in calls.values() if c.get("transcript")]
    if with_lines:
        c = max(with_lines, key=lambda x: x["created_at"])
        return {"who": c["target"], "call_id": c["call_id"], "status": "ended", "lines": c["transcript"]}
    return {"who": None, "call_id": None, "status": None, "lines": []}


# ── demo + state ──────────────────────────────────────────────────────────────

@app.post("/api/demo/fall")
async def demo_fall():
    if not HEYKOALA_API_KEY or not PUBLIC_BASE_URL:
        raise HTTPException(500, "HEYKOALA_API_KEY or PUBLIC_BASE_URL not configured")
    asyncio.create_task(_escalate("Fall detected", "fall"))
    return {"ok": True}


@app.post("/api/incident/simulate_fall")
async def incident_simulate_fall():
    """Dashboard 'Simulate fall' button alias for /api/demo/fall."""
    if not HEYKOALA_API_KEY or not PUBLIC_BASE_URL:
        raise HTTPException(500, "HEYKOALA_API_KEY or PUBLIC_BASE_URL not configured")
    asyncio.create_task(_escalate("Fall detected", "fall"))
    return {"ok": True}


@app.post("/api/incident/close")
async def incident_close():
    """Dashboard 'Close incident' button."""
    global _active_incident, _incident_running
    if _active_incident:
        at = _now()
        _active_incident["status"]   = "resolved"
        _active_incident["resolved"] = True
        _active_incident["ended_at"] = at
        _active_incident["outcome"]  = "manually_closed"
        _active_incident["timeline"].append({"at": at, "text": "Manually closed by operator"})
        _active_incident = None
    _incident_running = False
    return {"ok": True}


@app.get("/api/summary")
async def get_summary():
    resolved = [i for i in incidents if i.get("resolved")]
    if not resolved:
        return {"summary": "No incidents today. Amma is well."}
    return {"summary": resolved[-1].get("summary", "Incident resolved.")}


@app.get("/api/state")
async def get_state():
    recent_calls = sorted(calls.values(), key=lambda c: c["created_at"], reverse=True)[:20]
    safe_calls = [{k: v for k, v in c.items() if k not in ("token", "transcript")} for c in recent_calls]

    # Active or most recent incident for dashboard display
    display_incident = _active_incident or (incidents[-1] if incidents else None)

    # Last resolved summary
    resolved = [i for i in incidents if i.get("resolved")]
    last_summary = resolved[-1]["summary"] if resolved else None

    # Contacts without ambulance entry
    contacts = [c for c in PROFILE.get("contacts", []) if c["id"] != "ambulance"]

    return {
        "profile":          PROFILE,
        "incident":         display_incident,
        "active_incident":  _active_incident,
        "recent_incidents": incidents[-5:],
        "recent_calls":     safe_calls,
        "contacts":         contacts,
        "status":           "emergency" if _active_incident else "ok",
        "medicines":        [],
        "notes":            [],
        "last_summary":     last_summary,
    }


# ── static files ──────────────────────────────────────────────────────────────

app.mount(
    "/",
    StaticFiles(directory=Path(__file__).parent.parent / "web", html=True),
    name="static",
)
