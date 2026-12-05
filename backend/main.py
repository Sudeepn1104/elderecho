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
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")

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
        "noise_cancellation": True,
        "noise_cancellation_provider": "krisp_viva",
        "noise_cancellation_level": 75,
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
    }


@app.post("/voice/config")
async def voice_config(request: Request):
    body = await request.json()
    logger.info("voice/config webhook: %s", body)

    # --- TESTING CONFIG ---
    return {
        "system_prompt": (
            "You are ElderEcho, a warm companion for an elderly woman you call Amma. "
            "Speak simple Kannada by default; if she speaks English, reply in English. "
            "Short sentences, one question at a time."
        ),
        "model_type": "standard",
        "first_message": "ನಮಸ್ಕಾರ ಅಮ್ಮಾ, ಹೇಗಿದ್ದೀರಾ?",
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
    # --- FULL PRODUCTION CONFIG (restore when done testing) ---
    # return {
    #     "model_type": "standard",
    #     "uninterruptible_greeting": False,
    #     "system_prompt": (
    #         "You are ElderEcho, a warm companion for an elderly woman you call Amma. "
    #         "Speak simple Kannada by default; if she speaks English, reply in English. "
    #         "Short sentences, one question at a time."
    #     ),
    #     "first_message": "ನಮಸ್ಕಾರ ಅಮ್ಮಾ, ಹೇಗಿದ್ದೀರಾ?",
    #     "stt_config": {
    #         "provider": "sarvam",
    #         "config": {"model": "saaras:v4", "language": "unknown"},
    #     },
    #     "llm_config": {
    #         "provider": "bedrock",
    #         "config": {
    #             "model": "apac.anthropic.claude-3-5-sonnet-20241022-v2:0",
    #         },
    #     },
    #     "tts_config": {
    #         "provider": "sarvam",
    #         "config": {
    #             "model": "bulbul:v4-flash",
    #             "target_language_code": "kn-IN",
    #             "speaker": "chaitra_kn_conversation",
    #         },
    #     },
    #     "call_event_webhook": {
    #         "webhook_url": f"{PUBLIC_BASE_URL}/voice/events",
    #         "call_events": [
    #             "room_started",
    #             "room_finished",
    #             "participant_joined",
    #             "participant_left",
    #         ],
    #     },
    # }


@app.post("/voice/events")
async def voice_events(request: Request):
    body = await request.json()
    logger.info("voice/events webhook: %s", body)
    return {"ok": True}


from backend import calls  # noqa: E402  (Step 4: ringing calls for the parent/contact pages)

app.include_router(calls.router)

app.mount(
    "/",
    StaticFiles(directory=Path(__file__).parent.parent / "web", html=True),
    name="static",
)
