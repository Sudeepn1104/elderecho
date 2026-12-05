"""Ringing calls for the parent and contact pages (Build Kit, Step 4).

Every voice call ElderEcho places to a person (Amma, Ravi, Meena...) is a HeyKoala web call.
The browser page of that person polls GET /api/poll/{who}, sees the ringing call, joins it
with the HeyKoala browser SDK (token only, no LiveKit URL needed), reports what happened
through POST /api/calls/{id}/{event} and sends each finished line of speech to
POST /api/calls/{id}/transcript (read back with GET /api/transcript).

Wire it into main.py (before the static mount):

    from backend import calls
    app.include_router(calls.router)

Used by the escalation engine (Step 5) like this:

    call = await calls.create_call("ravi", "family_alert", context={"incident_id": inc_id, "message": "..."})
    ev = await calls.wait_for(call["id"], {"decision", "declined"}, timeout=RING_SECONDS)
    # ev is None on timeout, else {"type": "decision", "decision": "coming", ...}

and from /voice/config: calls.get_call(metadata["call_id"]) gives who / purpose / context.

The agent's tools (record_decision, report_status) should call calls.add_event(...) too, so a
spoken answer and a button press take the same path.
"""

import asyncio
import logging
import os
import time
import uuid
from typing import Awaitable, Callable, Optional

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

logger = logging.getLogger(__name__)
router = APIRouter()

# A call nobody joined stops ringing after this many seconds (the escalation engine
# normally moves on sooner, after RING_SECONDS).
RING_EXPIRE_SECONDS = int(os.getenv("RING_EXPIRE_SECONDS", "120"))

DECISIONS = {"call_ambulance", "coming", "handled"}
VERDICTS = {"ok", "unclear", "emergency"}
SIMPLE_EVENTS = {"joined", "declined", "ended"}

CALLS: dict[str, dict] = {}
_changed = asyncio.Condition()
_listeners: list[Callable[[dict, dict], Awaitable[None] | None]] = []


def _env(name: str) -> str:
    # Read at call time: main.py runs load_dotenv() after importing this module.
    return os.getenv(name, "").strip()


def _public(call: dict) -> dict:
    """What the pages see (no internal bookkeeping)."""
    return {k: v for k, v in call.items() if k not in ("events", "transcript")} | {"events": call["events"][-10:]}


def latest_transcript() -> dict:
    """Transcript of the newest call that has one, for the dashboard's "Live call" card.

    Sudeep: include this in GET /api/state as "transcript" (and add "en" to each line once
    Bedrock translates it). The dashboard also reads GET /api/transcript directly.
    """
    with_lines = [c for c in CALLS.values() if c["transcript"]]
    if not with_lines:
        return {"call_id": None, "who": None, "purpose": None, "status": None, "lines": []}
    call = max(with_lines, key=lambda c: c["created_at"])
    return {"call_id": call["id"], "who": call["who"], "purpose": call["purpose"],
            "status": call["status"], "lines": call["transcript"][-30:]}


async def create_call(who: str, purpose: str, context: Optional[dict] = None, name: Optional[str] = None) -> dict:
    """Create a HeyKoala web call for `who` and mark it ringing on their page."""
    api_key, base = _env("HEYKOALA_API_KEY"), _env("HEYKOALA_BASE_URL").rstrip("/")
    public_base = _env("PUBLIC_BASE_URL").rstrip("/")
    if not (api_key and base and public_base):
        raise RuntimeError("HEYKOALA_API_KEY, HEYKOALA_BASE_URL and PUBLIC_BASE_URL must be set in .env")

    call_id = str(uuid.uuid4())
    payload = {
        "participant_name": name or who.title(),
        "participant_identity": who,
        "metadata": {"call_id": call_id, "who": who, "purpose": purpose},
        "webhook_url": f"{public_base}/voice/config",
        # Noise filter, set exactly as the HeyKoala integration guide says.
        "noise_cancellation": True,
        "noise_cancellation_provider": "krisp_viva",
        "noise_cancellation_level": 75,
    }
    logger.info("HeyKoala /webCall request: %s", payload)
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(f"{base}/webCall", json=payload, headers={"X-API-Key": api_key})
    logger.info("HeyKoala /webCall response %s: %s", resp.status_code, resp.text[:500])
    resp.raise_for_status()
    data = resp.json()

    call = {
        "id": call_id,
        "who": who,
        "purpose": purpose,  # checkin | emergency_check | family_alert | family_message | ambulance
        "status": "ringing",  # ringing -> joined -> ended, or ringing -> declined / expired
        "created_at": time.time(),
        "token": data["token"],  # pages join with the HeyKoala SDK using only this token
        "room_name": data["room_name"],
        "context": context or {},
        "decision": None,
        "verdict": None,
        "events": [],
        "transcript": [],  # [{id, speaker: agent|user, text, at}] sent by the page during the call
    }
    CALLS[call_id] = call
    await _notify(call, {"type": "ringing", "at": call["created_at"]})
    return call


def get_call(call_id: str) -> Optional[dict]:
    return CALLS.get(call_id)


def on_event(fn: Callable[[dict, dict], Awaitable[None] | None]) -> None:
    """Register fn(call, event), run after every call event (e.g. to add timeline rows)."""
    _listeners.append(fn)


async def add_event(call_id: str, kind: str, **data) -> dict:
    """Record joined / declined / ended / decision / verdict for a call."""
    call = CALLS.get(call_id)
    if not call:
        raise KeyError(call_id)
    event = {"type": kind, "at": time.time(), **data}
    if kind in ("joined", "declined", "ended"):
        call["status"] = kind
    elif kind == "decision":
        call["decision"] = data.get("decision")
    elif kind == "verdict":
        call["verdict"] = data.get("level")
    logger.info("call %s (%s/%s) event: %s", call_id, call["who"], call["purpose"], event)
    await _notify(call, event)
    return event


async def wait_for(call_id: str, kinds: set[str], timeout: float) -> Optional[dict]:
    """Wait until the call gets an event whose type is in `kinds`. None on timeout."""
    call = CALLS[call_id]
    seen = len(call["events"])

    def match():
        return next((e for e in call["events"][seen:] if e["type"] in kinds), None)

    async with _changed:
        try:
            await asyncio.wait_for(_changed.wait_for(match), timeout)
        except asyncio.TimeoutError:
            return None
    return match()


async def _notify(call: dict, event: dict) -> None:
    call["events"].append(event)
    async with _changed:
        _changed.notify_all()
    for fn in _listeners:
        try:
            res = fn(call, event)
            if asyncio.iscoroutine(res):
                await res
        except Exception:
            logger.exception("call event listener failed")


def _expire_stale() -> None:
    now = time.time()
    for call in CALLS.values():
        if call["status"] == "ringing" and now - call["created_at"] > RING_EXPIRE_SECONDS:
            call["status"] = "expired"


# ---------------------------------------------------------------- HTTP


@router.get("/api/poll/{who}")
async def poll(who: str):
    """Newest ringing call for 'parent' or a contact id, plus their latest call (any status)."""
    _expire_stale()
    mine = sorted((c for c in CALLS.values() if c["who"] == who), key=lambda c: c["created_at"])
    ringing = [c for c in mine if c["status"] == "ringing"]
    return {
        "who": who,
        "call": _public(ringing[-1]) if ringing else None,
        "latest": _public(mine[-1]) if mine else None,
    }


class DecisionBody(BaseModel):
    decision: str
    reason: Optional[str] = None


class VerdictBody(BaseModel):
    level: str
    reason: Optional[str] = None


def _need(call_id: str) -> dict:
    call = CALLS.get(call_id)
    if not call:
        raise HTTPException(404, "Unknown call")
    return call


class TranscriptBody(BaseModel):
    id: str
    speaker: str  # "agent" or "user" (from the HeyKoala SDK)
    text: str


@router.post("/api/calls/{call_id}/transcript")
async def transcript(call_id: str, body: TranscriptBody):
    """A finished line of speech from the SDK on the page. Same id again = corrected line."""
    call = _need(call_id)
    line = {"id": body.id, "speaker": body.speaker, "text": body.text.strip()[:1000], "at": time.time()}
    for i, old in enumerate(call["transcript"]):
        if old["id"] == body.id:
            call["transcript"][i] = line | {"at": old["at"]}
            break
    else:
        call["transcript"].append(line)
        call["transcript"] = call["transcript"][-200:]
    logger.info("call %s transcript %s: %s", call_id, body.speaker, line["text"])
    return {"ok": True}


@router.get("/api/transcript")
async def get_transcript():
    return latest_transcript()


@router.post("/api/calls/{call_id}/decision")
async def decision(call_id: str, body: DecisionBody):
    _need(call_id)
    if body.decision not in DECISIONS:
        raise HTTPException(422, f"decision must be one of {sorted(DECISIONS)}")
    return await add_event(call_id, "decision", decision=body.decision, reason=body.reason, source="button")


@router.post("/api/calls/{call_id}/verdict")
async def verdict(call_id: str, body: VerdictBody):
    _need(call_id)
    if body.level not in VERDICTS:
        raise HTTPException(422, f"level must be one of {sorted(VERDICTS)}")
    return await add_event(call_id, "verdict", level=body.level, reason=body.reason, source="button")


@router.post("/api/calls/{call_id}/{event}")
async def simple_event(call_id: str, event: str):
    _need(call_id)
    if event not in SIMPLE_EVENTS:
        raise HTTPException(404, "Unknown call event")
    return await add_event(call_id, event)
