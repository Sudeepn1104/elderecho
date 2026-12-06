import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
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
TALK_SECONDS       = int(os.getenv("TALK_SECONDS", "180"))
USE_SARVAM_TTS     = os.getenv("USE_SARVAM_TTS", "false").lower() == "true"
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN  = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM_NUMBER = os.getenv("TWILIO_FROM_NUMBER", "")
# REAL_PHONE_CALLS gates all outbound Twilio calls; must be true + creds present.
REAL_PHONE_CALLS   = os.getenv("REAL_PHONE_CALLS", "false").lower() == "true"
USE_TWILIO         = REAL_PHONE_CALLS and bool(TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_FROM_NUMBER)

DEVICE_KEY       = os.getenv("DEVICE_KEY", os.getenv("DEVICE_SECRET", ""))  # DEVICE_SECRET is a deprecated alias
LOGIN_REQUIRED   = os.getenv("LOGIN_REQUIRED", "true").lower() == "true"
FAMILY_EMAIL     = os.getenv("FAMILY_EMAIL",    "family@example.com")
FAMILY_PASSWORD  = os.getenv("FAMILY_PASSWORD", "elderecho123")
SESSION_SECRET   = os.getenv("SESSION_SECRET") or secrets.token_hex(32)

# Startup warnings
if not os.getenv("PUBLIC_BASE_URL", ""):
    logger.warning("=" * 60)
    logger.warning("PUBLIC_BASE_URL is not set — tool callbacks will fail!")
    logger.warning("Set PUBLIC_BASE_URL in .env to your ngrok/tunnel URL.")
    logger.warning("=" * 60)
if USE_TWILIO:
    logger.info("Real phone calls ENABLED via Twilio (from %s)", TWILIO_FROM_NUMBER)
elif REAL_PHONE_CALLS:
    logger.warning("REAL_PHONE_CALLS=true but Twilio credentials missing — set TWILIO_* in .env")
else:
    logger.info("Real phone calls OFF (REAL_PHONE_CALLS=false) — set REAL_PHONE_CALLS=true + TWILIO_* to enable")
if LOGIN_REQUIRED:
    logger.info("Dashboard login ENABLED (email/password, FAMILY_EMAIL=%s)", FAMILY_EMAIL)
else:
    logger.warning("Dashboard login DISABLED (LOGIN_REQUIRED=false) — set LOGIN_REQUIRED=true in production")

_DEFAULT_FAMILY_PASSWORD = "elderecho123"


def _check_insecure_config() -> None:
    """Log loud warnings for unsafe default settings. Called once at startup."""
    if FAMILY_PASSWORD == _DEFAULT_FAMILY_PASSWORD:
        logger.warning("=" * 60)
        logger.warning("SECURITY: FAMILY_PASSWORD is set to the default '%s'", _DEFAULT_FAMILY_PASSWORD)
        logger.warning("Change FAMILY_PASSWORD in .env before deploying!")
        logger.warning("=" * 60)
    if not os.getenv("SESSION_SECRET"):
        logger.warning(
            "SESSION_SECRET not set — a random key was generated. "
            "All sessions will be invalidated on restart. Set SESSION_SECRET in .env."
        )


_check_insecure_config()

# ── profile ───────────────────────────────────────────────────────────────────
# backend/profile.json is a read-only demo template (git-tracked).
# All runtime writes go to data/profile.json (gitignored).
_TEMPLATE_PATH     = Path(__file__).parent / "profile.json"
_DATA_PROFILE_PATH = Path(__file__).parent.parent / "data" / "profile.json"

def _load_profile_from_file() -> dict:
    # Prefer the user-writable data copy when it exists
    for path in (_DATA_PROFILE_PATH, _TEMPLATE_PATH):
        try:
            with open(path, encoding="utf-8") as _f:
                return json.load(_f)
        except FileNotFoundError:
            continue
        except Exception:
            continue
    return {}

PROFILE: dict = _load_profile_from_file()

def _save_profile() -> None:
    # Write to SQLite (authoritative store)
    try:
        _db.execute(
            "INSERT OR REPLACE INTO profile (id, data) VALUES (1, ?)",
            (json.dumps(PROFILE, ensure_ascii=False),)
        )
        _db.commit()
    except Exception as exc:
        logger.warning("profile SQLite write failed: %s", exc)
    # Mirror to data/profile.json (never touches the git-tracked template)
    try:
        _DATA_PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(_DATA_PROFILE_PATH, "w", encoding="utf-8") as _f:
            json.dump(PROFILE, _f, indent=2, ensure_ascii=False)
    except Exception as exc:
        logger.warning("profile file write failed: %s", exc)

def _now():
    return datetime.now(timezone.utc).isoformat()

_IST = ZoneInfo("Asia/Kolkata")

def _fmt_ist(iso_str: str) -> str:
    """Convert a UTC ISO string to India time like '5:52 PM'."""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.astimezone(_IST).strftime("%I:%M %p").lstrip("0")
    except Exception:
        return iso_str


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
    conn.execute(
        "CREATE TABLE IF NOT EXISTS profile "
        "(id INTEGER PRIMARY KEY, data TEXT NOT NULL)"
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


def _expire_incident_calls(inc_id: str) -> None:
    """Mark every ringing/active call for a given incident as expired."""
    for _c in calls.values():
        if _c.get("incident_id") == inc_id and _c.get("status") in ("ringing", "active"):
            _c["status"] = "expired"
            _persist_call(_c)


# ── in-memory state ───────────────────────────────────────────────────────────
calls: dict = {}     # call_id → record
incidents: list = [] # chronological
_active_incident = None
_incident_running = False
_escalation_task: "asyncio.Task | None" = None  # currently-running escalation task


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

# Override profile from SQLite if a saved version exists (more reliable than file on restart)
def _db_load_profile():
    try:
        row = _db.execute("SELECT data FROM profile WHERE id=1").fetchone()
        if row:
            return json.loads(row[0])
    except Exception:
        pass
    return None

_p = _db_load_profile()
if _p is not None:
    PROFILE = _p

# ── profile helpers ───────────────────────────────────────────────────────────

def _medicines_str(p: dict) -> str:
    """Human-readable medicine list from profile; handles both old string and new list format."""
    meds = p.get("medicines", [])
    if meds and isinstance(meds, list):
        parts = []
        for m in meds:
            if isinstance(m, dict):
                line = " ".join(filter(None, [m.get("name"), m.get("dose"), m.get("time") and f"at {m['time']}"])).strip()
                if line:
                    parts.append(line)
        return ", ".join(parts) if parts else "None listed"
    return p.get("medicine", "None listed")


def _slugify(name: str) -> str:
    """Generate a URL-safe id from a person's name."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "contact"


_KANNADA_RELATION_MAP = {
    "ಮಗ": "son", "ಮಗನು": "son",
    "ಮಗಳು": "daughter",
    "ನೆರೆಹೊರೆ": "neighbour", "ನೆರೆಹೊರೆಯವರು": "neighbour", "ನೆರೆಮನೆ": "neighbour",
    "ಆಂಬ್ಯುಲೆನ್ಸ್": "ambulance", "ಅಂಬ್ಯುಲೆನ್ಸ್": "ambulance",
}


def _resolve_contact(who: str):
    """Resolve a contact by id, name, relation (English or Kannada word)."""
    if not who:
        return None
    who_stripped = who.strip()
    en_relation = _KANNADA_RELATION_MAP.get(who_stripped)
    search = (en_relation or who_stripped).lower()
    # 1. exact id
    for c in PROFILE["contacts"]:
        if c["id"].lower() == search or c["id"] == who_stripped:
            return c
    # 2. name
    for c in PROFILE["contacts"]:
        if c.get("name", "").lower() == search:
            return c
    # 3. relation (first match = highest priority in profile order)
    for c in PROFILE["contacts"]:
        if c.get("relation", "").lower() == search:
            return c
    return None

# ── app ───────────────────────────────────────────────────────────────────────
app = FastAPI(title="ElderEcho")


class _InvalidJSONError(Exception):
    pass


@app.exception_handler(_InvalidJSONError)
async def _invalid_json_handler(request: Request, exc: _InvalidJSONError):
    return JSONResponse({"error": "invalid JSON"}, status_code=400)


# ── auth helpers ──────────────────────────────────────────────────────────────

def _make_session_token() -> str:
    return hmac.new(SESSION_SECRET.encode(), b"ee-authenticated", hashlib.sha256).hexdigest()


def _verify_session(token: str) -> bool:
    if not token:
        return False
    return hmac.compare_digest(token, _make_session_token())


# Paths that require a session when LOGIN_REQUIRED=true.
# Everything NOT listed here is accessible without auth (home.html, contact.html,
# voice/tools callbacks, poll, calls, language toggle).
_PROTECTED_PREFIXES = (
    "/api/state",
    "/api/checkin",
    "/api/incident",
    "/api/summary",
    "/api/transcript",
    "/api/demo",
    "/api/debug",
    "/api/profile",
)
_PROTECTED_HTML = {"/dashboard.html", "/dashboard", "/setup.html"}


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    if not LOGIN_REQUIRED:
        return await call_next(request)

    path = request.url.path

    # Always allow: login/logout, voice callbacks, tool callbacks, device endpoint,
    # contact/home pages and their API calls, public state, static assets
    if (path in ("/api/login", "/api/logout", "/api/call/start", "/api/public/state")
            or path.startswith("/voice/")
            or path.startswith("/tools/")
            or path.startswith("/api/poll/")
            or path.startswith("/api/calls/")
            or path.startswith("/api/device/")
            or path.startswith("/api/language")
            or path.startswith("/api/public/")
            or path == "/login.html"):
        return await call_next(request)

    protected = (
        path in _PROTECTED_HTML
        or any(path.startswith(p) for p in _PROTECTED_PREFIXES)
    )
    if not protected:
        return await call_next(request)

    token = request.cookies.get("ee_session", "")
    if _verify_session(token):
        # Logged-in but profile not set up yet → guide to setup
        if path in ("/dashboard.html", "/dashboard") and not PROFILE.get("setup_complete"):
            return RedirectResponse("/setup.html", status_code=302)
        return await call_next(request)

    if path.startswith("/api/"):
        return JSONResponse({"error": "not_authenticated"}, status_code=401)
    return RedirectResponse("/login.html", status_code=302)


# ── helpers ───────────────────────────────────────────────────────────────────

_LANG_RULES = (
    "LANGUAGE RULES\n"
    "- Reply in exactly ONE language per turn: the language of the elder's LAST message.\n"
    "- Kannada reply → Kannada script only. Medicine names and proper nouns may stay in English.\n"
    "- English reply → English only, no Kannada.\n"
    "- Short filler words (ok, hmm, haan, yes, no) keep the current language.\n"
    "- Translate all profile data and tool results before speaking; "
    "never say them verbatim in English during a Kannada reply.\n"
    "- Never switch languages mid-sentence."
)

def _lang_rules_mix(call_name: str) -> str:
    return (
        "LANGUAGE RULES — Mix mode\n"
        "- Blend Kannada and English naturally as many South Indian families speak.\n"
        "- Use Kannada for warmth and familiarity; English for medical terms, numbers, and clarity.\n"
        f"- Mid-sentence code-switching is natural: '{call_name}, how are you feeling today?'\n"
        "- Do not force 100% Kannada or 100% English for a full turn.\n"
        "- Medicine names, medical terms, and proper nouns stay in English.\n"
    )


def _elder_config(lang: str) -> dict:
    """STT + LLM config for elder-facing calls, keyed to language.
    TTS is added only when USE_SARVAM_TTS=true; default TTS avoids silence risk."""
    # mix → kn-IN STT (the agent will understand Kannada-English mixing)
    stt_lang = "en-IN" if lang == "en" else "kn-IN"
    cfg: dict = {
        "model_type": "standard",
        "background_sound": False,
        "thinking_sound": False,
        "stt_config": {
            "provider": "sarvam",
            "config": {"model": "saarika:v2.5", "language": stt_lang},
        },
        "llm_config": {
            "provider": "openrouter",
            "config": {
                "model": "anthropic/claude-haiku-5.5",
                "api_key": OPENROUTER_API_KEY,
                "reasoning_effort": "low",
                "temperature": 0.2,
            },
        },
    }
    if USE_SARVAM_TTS:
        tts_lang = "kn-IN" if lang == "kn" else "en-IN"
        cfg["tts_config"] = {
            "provider": "sarvam",
            "config": {"model": "bulbul:v3", "target_language_code": tts_lang, "speaker": "shubh"},
        }
    return cfg


def _family_config() -> dict:
    """English-only STT + LLM config for family, neighbour, and ambulance calls."""
    cfg: dict = {
        "model_type": "standard",
        "background_sound": False,
        "thinking_sound": False,
        "stt_config": {
            "provider": "sarvam",
            "config": {"model": "saarika:v2.5", "language": "en-IN"},
        },
        "llm_config": {
            "provider": "openrouter",
            "config": {
                "model": "anthropic/claude-haiku-5.5",
                "api_key": OPENROUTER_API_KEY,
                "reasoning_effort": "low",
                "temperature": 0.2,
            },
        },
    }
    if USE_SARVAM_TTS:
        cfg["tts_config"] = {
            "provider": "sarvam",
            "config": {"model": "bulbul:v3", "target_language_code": "en-IN", "speaker": "shubh"},
        }
    return cfg


def _fmt_time(iso_str: str) -> str:
    """Convert a UTC ISO string to local 12-hour time like '5:42 PM'."""
    try:
        ts = iso_str.split("+")[0].replace("Z", "")
        dt = datetime.fromisoformat(ts).replace(tzinfo=timezone.utc)
        local = dt.astimezone()
        h = local.hour % 12 or 12
        m = local.strftime("%M")
        ampm = "AM" if local.hour < 12 else "PM"
        return f"{h}:{m} {ampm}"
    except Exception:
        return iso_str or ""


def _inc_step(inc, text, simulated=False):
    """Add a step to an incident and immediately persist it."""
    at = _now()
    inc["steps"].append({"time": at, "text": text})
    inc["timeline"].append({"at": at, "text": text, "simulated": simulated, "label": _fmt_time(at)})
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


async def _twilio_notify(contact: dict, reason: str, friendly: bool = False) -> None:
    """Call + SMS a family contact's real phone number via Twilio. Fire-and-forget.

    friendly=True  → warm chat request ("Amma wants to talk to you")
    friendly=False → emergency alert  ("Amma may need urgent help")
    """
    if not USE_TWILIO:
        return
    phone = contact.get("phone", "").strip()
    if not phone or phone.startswith("+91XXXX"):
        logger.warning("twilio: no real phone for %s — set phone in profile.json", contact["id"])
        return

    cn          = PROFILE.get("call_name", PROFILE["name"])
    name        = contact.get("name", contact["id"])
    contact_url = f"{PUBLIC_BASE_URL}/contact?who={contact['id']}"
    address     = PROFILE.get("address", "home")

    if friendly:
        twiml = (
            "<Response>"
            f"<Say>Hello {name}, this is Elder Echo. "
            f"{cn} would like to talk with you. "
            "Please check your SMS for a link to join. Thank you.</Say>"
            "</Response>"
        )
        sms_body = (
            f"📞 {cn} wants to talk with you. "
            f"Tap to join: {contact_url}"
        )
    else:
        twiml = (
            "<Response>"
            f"<Say>Hello {name}, this is Elder Echo. "
            f"{cn} at {address} may need urgent help. "
            "Please check your SMS for a link to respond. "
            "Thank you.</Say>"
            "</Response>"
        )
        sms_body = (
            f"⚠️ ElderEcho: {cn} may need help. "
            f"{reason}. "
            f"Tap to respond: {contact_url}"
        )

    base = f"https://api.twilio.com/2010-04-01/Accounts/{TWILIO_ACCOUNT_SID}"
    auth = (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            call_res, sms_res = await asyncio.gather(
                client.post(f"{base}/Calls.json",
                            data={"From": TWILIO_FROM_NUMBER, "To": phone, "Twiml": twiml},
                            auth=auth),
                client.post(f"{base}/Messages.json",
                            data={"From": TWILIO_FROM_NUMBER, "To": phone, "Body": sms_body},
                            auth=auth),
                return_exceptions=True,
            )
            for label, res in (("call", call_res), ("sms", sms_res)):
                if isinstance(res, Exception):
                    logger.error("twilio %s → %s error: %s", label, phone, res)
                else:
                    logger.info("twilio %s → %s status=%s", label, phone, res.status_code)
                    if res.status_code >= 400:
                        logger.warning("twilio %s error body: %s", label, res.text[:200])
    except Exception as exc:
        logger.error("twilio notify unexpected error: %s", exc)


def _reason_phrase(name: str, reason: str) -> str:
    """Convert a raw incident reason into a readable sentence for call scripts."""
    r = reason.lower()
    if "fall" in r:
        return f"{name} has had a fall."
    if "sos" in r or "button" in r:
        return f"{name} pressed the SOS button."
    return f"Alert: {reason}."


def _config_for_call(call):
    purpose    = call.get("purpose", "checkin")
    call_id    = call["call_id"]
    p          = PROFILE
    cn         = p.get("call_name", p["name"])
    gender     = p.get("gender", "female")
    elder_desc = "elderly woman" if gender == "female" else "elderly man"

    # Pronoun for elder (used in family-side messages)
    elder_pron = "He" if gender == "male" else "She"

    # ── elder calls ──────────────────────────────────────────────────────────────
    if purpose == "checkin":
        lang = call.get("lang") or p.get("language") or None
        cfg  = _elder_config(lang or "kn")

        set_lang_tool = _tool(
            "set_language",
            "Save the elder's preferred language for all future calls.",
            call_id, "set_language",
            [{"name": "language", "type": "string",
              "description": "kn for Kannada only, en for English only, mix for natural Kannada-English mixing",
              "required": True, "location": "body"}],
        )

        # Include all contacts (family + ambulance) so the agent can call any of them
        all_contacts = p["contacts"]
        contact_opts = "; ".join(
            f"{c['id']} ({c['relation']}, {c['name']})" for c in all_contacts
        )
        # Build relation list from actual profile for the call instruction
        relation_desc = "/".join(
            dict.fromkeys(c["relation"] for c in all_contacts if c["id"] != "ambulance")
        ) or "family member"

        call_family_tool = _tool(
            "call_family_member",
            (
                f"Call a family member or the ambulance when {cn} asks to speak with or summon someone. "
                f"Accepts contact_id OR the 'who' field with a name, relation, or Kannada word "
                f"(ಮಗ=son, ಮಗಳು=daughter, ನೆರೆಹೊರೆ=neighbour, ಆಂಬ್ಯುಲೆನ್ಸ್=ambulance). "
                f"Available: {contact_opts}."
            ),
            call_id, "call_family_member",
            [
                {"name": "contact_id", "type": "string",
                 "description": f"ID of the contact to call. Options: {contact_opts}",
                 "required": False, "location": "body"},
                {"name": "who", "type": "string",
                 "description": "Name, relation (English or Kannada) if contact_id not known",
                 "required": False, "location": "body"},
                {"name": "reason", "type": "string",
                 "description": f"Why {cn} wants to call",
                 "required": False, "location": "body"},
            ],
        )

        # If no language preference → ask first
        if not lang:
            cfg.update({
                "system_prompt": (
                    f"You are ElderEcho, a warm companion for {cn}.\n\n"
                    "FIRST: ask which language they prefer using the first_message, then call set_language:\n"
                    "- Kannada / ಕನ್ನಡ / ಆಗಲಿ → language='kn'\n"
                    "- English → language='en'\n"
                    "- mix / both / ಎರಡೂ / mixed → language='mix'\n"
                    "After saving the language, continue the check-in normally using that language.\n"
                    "Check-in topics: wellness, medicines taken, any discomfort. "
                    "Short sentences, one question at a time.\n\n"
                    f"If {cn} asks to call someone ({relation_desc} or by name), "
                    "use call_family_member immediately."
                ),
                "first_message": "ನಮಸ್ಕಾರ! ಕನ್ನಡ, English, ಅಥವಾ ಎರಡೂ ಸೇರಿಸಿ ಮಾತನಾಡೋಣವಾ?",
                "tools": [set_lang_tool, call_family_tool],
            })
            return cfg

        lang_rules = _lang_rules_mix(cn) if lang == "mix" else _LANG_RULES
        first_msg = (
            f"ನಮಸ್ಕಾರ {cn}, ಹೇಗಿದ್ದೀರಾ?" if lang in ("kn", "mix")
            else f"Hello {cn}, how are you today?"
        )
        call_instr = (
            f"If {cn} asks to call someone ({relation_desc} or by name), "
            "use call_family_member immediately with the matching contact_id. "
            f"Tell {cn} their phone is ringing."
        )
        cfg.update({
            "system_prompt": (
                f"You are ElderEcho, a warm companion for an {elder_desc} you call {cn}. "
                f"Short sentences, one question at a time.\n\n"
                f"{call_instr}\n\n"
                f"{lang_rules}"
            ),
            "first_message": first_msg,
            "tools": [set_lang_tool, call_family_tool],
        })

    elif purpose == "emergency_check":
        attempt = call.get("attempt", 1)
        lang    = call.get("lang") or p.get("language") or "kn"
        cfg     = _elder_config(lang)
        lang_rules = _lang_rules_mix(cn) if lang == "mix" else _LANG_RULES
        family_contacts = [c for c in p["contacts"] if c["id"] != "ambulance"]
        first_family    = family_contacts[0] if family_contacts else None
        family_desc     = (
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
                f"{cn}, ನೀವು ಸರಿ ಇದ್ದೀರಾ? ಏನಾಯಿತು?" if lang in ("kn", "mix")
                else f"{cn}, are you okay? What happened?"
            )
            cfg.update({
                "system_prompt": (
                    f"You are ElderEcho. Urgent wellness check for {p['name']} ({cn}), age {p['age']}.\n\n"
                    f"{lang_rules}\n\n"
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
                    "   Kannada: \"ನಿಧಾನವಾಗಿ ಕೂರಿ ವಿಶ್ರಾಂತಿ ತೆಗೆಳ್ಳಿ.\" / English: \"Sit down slowly and rest.\"\n"
                    "   Kannada: \"ಬೇಗ ಎದ್ದೇಳಲು ಪ್ರಯತ್ನಿಸಬೇಡಿ.\" / English: \"Don't try to get up quickly.\"\n"
                    "   Kannada: \"ನೋವಿರುವ ಜಾಗದಲ್ಲಿ ತಣ್ಣನೆಯ ಬಟ್ಟೆ ಇಡಿ.\" / English: \"Put a cold cloth on the painful area.\"\n"
                    "   Kannada: \"ನಿಧಾನವಾಗಿ ಆಳವಾಗಿ ಉಸಿರಾಡಿ.\" / English: \"Take slow, deep breaths.\"\n"
                    "   Never suggest medicines or doses. Never diagnose.\n"
                    f"2. Ask whether to call {family_desc}.\n"
                    "   Yes → call request_family_call(reason=<what they said>).\n"
                    "   No  → call report_status(level=\"concern\", reason=<what they said>).\n\n"
                    "Short sentences only. One question at a time."
                ),
                "first_message": first_msg,
                "tools": [report_tool, req_family_tool],
            })
        else:
            first_msg = (
                f"{cn}, ನನ್ನ ಮಾತು ಕೇಳಿಸುತ್ತಿದೆಯೇ? ಏನಾದರೂ ಹೇಳಿ." if lang in ("kn", "mix")
                else f"{cn}, can you hear me? Say anything at all."
            )
            cfg.update({
                "system_prompt": (
                    f"You are ElderEcho. Second urgent check for {p['name']} ({cn}), age {p['age']}.\n\n"
                    f"{lang_rules}\n\n"
                    "Say: can you hear me? Say anything at all.\n\n"
                    "If they respond and are okay → report_status(level=\"ok\", reason=<summary>).\n"
                    "If they mention pain, dizziness, or any problem:\n"
                    "  Red flags (chest pain / can't breathe) → report_status(level=\"ambulance\", reason=...).\n"
                    "  Serious (head injury / bleeding / can't move / confused) → report_status(level=\"emergency\", reason=...).\n"
                    f"  Other concern → give 1 safe tip, ask whether to call {family_desc}.\n"
                    "    Yes → request_family_call(reason=...). No → report_status(level=\"concern\", reason=...).\n"
                    "If no clear response → report_status(level=\"emergency\", reason=\"no response on second attempt\").\n"
                    "Very short sentences."
                ),
                "first_message": first_msg,
                "tools": [report_tool, req_family_tool],
            })

    elif purpose == "chest_pain_check":
        lang = call.get("lang") or p.get("language") or "kn"
        cfg  = _elder_config(lang)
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
        lang_rules = _lang_rules_mix(cn) if lang == "mix" else _LANG_RULES
        first_msg = (
            f"{cn}, ನಾನು ಡಾಕ್ಟರ್ ಅಲ್ಲ, ಆದರೆ ಕೆಲವು ಪ್ರಶ್ನೆ ಕೇಳುತ್ತೇನೆ, ನಂತರ ಯಾರಾದರೂ ಬರುತ್ತಾರೆ. "
            f"ಎದೆ ನೋವು ಕೈ, ದವಡೆ, ಅಥವಾ ಬೆನ್ನಿಗೆ ಹರಡುತ್ತಿದೆಯೇ?" if lang in ("kn", "mix")
            else
            f"{cn}, I'm not a doctor, so I'm going to ask a few quick questions "
            f"and then get someone to check on you. "
            f"First: is the chest pain spreading to your arm, jaw, or back?"
        )
        cfg.update({
            "system_prompt": (
                f"You are ElderEcho. {cn} reported chest pain.\n\n"
                f"{lang_rules}\n\n"
                "Say you are not a doctor, you will ask a few quick questions, then get someone to help.\n\n"
                "Ask these THREE questions one at a time, waiting for each answer:\n"
                "1. English: \"Is the pain spreading to your arm, jaw, or back?\"\n"
                "   Kannada: \"ನೋವು ಕೈ, ದವಡೆ, ಅಥವಾ ಬೆನ್ನಿಗೆ ಹರಡುತ್ತಿದೆಯೇ?\"\n"
                "2. English: \"Are you sweating, breathless, or feeling dizzy?\"\n"
                "   Kannada: \"ಬೆವರು, ಉಸಿರಾಟ ಸಮಸ್ಯೆ, ಅಥವಾ ತಲೆ ತಿರುಗುತ್ತಿದೆಯೇ?\"\n"
                "3. English: \"Did the pain start suddenly, or is it very strong?\"\n"
                "   Kannada: \"ನೋವು ಇದ್ದಕ್ಕಿದ್ದಂತೆ ಬಂತೇ, ಅಥವಾ ತುಂಬಾ ತೀವ್ರವಾಗಿದೆಯೇ?\"\n\n"
                "Ask each question in the elder's language (follow LANGUAGE RULES above).\n\n"
                "After all three answers (or ~30 seconds if no clear answer), call report_chest_pain:\n"
                "  red_flag=true  → ANY yes, OR any unclear answer, OR no answer to a question.\n"
                "  red_flag=false → ALL three clearly answered 'no'.\n"
                "  answers → one-line summary of what they said for each question.\n\n"
                "Do NOT diagnose. Do NOT suggest medicines. Do NOT say it is 'just gas' or reassure them it is nothing."
            ),
            "first_message": first_msg,
            "tools": [cp_tool],
        })

    # ── family / ambulance calls (English only) ──────────────────────────────────
    elif purpose == "family_message":
        cfg     = _family_config()
        contact = next((c for c in p["contacts"] if c["id"] == call.get("target")), {})
        name    = contact.get("name", "there")
        cfg.update({
            "system_prompt": (
                "You are ElderEcho, a home companion assistant. Speak English only. "
                f"{cn} would like to have a chat with {name}. "
                f"Tell them warmly that {cn} wants to talk. Ask if they can speak now."
            ),
            "first_message": (
                f"Hello {name}! {cn} would like to have a chat with you. "
                f"{elder_pron}'s doing well and would love to talk. Can you speak now?"
            ),
        })

    elif purpose == "family_alert":
        cfg       = _family_config()
        incident  = next((i for i in incidents if i["id"] == call.get("incident_id")), None)
        reason    = incident["reason"] if incident else "An incident"
        contact   = next((c for c in p["contacts"] if c["id"] == call.get("target")), {})
        elder_stmt = (incident or {}).get("amma_statement", "")
        stmt_part  = f" {cn} said: '{elder_stmt}'." if elder_stmt else ""
        # Fix 1: describe the elder as the contact's relative, not the other way round
        c_rel = contact.get("relation", "").lower()
        elder_gender = p.get("gender", "unknown")
        if c_rel in ("son", "daughter"):
            elder_rel = "your mother" if elder_gender == "female" else (
                "your father" if elder_gender == "male" else "your parent"
            )
        elif c_rel == "neighbour":
            elder_rel = "your neighbour"
        else:
            elder_rel = "your family member"
        # Fix 2: convert raw reason into a readable sentence
        reason_phrase = _reason_phrase(p["name"], reason)
        contact_name = contact.get("name", "")
        greeting = f"Hello {contact_name}, " if contact_name else "Hello, "
        cfg.update({
            "system_prompt": (
                "You are ElderEcho, a home safety assistant. Speak English only. "
                f"{reason_phrase} {p['name']} ({cn}), age {p['age']}, "
                f"is at {p['address']}.{stmt_part} "
                "Explain what happened in 2 sentences. "
                "Then ask: 'Are you able to come help, or should I call an ambulance?' "
                "When you have a clear answer, call record_decision."
            ),
            "first_message": (
                f"{greeting}this is ElderEcho calling about {p['name']}, {elder_rel}. "
                f"{reason_phrase}{stmt_part} "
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
        cfg        = _family_config()
        incident   = next((i for i in incidents if i["id"] == call.get("incident_id")), None)
        reason     = incident["reason"] if incident else "An incident"
        allergies  = ", ".join(p["allergies"]) if p["allergies"] else "none"
        elder_stmt = (incident or {}).get("amma_statement", "")
        stmt_part  = f" {cn} reported: '{elder_stmt}'." if elder_stmt else ""
        cfg.update({
            "system_prompt": (
                "You are ElderEcho. SIMULATED AMBULANCE CALL — not a real dispatch. "
                "Speak English only. Read the patient summary clearly and completely, then end the call."
            ),
            "first_message": (
                f"SIMULATED AMBULANCE DISPATCH. "
                f"Patient: {p['name']}. Age: {p['age']}. Address: {p['address']}. "
                f"Situation: {reason}.{stmt_part} "
                f"Medical conditions: {', '.join(p['conditions'])}. "
                f"Current medication: {_medicines_str(p)}. "
                f"Allergies: {allergies}. "
                f"This is a simulation."
            ),
        })

    else:
        cfg = _family_config()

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
                "message": f"{inc['reason']}. Please respond.",
            }

    # Expire any stale ringing calls for the same target so poll doesn't surface ghosts
    for _c in list(calls.values()):
        if _c["target"] == target and _c.get("status") == "ringing" and not _is_live_ringing(_c):
            _c["status"] = "expired"
            _persist_call(_c)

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
        "lang":        (PROFILE.get("language") or "kn") if target == "parent" else "en",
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


async def _wait_verdict(call_id, ring_timeout):
    # Phase 1: wait up to ring_timeout seconds for call to be answered
    for _ in range(ring_timeout):
        c = calls.get(call_id, {})
        if c.get("verdict"):
            return c["verdict"]
        if c.get("status") == "active":
            break
        if c.get("status") == "ended":
            return None
        await asyncio.sleep(1)
    else:
        return None  # never answered within ring_timeout

    # Phase 2: call is active — wait up to TALK_SECONDS for a verdict
    for _ in range(TALK_SECONDS):
        c = calls.get(call_id, {})
        if c.get("verdict"):
            return c["verdict"]
        if c.get("status") == "ended":
            return None
        await asyncio.sleep(1)
    return None


async def _wait_decision(call_id, ring_timeout):
    # Phase 1: wait up to ring_timeout seconds for call to be answered
    for _ in range(ring_timeout):
        c = calls.get(call_id, {})
        if c.get("decision"):
            return c["decision"]
        if c.get("status") == "active":
            break
        if c.get("status") in ("ended", "declined"):
            return None
        await asyncio.sleep(1)
    else:
        return None  # never answered within ring_timeout

    # Phase 2: call is active — wait up to TALK_SECONDS for a decision
    for _ in range(TALK_SECONDS):
        c = calls.get(call_id, {})
        if c.get("decision"):
            return c["decision"]
        if c.get("status") in ("ended", "declined"):
            return None
        await asyncio.sleep(1)
    return None


# ── escalation engine ─────────────────────────────────────────────────────────

async def _escalate(reason, source):
    global _active_incident, _incident_running, _escalation_task

    if _incident_running:
        logger.warning("Incident already running, ignoring: %s", reason)
        return
    _incident_running = True

    incident_id = str(uuid.uuid4())
    inc = {
        "id":           incident_id,
        "reason":       reason,
        "source":       source,
        "started_at":   _now(),
        "steps":        [],
        "timeline":     [],
        "step":         "detected",
        "step_at":      _now(),
        "step_history": ["detected"],
        "status":       "active",
        "resolved":     False,
        "outcome":      None,
        "ended_at":     None,
        "summary":      None,
    }
    incidents.append(inc)
    _active_incident = inc

    def _guard():
        """Raise CancelledError if this incident is no longer the active one."""
        if _active_incident is None or _active_incident.get("id") != incident_id:
            raise asyncio.CancelledError("incident no longer active")

    def step(text, simulated=False):
        _inc_step(inc, text, simulated)

    def resolve(outcome):
        if inc.get("resolved"):   # guard: asyncio.gather can call this from two branches
            return
        inc["resolved"]  = True
        inc["status"]    = "resolved"
        inc["outcome"]   = outcome
        inc["ended_at"]  = _now()
        _expire_incident_calls(inc["id"])
        # Human-readable summary: skip steps[0] ("Fall detected (…)") because inc["reason"] already says "Fall detected"
        steps_text = " → ".join(s["text"] for s in inc["steps"][1:])
        inc["summary"] = (
            f"{_fmt_ist(inc['started_at'])}: {inc['reason']}. "
            + steps_text
            + f". Outcome: {outcome}."
        )
        step(f"Resolved: {outcome}")  # also persists via _inc_step

    cn = PROFILE.get("call_name", PROFILE["name"])
    source_label = "demo trigger" if source == "fall" else source
    step(f"{reason} ({source_label})")

    # Build contact sequence from profile order; every contact gets 2 attempts
    CONTACT_SEQUENCE = [
        (c["id"], c["name"])
        for c in PROFILE["contacts"]
        if c["id"] != "ambulance"
    ]

    try:
        # Ask elder — up to two attempts (skipped for SOS: elder already asked for help)
        elder_verdict = None
        if source == "sos":
            step("SOS pressed — calling family")
        else:
            for attempt in (1, 2):
                _guard()
                inc["step"] = f"emergency_check_{attempt}"
                inc["step_history"].append(inc["step"])
                inc["step_at"] = _now()
                step(f"Asking {cn} ({attempt}/2)")
                ec_call = await _hk_start_call("parent", "emergency_check", incident_id, attempt=attempt)
                _guard()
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
            _guard()
            inc["ambulance_called"] = True  # set synchronously before any await so parallel contact branch can read it
            inc["step"]    = "ambulance"
            inc["step_history"].append(inc["step"])
            inc["step_at"] = _now()
            step("Calling ambulance (SIMULATED)", simulated=True)
            try:
                _guard()
                await _hk_start_call("ambulance", "ambulance", incident_id)
                # Also call + SMS the ambulance contact's real phone
                amb_contact = next((x for x in PROFILE["contacts"] if x["id"] == "ambulance"), {})
                asyncio.create_task(_twilio_notify(amb_contact, reason))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                step(f"Ambulance call error: {e}")

        async def do_contact_escalation():
            """Call each configured contact × 2 attempts. Returns 'resolved', 'ambulance', or 'exhausted'."""
            for cid, cname in CONTACT_SEQUENCE:
                for attempt in (1, 2):
                    _guard()
                    inc["step"]    = f"contact:{cid}:{attempt}"
                    inc["step_history"].append(inc["step"])
                    inc["step_at"] = _now()
                    step(f"Calling {cname} ({attempt}/2)")
                    try:
                        c = await _hk_start_call(cid, "family_alert", incident_id, attempt=attempt)
                        # Real phone call + SMS (fire-and-forget; non-blocking)
                        contact_obj = next((x for x in PROFILE["contacts"] if x["id"] == cid), {})
                        asyncio.create_task(_twilio_notify(contact_obj, reason))
                        _guard()
                        decision = await _wait_decision(c["call_id"], RING_SECONDS)
                        if decision == "call_ambulance":
                            step(f"{cname} requested ambulance")
                            return "ambulance"
                        elif decision == "coming":
                            if inc.get("ambulance_called"):
                                resolve(f"Ambulance (simulated) + {cname} is coming")
                            else:
                                resolve(f"{cname} is coming")
                            return "resolved"
                        elif decision == "handled":
                            resolve(f"{cname} handled the situation")
                            return "resolved"
                        else:
                            step(f"{cname} didn't answer")
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        step(f"Alert {cname} error: {e}")
            return "exhausted"

        if elder_verdict == "concern":
            resolve("concern_noted")
            return

        if elder_verdict == "ambulance":
            # Chest pain / can't breathe → triage call before dispatching
            inc["step"]    = "chest_pain_check"
            inc["step_history"].append(inc["step"])
            inc["step_at"] = _now()
            step("Chest pain — running symptom check")
            _guard()
            cp_call   = await _hk_start_call("parent", "chest_pain_check", incident_id)
            _guard()
            cp_verdict = await _wait_verdict(cp_call["call_id"], CHECK_SECONDS)
            # chest_pain_safe (all three clearly no): safe tips given; call family only
            # chest_pain_red or no tool call (safe default): ambulance + family in parallel
            if cp_verdict == "chest_pain_safe":
                family_result = await do_contact_escalation()
                if family_result != "resolved":
                    _guard()
                    await do_ambulance()
                    resolve("Ambulance dispatched after chest-pain concern (simulated)")
            else:
                await asyncio.gather(do_ambulance(), do_contact_escalation(), return_exceptions=True)
                resolve("Ambulance + family alerted (simulated)")
            return

        if elder_verdict is None and source != "sos":
            step(f"{cn} didn't respond — escalating to contacts")
        # elder_verdict "emergency" or "family_requested" → fall through

        _guard()
        family_result = await do_contact_escalation()
        if family_result != "resolved":
            _guard()
            await do_ambulance()
            resolve("Ambulance dispatched (simulated)")

    except asyncio.CancelledError:
        pass  # task cancelled by incident_close() or resolve() — stop cleanly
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
    if _incident_running:
        raise HTTPException(409, {"error": "emergency in progress"})
    if not HEYKOALA_API_KEY or not PUBLIC_BASE_URL:
        raise HTTPException(500, "HEYKOALA_API_KEY or PUBLIC_BASE_URL not configured")
    try:
        record = await _hk_start_call("parent", "checkin")
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"ok": True, "token": record["token"], "room_name": record["room_name"], "call_id": record["call_id"]}


@app.post("/voice/config")
async def voice_config(request: Request):
    body = await _parse_json(request)
    call_id = (body.get("metadata") or {}).get("call_id")
    call = calls.get(call_id) if call_id else None
    if call is None:
        logger.warning("voice/config: unknown call_id=%s, using fallback checkin config", call_id)
        call = {"call_id": call_id or "unknown", "purpose": "checkin", "lang": "kn"}
    try:
        return _config_for_call(call)
    except Exception as exc:
        logger.error("voice/config: error building config for call_id=%s: %s", call_id, exc, exc_info=True)
        # Return a minimal safe English config so the agent can speak
        safe = _family_config()
        safe["system_prompt"] = "You are ElderEcho. Say hello and ask if the person is okay. Speak English."
        safe["first_message"] = "Hello, this is ElderEcho. Are you okay?"
        return safe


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
    body   = await _parse_json(request)
    if call_id not in calls:
        return {"ok": False, "error": "call not found"}
    level  = body.get("level", "")
    reason = body.get("reason", "")
    if not level:
        return {"ok": False, "error": "missing param: level"}
    if level not in ("ok", "concern", "emergency", "ambulance"):
        return {"ok": False, "error": f"invalid level '{level}'; use ok, concern, emergency, or ambulance"}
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
    body     = await _parse_json(request)
    if call_id not in calls:
        return {"ok": False, "error": "call not found"}
    decision = body.get("decision", "")
    if not decision:
        return {"ok": False, "error": "missing param: decision"}
    calls[call_id]["decision"] = decision
    _persist_call(calls[call_id])
    logger.info("record_decision call=%s decision=%s", call_id[:8], decision)
    return {"ok": True}


@app.post("/tools/{call_id}/set_language")
async def tool_set_language(call_id: str, request: Request):
    _require_tool_auth(request)
    body = await _parse_json(request)
    lang = body.get("language", "")
    if not lang:
        return {"ok": False, "error": "missing param: language"}
    if lang not in ("kn", "en", "mix"):
        return {"ok": False, "error": "language must be kn, en, or mix"}
    PROFILE["language"] = lang
    _save_profile()
    if call_id in calls:
        calls[call_id]["lang"] = lang
    logger.info("set_language call=%s language=%s", call_id[:8], lang)
    return {"ok": True}


@app.post("/tools/{call_id}/request_family_call")
async def tool_request_family_call(call_id: str, request: Request):
    _require_tool_auth(request)
    body   = await _parse_json(request)
    if call_id not in calls:
        return {"ok": False, "error": "call not found"}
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
    body     = await _parse_json(request)
    if call_id not in calls:
        return {"ok": False, "error": "call not found"}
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


@app.post("/tools/{call_id}/call_family_member")
async def tool_call_family_member(call_id: str, request: Request):
    _require_tool_auth(request)
    body       = await _parse_json(request)
    contact_id = body.get("contact_id", "").strip()
    who        = body.get("who", "").strip()
    reason     = body.get("reason", "wants to chat")

    # Resolve contact: try contact_id first, then fuzzy 'who' field
    contact = None
    if contact_id:
        contact = next((c for c in PROFILE["contacts"] if c["id"] == contact_id), None)
    if not contact and who:
        contact = _resolve_contact(who)
    if not contact and contact_id:
        contact = _resolve_contact(contact_id)

    if not contact:
        ref = contact_id or who or "(none)"
        valid = [c["id"] for c in PROFILE["contacts"]]
        return {"ok": False, "error": f"unknown contact '{ref}'. Valid: {', '.join(valid)}"}

    cn    = PROFILE.get("call_name", PROFILE["name"])
    name  = contact["name"]
    phone = contact.get("phone", "")
    is_ambulance = contact.get("id") == "ambulance"

    # Add calling step to active incident timeline
    if _active_incident:
        step_text = f"Calling {name} · {phone}" if phone else f"Calling {name}"
        _inc_step(_active_incident, step_text, simulated=is_ambulance or not REAL_PHONE_CALLS)

    if is_ambulance:
        # Ambulance is always simulated — never a real HeyKoala/Twilio call
        logger.info("call_family_member SIMULATED ambulance call=%s", call_id[:8])
        return {"ok": True, "message": f"SIMULATED: Calling ambulance at {phone}. Dispatching to {PROFILE.get('address', 'your address')}."}

    async def _do():
        try:
            await _hk_start_call(contact["id"], "family_message")
        except Exception as exc:
            logger.error("family_message HeyKoala error for %s: %s", contact["id"], exc)
        asyncio.create_task(_twilio_notify(contact, reason, friendly=True))

    asyncio.create_task(_do())
    logger.info("call_family_member call=%s contact=%s reason=%s", call_id[:8], contact["id"], reason)
    return {"ok": True, "message": f"Calling {name} now. Their phone will ring and they will get a message."}


# ── auth ──────────────────────────────────────────────────────────────────────

@app.post("/api/login")
async def api_login(request: Request):
    body     = await request.json()
    email    = str(body.get("email", "")).strip().lower()
    password = str(body.get("password", ""))
    if not hmac.compare_digest(email, FAMILY_EMAIL.lower()):
        raise HTTPException(401, "Invalid email or password")
    if not hmac.compare_digest(password, FAMILY_PASSWORD):
        raise HTTPException(401, "Invalid email or password")
    response = JSONResponse({"ok": True})
    response.set_cookie(
        "ee_session", _make_session_token(),
        httponly=True, samesite="lax", max_age=86400 * 30,
    )
    return response


@app.post("/api/logout")
async def api_logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie("ee_session")
    return response


# ── profile API ───────────────────────────────────────────────────────────────

@app.get("/api/profile")
async def api_get_profile():
    return PROFILE


@app.post("/api/profile")
async def api_save_profile(request: Request):
    global PROFILE
    body = await request.json()

    errors = []
    if not str(body.get("name", "")).strip():
        errors.append("Elder full name is required")
    if not str(body.get("call_name", "")).strip():
        errors.append("Call name (how to address them) is required")
    try:
        age = int(body.get("age", 0))
        if not (1 <= age <= 120):
            raise ValueError
    except (ValueError, TypeError):
        errors.append("Age must be a number between 1 and 120")
    # Fix 8: validate doctor_phone (empty or +91 + 10 digits, spaces/dashes stripped)
    doc_phone = re.sub(r"[\s\-]", "", str(body.get("doctor_phone", ""))).strip()
    if doc_phone and not re.match(r"^\+91\d{10}$", doc_phone):
        errors.append(
            f"Doctor phone must be +91 followed by 10 digits (or empty); got '{doc_phone}'"
        )
    # Fix 8: validate ambulance_number (3–15 digits, optional leading +)
    amb_raw = str(body.get("ambulance_number", "108")).strip() or "108"
    if not re.match(r"^\+?\d{3,15}$", re.sub(r"\s", "", amb_raw)):
        errors.append(
            f"Ambulance number must be 3–15 digits (optional +); got '{amb_raw}'"
        )
    if errors:
        raise HTTPException(400, "; ".join(errors))

    # Fix 7: validate medicine times
    for med in body.get("medicines", []):
        t = str(med.get("time", "")).strip()
        if t and not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", t):
            raise HTTPException(400, f"Invalid medicine time '{t}' — use HH:MM (00:00–23:59)")

    # Contacts: Fix 5 (normalize phones), Fix 6 (≥1 required), Fix 8 (unique IDs)
    contacts = []
    used_ids: set = set()
    for idx, c in enumerate(body.get("contacts", [])):
        # Fix 5: strip spaces and dashes before +91 check
        phone = re.sub(r"[\s\-]", "", str(c.get("phone", ""))).strip()
        if phone and not re.match(r"^\+91[0-9]{10}$", phone):
            raise HTTPException(
                400,
                f"Phone for '{c.get('name', 'contact')}' must be +91 followed by 10 digits (got '{phone}')"
            )
        # Fix 8: keep provided id; generate from name with -2/-3 for duplicates
        raw_id = str(c.get("id", "")).strip()
        if raw_id:
            cid = raw_id
        else:
            base = _slugify(str(c.get("name", ""))) or f"contact-{idx+1}"
            cid = base
            n = 2
            while cid in used_ids:
                cid = f"{base}-{n}"
                n += 1
        used_ids.add(cid)
        contacts.append({
            "id":       cid,
            "name":     str(c.get("name", "")).strip(),
            "relation": str(c.get("relation", "")).strip(),
            "phone":    phone,
        })

    # Fix 6: at least one non-ambulance family contact required
    if not contacts:
        raise HTTPException(400, "At least one family contact is required")

    # Ambulance is always the last contact
    amb_num = str(body.get("ambulance_number", "108")).strip() or "108"
    if re.match(r"^\d+$", amb_num):
        amb_phone = f"+91{amb_num}" if len(amb_num) > 3 else amb_num  # 108 stays as 108
    else:
        amb_phone = amb_num
    contacts.append({
        "id":       "ambulance",
        "name":     "Ambulance",
        "relation": "ambulance",
        "phone":    amb_phone,
    })

    was_first = not PROFILE.get("setup_complete", False)
    PROFILE.update({
        "name":             str(body["name"]).strip(),
        "call_name":        str(body["call_name"]).strip(),
        "gender":           body.get("gender", "female"),
        "age":              int(body["age"]),
        "address":          str(body.get("address", "")).strip(),
        "language":         body.get("language") or PROFILE.get("language"),
        "conditions":       [c.strip() for c in body.get("conditions", []) if str(c).strip()],
        "allergies":        [a.strip() for a in body.get("allergies", []) if str(a).strip()],
        "doctor_name":      str(body.get("doctor_name", "")).strip(),
        "doctor_phone":     str(body.get("doctor_phone", "")).strip(),
        "medicines":        body.get("medicines", []),
        "checkin_times":    body.get("checkin_times", []),
        "ambulance_number": amb_num,
        "contacts":         contacts,
        "setup_complete":   True,
    })
    _save_profile()
    return {"ok": True, "first_setup": was_first}


# ── language preference ────────────────────────────────────────────────────────

@app.get("/api/language")
async def get_language():
    return {"language": PROFILE.get("language")}


@app.post("/api/language")
async def set_language_api(request: Request):
    body = await request.json()
    lang = body.get("language", "")
    if lang not in ("kn", "en", "mix"):
        raise HTTPException(400, "language must be 'kn', 'en', or 'mix'")
    PROFILE["language"] = lang
    _save_profile()
    return {"ok": True, "language": lang}


# ── call lifecycle ────────────────────────────────────────────────────────────

def _is_live_ringing(call: dict, max_age: int = 60) -> bool:
    """True only if the call is ringing, has a token, and belongs to the current active incident (or is a fresh checkin)."""
    if call.get("status") != "ringing":
        return False
    if not call.get("token"):
        return False
    inc_id = call.get("incident_id")
    if inc_id:
        # Emergency call: only live if its incident is still the active one
        if _active_incident is None or _active_incident["id"] != inc_id:
            return False
        return True
    # Checkin/standalone call: use age-based check
    try:
        created = datetime.fromisoformat(call["created_at"].replace("Z", "+00:00"))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - created).total_seconds() < max_age
    except Exception:
        return False


@app.get("/api/poll/{who}")
async def poll(who: str):
    target_calls = [c for c in calls.values() if c["target"] == who]
    ringing = [c for c in target_calls if _is_live_ringing(c)]

    # Latest call for this target regardless of status (used by contact.html after answering)
    latest_any = max(target_calls, key=lambda c: c.get("created_at", ""), default=None)
    latest_safe = None
    if latest_any:
        latest_safe = {k: v for k, v in latest_any.items() if k not in ("token", "transcript")}

    if not ringing:
        return {"who": who, "call": None, "latest": latest_safe}

    # Prefer emergency/check calls over checkin if both are ringing simultaneously
    _PRIORITY_PURPOSES = {"emergency_check", "chest_pain_check"}
    priority = [c for c in ringing if c.get("purpose") in _PRIORITY_PURPOSES]
    latest = max(priority or ringing, key=lambda c: c["created_at"])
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
    global _escalation_task
    if not HEYKOALA_API_KEY or not PUBLIC_BASE_URL:
        raise HTTPException(500, "HEYKOALA_API_KEY or PUBLIC_BASE_URL not configured")
    if _incident_running:
        raise HTTPException(409, "Incident already in progress")
    _escalation_task = asyncio.create_task(_escalate("Fall detected", "fall"))
    return {"ok": True}


@app.post("/api/incident/simulate_fall")
async def incident_simulate_fall():
    """Dashboard 'Simulate fall' button alias for /api/demo/fall."""
    global _escalation_task
    if not HEYKOALA_API_KEY or not PUBLIC_BASE_URL:
        raise HTTPException(500, "HEYKOALA_API_KEY or PUBLIC_BASE_URL not configured")
    if _incident_running:
        raise HTTPException(409, "Incident already in progress")
    _escalation_task = asyncio.create_task(_escalate("Fall detected", "fall"))
    return {"ok": True}


async def _parse_json(request: Request) -> dict:
    """Parse JSON body; raises _InvalidJSONError (→ 400) instead of propagating JSONDecodeError."""
    try:
        return await request.json()
    except Exception:
        raise _InvalidJSONError()


def _device_auth(request: Request):
    """Check X-Device-Key (or X-Device-Secret alias) against DEVICE_KEY."""
    if not DEVICE_KEY:
        raise HTTPException(503, "DEVICE_KEY not configured — set it in .env to enable device triggers")
    key = request.headers.get("X-Device-Key", "") or request.headers.get("X-Device-Secret", "")
    if not hmac.compare_digest(key, DEVICE_KEY):
        raise HTTPException(403, "Invalid device key")


@app.post("/api/device/event")
async def device_event(request: Request):
    """Main pendant / IoT trigger endpoint.

    POST with header ``X-Device-Key: <DEVICE_KEY>`` and body ``{"type": "fall"|"sos"|"ok"}``.

    - fall → escalate 'Fall detected'  (source='pendant')
    - sos  → escalate 'SOS triggered'  (source='sos')
    - ok   → heartbeat / elder is fine; returns ok=True immediately
    """
    _device_auth(request)
    body    = await _parse_json(request)
    ev_type = str(body.get("type", "")).strip().lower()

    if ev_type == "ok":
        global _active_incident, _incident_running, _escalation_task
        if _escalation_task and not _escalation_task.done():
            _escalation_task.cancel()
        _escalation_task = None
        if _active_incident:
            at     = _now()
            inc_id = _active_incident["id"]
            _expire_incident_calls(inc_id)
            _active_incident["status"]   = "resolved"
            _active_incident["resolved"] = True
            _active_incident["ended_at"] = at
            _active_incident["outcome"]  = "elder_pressed_ok"
            _active_incident["timeline"].append(
                {"at": at, "text": "Elder pressed OK on pendant", "label": _fmt_time(at)}
            )
            _persist_incident(_active_incident)
            _active_incident = None
        _incident_running = False
        return {"ok": True, "type": "ok"}

    if ev_type not in ("fall", "sos"):
        raise HTTPException(400, f"Unknown event type '{ev_type}'. Expected: fall, sos, ok")

    if not HEYKOALA_API_KEY or not PUBLIC_BASE_URL:
        raise HTTPException(500, "HEYKOALA_API_KEY or PUBLIC_BASE_URL not configured")
    if _incident_running:
        raise HTTPException(409, "Incident already in progress")

    if ev_type == "fall":
        _escalation_task = asyncio.create_task(_escalate("Fall detected", "pendant"))
        return {"ok": True, "type": "fall", "source": "pendant"}
    else:  # sos
        _escalation_task = asyncio.create_task(_escalate("SOS triggered", "sos"))
        return {"ok": True, "type": "sos", "source": "sos"}


@app.post("/api/device/fall")
async def device_fall(request: Request):
    """Backward-compatible alias for POST /api/device/event with type=fall."""
    global _escalation_task
    _device_auth(request)
    if not HEYKOALA_API_KEY or not PUBLIC_BASE_URL:
        raise HTTPException(500, "HEYKOALA_API_KEY or PUBLIC_BASE_URL not configured")
    if _incident_running:
        raise HTTPException(409, "Incident already in progress")
    _escalation_task = asyncio.create_task(_escalate("Fall detected", "pendant"))
    return {"ok": True, "source": "pendant"}


@app.post("/api/incident/close")
async def incident_close():
    """Dashboard 'Close incident' button."""
    global _active_incident, _incident_running, _escalation_task
    if _escalation_task and not _escalation_task.done():
        _escalation_task.cancel()
    _escalation_task = None
    if _active_incident:
        at      = _now()
        inc_id  = _active_incident["id"]
        _expire_incident_calls(inc_id)
        _active_incident["status"]   = "resolved"
        _active_incident["resolved"] = True
        _active_incident["ended_at"] = at
        _active_incident["outcome"]  = "manually_closed"
        _active_incident["timeline"].append({
            "at": at, "text": "Manually closed by operator", "label": _fmt_time(at),
        })
        steps_text = " → ".join(
            s["text"] for s in _active_incident.get("steps", [])[1:]
        )
        _active_incident["summary"] = (
            f"Closed manually by family at {_fmt_ist(at)}."
            + (f" Steps: {steps_text}." if steps_text else "")
        )
        _persist_incident(_active_incident)
        _active_incident = None
    _incident_running = False
    return {"ok": True}


@app.get("/api/summary")
async def get_summary():
    cn = PROFILE.get("call_name", PROFILE.get("name", "Elder"))
    resolved = [i for i in incidents if i.get("resolved")]
    if not resolved:
        return {"summary": f"No incidents today. {cn} is well."}
    return {"summary": resolved[-1].get("summary", "Incident resolved.")}


@app.get("/api/public/state")
async def get_public_state():
    """Unauthenticated endpoint for elder's device (home.html) and contact pages.
    Returns only the fields needed for UI — NO phones, address, or transcripts.
    """
    contacts = [
        {"id": c["id"], "name": c.get("name", ""), "relation": c.get("relation", "")}
        for c in PROFILE.get("contacts", [])
        if c["id"] != "ambulance"
    ]
    active_inc = None
    if _active_incident:
        active_inc = {
            "id":        _active_incident["id"],
            "status":    _active_incident.get("status", "active"),
            "kind":      _active_incident.get("reason", ""),
            "started_at": _active_incident.get("started_at"),
            "timeline":  _active_incident.get("timeline", []),
        }
    return {
        "call_name":       PROFILE.get("call_name") or PROFILE.get("name") or "Elder",
        "gender":          PROFILE.get("gender", "unknown"),
        "language":        PROFILE.get("language"),
        "active_incident": active_inc,
        "contacts":        contacts,
    }


@app.get("/api/state")
async def get_state():
    recent_calls = sorted(calls.values(), key=lambda c: c.get("created_at", ""), reverse=True)[:20]
    safe_calls = [{k: v for k, v in c.items() if k not in ("token", "transcript")} for c in recent_calls]

    # Active or most recent incident for dashboard display
    display_incident = _active_incident or (incidents[-1] if incidents else None)

    # Last resolved summary
    resolved = [i for i in incidents if i.get("resolved")]
    last_summary = resolved[-1]["summary"] if resolved else None

    # Contacts without ambulance entry
    contacts = [c for c in PROFILE.get("contacts", []) if c["id"] != "ambulance"]

    # Return today's medicines from profile as pending items
    profile_meds = PROFILE.get("medicines", [])
    if profile_meds and isinstance(profile_meds, list):
        medicines = [
            {"name": m.get("name", ""), "dose": m.get("dose", ""),
             "time": m.get("time", ""), "status": "pending"}
            for m in profile_meds if isinstance(m, dict) and m.get("name")
        ]
    else:
        medicines = []

    return {
        "profile":          PROFILE,
        "incident":         display_incident,
        "active_incident":  _active_incident,
        "recent_incidents": incidents[-5:],
        "recent_calls":     safe_calls,
        "contacts":         contacts,
        "status":           "emergency" if _active_incident else "ok",
        "medicines":        medicines,
        "notes":            [],
        "last_summary":     last_summary,
    }


# ── debug ─────────────────────────────────────────────────────────────────────

@app.get("/api/debug/config/{purpose}")
async def debug_config(purpose: str, lang: str = "kn"):
    """Return the exact JSON ElderEcho would send to HeyKoala for a given purpose + language."""
    if lang not in ("kn", "en", "mix"):
        raise HTTPException(400, "lang must be 'kn', 'en', or 'mix'")
    mock_call = {
        "call_id":     "debug-00000000",
        "purpose":     purpose,
        "lang":        lang,
        "attempt":     1,
        "target":      "parent" if purpose not in ("family_alert", "ambulance") else next(
            (c["id"] for c in PROFILE.get("contacts", []) if c["id"] != "ambulance"), "contact"
        ),
        "incident_id": None,
    }
    cfg = _config_for_call(mock_call)
    # Redact API key from debug output
    if "llm_config" in cfg and "config" in cfg["llm_config"]:
        cfg["llm_config"] = dict(cfg["llm_config"])
        cfg["llm_config"]["config"] = {
            k: ("***" if k == "api_key" else v)
            for k, v in cfg["llm_config"]["config"].items()
        }
    return cfg


# ── static files ──────────────────────────────────────────────────────────────

app.mount(
    "/",
    StaticFiles(directory=Path(__file__).parent.parent / "web", html=True),
    name="static",
)
