// ElderEcho shared web helpers.
// - api(path, opts): calls the FastAPI backend, or the in-browser mock when mock mode is on.
// - joinVoice(token, livekitUrl): joins a HeyKoala/LiveKit room and plays the agent's audio.
//
// Mock mode: open any page with ?mock=1 (turn off with ?mock=0). The flag is stored in
// localStorage, so home.html, contact.html and dashboard.html opened in tabs of the same
// browser share one simulated state. The mock follows the same escalation rules as the
// backend (see web/API.md), with short timers so the demo flow can be rehearsed.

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
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    return data;
  }

  // ---------------------------------------------------------------- mock API
  const CONTACTS = {
    ravi: { name: 'Ravi', relation: 'Son' },
    meena: { name: 'Meena', relation: 'Neighbour' },
  };
  // Mock timers (ms). The real backend decides its own timings.
  const T = { ask: 15000, ring: 20000 };

  function load() {
    const raw = store.get('ee_mock_state');
    if (raw) { try { return JSON.parse(raw); } catch {} }
    const today = new Date();
    const at = (h, m) => new Date(today.getFullYear(), today.getMonth(), today.getDate(), h, m).toISOString();
    return {
      status: 'ok',
      parent: { name: 'Amma', last_checkin: at(9, 30), last_checkin_result: 'ok' },
      incident: null,
      last_summary: null,
      pending_call: null,
      ringing: {},
      medicines: [
        { name: 'BP tablet (Amlodipine)', time: '08:00', status: 'taken' },
        { name: 'Diabetes (Metformin)', time: '13:00', status: 'missed' },
        { name: 'Vitamin D', time: '20:00', status: 'pending' },
      ],
      log: [{ at: at(9, 30), label: 'Morning check-in: Amma said she slept well' }],
    };
  }
  function save(s) { store.set('ee_mock_state', JSON.stringify(s)); }
  const now = () => Date.now();
  const iso = () => new Date().toISOString();

  function push(s, label, extra = {}) {
    s.incident.timeline.push({ at: iso(), label, ...extra });
  }

  function ring(s, who) {
    s.ringing = { [who]: true };
    s.incident.step = who === 'ravi' ? 'calling_son' : 'calling_neighbour';
    s.incident.step_at = now();
    const c = CONTACTS[who];
    push(s, `Calling ${c.name} (${c.relation.toLowerCase()})`);
  }

  function ambulance(s, why) {
    s.ringing = {};
    s.incident.step = 'ambulance';
    s.incident.step_at = now();
    push(s, `Ambulance called: ${why}`, { simulated: true });
  }

  function resolve(s, how) {
    const inc = s.incident;
    push(s, how);
    inc.step = 'resolved';
    inc.resolved_at = iso();
    s.ringing = {};
    s.pending_call = null;
    s.status = 'ok';
    const secs = Math.round((Date.parse(inc.resolved_at) - Date.parse(inc.started_at)) / 1000);
    inc.summary = summarize(inc, secs);
    s.last_summary = inc.summary;
    s.log.push({ at: iso(), label: `Incident closed: ${how}` });
  }

  function summarize(inc, secs) {
    const t = new Date(inc.started_at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    const steps = inc.timeline.map(e => e.label).slice(1).join('; ');
    return `Fall alert at ${t}. ${steps}. Total time: ${Math.floor(secs / 60)}m ${secs % 60}s.`;
  }

  // Advance the escalation ladder based on elapsed time (fixed rules, no AI).
  function tick(s) {
    const inc = s.incident;
    if (!inc || inc.step === 'resolved') return;
    const el = now() - inc.step_at;
    if (inc.step === 'asking_parent' && el > T.ask) {
      if (!inc.asked_again) {
        inc.asked_again = true;
        inc.step_at = now();
        push(s, 'No clear answer. Asking again, simpler: "Amma, are you okay? Say yes or no."');
        s.pending_call = { call_id: inc.id + '-ask2', reason: 'emergency', say: 'ಅಮ್ಮಾ, ನೀವು ಚೆನ್ನಾಗಿದ್ದೀರಾ? Amma, are you okay?' };
      } else {
        push(s, 'Still no answer from Amma');
        s.pending_call = null;
        ring(s, 'ravi');
      }
    } else if (inc.step === 'calling_son' && s.ringing.ravi && el > T.ring) {
      push(s, 'Ravi did not answer');
      ring(s, 'meena');
    } else if (inc.step === 'calling_neighbour' && s.ringing.meena && el > T.ring) {
      push(s, 'Meena did not answer');
      ambulance(s, 'no family member reached');
    }
  }

  function state(s) {
    const inc = s.incident;
    return {
      status: s.status,
      parent: s.parent,
      incident: inc,
      last_summary: s.last_summary,
      medicines: s.medicines,
      log: s.log,
      ringing: Object.keys(s.ringing).filter(k => s.ringing[k]),
      server_time: iso(),
    };
  }

  async function mockApi(path, opts = {}) {
    await new Promise(r => setTimeout(r, 120));
    const [p, q] = path.split('?');
    const params = new URLSearchParams(q || '');
    const body = opts.body || {};
    const s = load();
    tick(s);
    let out;

    switch (`${opts.method || 'GET'} ${p}`) {
      case 'GET /api/state':
        out = state(s); break;

      case 'GET /api/poll/parent': {
        const pc = s.pending_call;
        out = pc ? { action: 'join_call', ...pc, token: null, livekit_url: null } : { action: 'none' };
        out.status = s.status;
        break;
      }

      case 'POST /api/call/start':
        throw new Error('Mock mode: no real voice call. Turn off with ?mock=0');

      case 'POST /api/checkin/start':
        s.pending_call = { call_id: 'chk-' + now(), reason: 'checkin', say: 'ನಮಸ್ಕಾರ ಅಮ್ಮಾ, ಹೇಗಿದ್ದೀರಾ? Hello Amma, how are you?' };
        s.log.push({ at: iso(), label: 'Check-in call started' });
        out = { ok: true }; break;

      case 'POST /api/parent/ok':
        if (s.incident && s.incident.step !== 'resolved') {
          resolve(s, 'Amma pressed "I\'m okay"');
        } else {
          s.pending_call = null;
          s.parent.last_checkin = iso();
          s.parent.last_checkin_result = 'ok';
          s.log.push({ at: iso(), label: 'Amma pressed "I\'m okay"' });
        }
        out = { ok: true }; break;

      case 'POST /api/simulate/fall': {
        const id = 'inc-' + now();
        s.status = 'emergency';
        s.incident = { id, type: 'fall', step: 'asking_parent', started_at: iso(), step_at: now(), asked_again: false, timeline: [], summary: null };
        push(s, 'Fall detected (pendant)');
        push(s, 'ElderEcho asking: "Amma, are you okay?"');
        s.pending_call = { call_id: id + '-ask1', reason: 'emergency', say: 'ಅಮ್ಮಾ, ನೀವು ಚೆನ್ನಾಗಿದ್ದೀರಾ? Amma, are you okay?' };
        s.log.push({ at: iso(), label: 'Fall detected' });
        out = { ok: true, incident_id: id }; break;
      }

      case 'POST /api/incident/close':
        if (s.incident && s.incident.step !== 'resolved') resolve(s, 'Closed from dashboard');
        out = { ok: true }; break;

      case 'GET /api/poll/contact': {
        const who = params.get('who');
        const inc = s.incident;
        const active = inc && inc.step !== 'resolved';
        out = {
          who, contact: CONTACTS[who] || null,
          ringing: !!s.ringing[who],
          incident: active ? { id: inc.id, type: inc.type, step: inc.step, started_at: inc.started_at, message: 'Amma may have fallen and is not answering.', timeline: inc.timeline } : null,
          last_summary: s.last_summary,
        };
        break;
      }

      case 'POST /api/contact/respond': {
        const { who, action } = body;
        const c = CONTACTS[who] || { name: who };
        const inc = s.incident;
        if (!inc || inc.step === 'resolved') { out = { ok: false }; break; }
        if (action === 'answer') {
          s.ringing = {};
          inc.step_at = now();
          push(s, `${c.name} answered. ElderEcho read out the situation`);
        } else if (action === 'decline') {
          push(s, `${c.name} declined`);
          if (who === 'ravi') ring(s, 'meena'); else ambulance(s, 'no family member reached');
        } else if (action === 'ambulance') {
          push(s, `${c.name} asked for an ambulance`);
          ambulance(s, `requested by ${c.name}`);
        } else if (action === 'going') {
          s.ringing = {};
          inc.step = 'help_on_way';
          inc.step_at = now();
          push(s, `${c.name} is going to Amma`);
        } else if (action === 'fine') {
          resolve(s, `${c.name} confirmed Amma is fine`);
        }
        out = { ok: true, token: null, livekit_url: null }; break;
      }

      case 'GET /api/summary/daily': {
        const meds = s.medicines.map(m => `${m.name}: ${m.status}`).join(', ');
        const incs = s.log.filter(l => /Fall/.test(l.label)).length;
        out = { summary: `Amma had a calm day. Check-ins answered: ${s.log.filter(l => /check-in|okay/i.test(l.label)).length}. Medicines: ${meds}. Fall alerts today: ${incs}.${s.last_summary ? ' Last incident: ' + s.last_summary : ''}` };
        break;
      }

      case 'POST /api/mock/reset':
        store.set('ee_mock_state', '');
        out = { ok: true }; break;

      default:
        throw new Error(`Mock: no handler for ${opts.method || 'GET'} ${p}`);
    }
    save(s);
    return out;
  }

  // ---------------------------------------------------------------- voice
  let room = null;
  async function joinVoice(token, livekitUrl, onEnd) {
    if (!window.LivekitClient) throw new Error('LiveKit client not loaded');
    if (!token || !livekitUrl) throw new Error('No voice token / LIVEKIT_URL from server');
    const { Room, RoomEvent, Track } = window.LivekitClient;
    await leaveVoice();
    room = new Room({ adaptiveStream: true, dynacast: true });
    room.on(RoomEvent.TrackSubscribed, (track) => {
      if (track.kind === Track.Kind.Audio) {
        const el = track.attach();
        el.autoplay = true;
        el.dataset.ee = '1';
        document.body.appendChild(el);
      }
    });
    room.on(RoomEvent.TrackUnsubscribed, (track) => track.detach().forEach(el => el.remove()));
    room.on(RoomEvent.Disconnected, () => { room = null; onEnd && onEnd(); });
    await room.connect(livekitUrl, token);
    await room.localParticipant.setMicrophoneEnabled(true);
  }
  async function leaveVoice() {
    if (room) { const r = room; room = null; await r.disconnect(); }
  }
  const inVoice = () => !!room;

  function fmtTime(isoStr) {
    if (!isoStr) return '';
    return new Date(isoStr).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' });
  }

  function mockBadge() {
    if (!MOCK) return;
    const b = document.createElement('div');
    b.textContent = 'MOCK MODE';
    b.title = 'Simulated backend. Add ?mock=0 to the URL to use the real server.';
    b.style.cssText = 'position:fixed;bottom:8px;left:8px;background:#6b4ce6;color:#fff;font:600 11px system-ui;padding:4px 8px;border-radius:6px;z-index:999;letter-spacing:.5px';
    document.body.appendChild(b);
  }
  document.addEventListener('DOMContentLoaded', mockBadge);

  window.EE = { api: MOCK ? mockApi : realApi, MOCK, joinVoice, leaveVoice, inVoice, fmtTime, CONTACTS };
})();
