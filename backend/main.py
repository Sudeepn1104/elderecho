import logging
import os
import uuid
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

HEYKOALA_BASE_URL = os.getenv("HEYKOALA_BASE_URL", "").rstrip("/")
HEYKOALA_API_KEY = os.getenv("HEYKOALA_API_KEY", "")
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
LIVEKIT_URL = os.getenv("LIVEKIT_URL", "")

app = FastAPI(title="ElderEcho")


@app.post("/api/call/start")
async def start_call():
    if not HEYKOALA_API_KEY:
        raise HTTPException(500, "HEYKOALA_API_KEY not configured")
    if not PUBLIC_BASE_URL:
        raise HTTPException(500, "PUBLIC_BASE_URL not configured")

    call_id = str(uuid.uuid4())
    webhook_url = f"{PUBLIC_BASE_URL}/voice/config"

    payload = {
        "participant_name": "Amma",
        "participant_identity": "parent",
        "metadata": {"call_id": call_id},
        "webhook_url": webhook_url,
    }

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{HEYKOALA_BASE_URL}/webCall",
            json=payload,
            headers={"X-API-Key": HEYKOALA_API_KEY},
        )
        resp.raise_for_status()

    data = resp.json()
    return {
        "token": data["token"],
        "room_name": data["room_name"],
        "livekit_url": LIVEKIT_URL,
    }


@app.post("/voice/config")
async def voice_config(request: Request):
    body = await request.json()
    logger.info("voice/config webhook: %s", body)

    return {
        "system_prompt": (
            "You are ElderEcho, a warm companion for an elderly woman you call Amma. "
            "Speak simple Kannada by default; if she speaks English, reply in English. "
            "Short sentences, one question at a time."
        ),
        "first_message": "ನಮಸ್ಕಾರ ಅಮ್ಮಾ, ಹೇಗಿದ್ದೀರಾ?",
        # Field names follow the HeyKoala integration guide. With saaras:v4 + "unknown"
        # and voice/language below, the agent joined and left silently (tested 5 Dec).
        "stt_config": {
            "provider": "sarvam",
            "config": {"model": "saaras:v3", "language": "kn-IN"},
        },
        "llm_config": {
            "provider": "bedrock",
            "config": {
                "model": "global.anthropic.claude-haiku-4-5-20251001-v1:0",
                "temperature": 0.3,
            },
        },
        "tts_config": {
            "provider": "sarvam",
            "config": {
                "model": "bulbul:v4-flash",
                "speaker": "chaitra_kn_conversation",
                "target_language_code": "kn-IN",
            },
        },
    }


from backend import calls  # noqa: E402  (Step 4: ringing calls for the parent/contact pages)

app.include_router(calls.router)

app.mount(
    "/",
    StaticFiles(directory=Path(__file__).parent.parent / "web", html=True),
    name="static",
)
