// Mijn scherm: your own dashboards. Pages of tiles (gauge, number, bar, graph), any signal or manufacturer value, presets,
// reorder, full-screen and HUD mirror mode. Layouts are a per-browser convenience (localStorage); values come from the SignalBus.
import { html, useState, useEffect, useMemo, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { createStore, useStore, loadPref, savePref } from '../store.js';
import { RecordBar, playback, playedSignal, playedPoints } from './obdx/record.js';
import { CustomTile, TileOptions } from './obdx/tiles.js';
import { cleanOpt } from './obdx/pure.js';
import { ValueGraph } from './obdx/graph.js';
import { appState, vehicle, pidsStore, refreshPids, signals, signalsTick, mergeSignals, freshSignal, get, post, del, attempt, refreshState, ensureMfrPolling, toast } from '../api.js';
import { Card, Btn, AsyncBtn, Note, Empty, Sheet, SearchInput, Seg, Field, useConfirm, Disclosure } from '../ui.js';
import { GAUGE_RANGE, DASH, CHART_COLORS } from '../format.js';
import { Help, GLOSSARY } from '../help.js';
import { Tile, TILE_KINDS, MULTI_MAX, useExpert, useTicker, ExportButton, useAssessor, situationFrom, saveBlob, batteryVerdict, isBatteryKey } from '../widgets.js';
import { useBattery } from '../battery.js';
import { NAMES } from '../names.js';
import { PickFile } from './export.js';
import { fitKeys, useCar } from '../car.js';
import { t } from '../i18n.js';
import { ControlTiles } from './script/tiles.js';

export const dashFocus = createStore(false, 'dashFocus');
export const dashHud = createStore(!!loadPref('dashHud', false), 'dashHud');

// ---------------------------------------------------------------- layout model
let idSeq = 0;
const newId = (p) => `${p}${Date.now().toString(36)}${(idSeq++).toString(36)}`;
const tileOf = (key, kind = 'getal') => ({ id: newId('t'), key, kind });
const pageOf = (name, keys, kinds) => ({ id: newId('p'), name, tiles: keys.map((k, i) => tileOf(k, (kinds && kinds[i]) || 'getal')) });

// Keys are PID keys (autocan/kb/pids.py) and `afgeleid.*` (autocan/session/derived.py); a value this car does not give shows "onbekend".
// Each preset is built for the car on screen: only values this car answers (a scan told which); an unknown car gets the general set.
const buildPage = (name, car, keys, kinds) => {
  const kept = fitKeys(car, keys);
  return pageOf(name, kept, kept.map((k) => kinds[keys.indexOf(k)] || (k === 'hybrid_batt_life' ? 'balk' : 'getal')));
};
const BEGINNER_KEYS = ['speed', 'rpm', 'coolant_temp', 'afgeleid.accu', 'fuel_level', 'afgeleid.verbruik_l100'];
export const PRESETS = {
  beginner: { name: 'Beginner', sub: 'Wat iedereen begrijpt', build: (car) => buildPage('Beginner', car, BEGINNER_KEYS, ['meter', 'meter', 'meter', 'getal', 'balk', 'getal']) },
  track: { name: 'Circuit', sub: 'Temperaturen en toeren', build: (car) => buildPage('Circuit', car, ['rpm', 'speed', 'oil_temp', 'coolant_temp', 'intake_temp', 'afgeleid.versnelling_g', 'throttle', 'afgeleid.klop_indicatie'], ['meter', 'getal', 'meter', 'meter', 'getal', 'grafiek', 'balk', 'getal']) },
  eco: { name: 'Zuinig', sub: 'Verbruik en rustig rijden', build: (car) => buildPage('Zuinig', car, ['afgeleid.verbruik_l100', 'afgeleid.verbruik_lh', 'speed', 'rpm', 'engine_load', 'throttle'], ['grafiek', 'getal', 'getal', 'balk', 'balk', 'balk']) },
  turbo: { name: 'Turbo', sub: 'Druk en inlaatlucht', build: (car) => buildPage('Turbo', car, ['afgeleid.boost_kpa', 'map', 'intake_temp', 'afgeleid.lambda', 'afgeleid.ontsteking_terugname', 'rpm'], ['grafiek', 'meter', 'meter', 'getal', 'getal', 'getal']) },
};
/** True while the layout on screen is still the untouched default Beginner page (so a new car may get one built for what it answers). */
function isDefaultLayout(l) {
  const p = l && l.pages && l.pages.length === 1 ? l.pages[0] : null;
  return !!p && p.name === 'Beginner' && p.tiles.length === BEGINNER_KEYS.length && p.tiles.every((t, i) => t.key === BEGINNER_KEYS[i]);
}

const VALID_KINDS = new Set(TILE_KINDS.map((k) => k.value));
/** Never crash on a layout from an older version or a corrupted store: bad tiles are dropped, unknown kinds become a plain number. */
export function sanitize(raw) {
  const pages = (raw && Array.isArray(raw.pages) ? raw.pages : []).map((p) => {
    if (!p || typeof p !== 'object') return null;
    const tiles = (Array.isArray(p.tiles) ? p.tiles : []).map((t) => {
      if (!t || typeof t !== 'object') return null;
      const kind = VALID_KINDS.has(t.kind) ? t.kind : 'getal';
      const id = typeof t.id === 'string' ? t.id : newId('t');
      if (kind === 'multi') {   // several values in one graph: up to MULTI_MAX distinct keys, `key` is the first
        const keys = [...new Set((Array.isArray(t.keys) ? t.keys : [t.key]).filter((k) => typeof k === 'string' && k))].slice(0, MULTI_MAX);
        return keys.length ? { id, key: keys[0], kind, keys, ...(cleanOpt(t.opt) ? { opt: cleanOpt(t.opt) } : {}) } : null;
      }
      if (typeof t.key !== 'string' || !t.key) return null;
      return { id, key: t.key, kind, ...(cleanOpt(t.opt) ? { opt: cleanOpt(t.opt) } : {}) };
    }).filter(Boolean);
    return { id: typeof p.id === 'string' ? p.id : newId('p'), name: typeof p.name === 'string' && p.name.trim() ? p.name.slice(0, 40) : t('Pagina'), tiles };
  }).filter(Boolean);
  if (!pages.length) pages.push(PRESETS.beginner.build());
  const active = raw && pages.some((p) => p.id === raw.active) ? raw.active : pages[0].id;
  return { pages, active };
}
export function move(list, id, dir) {
  const i = list.findIndex((t) => t.id === id), j = i + dir;
  if (i < 0 || j < 0 || j >= list.length) return list;
  const out = list.slice(); out[i] = list[j]; out[j] = list[i];
  return out;
}

// ---------------------------------------------------------------- one layout per car
// A layout belongs to the car (VIN) it was made for. Stored in this browser as {v: 2, last, cars: {key: {name, pages, active}}};
// the old single layout ({pages, active}) becomes the 'algemeen' entry. A car that has no layout yet starts from the one on screen.
export const GENERAL_CAR = 'algemeen';
export function readCars(raw) {
  const cars = {};
  if (raw && raw.cars && typeof raw.cars === 'object' && !Array.isArray(raw.cars)) {
    for (const [k, v] of Object.entries(raw.cars)) if (v && typeof v === 'object') cars[k] = { ...sanitize(v), name: typeof v.name === 'string' ? v.name.slice(0, 60) : '' };
  } else if (raw && Array.isArray(raw.pages)) cars[GENERAL_CAR] = { ...sanitize(raw), name: '' };
  const last = raw && typeof raw.last === 'string' && cars[raw.last] ? raw.last : Object.keys(cars)[0] || GENERAL_CAR;
  if (!cars[last]) cars[last] = { ...sanitize(null), name: '' };
  return { last, cars };
}
const carsInit = readCars(loadPref('dashboards', null));
const carsStore = createStore(carsInit, 'dashboardCars');                 // {last, cars}
export const layoutStore = createStore(sanitize(carsInit.cars[carsInit.last]), 'dashboards');   // layout of the car shown now
function persist() { const c = carsStore.get(); savePref('dashboards', { v: 2, last: c.last, cars: c.cars }); }
function setLayout(fn) {
  layoutStore.set((l) => {
    const n = sanitize(fn(l));
    carsStore.set((c) => ({ ...c, cars: { ...c.cars, [c.last]: { ...n, name: (c.cars[c.last] && c.cars[c.last].name) || '' } } }));
    persist();
    return n;
  });
}
/** Show the layout of another car. A car without one starts as a copy of what is on screen (so a layout made before the VIN was known is not lost). */
export function switchCar(key, name, build) {
  const c = carsStore.get();
  if (!key || key === c.last) { if (key && name && c.cars[key] && c.cars[key].name !== name) { carsStore.set({ ...c, cars: { ...c.cars, [key]: { ...c.cars[key], name } } }); persist(); } return; }
  const known = c.cars[key];
  const base = known || (build && isDefaultLayout(layoutStore.get()) ? { ...sanitize({ pages: [build()] }), name: '' } : { ...sanitize(layoutStore.get()), name: '' });
  const next = { ...base, name: name || base.name || '' };
  carsStore.set({ last: key, cars: { ...c.cars, [key]: next } });
  layoutStore.set(sanitize(next));
  persist();
}
const patchPage = (id, fn) => setLayout((l) => ({ ...l, pages: l.pages.map((p) => (p.id === id ? fn(p) : p)) }));
/** Key and plain name of the connected car; null until a VIN is known (the layout then stays with the last car). */
export function carOf(v) {
  const vin = v && typeof v.vin === 'string' && v.vin.length >= 11 ? v.vin : null;
  if (!vin) return null;
  const vi = v.vin_info || {};
  return { key: vin, name: `${[vi.manufacturer, vi.model].filter(Boolean).join(' ') || t('Auto')} (…${vin.slice(-4)})` };
}

// ---------------------------------------------------------------- per-channel history + update rate
const HISTORY_S = 60;
const hist = new Map();   // key -> {t: last signal time, pts: [[t, v]], stamps: [t]}
function trackKeys(keys) {
  const offKeys = new Set(hist.keys());
  for (const k of offKeys) if (!keys.has(k)) hist.delete(k);
  const nowT = Date.now() / 1000;
  for (const key of keys) {
    const s = signals.get(key);
    if (!s) continue;
    let h = hist.get(key);
    if (!h) { h = { t: 0, pts: [], stamps: [] }; hist.set(key, h); }
    if (s.t === h.t) continue;
    h.t = s.t;
    h.stamps.push(s.t);
    while (h.stamps.length && h.stamps[0] < s.t - 10) h.stamps.shift();
    if (typeof s.v === 'number' && Number.isFinite(s.v)) { h.pts.push([s.t, s.v]); while (h.pts.length && h.pts[0][0] < nowT - HISTORY_S - 2) h.pts.shift(); }
  }
}
function hzOf(key) {
  const h = hist.get(key);
  if (!h || h.stamps.length < 2) return null;
  const span = h.stamps[h.stamps.length - 1] - h.stamps[0];
  return span > 0 ? (h.stamps.length - 1) / span : null;
}

// ---------------------------------------------------------------- catalogue: everything that can be a tile
const DERIVED_NL = () => ({
  'afgeleid.accu': [NAMES.accu, 'V', 'accu'], 'afgeleid.boost_kpa': [t('Turbodruk'), 'kPa', 'turbodruk'], 'afgeleid.klop_indicatie': [t('Klop (indirect)'), '', 'klop'],
  'afgeleid.ontsteking_terugname': [t('Ontstekingsterugname'), '°', 'klop'], 'afgeleid.verbruik_l100': [t('Verbruik'), 'L/100 km', 'verbruik'], 'afgeleid.verbruik_lh': [t('Verbruik per uur'), 'L/u', 'verbruik'],
  'afgeleid.vermogen_kw': [t('Vermogen (schatting)'), 'kW', 'schatting'], 'afgeleid.versnelling': [t('Versnelling (schatting)'), '', 'schatting'], 'afgeleid.versnelling_g': [t('G-kracht'), 'g', 'schatting'], 'afgeleid.lambda': [t('Lambda'), '', 'lambda'],
});
function useCatalog(open) {
  const pids = useStore(pidsStore);
  const [mfr, setMfr] = useState([]);
  useEffect(() => { if (!pids.pids) refreshPids(); }, []);
  useEffect(() => {
    if (!open) return undefined;
    let alive = true;
    get('/api/vehicle/values', { timeout: 8000 }).then((r) => { ensureMfrPolling(r); if (alive) setMfr(r.items || []); }).catch((e) => console.debug('fabrikantwaarden', e.message));
    return () => { alive = false; };
  }, [open]);
  return useMemo(() => {
    const out = new Map();
    for (const m of pids.pids || []) {
      if (m.unit === undefined || m.pid == null) continue;
      if (m.pid % 0x20 === 0 && m.pid <= 0xe0) continue;   // bitmap PIDs are no values
      const [min, max] = GAUGE_RANGE[m.pid] || [m.min, m.max];
      out.set(m.key, { key: m.key, pid: m.pid, label: isBatteryKey(m.key) ? NAMES.accu : m.name_nl, unit: m.unit, src: 'obd', group: m.category || t('Standaard'), min, max, explain: m.explain_nl ? { t: m.name_nl, x: [m.explain_nl, m.normal_nl && m.normal_nl !== '—' ? t('Normaal: {normal_nl}', { normal_nl: m.normal_nl }) : ''].filter(Boolean).join(' ') } : null, available: m.supported });
    }
    for (const [key, s] of signals) {
      if (out.has(key)) { const e = out.get(key); if (!e.label) e.label = s.label; continue; }
      const d = DERIVED_NL()[key];
      out.set(key, { key, label: (d && d[0]) || s.label || key, unit: s.u || (d && d[1]) || '', src: s.src || (key.split('.')[0]), group: key.startsWith('afgeleid.') ? t('Berekend') : key.startsWith('mfr.') ? t('Fabrikant') : t('CAN en geleerd'), min: null, max: null, explain: d ? GLOSSARY[d[2]] : null });
    }
    for (const [key, d] of Object.entries(DERIVED_NL())) if (!out.has(key)) out.set(key, { key, label: d[0], unit: d[1], src: 'afgeleid', group: 'Berekend', min: null, max: null, explain: GLOSSARY[d[2]] });
    for (const it of mfr) {
      const key = String(it.key || '').startsWith('mfr.') ? it.key : t('mfr.{key}', { key: it.key });
      if (!it.key || out.has(key)) continue;
      out.set(key, { key, label: it.label_nl || it.label_en || it.key, unit: it.unit || '', src: 'mfr', group: it.group ? t('Fabrikant · {group}', { group: it.group }) : t('Fabrikant'), min: null, max: null, explain: null, available: it.available !== false, confidence: it.confidence, preview: it.value });
    }
    return out;
  }, [pids.pids, mfr, open]);
}

function AddTile({ open, onClose, onAdd, cat, expert, editKeys, onSaveKeys }) {
  const [q, setQ] = useState('');
  const [kind, setKind] = useState('getal');
  const [picked, setPicked] = useState([]);
  const [showUnanswered, setShowUnanswered] = useState(false);
  const editing = !!editKeys;   // changing the values of an existing multi-graph tile
  useEffect(() => { if (open) { setQ(''); setShowUnanswered(false); setPicked(editKeys ? [...editKeys] : []); if (editKeys) setKind('multi'); } }, [open, editKeys]);
  const multi = kind === 'multi' || editing;
  const term = q.trim().toLowerCase();
  // The 12 V battery has two keys for one signal (afgeleid.accu and the PID ecu_voltage): one entry "Accu" in the list.
  const matches = [...cat.values()].filter((e) => e.key !== 'ecu_voltage' && (expert || !/^(dbc|geleerd)\./.test(e.key)) && (!term || `${e.label} ${e.key} ${e.group}`.toLowerCase().includes(term)));
  // What this car answers comes first, then the best name match, so "turbodruk" does not start with a diesel-only value.
  const score = (e) => (e.available === false ? 4 : 0) + (term && String(e.label).toLowerCase() === term ? -2 : term && String(e.label).toLowerCase().startsWith(term) ? -1 : 0);
  matches.sort((a, b) => score(a) - score(b) || String(a.label).localeCompare(String(b.label), 'nl'));
  const unanswered = matches.filter((e) => e.available === false);
  // Eenvoudig: only what the car really gave, unless the owner asks for the rest.
  const list = expert || showUnanswered ? matches : matches.filter((e) => e.available !== false);
  const groups = [...new Set(list.map((e) => e.group))];
  const meaning = (e) => (e.explain && e.explain.x ? String(e.explain.x).split(/(?<=[.!?])\s/)[0] : '');
  const toggle = (key) => setPicked((l) => (l.includes(key) ? l.filter((k) => k !== key) : l.length >= MULTI_MAX ? l : [...l, key]));
  const make = () => { if (editing) onSaveKeys(picked); else onAdd(picked[0], 'multi', picked); onClose(); };
  return html`<${Sheet} open=${open} onClose=${onClose} label=${editing ? t('Waarden van de grafiek') : t('Waarde toevoegen')}>
    <div class="col" style="gap:10px">
      <div class="row"><b class="grow">${editing ? t('Waarden in deze grafiek') : t('Waarde toevoegen')}</b>
        ${multi && html`<${Btn} sm kind="primary" disabled=${picked.length < 1 || (!editing && picked.length < 2)} onClick=${make}>${editing ? t('Bewaren') : t('Grafiek maken')} (${picked.length})<//>`}
        <${Btn} sm kind="ghost" onClick=${onClose}>${multi ? t('Annuleren') : t('Klaar')}<//></div>
      <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek: toerental, olie, turbo…')} />
      ${!editing && html`<${Seg} label=${t('Soort tegel')} value=${kind} onChange=${setKind} options=${TILE_KINDS} />`}
      ${multi && html`<p class="small muted" style="margin:0">${t('Kies')} ${editing ? 'tot' : t('2 tot')} ${MULTI_MAX} ${t('waarden. Elke lijn wordt op zijn eigen schaal getekend, zodat je de vorm kunt vergelijken; de getallen staan eronder')}.</p>`}
    </div>
    ${groups.length === 0 && html`<p class="muted small" style="padding:10px 2px">${t('Niets gevonden. Verbind je auto; waarden die je auto echt geeft verschijnen hier.')}</p>`}
    ${groups.map((g) => html`<div key=${g}><div class="pick-cat">${g}</div>
      ${list.filter((e) => e.group === g).map((e) => html`<div class="pick" key=${e.key}>
        <div class="grow col" style="gap:1px"><span class="ellipsis">${e.label}</span>
          ${!expert && meaning(e) && html`<span class="tiny muted clamp2">${meaning(e)}</span>`}
          <span class="tiny faint ellipsis">${e.available === false ? t('Deze auto gaf hier nog geen antwoord op · ') : ''}${e.confidence ? t('zekerheid: {confidence}', { confidence: e.confidence }) : ''}${expert ? t(' {key}', { key: e.key }) : ''}${e.preview != null ? t(' · nu {preview}{v}', { preview: e.preview, v: e.unit ? ` ${e.unit}` : '' }) : ''}</span></div>
        ${multi ? html`<label class="check"><input type="checkbox" aria-label=${t('{label} in de grafiek', { label: e.label })} checked=${picked.includes(e.key)} disabled=${!picked.includes(e.key) && picked.length >= MULTI_MAX} onChange=${() => toggle(e.key)} /></label>`
          : html`<${Btn} sm icon="sparkle" onClick=${() => onAdd(e.key, kind)}>${t('Toevoegen')}<//>`}
      </div>`)}
    </div>`)}
    ${!expert && unanswered.length > 0 && html`<div style="padding:10px 0"><${Btn} sm kind="ghost" onClick=${() => setShowUnanswered(!showUnanswered)}>${showUnanswered ? t('Verberg waarden die mijn auto niet gaf') : t('Toon ook {length} waarden die mijn auto niet gaf', { length: unanswered.length })}<//></div>`}
  <//>`;
}

// ---------------------------------------------------------------- live feed lifecycle
function useLiveFeed(connected) {
  const keepRef = useRef(false);
  const s = useStore(appState);
  keepRef.current = !!(s && s.trip && s.trip.running) || !!(s && s.settings && s.settings.auto_trip);

  useEffect(() => {
    if (!connected) return undefined;
    let cancelled = false;
    post('/api/drive/watch', {}, { timeout: 15000 }).catch((e) => { if (!cancelled) console.warn('drive watch mislukt', e); });
    return () => { cancelled = true; if (!keepRef.current) del('/api/drive/watch', { timeout: 8000 }).catch((e) => console.warn('drive watch stoppen mislukt', e)); };
  }, [connected]);

  // WS sends only changes: a steady value needs this snapshot to stay fresh (same as Rijden).
  useEffect(() => {
    if (!connected) return undefined;
    let stop = false;
    const tick = async () => {
      try { const r = await get('/api/signals', { timeout: 3000 }); if (!stop) mergeSignals(r); }
      catch (e) { console.debug('signalen ophalen mislukt', e.message); }
    };
    tick();
    const id = setInterval(tick, 2000);
    return () => { stop = true; clearInterval(id); };
  }, [connected]);
}

function WakeLock({ on }) {
  useEffect(() => {
    if (!on) return undefined;
    let lock = null, stop = false;
    const req = async () => {
      if (!navigator.wakeLock || document.visibilityState !== 'visible') return;
      try { const l = await navigator.wakeLock.request('screen'); if (stop) l.release(); else lock = l; }
      catch (e) { console.debug('scherm wakker houden niet beschikbaar', e.message); }
    };
    req();
    const onVis = () => { if (document.visibilityState === 'visible') req(); };
    document.addEventListener('visibilitychange', onVis);
    return () => { stop = true; document.removeEventListener('visibilitychange', onVis); if (lock) lock.release().catch(() => {}); };
  }, [on]);
  return null;
}

// ---------------------------------------------------------------- screen
function resolveMeta(key, cat, sig) {
  const e = cat.get(key);
  const d = DERIVED_NL()[key];
  const label = (e && e.label) || (d && d[0]) || (sig && sig.label) || key;
  const unit = (sig && sig.u) || (e && e.unit) || (d && d[1]) || '';
  return { label, unit, min: e && typeof e.min === 'number' ? e.min : null, max: e && typeof e.max === 'number' ? e.max : null, help: e && e.explain ? e.explain : d ? GLOSSARY[d[2]] : null };
}

export function DashboardsScreen() {
  const [styling, setStyling] = useState(null);
  useEffect(() => { get('/api/vehicle/values', { timeout: 8000 }).then(ensureMfrPolling).catch((e) => console.debug('fabrikantwaarden', e.message)); }, []);
  const layout = useStore(layoutStore);
  const s = useStore(appState);
  const focus = useStore(dashFocus);
  const hud = useStore(dashHud);
  const expert = useExpert();
  const connected = !!(s && s.conn && s.conn.state === 'connected');
  const [edit, setEdit] = useState(false);
  const [adding, setAdding] = useState(false);
  const [naming, setNaming] = useState(null);
  const [editMulti, setEditMulti] = useState(null);   // id of the multi-graph tile whose values are being chosen
  const [ask, dlg] = useConfirm();
  const cars = useStore(carsStore);
  const car = useStore(vehicle, (v) => { const c = carOf(v); return c ? `${c.key}\u0000${c.name}` : ''; });
  // A layout belongs to its car: when a VIN becomes known, show (or start) that car's layout. No VIN: stay with the last car.
  const traits = useCar();
  useEffect(() => { if (car) { const [k, n] = car.split('\u0000'); switchCar(k, n, () => PRESETS.beginner.build(traits)); } }, [car]);
  const assessor = useAssessor();
  const batt = useBattery();
  const pidList = useStore(pidsStore).pids;
  const page = layout.pages.find((p) => p.id === layout.active) || layout.pages[0];
  const keys = useMemo(() => new Set(page.tiles.flatMap((t) => (t.kind === 'multi' ? t.keys || [t.key] : [t.key]))), [page]);
  const cat = useCatalog(adding || !!editMulti);
  useLiveFeed(connected);
  // WS-rate: feed history for Hz and graphs; rendering stays at 4 Hz to spare the phone.
  useEffect(() => { trackKeys(keys); const off = signalsTick.subscribe(() => trackKeys(keys)); return off; }, [keys]);
  useTicker(250);
  const nowT = Date.now() / 1000;

  // Live PIDs not covered by the drive watch list are polled only when nobody else owns the user poll group.
  const liveOwned = useRef(false);
  useEffect(() => {
    if (!connected) return undefined;
    const wanted = (pidsStore.get().pids || []).filter((m) => keys.has(m.key)).map((m) => m.pid).filter((p) => !WATCH_PIDS.has(p));
    if (!wanted.length || (s.live && s.live.running)) return undefined;
    let cancelled = false;
    post('/api/live', { pids: wanted }, { timeout: 12000 }).then(() => { if (!cancelled) liveOwned.current = true; refreshState(); })
      .catch((e) => { if (!cancelled) console.debug('live-waarden', e.message); });
    return () => { cancelled = true; if (liveOwned.current) { liveOwned.current = false; del('/api/live', { timeout: 8000 }).then(refreshState).catch((e) => console.debug('live stoppen', e.message)); } };
  }, [connected, [...keys].sort().join(',')]);

  const setActive = (id) => setLayout((l) => ({ ...l, active: id }));
  const addTile = (key, kind, ks) => { patchPage(page.id, (p) => ({ ...p, tiles: [...p.tiles, { ...tileOf(key, kind), ...(kind === 'multi' ? { keys: ks && ks.length ? ks : [key] } : {}) }] })); };
  const removeTile = (id) => patchPage(page.id, (p) => ({ ...p, tiles: p.tiles.filter((t) => t.id !== id) }));
  const changeKind = (id, kind) => patchPage(page.id, (p) => ({ ...p, tiles: p.tiles.map((t) => {
    if (t.id !== id) return t;
    const { keys: _old, ...rest } = t;
    return kind === 'multi' ? { ...rest, kind, keys: [t.key] } : { ...rest, kind };
  }) }));
  const setTileKeys = (id, ks) => patchPage(page.id, (p) => ({ ...p, tiles: p.tiles.map((t) => (t.id === id ? { ...t, key: ks[0] || t.key, keys: ks } : t)) }));
  const moveTile = (id, dir) => patchPage(page.id, (p) => ({ ...p, tiles: move(p.tiles, id, dir) }));
  const addPage = () => { const p = { id: newId('p'), name: t('Pagina {v}', { v: layout.pages.length + 1 }), tiles: [] }; setLayout((l) => ({ pages: [...l.pages, p], active: p.id })); setEdit(true); setAdding(true); };
  const addPreset = (k) => { const p = PRESETS[k].build(traits); setLayout((l) => ({ pages: [...l.pages, p], active: p.id })); };
  const renamePage = () => setNaming(page.name);
  const saveName = () => { const v = (naming || '').trim(); if (v) patchPage(page.id, (p) => ({ ...p, name: v.slice(0, 40) })); setNaming(null); };
  const removePage = async () => {
    const ok = await ask({ title: t('Pagina "{name}" verwijderen?', { name: page.name }), level: 'warn', confirmText: t('Verwijderen'), body: html`<p style="margin:0">${t('Alle tegels op deze pagina verdwijnen.')}</p>` });
    if (ok) setLayout((l) => ({ ...l, pages: l.pages.filter((p) => p.id !== page.id), active: null }));
  };
  const toggleFocus = async () => {
    const v = !dashFocus.get();
    dashFocus.set(v);
    try {
      if (v && document.documentElement.requestFullscreen) await document.documentElement.requestFullscreen();
      else if (!v && document.fullscreenElement) await document.exitFullscreen();
    } catch (e) { console.debug('volledig scherm', e.message); }
  };
  const carName = (cars.cars[cars.last] && cars.cars[cars.last].name) || '';
  const others = Object.entries(cars.cars).filter(([k]) => k !== cars.last);
  const saveLayoutFile = () => { saveBlob(new Blob([JSON.stringify({ autocan: 'mijn-scherm', v: 2, car: carName || null, pages: layout.pages }, null, 2)], { type: 'application/json' }), `autocan-mijn-scherm${carName ? `-${carName.replace(/[^\w-]+/g, '_')}` : ''}.json`); toast('ok', t('Indeling bewaard als bestand. Kijk bij je downloads.')); };
  const openLayoutFile = async (file) => {
    try {
      const raw = JSON.parse(await file.text());
      const got = sanitize(raw && Array.isArray(raw.pages) ? raw : null);
      if (!raw || !Array.isArray(raw.pages) || !got.pages.length) { toast('error', t('Dit bestand bevat geen indeling van Mijn scherm.')); return; }
      setLayout((l) => ({ pages: [...l.pages, ...got.pages.map((p) => ({ ...p, id: newId('p'), tiles: p.tiles.map((t) => ({ ...t, id: newId('t') })) }))], active: l.active }));
      toast('ok', t('{length} pagina{v} toegevoegd.', { length: got.pages.length, v: got.pages.length === 1 ? '' : "'s" }));
    } catch (e) { toast('error', t('Dit bestand kon niet gelezen worden.')); }
  };
  const copyFrom = (key) => {
    const src = cars.cars[key];
    if (!src) return;
    setLayout(() => ({ pages: src.pages.map((p) => ({ ...p, id: newId('p'), tiles: p.tiles.map((t) => ({ ...t, id: newId('t') })) })), active: null }));
    toast('ok', t('Indeling van {v} overgenomen.', { v: src.name || t('die auto') }));
  };
  const toggleHud = () => { const v = !dashHud.get(); dashHud.set(v); savePref('dashHud', v); };
  useEffect(() => {   // browser-level exit (Esc on desktop) leaves our focus mode too
    const off = () => { if (!document.fullscreenElement && dashFocus.get()) dashFocus.set(false); };
    document.addEventListener('fullscreenchange', off);
    return () => { document.removeEventListener('fullscreenchange', off); dashFocus.set(false); };
  }, []);

  const pidMeta = useMemo(() => new Map((pidList || []).map((m) => [m.pid, m])), [pidList]);
  const vals = situationFrom((pid) => { const m = pidMeta.get(pid); const g = m && freshSignal([m.key]); return g && typeof g.v === 'number' ? g.v : null; });
  const played = useStore(playback);
  const read = (k) => (played ? playedSignal(played, k) : freshSignal([k]));
  const seriesOf = (t) => (t.keys || [t.key]).map((k, i) => {
    const sig = read(k);
    const m = resolveMeta(k, cat, signals.get(k));
    const h = hist.get(k);
    return { key: k, label: m.label, unit: m.unit, colour: CHART_COLORS[i % CHART_COLORS.length], own: !!played, pts: played ? playedPoints(played, k) : h ? h.pts : [], value: sig && typeof sig.v === 'number' ? sig.v : null };
  });
  const exportRows = () => [...keys].map((key) => { const sig = freshSignal([key]); const m = resolveMeta(key, cat, signals.get(key)); return { waarde: m.label, nu: sig ? sig.v : '', eenheid: m.unit, sleutel: key }; });
  const tiles = html`<div class=${`dash-grid ${focus && hud ? 'mirror' : ''} ${edit && !focus ? 'editing' : ''}`} aria-live="off">
    ${page.tiles.map((tile, i) => {
      const fresh = read(tile.key);
      const last = played ? fresh : signals.get(tile.key);
      const m = resolveMeta(tile.key, cat, last);
      const isBatt = tile.kind !== 'multi' && isBatteryKey(tile.key);        // the 12 V battery: one value, one text, everywhere (battery.js)
      const v = isBatt && !played ? batt.v : fresh ? fresh.v : null;
      const h = hist.get(tile.key);
      const series = tile.kind === 'multi' ? seriesOf(tile) : null;
      const label = series ? `${series.slice(0, 2).map((x) => x.label).join(' + ')}${series.length > 2 ? ` + ${series.length - 2}` : ''}` : m.label;
      const entry = cat.get(tile.key);
      const judged = played ? null : isBatt ? (batt.v != null ? batteryVerdict(batt.v, batt.source) : null) : fresh && typeof v === 'number' && !series ? assessor.assess(tile.key, (entry && entry.pid) ?? (pidList || []).find((x) => x.key === tile.key)?.pid, v, vals) : null;
      // A car owner sees a status line only when there is a real judgement (speed or fuel level have none); the why stays in the (i) help.
      const verdict = judged && (expert || judged.verdict !== 'onbekend') ? judged : null;
      return html`<${CustomTile} key=${tile.id} opt=${tile.opt} kind=${tile.kind} label=${label} value=${v} unit=${m.unit} min=${m.min} max=${m.max} pts=${played ? playedPoints(played, tile.key) : h ? h.pts : []} now=${played ? played.at : nowT} series=${series} verdict=${verdict}
        hz=${hzOf(tile.key)} expert=${expert} keyName=${series ? series.map((x) => x.key).join(' + ') : tile.key} source=${isBatt ? (batt.source === 'scan' ? 'scan' : fresh ? fresh.src : '') : fresh ? fresh.src : ''} stale=${isBatt ? false : !fresh && !!last}
        note=${isBatt && batt.source === 'scan' ? t('van de laatste scan') : null}
        help=${!focus && !series && m.help && html`<${Help} term=${m.help} icon />`}
        onRemove=${edit && !focus ? () => removeTile(tile.id) : null}
        actions=${edit && !focus && html`<span class="row" style="gap:2px">
          <button class="dt-mv" aria-label=${t('{label} naar voren', { label })} disabled=${i === 0} onClick=${() => moveTile(tile.id, -1)}>‹</button>
          <button class="dt-mv" aria-label=${t('{label} naar achteren', { label })} disabled=${i === page.tiles.length - 1} onClick=${() => moveTile(tile.id, 1)}>›</button>
          <button class="dt-mv" title=${t('Opmaak')} aria-label=${t('{label}: opmaak', { label })} onClick=${() => setStyling({ id: tile.id, opt: tile.opt, label })}><${Icon} name="settings" size=${15} /></button>
          ${series && html`<button class="dt-mv" title=${t('Waarden')} aria-label=${t('Waarden van deze grafiek kiezen')} onClick=${() => setEditMulti(tile.id)}><${Icon} name="list" size=${15} /></button>`}
          <select class="dt-kind" aria-label=${t('{label}: soort tegel', { label })} value=${tile.kind} onChange=${(e) => changeKind(tile.id, e.currentTarget.value)}>${TILE_KINDS.map((k) => html`<option value=${k.value}>${k.label}</option>`)}</select>
        </span>`} />`;
    })}
  </div>`;

  if (focus) {
    return html`<div class=${`page dash-focus ${hud ? 'hud' : ''}`}>
      <${WakeLock} on=${true} />
      <div class="dash-focus-bar">
        <span class="dt-page ellipsis">${page.name}</span>
        <div class="row"><${Btn} sm kind=${hud ? 'primary' : 'ghost'} icon="focus" onClick=${toggleHud}>${hud ? t('Spiegel aan') : t('Spiegel uit')}<//>
          <${Btn} sm icon="x" onClick=${toggleFocus}>${t('Sluiten')}<//></div>
      </div>
      ${tiles}
      <p class="tiny faint dash-note">${hud ? t('Spiegelbeeld voor weerkaatsing in de voorruit. Kijk nooit langer dan veilig is.') : t('Kijk nooit langer naar dit scherm dan veilig is.')}</p>
    </div>`;
  }

  return html`<div class="page">
    <div class="ph"><div><h1>${t('Mijn scherm')}</h1><p>${t('Kies zelf welke waarden je wil zien, zo groot als jij wil.')}</p>
      <p class="tiny faint" id="dash-car" style="margin:4px 0 0">${carName ? t('Deze indeling hoort bij {replace} en wordt in deze browser bewaard.', { replace: carName.replace(/\s*\(…[^)]*\)\s*$/, '') }) : t('Deze indeling wordt in deze browser bewaard. Zodra je auto bekend is, hoort ze bij die auto.')}</p></div>
      <div class="actions">
        <${Btn} icon="focus" onClick=${toggleFocus}>${t('Volledig scherm')}<//>
        <${Btn} kind=${edit ? 'primary' : ''} icon="wrench" onClick=${() => setEdit(!edit)}>${edit ? t('Klaar') : t('Aanpassen')}<//>
      </div></div>
    ${!connected && html`<${Note} level="info" title=${t('Geen adapter verbonden')}>${t('Alle waarden blijven leeg tot je verbindt.')} <a href="#connect">${t('Naar Verbinden ›')}</a><//>`}
    <div class="dash-tabs">
      <${Seg} label=${t('Pagina\'s')} value=${page.id} onChange=${setActive} options=${layout.pages.map((p) => ({ value: p.id, label: p.name }))} />
      <${Btn} sm kind="ghost" icon="sparkle" onClick=${addPage}>${t('Pagina')}<//>
    </div>
    ${edit && html`<div class="row wrap">
      <${Btn} sm icon="activity" onClick=${() => setAdding(true)}>${t('Waarde toevoegen')}<//>
      <${Btn} sm kind="ghost" onClick=${renamePage}>${t('Naam wijzigen')}<//>
      <${Btn} sm kind="ghost" onClick=${removePage} disabled=${layout.pages.length === 1}>${t('Pagina verwijderen')}<//>
      <span class="grow"></span>
      <${Btn} sm kind="ghost" icon="download" onClick=${saveLayoutFile} title=${t('Bewaar de indeling van deze auto als bestand')}>${t('Indeling bewaren')}<//>
      <${PickFile} accept=".json" onFile=${openLayoutFile}>${t('Indeling openen')}<//>
      <${ExportButton} rows=${exportRows} filename=${`autocan-${page.name}`} />
    </div>
    ${others.length > 0 && html`<div class="row wrap small muted" style="gap:6px 10px"><label for="dash-copy">${t('Indeling overnemen van een andere auto:')}</label>
      <select id="dash-copy" class="inp" style="width:auto;height:34px" value="" onChange=${(e) => { const k = e.currentTarget.value; e.currentTarget.value = ''; if (k) copyFrom(k); }}>
        <option value="">${t('Kies een auto…')}</option>${others.map(([k, c]) => html`<option value=${k}>${c.name || (k === GENERAL_CAR ? t('Zonder auto') : k)}</option>`)}</select></div>`}`}
    <${RecordBar} connected=${connected} />
    <${ControlTiles} />
    ${page.tiles.length ? tiles : html`<${Card}><${Empty} icon="activity" title=${t('Nog geen waarden op deze pagina')} action=${html`<${Btn} kind="primary" onClick=${() => { setEdit(true); setAdding(true); }}>${t('Waarde toevoegen')}<//>`}>${t('Voeg toe wat jij belangrijk vindt, of kies hieronder een kant-en-klaar scherm.')}<//><//>`}
    ${page.tiles.filter((x) => x.kind === 'multi' || x.kind === 'grafiek').map((x) => html`<${Card} key=${x.id}>
      <${Disclosure} summary=${t('Grafiek groot: {label}', { label: seriesOf(x).map((s) => s.label).join(' + ') })}><${ValueGraph} series=${seriesOf(x)} /><//><//>`)}
    ${styling && html`<${TileOptions} opt=${styling.opt} label=${styling.label} onClose=${() => setStyling(null)}
      onSave=${(opt) => { setLayout((l) => ({ ...l, pages: l.pages.map((p) => ({ ...p, tiles: p.tiles.map((x) => (x.id === styling.id ? { ...x, opt } : x)) })) })); setStyling(null); }} />`}
    <${Card} title=${t('Kant-en-klaar scherm')} icon="star" sub=${t('Voegt een nieuwe pagina toe')}>
      <div class="preset-row">${Object.entries(PRESETS).map(([k, p]) => html`<button class="preset" key=${k} onClick=${() => addPreset(k)}><b>${t(p.name)}</b><span class="s">${t(p.sub)}</span></button>`)}</div>
    <//>
    ${expert && html`<p class="tiny faint" style="margin:0 2px">${t('Expert: per tegel staat hoeveel keer per seconde er een nieuwe waarde in deze app aankomt (meting over de laatste 10 s).')}</p>`}
    <${AddTile} open=${adding} onClose=${() => setAdding(false)} onAdd=${addTile} cat=${cat} expert=${expert} />
    ${editMulti && html`<${AddTile} open onClose=${() => setEditMulti(null)} cat=${cat} expert=${expert}
      editKeys=${(page.tiles.find((t) => t.id === editMulti) || {}).keys || []} onSaveKeys=${(ks) => setTileKeys(editMulti, ks)} />`}
    ${naming != null && html`<${Sheet} open onClose=${() => setNaming(null)} label=${t('Naam wijzigen')}><div class="col" style="gap:12px">
      <b>${t('Naam van deze pagina')}</b>
      <${Field} label=${t('Naam')}><input class="inp" value=${naming} maxLength="40" autoFocus onInput=${(e) => setNaming(e.currentTarget.value)} /><//>
      <div class="row"><span class="grow"></span><${Btn} kind="ghost" onClick=${() => setNaming(null)}>${t('Annuleren')}<//><${AsyncBtn} kind="primary" onClick=${saveName}>${t('Bewaren')}<//></div>
    </div><//>`}
    ${dlg}
  </div>`;
}

// PIDs already covered by the drive watch group (autocan/session/derived.py DerivedSignals.REQUIRED_PIDS); no extra poll needed for these.
const WATCH_PIDS = new Set([0x0C, 0x0D, 0x05, 0x04, 0x0B, 0x0E, 0x10, 0x11, 0x42, 0x49, 0x24, 0x44, 0x06, 0x07, 0x33, 0x5E, 0xA4, 0x62, 0x63, 0x01, 0x5C, 0x0F]);
