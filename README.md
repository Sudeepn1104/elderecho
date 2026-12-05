# ElderEcho

Kannada voice companion for elderly parents, powered by HeyKoala + Sarvam + AWS Bedrock.

## Setup

1. **Fill in `.env`** — two values are required before running:

   ```
   PUBLIC_BASE_URL=https://your-tunnel.ngrok.io   # public URL HeyKoala can reach
   LIVEKIT_URL=wss://your-project.livekit.cloud    # from your LiveKit dashboard
   ```

   For local development expose port 8000 publicly:
   ```
   ngrok http 8000
   # then set PUBLIC_BASE_URL to the https://... URL ngrok prints
   ```

2. **Install dependencies**:
   ```
   pip install -r requirements.txt
   ```

3. **Run** (from the project root):
   ```
   uvicorn backend.main:app --reload --port 8000 --no-access-log
   ```

4. Open **http://localhost:8000** in a browser and press **Start**.

## How it works

- The browser POSTs `/api/call/start` → server calls HeyKoala `/webCall` and gets a LiveKit token.
- HeyKoala's agent POSTs `/voice/config` to fetch the Kannada system prompt, STT/LLM/TTS settings.
- The browser joins the LiveKit room and streams audio bidirectionally.
