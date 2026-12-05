import asyncio
import json
import logging
import os
import sqlite3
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
RING_SECONDS       = int(os.getenv("RING_SECONDS", "30"))

# ── profile ───────────────────────────────────────────────────────────────────
with open(Path(__file__).parent / "profile.json", encoding="utf-8") as _f:
    PROFILE = json.load(_f)

_PROFILE_PATH = Path(__file__).parent / "profile.json"

def _save_profile():
    with open(_PROFILE_PATH, "w", encoding="utf-8") as _f:
        json.dump(PROFILE, _f, indent=2, ensure_ascii=False)

def _now():
    return datetime.now(timezone.utc).isoformat()


# ── database ──────────────────────────────────────────────────────────────────
_DB_PATH = Path(__file__).parent.parent / "data" / "elderecho.db"


def _db_init() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS incidents "
        "(id TEXT PRIMARY KEY, data TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS calls "
        "(call_id TEXT PRIMARY KEY, data TEXT NOT NULL)"
    )
    conn.commit()
    return conn


_db: sqlite3.Connection = _db_init()


def _persist_incident(inc: dict) -> None:
    _db.execute(
        "INSERT OR REPLACE INTO incidents (id, data) VALUES (?, ?)",
        (inc["id"], json.dumps(inc)),
    )
    _db.commit()


def _persist_call(call: dict) -> None:
    safe = {k: v for k, v in call.items() if k != "token"}
    _db.execute(
        "INSERT OR REPLACE INTO calls (call_id, data) VALUES (?, ?)",
        (call["call_id"], json.dumps(safe)),
    )
    _db.commit()


# ── in-memory state ───────────────────────────────────────────────────────────
calls: dict = {}     # call_id → record
incidents: list = [] # chronological
_active_incident = None
_incident_running = False


def _load_from_db() -> None:
    """Restore incidents and calls from SQLite on startup."""
    rows = _db.execute(
        "SELECT data FROM incidents ORDER BY rowid"
    ).fetchall()
    for r in rows:
        inc = json.loads(r[0])
        # An incident still marked active means the server crashed mid-escalation.
        if not inc.get("resolved"):
            inc["status"]   = "interrupted"
            inc["resolved"] = True
            inc["ended_at"] = _now()
            inc["outcome"]  = "server_restart"
            _persist_incident(inc)
        incidents.append(inc)

    rows = _db.execute(
        "SELECT data FROM calls ORDER BY rowid"
    ).fetchall()
    for r in rows:
        c = json.loads(r[0])
        # Calls that were in-flight when the server stopped are now dead;
        # mark them "expired" so /api/poll never surfaces them.
        if c.get("status") in ("ringing", "active"):
            c["status"] = "expired"
        calls[c["call_id"]] = c


_load_from_db()

# ── app ───────────────────────────────────────────────────────────────────────
app = FastAPI(title="ElderEcho")


# ── helpers ───────────────────────────────────────────────────────────────────

def _base_config():
    """Working STT + LLM config reused for every call."""
    return {
        "model_type": "standard",
        "background_sound": False,
        "thinking_sound": False,
        "stt_config": {
            "provider": "sarvam",
            "config": {"model": "saarika:v2.5", "language": "unknown"},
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


def _inc_step(inc, text, simulated=False):
    """Add a step to an incident and immediately persist it."""
    at = _now()
    inc["steps"].append({"time": at, "text": text})
    inc["timeline"].append({"at": at, "text": text, "simulated": simulated})
    logger.info("[%s] %s", inc["id"][:8], text)
    _persist_incident(inc)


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
    purpose   = call.get("purpose", "checkin")
    call_id   = call["call_id"]
    p         = PROFILE
    cfg       = _base_config()
    cn        = p.get("call_name", p["name"])           # e.g. "Amma" or "Appa"
    gender    = p.get("gender", "female")
    pronoun   = "her" if gender == "female" else "him"
    they_are  = "she is" if gender == "female" else "he is"
    elder_desc = "elderly woman" if gender == "female" else "elderly man"

    if purpose == "checkin":
        lang = p.get("language")  # None → first time; "kn" or "en" → known preference
        lang_desc = "Kannada" if lang == "kn" else "English" if lang == "en" else "Kannada"
        lang_instr = (
            f"Start in {lang_desc}. "
            f"Always reply in the language {cn} just spoke: "
            f"if they speak English reply in English; if they speak Kannada reply in Kannada. "
            "Switch back naturally when they switch."
        )
        if lang is None:
            set_lang_tool = _tool(
                "set_language",
                "Save the elder's preferred language.",
                call_id, "set_language",
                [{"name": "language", "type": "string",
                  "description": "kn for Kannada, en for English",
                  "required": True, "location": "body"}],
            )
            cfg.update({
                "system_prompt": (
                    f"You are ElderEcho, a warm companion for an {elder_desc} you call {cn}. "
                    f"Ask {cn} whether they prefer Kannada or English. "
                    "When they answer, call set_language with 'kn' or 'en'. "
                    "Then continue the conversation in their chosen language. "
                    "Short sentences, one question at a time."
                ),
                "first_message": f"ನಮಸ್ಕಾರ {cn}! ಕನ್ನಡದಲ್ಲಿ ಮಾತನಾಡೋಣವಾ, or shall we speak in English?",
                "tools": [set_lang_tool],
            })
        else:
            first_msg = (
                f"ನಮಸ್ಕಾರ {cn}, ಹೇಗಿದ್ದೀರಾ?" if lang == "kn"
                else f"Hello {cn}, how are you today?"
            )
            cfg.update({
                "system_prompt": (
                    f"You are ElderEcho, a warm companion for an {elder_desc} you call {cn}. "
                    f"{lang_instr} "
                    "Short sentences, one question at a time."
                ),
                "first_message": first_msg,
            })

    elif purpose == "emergency_check":
        attempt   = call.get("attempt", 1)
        lang      = p.get("language") or "kn"
        lang_desc = "Kannada" if lang == "kn" else "English"
        lang_instr = (
            f"Start in {lang_desc}. "
            f"Always reply in the language {cn} just spoke: "
            f"if they speak English reply in English; if they speak Kannada reply in Kannada."
        )
        family_contacts = [c for c in p["contacts"] if c["id"] != "ambulance"]
        first_family = family_contacts[0] if family_contacts else None
        family_desc = (
            f"your {first_family['relation']} {first_family['name']}"
            if first_family else "your family"
        )
        report_tool = _tool(
            "report_status",
            (
                f"Report {cn}'s status. "
                "level: 'ok' (fine), 'concern' (problem but declined family call), "
                "'emergency' (serious — head injury / heavy bleeding / can't move / confusion), "
                "'ambulance' (chest pain or can't breathe — triggers urgent triage)."
            ),
            call_id, "report_status",
            [
                {"name": "level",  "type": "string",
                 "description": "ok | concern | emergency | ambulance",
                 "required": True,  "location": "body"},
                {"name": "reason", "type": "string",
                 "description": f"Brief summary of what {cn} said",
                 "required": True, "location": "body"},
            ],
        )
        req_family_tool = _tool(
            "request_family_call",
            f"{cn} wants family called. Use this when {cn} says yes to calling {family_desc}.",
            call_id, "request_family_call",
            [
                {"name": "reason", "type": "string",
                 "description": f"What {cn} said and what happened",
                 "required": True, "location": "body"},
            ],
        )
        if attempt == 1:
            first_msg = (
                f"{cn}, ನೀವು ಸರಿ ಇದ್ದೀರಾ? ಏನಾಯಿತು?" if lang == "kn"
                else f"{cn}, are you okay? What happened?"
            )
            cfg.update({
                "system_prompt": (
                    f"You are ElderEcho. Urgent wellness check for {p['name']} ({cn}), age {p['age']}. "
                    f"{lang_instr}\n\n"
                    f"Ask: \"{cn}, are you okay? What happened?\" Listen carefully.\n\n"
                    "Then act based on what you hear:\n\n"
                    "── FINE ──\n"
                    "They say they're okay / it was nothing / just a small slip but fine.\n"
                    "→ Call report_status(level=\"ok\", reason=<brief summary>).\n\n"
                    "── RED FLAGS (act immediately, never ask questions first) ──\n"
                    "Chest pain, chest tightness, chest pressure, can't breathe:\n"
                    "→ Call report_status(level=\"ambulance\", reason=<what they said>).\n"
                    "Head injury, heavy bleeding, can't move a limb, confused / doesn't know where they are:\n"
                    "→ Call report_status(level=\"emergency\", reason=<what they said>).\n\n"
                    "── CONCERN (pain, dizziness, minor fall, feeling unwell — not a red flag) ──\n"
                    "1. Give 1–2 short safe tips that fit — choose from:\n"
                    "   \"Sit down slowly and rest.\"\n"
                    "   \"Don't try to get up quickly.\"\n"
                    "   \"Put a cold cloth on the painful area.\"\n"
                    "   \"Take slow, deep breaths.\"\n"
                    "   Never suggest medicines or doses. Never diagnose.\n"
                    f"2. Ask: \"Shall I call {family_desc}?\"\n"
                    "   Yes → call request_family_call(reason=<what they said>).\n"
                    "   No  → call report_status(level=\"concern\", reason=<what they said>).\n\n"
                    "Short sentences only. One question at a time."
                ),
                "first_message": first_msg,
                "tools": [report_tool, req_family_tool],
            })
        else:
            first_msg = (
                f"{cn}, ನನ್ನ ಮಾತು ಕೇಳಿಸುತ್ತಿದೆಯೇ? ಏನಾದರೂ ಹೇಳಿ." if lang == "kn"
                else f"{cn}, can you hear me? Say anything at all."
            )
            cfg.update({
                "system_prompt": (
                    f"You are ElderEcho. Second urgent check for {p['name']} ({cn}), age {p['age']}. "
                    f"{lang_instr}\n\n"
                    "Say: can you hear me? Say anything at all.\n\n"
                    "If they respond and are okay → report_status(level=\"ok\", reason=<summary>).\n"
                    "If they mention pain, dizziness, or any problem:\n"
                    "  Red flags (chest pain / can't breathe) → report_status(level=\"ambulance\", reason=...).\n"
                    "  Serious (head injury / bleeding / can't move / confused) → report_status(level=\"emergency\", reason=...).\n"
                    "  Other concern → give 1 safe tip, ask \"Shall I call {family_desc}?\"\n"
                    "    Yes → request_family_call(reason=...). No → report_status(level=\"concern\", reason=...).\n"
                    "If no clear response → report_status(level=\"emergency\", reason=\"no response on second attempt\").\n"
                    "Very short sentences."
                ),
                "first_message": first_msg,
                "tools": [report_tool, req_family_tool],
            })

    elif purpose == "family_alert":
        incident  = next((i for i in incidents if i["id"] == call.get("incident_id")), None)
        reason    = incident["reason"] if incident else "An incident"
        contact   = next((c for c in p["contacts"] if c["id"] == call.get("target")), {})
        relation  = contact.get("relation", "family member")
        elder_stmt = (incident or {}).get("amma_statement", "")
        stmt_part  = f" {cn} said: '{elder_stmt}'." if elder_stmt else ""
        cfg.update({
            "system_prompt": (
                "You are ElderEcho, a home safety assistant. Speak English. "
                f"{reason} has been detected for {p['name']} ({cn}), age {p['age']}, "
                f"at {p['address']}.{stmt_part} "
                "Explain what happened in 2 sentences. "
                "Then ask: 'Are you able to come help, or should I call an ambulance?' "
                "When you have a clear answer, call record_decision."
            ),
            "first_message": (
                f"Hello, this is ElderEcho calling about {p['name']}, your {relation}. "
                f"{reason} has been detected.{stmt_part} "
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

    elif purpose == "chest_pain_check":
        lang      = p.get("language") or "kn"
        lang_desc = "Kannada" if lang == "kn" else "English"
        lang_instr = (
            f"Start in {lang_desc}. "
            f"Always reply in the language {cn} just spoke: "
            f"if they speak English reply in English; if they speak Kannada reply in Kannada."
        )
        cp_tool = _tool(
            "report_chest_pain",
            (
                "Report the outcome of the chest-pain symptom check. "
                "red_flag=true if ANY symptom was present, unclear, or not answered. "
                "red_flag=false ONLY if ALL three questions were clearly 'no'."
            ),
            call_id, "report_chest_pain",
            [
                {"name": "red_flag", "type": "boolean",
                 "description": "true = ambulance needed; false = no red flags (but still call family)",
                 "required": True, "location": "body"},
                {"name": "answers", "type": "string",
                 "description": "One-line summary of the three answers, e.g. 'spreading: no; sweating: yes; sudden: unclear'",
                 "required": True, "location": "body"},
            ],
        )
        cfg.update({
            "system_prompt": (
                f"You are ElderEcho. {cn} reported chest pain. {lang_instr}\n\n"
                "Say: \"I'm not a doctor, so I'm going to ask a few quick questions and then get someone to check on you.\"\n\n"
                "Ask these THREE questions one at a time, waiting for each answer:\n"
                "1. \"Is the pain spreading to your arm, jaw, or back?\"\n"
                "2. \"Are you sweating, breathless, or feeling dizzy?\"\n"
                "3. \"Did the pain start suddenly, or is it very strong?\"\n\n"
                "After all three answers (or ~30 seconds if no clear answer), call report_chest_pain:\n"
                "  red_flag=true  → ANY yes, OR any unclear answer, OR no answer to a question.\n"
                "  red_flag=false → ALL three clearly answered 'no'.\n"
                "  answers → one-line summary of what they said for each question.\n\n"
                "Do NOT diagnose. Do NOT suggest medicines. Do NOT say it is 'just gas' or reassure them it is nothing."
            ),
            "first_message": (
                f"{cn}, I'm not a doctor, so I'm going to ask a few quick questions "
                f"and then get someone to check on you. "
                f"First: is the chest pain spreading to your arm, jaw, or back?"
            ),
            "tools": [cp_tool],
        })

    elif purpose == "ambulance":
        incident   = next((i for i in incidents if i["id"] == call.get("incident_id")), None)
        reason     = incident["reason"] if incident else "An incident"
        allergies  = ", ".join(p["allergies"]) if p["allergies"] else "none"
        elder_stmt = (incident or {}).get("amma_statement", "")
        stmt_part  = f" {cn} reported: '{elder_stmt}'." if elder_stmt else ""
        cfg.update({
            "system_prompt": (
                "You are ElderEcho. SIMULATED AMBULANCE CALL — not a real dispatch. "
                "Read the patient summary clearly and completely, then end the call."
            ),
            "first_message": (
                f"SIMULATED AMBULANCE DISPATCH. "
                f"Patient: {p['name']}. Age: {p['age']}. Address: {p['address']}. "
                f"Situation: {reason}.{stmt_part} "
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

    try:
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
    except httpx.HTTPStatusError as exc:
        err_body = exc.response.text[:300]
        logger.error("HeyKoala /webCall %s %s — %s", exc.response.status_code, call_id[:8], err_body)
        record["status"] = "failed"
        _persist_call(record)
        raise RuntimeError(f"HeyKoala {exc.response.status_code}: {err_body}") from exc
    except Exception as exc:
        logger.error("HeyKoala /webCall error %s — %s", call_id[:8], exc)
        record["status"] = "failed"
        _persist_call(record)
        raise

    data = resp.json()
    record["token"]     = data["token"]
    record["room_name"] = data["room_name"]
    _persist_call(record)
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
        _inc_step(inc, text, simulated)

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
        step(f"Resolved: {outcome}")  # also persists via _inc_step

    cn = PROFILE.get("call_name", PROFILE["name"])
    step(f"Fall detected (source={source})")

    # Build contact sequence from profile order; every contact gets 2 attempts
    CONTACT_SEQUENCE = [
        (c["id"], c["name"])
        for c in PROFILE["contacts"]
        if c["id"] != "ambulance"
    ]

    try:
        # Ask elder — up to two attempts
        elder_verdict = None
        for attempt in (1, 2):
            inc["step"] = f"emergency_check_{attempt}"
            inc["step_at"] = _now()
            step(f"Asking {cn} ({attempt}/2)")
            ec_call = await _hk_start_call("parent", "emergency_check", incident_id, attempt=attempt)
            verdict = await _wait_verdict(ec_call["call_id"], CHECK_SECONDS)
            if verdict == "ok":
                resolve(f"{cn} confirmed they are okay")
                return
            if verdict in ("emergency", "ambulance", "concern", "family_requested"):
                elder_verdict = verdict
                break
            step(f"{cn} didn't answer ({attempt}/2)")

        # ── Act on what the elder said (or didn't say) ───────────────────────

        async def do_ambulance():
            inc["step"]    = "ambulance"
            inc["step_at"] = _now()
            step("Calling ambulance (SIMULATED)", simulated=True)
            try:
                await _hk_start_call("ambulance", "ambulance", incident_id)
            except Exception as e:
                step(f"Ambulance call error: {e}")

        async def do_contact_escalation():
            """Ravi×2 → Priya×2 → Suresh×2. Returns 'resolved', 'ambulance', or 'exhausted'."""
            for cid, cname in CONTACT_SEQUENCE:
                for attempt in (1, 2):
                    inc["step"]    = f"contact:{cid}:{attempt}"
                    inc["step_at"] = _now()
                    step(f"Calling {cname} ({attempt}/2)")
                    try:
                        c = await _hk_start_call(cid, "family_alert", incident_id, attempt=attempt)
                        decision = await _wait_decision(c["call_id"], RING_SECONDS)
                        if decision == "call_ambulance":
                            step(f"{cname} requested ambulance")
                            return "ambulance"
                        elif decision == "coming":
                            resolve(f"{cname} is coming")
                            return "resolved"
                        elif decision == "handled":
                            resolve(f"{cname} handled the situation")
                            return "resolved"
                        else:
                            step(f"{cname} didn't answer")
                    except Exception as e:
                        step(f"Alert {cname} error: {e}")
            return "exhausted"

        if elder_verdict == "concern":
            resolve("concern_noted")
            return

        if elder_verdict == "ambulance":
            # Chest pain / can't breathe → triage call before dispatching
            inc["step"]    = "chest_pain_check"
            inc["step_at"] = _now()
            step("Chest pain — running symptom check")
            cp_call   = await _hk_start_call("parent", "chest_pain_check", incident_id)
            cp_verdict = await _wait_verdict(cp_call["call_id"], CHECK_SECONDS)
            # chest_pain_safe (all three clearly no): safe tips given; call family only
            # chest_pain_red or no tool call (safe default): ambulance + family in parallel
            if cp_verdict == "chest_pain_safe":
                family_result = await do_contact_escalation()
                if family_result != "resolved":
                    await do_ambulance()
                    resolve("Ambulance dispatched after chest-pain concern (simulated)")
            else:
                await asyncio.gather(do_ambulance(), do_contact_escalation(), return_exceptions=True)
                resolve("Ambulance + family alerted (simulated)")
            return

        if elder_verdict is None:
            step(f"{cn} didn't respond — escalating to contacts")
        # elder_verdict "emergency" or "family_requested" → fall through

        family_result = await do_contact_escalation()
        if family_result != "resolved":
            await do_ambulance()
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
    try:
        record = await _hk_start_call("parent", "checkin")
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"token": record["token"], "room_name": record["room_name"], "call_id": record["call_id"]}


@app.post("/api/checkin")
async def api_checkin():
    """Dashboard 'Start check-in' button alias."""
    if not HEYKOALA_API_KEY or not PUBLIC_BASE_URL:
        raise HTTPException(500, "HEYKOALA_API_KEY or PUBLIC_BASE_URL not configured")
    try:
        record = await _hk_start_call("parent", "checkin")
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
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
    _persist_call(calls[call_id])
    cn = PROFILE.get("call_name", PROFILE["name"])
    inc_id = calls[call_id].get("incident_id")
    inc = next((i for i in incidents if i["id"] == inc_id), None) if inc_id else None
    if inc and reason:
        inc["amma_statement"] = reason
        _inc_step(inc, f"{cn} said: {reason}")
    if inc and level == "concern":
        _inc_step(inc, "Suggested rest; asked to call family")
        _inc_step(inc, f"{cn} declined; concern noted")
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
    _persist_call(calls[call_id])
    logger.info("record_decision call=%s decision=%s", call_id[:8], decision)
    return {"ok": True}


@app.post("/tools/{call_id}/set_language")
async def tool_set_language(call_id: str, request: Request):
    _require_tool_auth(request)
    body = await request.json()
    lang = body.get("language", "")
    if lang in ("kn", "en"):
        PROFILE["language"] = lang
        _save_profile()
        logger.info("set_language call=%s language=%s", call_id[:8], lang)
    return {"ok": True}


@app.post("/tools/{call_id}/request_family_call")
async def tool_request_family_call(call_id: str, request: Request):
    _require_tool_auth(request)
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    body   = await request.json()
    reason = body.get("reason", "")
    cn     = PROFILE.get("call_name", PROFILE["name"])
    inc_id = calls[call_id].get("incident_id")
    inc    = next((i for i in incidents if i["id"] == inc_id), None) if inc_id else None
    if inc:
        if reason:
            inc["amma_statement"] = reason
            _inc_step(inc, f"{cn} said: {reason}")
        _inc_step(inc, "Suggested rest; asked to call family")
        family_contacts = [c for c in PROFILE["contacts"] if c["id"] != "ambulance"]
        first_name = family_contacts[0]["name"] if family_contacts else "family"
        _inc_step(inc, f"{cn} asked to call {first_name}")
    calls[call_id]["verdict"] = "family_requested"
    _persist_call(calls[call_id])
    logger.info("request_family_call call=%s reason=%s", call_id[:8], reason)
    return {"ok": True}


@app.post("/tools/{call_id}/report_chest_pain")
async def tool_report_chest_pain(call_id: str, request: Request):
    _require_tool_auth(request)
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    body     = await request.json()
    red_flag = body.get("red_flag", True)   # default to true (safe side)
    answers  = body.get("answers", "")
    cn       = PROFILE.get("call_name", PROFILE["name"])
    inc_id   = calls[call_id].get("incident_id")
    inc      = next((i for i in incidents if i["id"] == inc_id), None) if inc_id else None
    if inc:
        _inc_step(inc, f"{cn} reported chest pain")
        if answers:
            _inc_step(inc, f"Symptom check: {answers}")
        if red_flag:
            _inc_step(inc, "Red flag → ambulance + family")
        else:
            _inc_step(inc, "No red flags → tips given, calling family")
    # Verdict drives _escalate: "chest_pain_red" or "chest_pain_safe"
    calls[call_id]["verdict"] = "chest_pain_red" if red_flag else "chest_pain_safe"
    _persist_call(calls[call_id])
    logger.info("report_chest_pain call=%s red_flag=%s", call_id[:8], red_flag)
    return {"ok": True}


# ── language preference ────────────────────────────────────────────────────────

@app.get("/api/language")
async def get_language():
    return {"language": PROFILE.get("language")}


@app.post("/api/language")
async def set_language_api(request: Request):
    body = await request.json()
    lang = body.get("language", "")
    if lang not in ("kn", "en"):
        raise HTTPException(400, "language must be 'kn' or 'en'")
    PROFILE["language"] = lang
    _save_profile()
    return {"ok": True, "language": lang}


# ── call lifecycle ────────────────────────────────────────────────────────────

def _is_live_ringing(call: dict, max_age: int = 60) -> bool:
    """True only if the call is ringing, has a token, and is recent enough to be real."""
    if call.get("status") != "ringing":
        return False
    if not call.get("token"):
        return False
    try:
        # Strip timezone suffix for Python < 3.11 compatibility
        ts = call["created_at"].split("+")[0].replace("Z", "")
        created = datetime.fromisoformat(ts)
        return (datetime.utcnow() - created).total_seconds() < max_age
    except Exception:
        return False


@app.get("/api/poll/{who}")
async def poll(who: str):
    target_calls = [c for c in calls.values() if c["target"] == who]
    ringing = [c for c in target_calls if _is_live_ringing(c)]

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
    _persist_call(calls[call_id])
    return {"ok": True}


@app.post("/api/calls/{call_id}/ended")
async def call_ended(call_id: str):
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    calls[call_id]["status"] = "ended"
    _persist_call(calls[call_id])
    return {"ok": True}


@app.post("/api/calls/{call_id}/declined")
async def call_declined(call_id: str):
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    calls[call_id]["status"] = "declined"
    _persist_call(calls[call_id])
    return {"ok": True}


@app.post("/api/calls/{call_id}/decision")
async def call_decision(call_id: str, request: Request):
    if call_id not in calls:
        raise HTTPException(404, "Call not found")
    body = await request.json()
    calls[call_id]["decision"] = body.get("decision")
    _persist_call(calls[call_id])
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
        _persist_incident(_active_incident)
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
