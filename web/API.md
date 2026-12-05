# ElderEcho web ↔ backend contract (Steps 4 & 6)

The pages in `web/` call these endpoints. `POST /api/call/start` and `/voice/config` already exist (Step 1); the rest are for the backend to add.
All responses are JSON. Times are ISO-8601 strings.

Every page also runs without the backend: open it with `?mock=1` (and `?mock=0` to switch back). Mock mode runs the same flow in the browser
(`web/api.js`, function `mockApi`) with short timers, so it is also a working reference for the rules below.

## Escalation rules (fixed in code; the AI only talks)

1. `POST /api/simulate/fall` (or the pendant) opens an incident: `step = "asking_parent"`. The parent's next poll gets a `join_call` with `reason: "emergency"`; the agent asks "Amma, are you okay?".
2. No clear answer → ask once more, simpler (a second `join_call` with a new `call_id`).
3. Still nothing → `step = "calling_son"`, `ringing = ["ravi"]`.
4. Ravi declines or doesn't answer in time → `step = "calling_neighbour"`, `ringing = ["meena"]`.
5. Meena declines or doesn't answer → `step = "ambulance"`. The timeline row has `simulated: true` (no real ambulance call).
6. Any of these closes the incident (`step = "resolved"`, `status = "ok"`) and writes the event `summary`: parent presses "I'm okay", a contact presses "She's fine", or the dashboard presses "Close incident".
   - "I'm going" → `step = "help_on_way"` (still an emergency until closed).
   - "Call ambulance" → `step = "ambulance"` (simulated).

Contacts are keyed by `who`: `ravi` (son), `meena` (neighbour).

## Parent: `web/home.html`

`GET /api/poll/parent` (every 2 s)
```json
{ "action": "none", "status": "ok" }
{ "action": "join_call", "status": "emergency", "call_id": "inc-17-ask1", "reason": "emergency",
  "say": "ಅಮ್ಮಾ, ನೀವು ಚೆನ್ನಾಗಿದ್ದೀರಾ? Amma, are you okay?",
  "token": "<livekit token from HeyKoala /webCall>", "livekit_url": "wss://..." }
```
- `reason` is `"checkin"` or `"emergency"`. For an emergency the page shows a full-screen "Amma, are you okay?" with a big "I'm okay" button.
- The backend creates the HeyKoala web call itself (same as `/api/call/start`) and keeps returning the same `call_id` until the call ends or is replaced. The page joins each `call_id` only once.
- For emergency calls, `/voice/config` should return the emergency prompt and `first_message` (it can find the call through `metadata.call_id`).

`POST /api/parent/ok` with no body. During an incident it closes the incident. Otherwise it logs a check-in as OK.

"Talk" uses the existing `POST /api/call/start`.

## Contact: `web/contact.html?who=ravi`

`GET /api/poll/contact?who=ravi` (every 2 s)
```json
{ "who": "ravi", "ringing": true,
  "incident": { "id": "inc-17", "type": "fall", "step": "calling_son", "started_at": "...",
                "message": "Amma may have fallen and is not answering.",
                "timeline": [ { "at": "...", "label": "Fall detected (pendant)" } ] },
  "last_summary": "..." }
```
`incident` is `null` when there is no active incident.

`POST /api/contact/respond` with the body `{ "who": "ravi", "incident_id": "inc-17", "action": "answer" }`.
- `action` is one of `answer`, `decline`, `ambulance`, `going`, `fine`.
- On `answer` the response can include `token` and `livekit_url`. The page then joins that room, so ElderEcho can brief Ravi by voice. This is optional; without them the page only shows the timeline.

## Dashboard: `web/dashboard.html`

`GET /api/state` (every 1.5 s)
```json
{
  "status": "ok | emergency",
  "parent": { "name": "Amma", "last_checkin": "...", "last_checkin_result": "ok" },
  "incident": null,
  "last_summary": "Fall alert at 3:02 PM. ... Total time: 1m 48s.",
  "medicines": [ { "name": "BP tablet", "time": "08:00", "status": "taken | missed | pending" } ],
  "ringing": ["ravi"]
}
```
When an incident is open (or was the last one), `incident` looks like this:
`{ "id", "type": "fall", "step", "started_at", "resolved_at", "summary", "timeline": [ { "at", "label", "simulated"? } ] }`.
Keep returning the last incident after it is resolved, so the timeline stays on screen.

The dashboard buttons call:
- `POST /api/checkin/start`: queues a `reason: "checkin"` call for the parent's poll.
- `POST /api/simulate/fall`: opens an incident.
- `POST /api/incident/close`: closes the open incident.
- `GET /api/summary/daily` returns `{ "summary": "..." }` (can come from Bedrock).
