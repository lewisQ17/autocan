// HTTP + WebSocket client for docs/API.md, and the app-wide stores fed by it.
import { t, getLang } from './i18n.js';
import { tx } from './i18n-data.js';
import { trData } from './i18n-server.js';
import { createStore } from './store.js';
import { applyServerTheme } from './shell/theme.js';

// ---------------------------------------------------------------- stores
export const appState = createStore(null, 'state');          // State
export const vehicle = createStore(null, 'vehicle');         // Vehicle | null
export const jobs = createStore({}, 'jobs');                 // {id: Job}
export const wsStatus = createStore('connecting', 'ws');     // connecting | open | closed
export const toasts = createStore([], 'toasts');
export const logLines = createStore([], 'log');              // [{t, level, msg}]
export const dtcStore = createStore({ dtcs: null, read_at: null, loading: false, error: null }, 'dtc');
export const liveTick = createStore(0, 'live');              // bumps on every live message
export const monitorTick = createStore(0, 'monitor');        // bumps on every monitor message
export const pidsStore = createStore({ pids: null, error: null }, 'pids');
export const signalsTick = createStore(0, 'signals');        // bumps on every signals message
export const tripStatus = createStore(null, 'trip');         // State.trip / WS `trip`
export const tripEvents = createStore([], 'tripEvents');     // newest first, max 40: WS `trip_event`
export const scriptEvents = createStore([], 'scriptEvents'); // newest first, max 60: WS `script`
// v6 workbench (docs/V6.md): UDS log lines (oldest first, max 2000), the service function that runs now, the last own-display values.
export const UDSLOG_MAX = 2000;
export const udsLog = createStore([], 'udsLog');            // [UdsLogEntry]
export const serviceRun = createStore(null, 'serviceRun');  // RunJob | null: WS `service_run`
export const v6Live = createStore(null, 'v6Live');          // last WS `v6_live` payload | null
/** Add UDS log entries (from the WS or GET /api/v6/udslog); entries with a seq that is already there are skipped. */
export function pushUds(entries) {
  const list = (Array.isArray(entries) ? entries : [entries]).filter((e) => e && typeof e === 'object');
  if (!list.length) return;
  udsLog.set((l) => {
    const last = l.length ? l[l.length - 1].seq : -Infinity;
    const add = list.filter((e) => typeof e.seq !== 'number' || e.seq > last);
    if (!add.length) return l;
    const next = l.concat(add);
    return next.length > UDSLOG_MAX ? next.slice(next.length - UDSLOG_MAX) : next;
  });
}

// ---------------------------------------------------------------- errors
export class ApiError extends Error {
  constructor(message, code = 'internal', status = 0, data = null) {
    super(message);
    this.code = code;
    this.status = status;
    this.data = data;   // parsed error body, e.g. {errors: [{line, msg}]} of a rejected script
  }
}

export const UI_HEADER = 'X-AutoCAN-UI';
/** Random per-process token that the server writes into index.html; '1' only when the page is served without a server (mock mode). */
const UI_TOKEN = (() => {
  try { return document.querySelector('meta[name="autocan-ui-token"]')?.content || '1'; } catch { return '1'; }
})();
const NET_MSG = () => t('De AutoCAN-server antwoordt niet. Draait het programma nog op deze computer?');
const STATUS_MSG = tx({
  400: 'Het verzoek was niet geldig.',
  403: 'Dit is geblokkeerd door de veiligheidsinstellingen.',
  404: 'Niet gevonden.',
  409: 'AutoCAN is nog met iets anders bezig.',
  413: 'Het bestand is te groot.',
  500: 'Er ging iets mis in AutoCAN. Bekijk het logboek voor details.',
  502: 'De AutoCAN-server is niet bereikbaar.',
  503: 'AutoCAN is even niet beschikbaar. Probeer het zo opnieuw.',
  504: 'Geen antwoord op tijd.',
});

/** Keep only short, human sentences from the server; never show stack traces. */
function cleanServerMessage(msg) {
  if (typeof msg !== 'string') return null;
  const m = msg.trim();
  if (!m || m.length > 400 || /Traceback|File "|\bat [\w.]+\(|Exception:|\n\s+at /.test(m)) return null;
  return m;
}

/**
 * fetch wrapper: JSON in/out, timeout, Dutch errors. Returns parsed JSON (or null for empty bodies).
 * opts: {method, body, form (FormData), timeout (ms)}
 */
export async function api(path, opts = {}) {
  const { method = 'GET', body, form, timeout = 15000 } = opts;
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeout);
  // UI_HEADER marks a request as coming from this page: guard_mw only lets agent proposals be approved with it (docs/V3.md rule 8).
  const headers = { [UI_HEADER]: UI_TOKEN, 'X-AutoCAN-Lang': getLang() };   // the server translates its own sentences (autocan/i18n.py)
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  try {
    let res;
    try {
      res = await fetch(path, {
        method,
        headers,
        body: form ?? (body !== undefined ? JSON.stringify(body) : undefined),
        signal: ctl.signal,
        cache: 'no-store',
      });
    } catch (e) {
      if (e.name === 'AbortError') throw new ApiError(t('Geen antwoord binnen {s} s.', { s: Math.round(timeout / 1000) }), 'timeout');
      throw new ApiError(NET_MSG(), 'network');
    }
    let text = '';
    try { text = await res.text(); } catch (e) {
      if (e.name === 'AbortError') throw new ApiError(t('Geen antwoord binnen {s} s.', { s: Math.round(timeout / 1000) }), 'timeout');
      throw new ApiError(NET_MSG(), 'network');
    }
    let data = null;
    if (text) {
      try { data = JSON.parse(text); } catch {
        if (!res.ok) throw new ApiError(STATUS_MSG[res.status] || t('Fout {status}.', { status: res.status }), 'internal', res.status);
        throw new ApiError(t('Onverwacht antwoord van de server.'), 'internal', res.status);
      }
    }
    trData(data);   // English viewer: Dutch display texts of the server become English here, once
    if (!res.ok) {
      const msg = cleanServerMessage(data && data.error) || STATUS_MSG[res.status] || t('Fout {status}.', { status: res.status });
      throw new ApiError(msg, (data && data.code) || 'internal', res.status, data);
    }
    return data;
  } finally {
    clearTimeout(timer);
  }
}

export const get = (p, o) => api(p, { ...o, method: 'GET' });
export const post = (p, body = {}, o) => api(p, { ...o, method: 'POST', body });
export const put = (p, body = {}, o) => api(p, { ...o, method: 'PUT', body });
export const del = (p, o) => api(p, { ...o, method: 'DELETE' });

export function errText(e) {
  if (e instanceof ApiError) return e.message;
  console.error(e);
  return t('Er ging iets mis. Bekijk het logboek voor details.');
}

// ---------------------------------------------------------------- toasts
let toastId = 0;
export function toast(level, msg, ms = 4500) {
  if (!msg) return;
  const id = ++toastId;
  toasts.set((l) => [...l.slice(-3), { id, level, msg }]);
  setTimeout(() => dismissToast(id), level === 'error' ? Math.max(ms, 7000) : ms);
}
export function dismissToast(id) { toasts.set((l) => l.filter((t) => t.id !== id)); }

/** Run an action, toast the error in Dutch, return result or undefined. */
export async function attempt(fn, okMsg) {
  try {
    const r = await fn();
    if (okMsg) toast('ok', okMsg);
    return r;
  } catch (e) {
    toast('error', errText(e));
    return undefined;
  }
}

// ---------------------------------------------------------------- live buffers (outside stores: high rate)
export const LIVE_WINDOW_S = 60;
export const liveSeries = new Map();   // key -> {last: Value, pts: [[t, v]], min, max}
export let liveLastT = 0;
export let liveLastRx = 0;   // browser clock at receipt (stale detection)

function onLive(data) {
  const t = data.t || Date.now() / 1000;
  liveLastT = t;
  liveLastRx = Date.now() / 1000;
  for (const v of data.values || []) {
    if (!v || !v.key) continue;
    let s = liveSeries.get(v.key);
    if (!s) { s = { last: v, pts: [], min: null, max: null }; liveSeries.set(v.key, s); }
    s.last = v;
    if (typeof v.value === 'number' && Number.isFinite(v.value) && v.ok !== false) {
      s.pts.push([t, v.value]);
      s.min = s.min == null ? v.value : Math.min(s.min, v.value);
      s.max = s.max == null ? v.value : Math.max(s.max, v.value);
    }
  }
  const cut = t - LIVE_WINDOW_S - 2;
  for (const s of liveSeries.values()) {
    let i = 0;
    while (i < s.pts.length && s.pts[i][0] < cut) i++;
    if (i) s.pts.splice(0, i);
  }
  liveTick.set((n) => n + 1);
}
export function clearLive() { liveSeries.clear(); liveTick.set((n) => n + 1); }

// ---------------------------------------------------------------- monitor buffers
export const monitorRows = new Map();   // "bus:id:x" -> {row, prevD, chg: [counter per byte]}
export const rawFrames = [];             // newest last, max 400
export const monitorStats = { fps: 0, dropped: 0, t: 0 };
export const monitorView = { paused: false };

const rowKey = (r) => `${r.bus}:${r.id}:${r.x ? 1 : 0}`;
export function mergeRows(rows) {
  for (const r of rows || []) {
    const k = rowKey(r);
    const cur = monitorRows.get(k);
    if (!cur) {
      monitorRows.set(k, { row: r, chg: new Array(Math.ceil((r.d || '').length / 2)).fill(0) });
      continue;
    }
    const n = Math.ceil((r.d || '').length / 2);
    if (cur.chg.length !== n) cur.chg = new Array(n).fill(0);
    for (let i = 0; i < n; i++) {
      if ((cur.row.d || '').slice(i * 2, i * 2 + 2) !== (r.d || '').slice(i * 2, i * 2 + 2)) cur.chg[i]++;
    }
    cur.row = r;
  }
}
function onMonitor(data) {
  monitorStats.fps = data.fps ?? monitorStats.fps;
  monitorStats.dropped = data.dropped ?? monitorStats.dropped;
  monitorStats.t = data.t || Date.now() / 1000;
  if (monitorView.paused) return;
  mergeRows(data.rows);
  if (data.raw && data.raw.length) {
    rawFrames.push(...data.raw);
    if (rawFrames.length > 400) rawFrames.splice(0, rawFrames.length - 400);
  }
  monitorTick.set((n) => n + 1);
}
export function clearMonitorView() {
  monitorRows.clear();
  rawFrames.length = 0;
  monitorTick.set((n) => n + 1);
}

// ---------------------------------------------------------------- signals (SignalBus mirror, high rate)
const SIGNAL_STALE_S = 3;                // same as SignalBus.STALE_AFTER
export const signals = new Map();        // key -> {key, v, u, src, label, t}
let signalClockOffset = Infinity;        // browser clock - server clock, smallest seen (a phone's clock may differ)

/** Accepts {values:{key:sig}}, {key:sig} or [sig, ...]. A value that is not a number/string/bool stays unknown. */
export function mergeSignals(data) {
  if (!data || typeof data !== 'object') return;
  const src = Array.isArray(data) ? data : data.values || data;
  const entries = Array.isArray(src) ? src.map((x) => [x && x.key, x]) : Object.entries(src);
  const rx = Date.now() / 1000;
  for (const [key, sig] of entries) {
    if (!key || !sig || typeof sig !== 'object') continue;
    const t = typeof sig.t === 'number' ? sig.t : rx;
    signals.set(key, { key, v: sig.v ?? null, u: sig.u || '', src: sig.src || '', label: sig.label || '', t });
    signalClockOffset = Math.min(signalClockOffset, rx - t);
  }
  signalsTick.set((n) => n + 1);
}
export function clearSignals() { signals.clear(); signalClockOffset = Infinity; signalsTick.set((n) => n + 1); }

/** The newest fresh signal among `keys` (aliases), or null: stale or absent is unknown, never a guess. */
export function freshSignal(keys, maxAge = SIGNAL_STALE_S) {
  const offset = Number.isFinite(signalClockOffset) ? signalClockOffset : 0;
  const now = Date.now() / 1000 - offset;
  for (const k of Array.isArray(keys) ? keys : [keys]) {
    const s = signals.get(k);
    if (s && s.v != null && now - s.t <= maxAge) return s;
  }
  return null;
}
// Manufacturer values only get real numbers while the poller runs: the first screen that shows them starts it (read-only requests).
let mfrAsked = 0;
export function ensureMfrPolling(r) {
  if (!r || r.polling !== false || !(r.items || []).some((v) => v.available === true)) return;
  if (Date.now() - mfrAsked < 15000) return;
  mfrAsked = Date.now();
  post('/api/vehicle/poll', { all_available: true }, { timeout: 8000 }).catch((e) => console.debug('fabrikantwaarden starten', e.message));
}

export function pushTripEvent(ev) {
  if (ev && typeof ev === 'object') tripEvents.set((l) => [ev, ...l].slice(0, 40));
}
export function pushScriptEvent(ev) {
  if (ev && typeof ev === 'object') scriptEvents.set((l) => [ev, ...l].slice(0, 60));
}

// ---------------------------------------------------------------- dispatch
const JOB_DONE = tx({ ecu_scan: 'Modulescan klaar.', did_scan: 'DID-scan klaar.', battery: 'Accutest klaar.', correlate: 'Vergelijken klaar.', scan: 'Scan klaar.' });
function mergeJob(job) {
  if (!job || !job.id) return;
  const prev = jobs.get()[job.id];
  jobs.set((j) => ({ ...j, [job.id]: job }));
  const finished = job.state !== 'running' && (!prev || prev.state === 'running');
  if (finished && prev) {
    if (job.state === 'done') {
      toast('ok', JOB_DONE[job.kind] || t('Taak klaar.'));
      if (job.kind === 'scan' || job.kind === 'ecu_scan') refreshDtcs();
    } else if (job.state === 'error') {
      toast('error', job.error || t('De taak is mislukt.'));
    }
  }
}

export function applyState(s) {
  if (!s || typeof s !== 'object') return;
  appState.set(s);
  if ('vehicle' in s) vehicle.set(s.vehicle);
  if (Array.isArray(s.jobs)) for (const j of s.jobs) mergeJob(j);
  if ('trip' in s) tripStatus.set(s.trip);
  applyTheme(s.settings && s.settings.theme);
}

export function applyTheme(theme) {
  applyServerTheme(theme === 'light' || theme === 'auto' ? theme : 'dark');   // dark is the default look; the viewer's own choice (menu Beeld) wins
}

function dispatch(msg) {
  if (!msg || typeof msg !== 'object') return;
  const d = msg.data;
  switch (msg.type) {
    case 'state': applyState(d); break;
    case 'job': mergeJob(d); break;
    case 'vehicle': vehicle.set(d); break;
    case 'live': onLive(d || {}); break;
    case 'monitor': onMonitor(d || {}); break;
    case 'signals': mergeSignals(d); break;
    case 'trip': tripStatus.set(d); break;
    case 'trip_event': pushTripEvent(d); break;
    case 'script': pushScriptEvent(d); break;
    case 'script_alarm': case 'script_say': break;     // sound and speech: screens/alerttap.js
    case 'log': if (d) logLines.set((l) => (l.length > 600 ? [...l.slice(-500), d] : [...l, d])); break;
    case 'toast': if (d) toast(d.level === 'warn' ? 'warn' : d.level || 'info', d.msg); break;
    case 'uds': pushUds(d); break;
    case 'service_run': serviceRun.set(d || null); break;
    case 'v6_live': v6Live.set(d || null); break;
    case 'pong': break;
    default: console.debug('onbekend WS-bericht', msg.type);
  }
}

// ---------------------------------------------------------------- refreshers
export async function refreshState() {
  try {
    applyState(await get('/api/state', { timeout: 8000 }));
    return true;
  } catch (e) {
    console.warn('state ophalen mislukt:', e.message);
    return false;
  }
}
/** Store the answer of /api/dtc. An empty list that was never read (read_at null) stays "not read": unknown is not "0 codes". */
export function setDtcs(r) {
  const list = (r && r.dtcs) || [];
  const readAt = (r && r.read_at) ?? null;
  dtcStore.set({ dtcs: readAt == null && !list.length ? null : list, read_at: readAt, loading: false, error: null });
}
export async function refreshDtcs() {
  dtcStore.set((s) => ({ ...s, loading: true, error: null }));
  try {
    const r = await get('/api/dtc');
    setDtcs(r);
  } catch (e) {
    dtcStore.set((s) => ({ ...s, loading: false, error: errText(e) }));
  }
}
export async function refreshPids() {
  try {
    const r = await get('/api/pids');
    pidsStore.set({ pids: r.pids || [], error: null });
  } catch (e) {
    pidsStore.set((s) => ({ ...s, error: errText(e) }));
  }
}
export async function refreshLog() {
  try {
    const r = await get('/api/log?n=300');
    logLines.set(r.lines || []);
  } catch (e) {
    console.warn('log ophalen mislukt:', e.message);
  }
}

// ---------------------------------------------------------------- WebSocket with backoff
let ws = null;
let backoff = 500;
let retryTimer = null;
let pingTimer = null;
let lastMsgAt = 0;
let stopped = false;

function wsUrl() {
  return (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/api/ws';
}

function scheduleReconnect() {
  if (stopped || retryTimer) return;
  const delay = Math.min(backoff, 10000) * (0.8 + Math.random() * 0.4);
  backoff = Math.min(backoff * 2, 10000);
  retryTimer = setTimeout(() => { retryTimer = null; openWs(); }, delay);
}

function stopPing() { if (pingTimer) { clearInterval(pingTimer); pingTimer = null; } }

export function openWs() {
  if (ws && (ws.readyState === 0 || ws.readyState === 1)) return;
  wsStatus.set('connecting');
  let sock;
  try {
    sock = new WebSocket(wsUrl());
  } catch (e) {
    console.error('WebSocket kon niet starten', e);
    wsStatus.set('closed');
    scheduleReconnect();
    return;
  }
  ws = sock;
  // Guard against a socket that never opens.
  const openTimeout = setTimeout(() => { if (sock.readyState === 0) { console.warn('WebSocket: open-timeout'); sock.close(); } }, 8000);
  sock.onopen = () => {
    clearTimeout(openTimeout);
    backoff = 500;
    lastMsgAt = Date.now();
    wsStatus.set('open');
    refreshState();
    refreshDtcs();
    stopPing();
    pingTimer = setInterval(() => {
      if (sock.readyState !== 1) return;
      if (Date.now() - lastMsgAt > 30000) {
        console.warn('WebSocket: 30 s stil, opnieuw verbinden');
        sock.close();
        return;
      }
      try { sock.send(JSON.stringify({ type: 'ping' })); } catch (e) { console.warn('ping mislukt', e); }
    }, 10000);
  };
  sock.onmessage = (ev) => {
    lastMsgAt = Date.now();
    let msg;
    try { msg = JSON.parse(ev.data); } catch (e) { console.warn('WebSocket: ongeldig bericht', e); return; }
    try { dispatch(trData(msg)); } catch (e) { console.error('WebSocket: bericht verwerken mislukt', msg && msg.type, e); }
  };
  sock.onerror = () => { console.warn('WebSocket-fout; opnieuw verbinden volgt'); };
  sock.onclose = () => {
    clearTimeout(openTimeout);
    stopPing();
    if (ws === sock) ws = null;
    wsStatus.set('closed');
    scheduleReconnect();
  };
}

export function startClient() {
  stopped = false;
  openWs();
  refreshState();
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && (!ws || ws.readyState > 1)) {
      clearTimeout(retryTimer); retryTimer = null; backoff = 500; openWs();
    }
  });
  window.addEventListener('online', () => { if (!ws || ws.readyState > 1) { clearTimeout(retryTimer); retryTimer = null; openWs(); } });
}
