# ElderEcho: what the web pages need from the backend

These are the endpoint names from the Build Kit. Rahul's pages (`home.html`, `contact.html`, `dashboard.html`) call them.

- **Step 4 (Rahul, done):** `backend/calls.py`, the ringing calls. To switch it on, add two lines to `main.py`, before `app.mount(...)`:
  ```python
  from backend import calls
  app.include_router(calls.router)
  ```
- **Steps 3, 5 and 8 (Sudeep):** the endpoints in the second half of this file. The pages read the shapes shown below. Every field is optional: a page shows what it gets.

Every page also runs with no backend: add `?mock=1` to the URL (`?mock=0` turns it off). `web/api.js` → `mockApi` then plays the whole flow in the browser with short timers. It is also a working reference for the rules.

## 1. Calls (`backend/calls.py`, done)

Every call ElderEcho places to a person is a HeyKoala web call. That person's page polls, rings, joins with the HeyKoala browser SDK (`web/vendor/heykoala-client-0.2.0.js`, token only, **no LIVEKIT_URL needed**) and reports back.

```python
call = await calls.create_call(who, purpose, context={...})
# who: "parent" or a contact id from profile.json ("ravi", "meena")
# purpose: checkin | emergency_check | family_alert | family_message | ambulance
# context: shown on the page. Use "message" (why we are calling) and "incident_id".

ev = await calls.wait_for(call["id"], {"decision", "declined"}, timeout=RING_SECONDS)
# None on timeout, else e.g. {"type": "decision", "decision": "coming", "source": "button"}

calls.get_call(call_id)                       # in /voice/config: metadata["call_id"] gives who / purpose / context
await calls.add_event(call_id, "decision", decision="coming", source="agent")   # from the record_decision tool
await calls.add_event(call_id, "verdict", level="ok", reason="...", source="agent")  # from the report_status tool
calls.on_event(fn)                            # fn(call, event) runs after every event, e.g. to add timeline rows
```

HTTP endpoints, used by the pages:

| Endpoint | What it does |
|---|---|
| `GET /api/poll/{who}` | Returns `{"call": <newest ringing call or null>, "latest": <their newest call, any status>}`. A call has `id, who, purpose, status, token, room_name, context, decision, verdict`. |
| `POST /api/calls/{id}/joined` | The page picked up. Amma's page joins by itself, contacts tap Answer. |
| `POST /api/calls/{id}/declined` | The contact tapped Decline. Escalation should move to the next person straight away. |
| `POST /api/calls/{id}/ended` | The person hung up. |
| `POST /api/calls/{id}/decision` | Body `{"decision": "call_ambulance" \| "coming" \| "handled"}`. These are the contact's fallback buttons: "Call ambulance", "I'm going", "She's fine". |
| `POST /api/calls/{id}/transcript` | Body `{"id", "speaker": "agent" \| "user", "text"}`: one finished line of speech, sent by the page from the SDK. Same `id` again replaces the line. |
| `GET /api/transcript` | The newest call's transcript: `{call_id, who, purpose, status, lines: [{id, speaker, text, at}]}`. The dashboard reads this directly. |
| `POST /api/calls/{id}/verdict` | Body `{"level": "ok" \| "unclear" \| "emergency"}`. Amma's "I'm okay" button sends `ok`. |

A ringing call nobody picks up turns `expired` after `RING_EXPIRE_SECONDS` (default 120). To stop a call that is ringing or in progress (for example when the incident is resolved), add an `ended` event. Amma's page then hangs up and clears the "are you okay?" screen.

HeyKoala has no "end call" endpoint, so `ended` is tracked only on our side.

## 2. Endpoints for Sudeep (Steps 3, 5 and 8)

| Endpoint | Button | Returns |
|---|---|---|
| `POST /api/checkin` | Start check-in | anything; creates a `checkin` call for `parent` |
| `POST /api/incident/simulate_fall` | Simulate fall | anything; `{"ok": false, "detail": "..."}` is shown as a message |
| `POST /api/incident/close` | Close incident | anything |
| `GET /api/summary` | Show daily summary | `{"summary": "💚 ... Ask her about: ..."}` |
| `GET /api/state` | (polled every 2 s) | see below |

```json
{
  "status": "ok | emergency",
  "incident": {
    "id": "inc-1", "reason": "fall",
    "status": "active | resolved",
    "step": "emergency_check | contact:ravi | contact:meena | ambulance",
    "started_at": 1733390000.5, "ended_at": null,
    "timeline": [ { "at": 1733390000.5, "text": "Fall detected", "simulated": false, "uncertain": false } ],
    "summary": "event summary once resolved"
  },
  "last_summary": "summary of the last incident",
  "medicines": [ { "name": "BP tablet", "time": "08:00", "status": "taken | missed | pending" } ],
  "notes": [ { "at": 1733390000.5, "text": "Slept well" } ],
  "contacts": [ { "id": "ravi", "name": "Ravi", "relation": "Son" }, { "id": "meena", "name": "Meena", "relation": "Neighbour" } ]
}
```

What the dashboard does with these fields:
- **Times** can be epoch seconds, epoch ms or ISO strings.
- **`step`:** keep it on the last ladder step, even after the incident is resolved. Set `status` to `resolved` when it ends. The dashboard then shows how far the escalation went, and the timer shows the total time from the fall to help.
- **`contacts`** come from `profile.json`, in escalation order. They decide the ladder boxes and the names on the contact pages.
- **Incident:** keep returning the last incident after it is resolved, so the timeline stays on screen.
- **Timeline rows:** `"simulated": true` gets a SIMULATED tag (use it for the ambulance row). `"uncertain": true` gets an UNCERTAIN tag.
- **Transcript** isn't part of `/api/state`: the dashboard reads `GET /api/transcript` from `calls.py`. For the English meaning of each Kannada line, translate with Bedrock and set `line["en"]` on the lines in `calls.get_call(id)["transcript"]`. The dashboard shows `en` under the Kannada once it's there.

## 3. Pendant endpoint for Sudeep (Step 9)

Rahul's ESP32 code (`hardware/pendant/pendant.ino`) sends:

```
POST /api/device/event
X-Device-Key: <DEVICE_KEY from .env>
Content-Type: application/json

{"type": "sos"}     # button press (works today, ESP32 only)
{"type": "fall"}    # fall detected (once the MPU6050 sensor is added)
```

What the endpoint should do:
- Wrong or missing key → 401.
- Otherwise call `raise_incident(reason=type, source="pendant")` and return any 2xx.
- If an incident is already active, return 200 and do nothing.

The pendant treats any 2xx as "delivered". It waits 10 s before it sends again.

## 4. Note for Sudeep: `/voice/config` vs the HeyKoala integration guide

Rahul tested `/voice/config` against the HeyKoala API Integration Guide (PDF) and HeyKoala's own `/providers` endpoints with real calls on 5 Dec. When this branch was merged with `main`, Sudeep's `/voice/config` was kept as it is. What Rahul found:

- **Bedrock is supported.** `GET /providers/llm/bedrock/models` lists `global.anthropic.claude-haiku-4-5-20251001-v1:0`, and a real call with it worked. The hackathon rule says the AI must run on AWS Bedrock; `main` currently uses OpenRouter for `llm_config`, so please switch back to `"provider": "bedrock"` before the demo.
- **What made the agent silent:** with STT `saaras:v4` + `"language": "unknown"` and TTS fields `"voice"` / `"language"`, the agent joined and left after about 1 second. This config worked (greeting spoken, transcript received):
  - STT: `{"provider": "sarvam", "config": {"model": "saaras:v3", "language": "kn-IN"}}`
  - LLM: `{"provider": "bedrock", "config": {"model": "global.anthropic.claude-haiku-4-5-20251001-v1:0", "temperature": 0.3}}`
  - TTS: `{"provider": "sarvam", "config": {"model": "bulbul:v4-flash", "speaker": "chaitra_kn_conversation", "target_language_code": "kn-IN"}}`
- `"model_type"` made no difference either way.
- **Agent transcript lines** are labelled `lk.transcription_final: "false"` even when complete, so the SDK never marks them final. `web/api.js` sends them once they stop changing for 0.8 s. A page that only keeps `final` lines will miss everything ElderEcho says.

**Please check**
1. **Optional extras from the guide:**
   - `"uninterruptible_greeting": true`, so Amma can't cut off "are you okay?" by accident.
   - `vad_config`; the guide's default block works as is.
   - `call_event_webhook`, which only gives room and participant join/leave events. The transcript comes from the browser SDK instead (see section 1).
2. **`LIVEKIT_URL` isn't needed any more.** The pages use HeyKoala's browser SDK, which joins with the token alone. If the README setup still mentions it, it can be dropped.
3. **`/voice/config` should switch on the call's purpose.** HeyKoala posts back `metadata` = `{call_id, who, purpose}`, and `calls.get_call(metadata["call_id"])["context"]` has the incident message. A test call to Ravi currently gets Amma's Kannada greeting.

## Escalation rules (from the kit; fixed in Python)

1. A fall opens the incident with `step = emergency_check` and a call to `parent` with purpose `emergency_check`. The agent asks "Amma, are you okay? Tell me your name" and "Do you need help?". If the answer is unclear, it asks once more, simpler. Wait `CHECK_SECONDS`. A verdict of `ok` resolves the incident.
2. Otherwise, for each contact in order: `step = contact:<id>` and a `family_alert` call. If the contact declines or doesn't decide within `RING_SECONDS`, move to the next contact. `coming` or `handled` resolves the incident. `call_ambulance` (or no decision from anyone) goes to step 3.
3. `step = ambulance`, a SIMULATED call where the agent reads the patient summary. "Chest pain" or "can't breathe" skips straight here.
4. When the incident ends, build the event summary: the time, what she said, every action and its result. Mark uncertain things as uncertain.
