// ElderEcho shared web helpers.
// - EE.api(path, opts): calls the FastAPI backend, or the in-browser mock when mock mode is on.
// - EE.joinVoice(token, {callId, onStatus, onEnd, onLine}): joins a HeyKoala call with the HeyKoala SDK and sends the transcript to the server.
//
// Mock mode: open any page with ?mock=1 (turn off with ?mock=0). The flag is stored in
// localStorage, so home.html, contact.html and dashboard.html in tabs of the same browser
// share one simulated backend. It follows the Build Kit's endpoints and escalation rules
// (see web/API.md) with short timers, so the demo can be rehearsed without keys.

(function () {
  const qs = new URLSearchParams(location.search);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch {} },
  };
  if (qs.get('mock') === '1') store.set('ee_mock', '1');
  if (qs.get('mock') === '0') store.set('ee_mock', '0');
  const MOCK = store.get('ee_mock') === '1';

  // ---------------------------------------------------------------- real API
  async function realApi(path, opts = {}) {
    const init = { method: opts.method || 'GET', headers: {} };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    const res = await fetch(path, init);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error((data && data.detail && (data.detail.msg || data.detail)) || `HTTP ${res.status}`);
    return data;
  }

  // ---------------------------------------------------------------- mock API
  const DEFAULT_CONTACTS = [
    { id: 'ravi',   name: 'Ravi',   relation: 'Son' },
    { id: 'suresh', name: 'Suresh', relation: 'Neighbour' },
    { id: 'priya',  name: 'Priya',  relation: 'Daughter' },
  ];
  const T = { check: 15000, ring: 20000 }; // CHECK_SECONDS / RING_SECONDS in the mock

  const now = () => Date.now() / 1000; // seconds, like Python time.time()
  const uid = () => Math.random().toString(36).slice(2, 10);

  function fresh() {
    const d = new Date();
    const at = (h, m) => new Date(d.getFullYear(), d.getMonth(), d.getDate(), h, m).getTime() / 1000;
    return {
      calls: {},
      incident: null,
      last_summary: null,
      contacts: DEFAULT_CONTACTS,
      medicines: [{ name: 'BP tablet', time: '08:00', status: 'taken', at: at(8, 12) }],
      notes: [{ at: at(9, 31), text: 'Slept well. Wants to visit the temple on Sunday.' }],
      transcript: [],
    };
  }
  function load() {
    const raw = store.get('ee_mock_state');
    if (raw) { try { return JSON.parse(raw); } catch {} }
    return fresh();
  }
  function save(s) { store.set('ee_mock_state', JSON.stringify(s)); }

  function row(s, text, extra = {}) { s.incident.timeline.push({ at: now(), text, ...extra }); }

  function newCall(s, who, purpose, context = {}) {
    const id = 'call-' + uid();
    s.calls[id] = { id, who, purpose, status: 'ringing', created_at: now(), token: null, room_name: null, context, decision: null, verdict: null, events: [] };
    return s.calls[id];
  }
  function endCalls(s, who) {
    Object.values(s.calls).forEach((c) => { if ((!who || c.who === who) && (c.status === 'ringing' || c.status === 'joined')) c.status = 'ended'; });
  }

  function step(s, name) { s.incident.step = name; s.incident.step_at = now(); }

  function callContact(s, idx) {
    const c = s.contacts[idx];
    if (!c) return goAmbulance(s, 'no family member reached');
    s.incident.contact_idx = idx;
    step(s, 'contact:' + c.id);
    const call = newCall(s, c.id, 'family_alert', { incident_id: s.incident.id, message: 'Amma may have fallen and is not answering.' });
    s.incident.call_id = call.id;
    row(s, `Calling ${c.name} (${c.relation.toLowerCase()})`);
  }

  function goAmbulance(s, why) {
    endCalls(s);
    step(s, 'ambulance');
    row(s, `Ambulance called: ${why}. ElderEcho read out Amma's name, age, address, conditions, medicine and allergies.`, { simulated: true });
    resolve(s, 'Ambulance on the way (simulated)');
  }

  function resolve(s, how) {
    const inc = s.incident;
    if (!inc || inc.status === 'resolved') return;
    if (inc.step !== 'ambulance') row(s, how);
    endCalls(s);
    inc.status = 'resolved';
    inc.ended_at = now();
    const secs = Math.round(inc.ended_at - inc.started_at);
    const t = new Date(inc.started_at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    inc.summary = `${t}: fall alert (${inc.reason}). What she said: ${inc.said || 'nothing clear (uncertain)'}. ` +
      inc.timeline.slice(1).map((e) => e.text + (e.simulated ? ' [simulated]' : '')).join('. ') +
      `. Total time ${Math.floor(secs / 60)}m ${secs % 60}s.`;
    s.last_summary = inc.summary;
  }

  // The escalation ladder: fixed rules on a timer, same order as the backend.
  function tick(s) {
    const inc = s.incident;
    if (!inc || inc.status !== 'active') return;
    const el = (now() - inc.step_at) * 1000;
    if (inc.step === 'emergency_check' && el > T.check) {
      if (!inc.asked_again) {
        inc.asked_again = true;
        inc.step_at = now();
        row(s, 'No clear answer. Asking again, simpler: "ಅಮ್ಮಾ, ಸಹಾಯ ಬೇಕಾ?" (Amma, do you need help?)');
      } else {
        row(s, 'Still no clear answer from Amma');
        endCalls(s, 'parent');
        callContact(s, 0);
      }
    } else if (inc.step.startsWith('contact:') && el > T.ring) {
      const call = s.calls[inc.call_id];
      if (call && call.status === 'ringing') {
        row(s, `${s.contacts[inc.contact_idx].name} did not answer`);
        call.status = 'expired';
        callContact(s, inc.contact_idx + 1);
      } else if (call && call.status === 'joined' && !call.decision && el > T.ring * 2) {
        row(s, `${s.contacts[inc.contact_idx].name} gave no decision`);
        goAmbulance(s, 'no decision from family');
      }
    }
  }

  function onCallEvent(s, call, ev) {
    const inc = s.incident;
    const active = inc && inc.status === 'active' && call.context.incident_id === inc.id;
    const c = s.contacts.find((x) => x.id === call.who);
    const name = c ? c.name : 'Amma';
    if (ev.type === 'joined') {
      call.status = 'joined';
      if (active && call.who !== 'parent') { row(s, `${name} answered. ElderEcho explained what happened`); inc.step_at = now(); }
      if (call.purpose === 'checkin') s.transcript = [
        { id: 'm1', speaker: 'agent', text: 'ನಮಸ್ಕಾರ ಅಮ್ಮಾ, ರಾತ್ರಿ ಚೆನ್ನಾಗಿ ನಿದ್ದೆ ಆಯ್ತಾ?', en: 'Good morning Amma, did you sleep well?', at: now() },
        { id: 'm2', speaker: 'user', text: 'ಚೆನ್ನಾಗಿ ನಿದ್ದೆ ಆಯ್ತು.', en: 'I slept well.', at: now() },
      ];
    } else if (ev.type === 'declined') {
      call.status = 'declined';
      if (active) { row(s, `${name} declined`); callContact(s, inc.contact_idx + 1); }
    } else if (ev.type === 'ended') {
      call.status = 'ended';
    } else if (ev.type === 'decision') {
      call.decision = ev.decision;
      if (!active) return;
      if (ev.decision === 'coming') { row(s, `${name} is going to Amma`); resolve(s, `${name} on the way`); }
      else if (ev.decision === 'handled') { row(s, `${name} says Amma is fine`); resolve(s, 'Handled by family'); }
      else if (ev.decision === 'call_ambulance') { row(s, `${name} asked for an ambulance`); goAmbulance(s, `requested by ${name}`); }
    } else if (ev.type === 'verdict') {
      call.verdict = ev.level;
      if (active && call.who === 'parent') {
        if (ev.level === 'ok') { inc.said = '"I\'m okay"'; row(s, 'Amma said she is okay'); resolve(s, 'Resolved: Amma is okay'); }
        else if (ev.level === 'emergency') { inc.said = 'asked for help'; row(s, 'Amma asked for help'); endCalls(s, 'parent'); callContact(s, 0); }
      } else if (call.purpose === 'checkin' && ev.level === 'ok') {
        s.notes.push({ at: now(), text: 'Check-in: Amma says she is okay.' });
      }
    }
    call.events.push(ev);
  }

  function state(s) {
    return {
      status: s.incident && s.incident.status === 'active' ? 'emergency' : 'ok',
      incident: s.incident,
      last_summary: s.last_summary,
      medicines: s.medicines,
      notes: s.notes.slice(-5),
      contacts: s.contacts,
      transcript: s.transcript,
      active_calls: Object.values(s.calls).filter((c) => c.status === 'ringing' || c.status === 'joined').map((c) => ({ id: c.id, who: c.who, purpose: c.purpose, status: c.status })),
    };
  }

  async function mockApi(path, opts = {}) {
    await new Promise((r) => setTimeout(r, 100));
    const method = opts.method || 'GET';
    const p = path.split('?')[0];
    const body = opts.body || {};
    const s = load();
    tick(s);
    let out, m;

    if (method === 'GET' && (m = p.match(/^\/api\/poll\/([\w-]+)$/))) {
      const mine = Object.values(s.calls).filter((c) => c.who === m[1]).sort((a, b) => a.created_at - b.created_at);
      const ringing = mine.filter((c) => c.status === 'ringing');
      out = { who: m[1], call: ringing.pop() || null, latest: mine.pop() || null };
    } else if (method === 'POST' && (m = p.match(/^\/api\/calls\/([\w-]+)\/transcript$/))) {
      s.transcript.push({ id: body.id, speaker: body.speaker, text: body.text, at: now() });
      out = { ok: true };
    } else if (method === 'GET' && p === '/api/transcript') {
      const live = Object.values(s.calls).filter((c) => c.status === 'joined').pop();
      out = { call_id: live ? live.id : null, who: live ? live.who : null, purpose: live ? live.purpose : null, status: live ? live.status : null, lines: s.transcript };
    } else if (method === 'POST' && (m = p.match(/^\/api\/calls\/([\w-]+)\/(joined|declined|ended|decision|verdict)$/))) {
      const call = s.calls[m[1]];
      if (!call) throw new Error('Unknown call');
      const ev = { type: m[2], at: now(), ...body, source: 'button' };
      if (m[2] === 'verdict') ev.level = body.level;
      onCallEvent(s, call, ev);
      out = ev;
    } else switch (`${method} ${p}`) {
      case 'GET /api/state': out = state(s); break;
      case 'POST /api/call/start': throw new Error('Mock mode has no real voice. Add ?mock=0 to the URL.');
      case 'POST /api/checkin':
        newCall(s, 'parent', 'checkin');
        out = { ok: true }; break;
      case 'POST /api/incident/simulate_fall': {
        if (s.incident && s.incident.status === 'active') { out = { ok: false, detail: 'incident already active' }; break; }
        const id = 'inc-' + uid();
        s.incident = { id, reason: 'fall', source: 'dashboard', status: 'active', step: 'emergency_check', step_at: now(), started_at: now(), ended_at: null, asked_again: false, contact_idx: -1, timeline: [], summary: null };
        row(s, 'Fall detected');
        newCall(s, 'parent', 'emergency_check', { incident_id: id });
        row(s, 'ElderEcho calling Amma: "ಅಮ್ಮಾ, ಏನೂ ತೊಂದರೆ ಇಲ್ವಾ? ನಿಮ್ಮ ಹೆಸರು ಹೇಳಿ." (Amma, are you okay? Tell me your name.)');
        out = { ok: true, incident_id: id }; break;
      }
      case 'POST /api/incident/close':
        if (s.incident && s.incident.status === 'active') resolve(s, 'Closed from the dashboard');
        out = { ok: true }; break;
      case 'GET /api/summary':
        out = { summary: `💚 Amma had a calm day. She took her ${s.medicines.map((x) => x.name).join(', ')} and slept well.${s.last_summary ? ' One alert today; family responded and she is safe.' : ''}\n\nAsk her about: the temple visit on Sunday · what she cooked today · how her knee feels.` };
        break;
      case 'POST /api/mock/reset': save(fresh()); return { ok: true };
      default: throw new Error(`Mock: no handler for ${method} ${p}`);
    }
    save(s);
    return out;
  }

  // ---------------------------------------------------------------- voice
  // HeyKoala browser SDK (@heykoalaai/client 0.2.0, copied into web/vendor). It joins with
  // just the /webCall token; no LiveKit URL needed.
  const SDK_URL = new URL('vendor/heykoala-client-0.2.0.js', document.currentScript.src).href;
  let sdk = null;
  let current = null; // { call: HeyKoalaCall, callId }

  // joinVoice(token, { callId, onEnd, onStatus, onLine })
  //   callId: our call id; transcript lines are sent to /api/calls/{callId}/transcript
  //   onStatus(status): connecting | listening | thinking | speaking | ended
  //   onLine({id, speaker, text, final}): every transcript update, for showing on the page
  async function joinVoice(token, opts = {}) {
    if (!token) throw new Error('No call token from the server');
    sdk = sdk || (await import(SDK_URL));
    await leaveVoice();
    const call = new sdk.HeyKoalaCall();
    const me = { call, callId: opts.callId || null };
    current = me;
    call.on('status', (s) => opts.onStatus && opts.onStatus(s));
    // HeyKoala labels the agent's lines "not final" even when they are complete (checked 5 Dec),
    // so a line that is not final is sent once it stops changing for 800 ms, and again when
    // the call ends. The server replaces a line with the same id, so resending is safe.
    const pending = new Map(); // seg.id -> { seg, timer }
    const send = (seg) => {
      if (!me.callId || !seg.text || !seg.text.trim()) return;
      realApi(`/api/calls/${me.callId}/transcript`, { method: 'POST', body: { id: seg.id, speaker: seg.speaker, text: seg.text } })
        .catch(() => {});
    };
    const flush = () => { pending.forEach((p) => { clearTimeout(p.timer); send(p.seg); }); pending.clear(); };
    me.flush = flush;
    call.on('transcript', (seg) => {
      opts.onLine && opts.onLine(seg);
      const p = pending.get(seg.id);
      if (p) clearTimeout(p.timer);
      if (seg.final) { pending.delete(seg.id); send(seg); return; }
      pending.set(seg.id, { seg, timer: setTimeout(() => { pending.delete(seg.id); send(seg); }, 800) });
    });
    call.on('error', (e) => console.warn('HeyKoala call error', e.code, e.message));
    call.on('ended', () => { flush(); if (current === me) current = null; opts.onEnd && opts.onEnd(); });
    try {
      await call.start({ token });
    } catch (e) {
      if (current === me) current = null;
      if (e.code === 'microphone_failed') throw new Error('Microphone blocked. Allow microphone access for this page (lock icon in the address bar), then try again');
      throw new Error((e.code ? e.code + ': ' : '') + e.message);
    }
  }
  async function leaveVoice() { if (current) { const c = current; current = null; c.flush && c.flush(); await c.call.end(); } }
  const inVoice = () => !!current;

  // Accepts epoch seconds, epoch ms or an ISO string.
  function toDate(t) {
    if (t === null || t === undefined || t === '') return null;
    if (typeof t === 'number') return new Date(t < 1e12 ? t * 1000 : t);
    const d = new Date(t);
    return isNaN(d) ? null : d;
  }
  function fmtTime(t) {
    const d = toDate(t);
    return d ? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' }) : '';
  }
  const esc = (v) => String(v ?? '').replace(/[&<>"]/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch]));

  document.addEventListener('DOMContentLoaded', () => {
    if (!MOCK) return;
    const b = document.createElement('div');
    b.textContent = 'MOCK MODE';
    b.title = 'Simulated backend. Add ?mock=0 to the URL to use the real server.';
    b.style.cssText = 'position:fixed;bottom:8px;left:8px;background:#6b4ce6;color:#fff;font:600 11px system-ui;padding:4px 8px;border-radius:6px;z-index:999;letter-spacing:.5px';
    document.body.appendChild(b);
  });

  window.EE = { api: MOCK ? mockApi : realApi, MOCK, joinVoice, leaveVoice, inVoice, fmtTime, toDate, esc, DEFAULT_CONTACTS };
})();
