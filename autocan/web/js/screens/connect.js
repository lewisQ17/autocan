// Verbinden (tab "Verbinden" of route connect; the tab "Adapter testen" is doctor.js): discovery, connect, stepper, troubleshooting.
import { html, useState, useEffect } from '../lib.js';
import { Icon } from '../icons.js';
import { createStore, useStore, loadPref, savePref } from '../store.js';
import { appState, get, post, applyState, toast, errText, ApiError } from '../api.js';
import { Card, Btn, Status, Empty, Note, ErrorNote, Field, Kv, Toggle, Disclosure } from '../ui.js';
import { CONN_TEXT, CONN_LEVEL, KIND_LABEL, TRANSPORT_LABEL, CAP_TEXT, TIP, plainLabel, brandOf, num } from '../format.js';
import { SgwCard } from '../sgw.js';
import { useExpert } from '../widgets.js';
import { StartGuide } from './start.js';
import { BITRATES, FD_RATES, FdHint, kbit, speedOptions } from './v9/networks_connect.js';
import { t } from '../i18n.js';
import { localeTag } from '../i18n-data.js';

const discoverStore = createStore({ result: null, loading: false, error: null, ble: null, at: 0 }, 'discover');
export const connAttempt = createStore({ pending: null, error: null }, 'connAttempt');

export async function runDiscover(ble) {
  if (discoverStore.get().loading) return;
  discoverStore.set((s) => ({ ...s, loading: true, error: null, ble }));
  try {
    const r = await get(`/api/discover?ble=${ble ? 1 : 0}`, { timeout: ble ? 25000 : 12000 });
    discoverStore.set({ result: r || {}, loading: false, error: null, ble, at: Date.now() });
  } catch (e) {
    discoverStore.set((s) => ({ ...s, loading: false, error: e }));
  }
}

/** POST /api/connect; keeps the last error (with code) for the stepper + tips. */
export async function connectTo(params) {
  connAttempt.set({ pending: params, error: null });
  try {
    const st = await post('/api/connect', params, { timeout: 60000 });
    applyState(st);
    connAttempt.set({ pending: null, error: null });
    return true;
  } catch (e) {
    connAttempt.set({ pending: null, error: e instanceof ApiError ? e : new ApiError(errText(e)), params });
    return false;
  }
}

export async function disconnect() {
  try {
    applyState(await post('/api/disconnect', {}, { timeout: 15000 }));
    connAttempt.set({ pending: null, error: null });
    toast('info', t('Verbinding verbroken.'));
  } catch (e) {
    toast('error', errText(e));
  }
}

// ---------------------------------------------------------------- grouping
const GROUPS = () => ([
  { id: 'own', title: t('Eigen adapter — Flipper CAN3 (GVRET)'), simple: t('Eigen adapter'), icon: 'chip' },
  { id: 'usb', title: t('USB-kabel'), simple: t('Met kabel'), icon: 'usb' },
  { id: 'bt', title: t('Bluetooth (klassiek)'), simple: t('Bluetooth'), icon: 'bluetooth' },
  { id: 'ble', title: t('Bluetooth LE'), simple: t('Bluetooth'), icon: 'ble' },
  { id: 'wifi', title: t('WiFi / netwerk'), simple: t('Wifi'), icon: 'wifi' },
  { id: 'can', title: t('CAN-adapters (python-can)'), simple: null, icon: 'can' },
  { id: 'rec', title: t('Opgenomen rit afspelen'), simple: t('Opgenomen rit'), icon: 'record' },
  // Developer tools only (state.dev_tools: --sim, AUTOCAN_DEV=1 or the demo backend). A normal user never gets this group.
  { id: 'sim', title: t('Simulator / demo'), simple: t('Demo-auto (geen echte auto nodig)'), icon: 'flask' },
]);

// DEVELOPER TOOL, never shown to a normal user: the simulated cars of autocan/sim/registry.py (tests/sim/test_sim_cars.py keeps name and
// label in step with it). groupDiscovered only adds them when devTools is true (state.dev_tools). Nothing here is a real car.
export const SIM_CARS = () => ([
  { name: 'golf', label: t('Volkswagen Golf 2.0 TDI, diesel'), hint: t('Dieselauto met roetfilter. Gesimuleerd, je hebt geen echte auto nodig.') },
  { name: 'corolla', label: t('Toyota Corolla Hybrid, benzine + elektrisch'), hint: t('Hybride: rijdt langzaam op de accu, dan staat het toerental op 0.') },
  { name: 'focus', label: t('Ford Focus 1.0 EcoBoost, benzine'), hint: t('Gewone benzineauto met handbak, zonder bak-computer.') },
  { name: 'ev', label: t('Elektrische auto, BYD Atto 3'), hint: t('Elektrisch: geen toerental, geen brandstof, maar enkele standaardwaarden.') },
  { name: 'oude', label: t('Oude auto uit 2006, Opel Astra benzine'), hint: t('Alleen de motorcomputer antwoordt, traag en met weinig waarden.') },
  { name: 'x29', label: t('Chrysler Pacifica 3.6, benzine'), hint: t('Spreekt zijn modules anders aan: handig om te testen of je adapter dat aankan.') },
]);

function hex4(n) { return typeof n === 'number' ? n.toString(16).padStart(4, '0') : null; }

// USB-serial chips that real OBD/CAN adapters use: FTDI, WCH CH340/CH9102, Silicon Labs CP210x, Prolific, STM32 (OBDLink, Flipper), Microchip.
const ADAPTER_VIDS = new Set([0x0403, 0x1a86, 0x10c4, 0x067b, 0x0483, 0x04d8]);
// Names that say "this is a diagnostic adapter" (paired Bluetooth adapters on a Mac show up as /dev/cu.<name>).
const ADAPTER_NAME_RE = /obd|elm|v-?link|vgate|icar|obdlink|konnwei|viecar|veepeak|carista|kiwi|scan|can\b|can3|flipper|usbserial|usbmodem|wchusbserial|slab_usbto|ttyusb|ttyacm/i;
// macOS lists every paired Bluetooth device (headphones, speakers, phones) and some system ports as /dev/cu.*: never an adapter.
const NOT_ADAPTER_RE = /Bluetooth-Incoming-Port|debug-console|wlan-debug|\bBLTH\b|cu\.BLTH|airpods|beats|bose|jbl|sony|headphone|speaker|iphone|ipad|watch/i;
/** Is this serial port probably a car adapter? `likely` = a primary button; `hide` = not shown in Eenvoudig. */
export function portLooks(p) {
  const path = String((p && p.path) || '');
  const text = `${path} ${(p && p.description) || ''} ${(p && p.manufacturer) || ''}`;
  const chip = p && typeof p.vid === 'number' && ADAPTER_VIDS.has(p.vid);
  const answered = !!(p && p.kind_guess && p.kind_guess !== 'auto');
  const named = ADAPTER_NAME_RE.test(text);
  const noise = NOT_ADAPTER_RE.test(text);
  // a Mac /dev/cu.* port without a USB id and without an adapter-like name is a paired Bluetooth gadget
  const macGadget = /^\/dev\/(cu|tty)\./.test(path) && (p == null || p.vid == null) && !named;
  return { likely: answered || chip || (named && !noise), hide: !answered && !chip && (noise || macGadget) };
}

export function groupDiscovered(r, bitrate, devTools = false) {
  const g = Object.fromEntries(GROUPS().map((x) => [x.id, []]));
  for (const p of (r && r.serial) || []) {
    const text = `${p.path || ''} ${p.description || ''} ${p.manufacturer || ''}`;
    if (/Bluetooth-Incoming-Port|debug-console|wlan-debug/i.test(text)) continue; // macOS system ports, never an adapter
    const look = portLooks(p);
    const isOwn = p.kind_guess === 'gvret' || /flipper|can3/i.test(text);
    const isBt = /bluetooth|spp|rfcomm/i.test(text) && !/usb/i.test(p.path || '');
    const kind = p.kind_guess || 'auto';
    g[isOwn ? 'own' : isBt ? 'bt' : 'usb'].push({
      key: `s:${p.path}`, kind, transport: 'serial', address: p.path,
      options: kind === 'gvret' ? {} : { baud: 'auto' },
      label: isOwn ? plainLabel('gvret', 'serial', text) : plainLabel(kind, isBt ? 'bluetooth' : 'serial', text),
      sub: p.path, hint: p.hint || p.description,
      vidpid: p.vid != null ? `${hex4(p.vid)}:${hex4(p.pid)}` : null,
      likely: look.likely || isOwn, unlikely: look.hide && !isOwn,
    });
  }
  for (const b of (r && r.ble) || []) {
    g.ble.push({
      key: `b:${b.address}`, kind: b.kind_guess || 'elm327', transport: 'ble', address: b.address, options: {},
      label: plainLabel(b.kind_guess || 'elm327', 'ble', b.name), sub: b.name || b.address, hint: b.hint, rssi: b.rssi,
      likely: !!b.kind_guess || ADAPTER_NAME_RE.test(b.name || ''),
    });
  }
  for (const c of (r && r.python_can) || []) {
    g.can.push({
      key: `c:${c.interface}:${c.channel}`, kind: 'pythoncan', transport: 'python-can', address: String(c.channel ?? ''),
      options: { interface: c.interface, bitrate },
      label: t('{v} via CAN-adapter', { v: brandOf(c.interface, c.note) || c.interface }), sub: `${c.interface} · ${c.channel ?? '—'}`,
      hint: c.note, available: c.available !== false, likely: c.available !== false,
    });
  }
  for (const p of (r && r.presets) || []) {
    const isRec = p.kind === 'replay';
    const isSim = !isRec && (p.kind === 'simulator' || p.transport === 'virtual' || /^emu-/.test(p.id || ''));
    if (isSim && !devTools) continue;                                  // the simulator and the emulators are test instruments
    const isOwn = /flipper|can3/i.test(p.label || '');
    g[isRec ? 'rec' : isSim ? 'sim' : isOwn ? 'own' : 'wifi'].push({
      key: `p:${p.id}`, kind: p.kind, transport: p.transport, address: p.address, options: p.options || {},
      label: p.label || plainLabel(p.kind, p.transport), sub: p.address, hint: isSim ? t('Alleen voor ontwikkelaars en tests: gesimuleerde gegevens, geen echte auto.') : null,
      preset: !isSim,                                                   // a standard address to try, not something that was found
    });
  }
  if (devTools && g.sim.some((p) => p.kind === 'simulator' && !(p.options && p.options.car))) {
    for (const c of SIM_CARS()) {
      g.sim.push({
        key: `sim:${c.name}`, kind: 'simulator', transport: 'virtual', address: t('sim-{name}', { name: c.name }), options: { car: c.name },
        label: c.label, sub: t('Simulatie · {name}', { name: c.name }), hint: c.hint,
      });
    }
  }
  for (const id of Object.keys(g)) nameAlike(g[id]);
  return GROUPS().map((x) => ({ ...x, items: g[x.id] })).filter((x) => x.items.length);
}

/**
 * Rows of one group that would read exactly the same ("Onbekende adapter via USB" three times) get a name of their own: the port they
 * sit on (cu.usbserial-1410), or "Poort 1/2/3" when even that is the same. Rows with a unique name are left alone.
 */
function nameAlike(items) {
  const byLabel = new Map();
  for (const it of items) byLabel.set(it.label, [...(byLabel.get(it.label) || []), it]);
  const tail = (it) => String(it.address || '').split(/[\\/]/).filter(Boolean).pop() || '';
  for (const same of byLabel.values()) {
    if (same.length < 2) continue;
    const tails = same.map(tail);
    let n = 0;
    for (const it of same) {
      const tl = tail(it);
      // the port name when it is unique in this group, else a number ("poort 1", "poort 2")
      it.label = `${it.label} · ${tl && tails.filter((x) => x === tl).length === 1 ? tl : t('poort {v}', { v: ++n })}`;
    }
  }
}

function Rssi({ dbm }) {
  if (typeof dbm !== 'number') return null;
  const bars = dbm >= -60 ? 4 : dbm >= -70 ? 3 : dbm >= -80 ? 2 : 1;
  const word = ['', 'zwak', 'matig', 'goed', 'sterk'][bars];
  return html`<span class="row tiny muted" style="gap:6px" title=${t('{dbm} dBm', { dbm })}>
    <span class="rssi" aria-hidden="true">${[1, 2, 3, 4].map((i) => html`<i class=${i <= bars ? 'on' : ''} style=${`height:${3 + i * 2.2}px`}></i>`)}</span>
    ${word} · ${dbm} dBm</span>`;
}

function AdapterCard({ it, group, busy, disabled }) {
  const expert = useExpert();
  const go = () => connectTo({ kind: it.kind, transport: it.transport, address: it.address, options: it.options });
  // Only a port that answered or carries a known adapter chip gets the primary button; the rest is a quiet try.
  const kind = it.likely && !it.preset ? 'primary' : it.preset || it.unlikely ? 'ghost' : '';
  return html`<div class=${`ad ${it.available === false || it.unlikely ? 'dim' : ''}`}>
    <span class="lead"><${Icon} name=${group.icon} /></span>
    <div class="grow col" style="gap:2px">
      <span class="t">${it.label}</span>
      ${expert && html`<span class="s mono ellipsis" title=${it.sub}>${it.sub}${it.vidpid ? ` · ${it.vidpid}` : ''}</span>`}
      ${it.rssi != null ? html`<${Rssi} dbm=${it.rssi} />` : it.hint && html`<span class="s ellipsis" title=${it.hint}>${it.hint}</span>`}
    </div>
    <${Btn} kind=${kind} sm onClick=${go} busy=${busy} disabled=${disabled || it.available === false}>${it.preset ? t('Probeer') : t('Verbind')}<//>
  </div>`;
}

// ---------------------------------------------------------------- stepper
const STEPS = () => ([[t('Zoeken'), t('Zoeken')], [t('Openen'), t('Openen')], [t('Adapter herkend'), t('Adapter')], [t('Auto gevonden'), t('Auto')]]);
function stepModel(conn, discovering, hasResult, attempt, veh) {
  const st = conn ? conn.state : 'disconnected';
  const ad = conn && conn.adapter;
  if (st === 'connected') {
    const car = !!((ad && ad.protocol) || veh);
    return { done: car ? 4 : 3, active: car ? -1 : 3, err: -1 };
  }
  if (st === 'connecting' || st === 'reconnecting' || attempt.pending) return { done: ad ? 2 : 1, active: ad ? 2 : 1, err: -1 };
  if (st === 'error' || attempt.error) return { done: ad ? 2 : 1, active: -1, err: ad ? 2 : 1 };
  if (discovering) return { done: 0, active: 0, err: -1 };
  return { done: hasResult ? 1 : 0, active: -1, err: -1 };
}
function Stepper({ m }) {
  return html`<div class="stepper" aria-label=${t('Verbindingsstappen')}>
    ${STEPS().map((s, i) => {
      const cls = i === m.err ? 'err' : i < m.done ? 'done' : i === m.active ? 'active' : '';
      const ic = i === m.err ? 'xCircle' : i < m.done ? 'checkCircle' : i === m.active ? 'clock' : 'minusCircle';
      return html`<div class=${`step ${cls}`} key=${s[0]} title=${s[0]}><div class="ln"></div><div class="lb"><${Icon} name=${ic} /><span class="ellipsis long">${s[0]}</span><span class="ellipsis short">${s[1]}</span></div></div>`;
    })}
  </div>`;
}

function ConnectedInfo({ ad }) {
  const caps = (ad.capabilities || []).filter((c) => CAP_TEXT[c]);
  return html`<div class="col" style="gap:14px">
    <div class="row top">
      <span class="lead" style="width:44px;height:44px;border-radius:14px;display:grid;place-items:center;background:var(--accent-soft);color:var(--accent)">
        <${Icon} name=${ad.transport === 'ble' ? 'ble' : ad.transport === 'bluetooth' ? 'bluetooth' : ad.transport === 'tcp' ? 'wifi' : ad.kind === 'simulator' ? 'flask' : ad.kind === 'gvret' ? 'chip' : ad.transport === 'python-can' ? 'can' : 'usb'} size=${22} /></span>
      <div class="grow col" style="gap:2px">
        <span style="font-weight:600;font-size:17px">${ad.name}</span>
        <span class="muted small">${plainLabel(ad.kind, ad.transport, ad.name)}</span>
      </div>
    </div>
    <${Kv} items=${[
      [t('Verbinding'), `${TRANSPORT_LABEL[ad.transport] || ad.transport} · ${ad.address}`],
      [t('Type'), kindLabel(ad.kind)],
      [t('Firmware'), ad.firmware],
      [t('Protocol'), ad.protocol || t('Nog niet bepaald')],
      ad.buses && ad.buses.length > 0 && [t('Bussen'), ad.buses.map((b) => `${b.name}${b.bitrate ? t(' ({num} kbit/s)', { num: kbit(b.bitrate) }) : ''}${b.fd ? ' · CAN FD' : ''}${b.listen_only ? t(' · alleen luisteren') : ''}`).join(', ')],
    ]} />
    ${caps.length > 0 && html`<div class="row wrap" style="gap:8px 16px">
      ${caps.map((c) => html`<span class="row small muted" style="gap:6px" key=${c}><span class="c-acc"><${Icon} name=${CAP_TEXT[c][1]} size=${16} /></span>${CAP_TEXT[c][0]}</span>`)}
    </div>`}
  </div>`;
}

function ConnectionCard({ go }) {
  const expert = useExpert();
  const s = useStore(appState);
  const disc = useStore(discoverStore);
  const att = useStore(connAttempt);
  const conn = (s && s.conn) || { state: 'disconnected' };
  const m = stepModel(conn, disc.loading, !!disc.result, att, s && s.vehicle);
  const lvl = CONN_LEVEL[conn.state] || 'off';
  const ad = conn.adapter;
  const failing = conn.state === 'error' || att.error;
  const transport = (att.params && att.params.transport) || (ad && ad.transport) || '';
  return html`<${Card} title=${t('Verbinding')} icon="plug" actions=${html`<${Status} level=${att.pending ? 'info' : lvl}>${att.pending ? t('Verbinden…') : conn.state === 'connected' && !expert ? t('Verbonden met je auto') : CONN_TEXT[conn.state]}<//>`}>
    <div class="col" style="gap:16px">
      <${Stepper} m=${m} />
      ${conn.detail && !failing && html`<div class="small muted">${conn.detail}</div>`}
      ${att.pending && html`<div class="small muted">${t('Bezig met')} ${plainLabel(att.pending.kind, att.pending.transport, att.pending.address)} (${att.pending.address})… ${t('Een ELM327 met automatische baudrate kan tot 20 s duren')}.</div>`}
      ${failing && html`<${ErrorNote} title=${t('Verbinden lukte niet')} error=${att.error || conn.detail} code=${att.error && att.error.code} detail=${conn.detail} transport=${transport}
        onRetry=${att.params ? () => connectTo(att.params) : undefined} />`}
      ${failing && maybeKline(att.params) && html`<${Note} level="info" title=${t('Is het een gewone K-lijn-kabel?')}>
        <p style="margin:0 0 8px">${t('Zo een kabel (KKL, voor auto\'s van voor ongeveer 2005) heeft geen eigen chip en zegt daarom niets terug. AutoCAN kan hem wel gebruiken.')}</p>
        <${Btn} sm onClick=${() => connectTo({ kind: 'kline', transport: 'serial', address: att.params.address, options: {} })}>${t('Verbind als K-lijn-kabel')}<//><//>`}
      ${conn.state === 'connected' && html`<${FdHint} adapter=${ad} />`}
      ${conn.state === 'reconnecting' && html`<${Note} level="warn" title=${t('Verbinding weggevallen')}>${t('AutoCAN probeert automatisch opnieuw te verbinden. Controleer de kabel of Bluetooth.')}<//>`}
      ${ad && conn.state === 'connected' && expert && html`<${ConnectedInfo} ad=${ad} />`}
      ${ad && conn.state === 'connected' && !ad.protocol && !(s && s.vehicle) && html`<${Note} level="info" title=${t('Wachten op de auto')}>${TIP.ignition}<//>`}
      ${(conn.state === 'connected' || conn.state === 'reconnecting' || conn.state === 'connecting') && html`<div class="row wrap">
        ${conn.state === 'connected' && html`<${Btn} kind="primary" icon="car" onClick=${() => go('home')}>${t('Naar mijn auto')}<//>`}
        <${Btn} icon="power" onClick=${disconnect}>${t('Verbreek')}<//>
      </div>`}
    </div>
  <//>`;
}

const kindLabel = (k) => (k === 'doip' ? t('DoIP (netwerkkabel)') : k === 'kline' ? t('K-lijn-kabel (KKL)') : KIND_LABEL[k] || k);
/** A serial port where nothing answered as an adapter: it can be a bare cable. */
const maybeKline = (p) => !!p && p.transport === 'serial' && (p.kind === 'auto' || p.kind === 'elm327') && !!p.address;

function ManualForm({ busy }) {
  const s = useStore(appState);
  const dev = !!(s && s.dev_tools);
  const [f, setF] = useState(() => loadPref('manual', { kind: 'auto', transport: 'serial', address: '', baud: 'auto', bitrate: '500000', iface: 'slcan', extra: '', libpath: '' }));
  const [err, setErr] = useState(null);
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  const ph = { serial: t('/dev/cu.usbserial-1410 of COM3'), ble: t('BLE-adres of naam (bv. vLinker MC-IOS)'), tcp: f.kind === 'doip' ? t('IP-adres van de auto, leeg = zelf zoeken') : '192.168.0.10:35000', 'python-can': t('kanaal, bv. can0 of PCAN_USBBUS1'), j2534: t('naam van het stuurprogramma, zoals de lijst hierboven'), virtual: dev ? t('giulia of naam van een opname') : t('naam van een opname') }[f.transport];
  const submit = async (e) => {
    e.preventDefault();
    setErr(null);
    if (f.kind === 'j2534' && f.transport !== 'j2534') { setErr(t('J2534 gebruikt de verbinding "J2534-stuurprogramma".')); return; }
    if (f.kind === 'pythoncan' && f.iface === 'socketcand' && !(f.host || '').trim()) { setErr(t('Vul het adres in van de computer waar de CAN-adapter aan hangt.')); return; }
    if (!f.address.trim() && f.kind !== 'doip') { setErr(t('Vul een adres in (poort, BLE-naam, IP:poort of kanaal).')); return; }
    let options = {};
    if (f.transport === 'serial' && f.kind !== 'kline') options.baud = f.baud === 'auto' ? 'auto' : Number(f.baud);
    if (f.kind === 'pythoncan' || f.transport === 'python-can') {
      options = { ...options, ...speedOptions(f), interface: f.iface };
      if (f.iface === 'socketcand') { const [host, port] = f.host.trim().split(':'); options.bus_kwargs = { host, ...(Number(port) ? { port: Number(port) } : {}) }; }
    }
    if (f.kind === 'gvret') options = { ...options, ...speedOptions(f) };
    if (f.kind === 'doip' && (f.modules || '').trim()) options.addresses = f.modules.trim();
    if (f.kind === 'j2534') { options.bitrate = Number(f.bitrate); if ((f.libpath || '').trim()) { options.library = f.libpath.trim(); options.manual_library = true; } }
    if (f.kind === 'j2534' && f.carproto) options.protocol = f.carproto;
    if (f.extra.trim()) {
      try {
        const x = JSON.parse(f.extra);
        if (!x || typeof x !== 'object' || Array.isArray(x)) throw new Error(t('geen object'));
        options = { ...options, ...x };
      } catch { setErr(t('Extra opties zijn geen geldige JSON, bv. {"ble_write_char": "fff2"}.')); return; }
    }
    savePref('manual', f);
    await connectTo({ kind: f.kind, transport: f.transport, address: f.address.trim(), options });
  };
  const bitrate = s && s.settings ? String(s.settings.default_bus_bitrate) : '500000';
  return html`<form onSubmit=${submit} class="col" style="gap:12px">
    <div class="form-grid">
      <${Field} label=${t('Soort adapter')}><select class="inp" value=${f.kind} onChange=${(e) => { const k = e.currentTarget.value; setF({ ...f, kind: k, ...(k === 'j2534' ? { transport: 'j2534' } : f.transport === 'j2534' ? { transport: 'serial' } : {}), ...(k === 'doip' ? { transport: 'tcp' } : {}), ...(k === 'kline' ? { transport: 'serial' } : {}), ...(k === 'pythoncan' ? { transport: 'python-can' } : {}) }); }}>
        ${['auto', 'elm327', 'kline', 'gvret', 'pythoncan', 'j2534', 'doip', ...(dev ? ['simulator'] : []), 'replay'].map((k) => html`<option value=${k}>${kindLabel(k)}</option>`)}
      </select><//>
      <${Field} label=${t('Verbinding')}><select class="inp" value=${f.transport} onChange=${set('transport')}>
        ${['serial', 'ble', 'tcp', 'python-can', ...(f.kind === 'j2534' || f.transport === 'j2534' ? ['j2534'] : []), ...(dev || f.kind === 'replay' || f.transport === 'virtual' ? ['virtual'] : [])].map((tr) => html`<option value=${tr}>${tr === 'serial' ? t('USB-kabel / Bluetooth-poort') : TRANSPORT_LABEL[tr]}</option>`)}
      </select><//>
      <${Field} label=${t('Adres')} cls="span2"><input class="inp mono" value=${f.address} placeholder=${ph} onInput=${set('address')} autocomplete="off" spellcheck="false" /><//>
      ${f.kind === 'doip' && html`<${Field} label=${t('Moduleadressen (mag leeg blijven)')} cls="span2" help=${t('AutoCAN zoekt zelf op de gewone plaatsen en onthoudt per auto wat het vond. Ken je een adres, vul het dan hier in.')}>
        <input class="inp mono" value=${f.modules || ''} placeholder="4010, 1000-10FF" onInput=${set('modules')} autocomplete="off" spellcheck="false" /><//>`}
      ${f.transport === 'serial' && f.kind !== 'kline' && html`<${Field} label=${t('Baudrate')} help=${t('“Automatisch” probeert 38400, 115200, 500000, 9600, 230400 en 2000000.')}>
        <select class="inp" value=${f.baud} onChange=${set('baud')}>
          ${['auto', '38400', '115200', '500000', '9600', '230400', '2000000'].map((b) => html`<option value=${b}>${b === 'auto' ? t('Automatisch') : b}</option>`)}
        </select><//>`}
      ${(f.kind === 'pythoncan' || f.kind === 'gvret' || f.kind === 'j2534' || f.transport === 'python-can') && html`<${Field} label=${t('CAN-bitrate')}>
        <select class="inp" value=${f.bitrate || bitrate} onChange=${set('bitrate')}>
          ${BITRATES.map((b) => html`<option value=${b}>${kbit(b)} kbit/s</option>`)}
        </select><//>`}
      ${(f.kind === 'pythoncan' || f.kind === 'gvret' || f.transport === 'python-can') && html`<${Field} label=${t('CAN FD')}>
        <select class="inp" value=${f.fd || ''} onChange=${set('fd')}>
          <option value="">${t('Nee, gewone CAN')}</option>${FD_RATES.map((b) => html`<option value=${b}>${t('Ja, data op {n} Mbit/s', { n: Number(b) / 1e6 })}</option>`)}
        </select><//>`}
      ${(f.kind === 'pythoncan' || f.transport === 'python-can') && html`<${Field} label=${t('python-can adapter-type')}>
        <select class="inp" value=${f.iface} onChange=${set('iface')}>
          ${['slcan', 'socketcan', 'pcan', 'kvaser', 'gs_usb', 'vector', 'ixxat', 'canalystii', 'usb2can', 'socketcand', ...(dev ? ['virtual'] : [])].map((b) => html`<option value=${b}>${b}</option>`)}
        </select><//>`}
      ${(f.kind === 'pythoncan' || f.transport === 'python-can') && f.iface === 'socketcand' && html`<${Field} label=${t('Computer met de CAN-adapter')} help=${t('Een andere computer op je eigen netwerk die zijn CAN-poort deelt.')}>
        <input class="inp mono" value=${f.host || ''} placeholder="192.168.0.20:29536" onInput=${set('host')} autocomplete="off" spellcheck="false" /><//>`}
      ${f.kind === 'j2534' && html`<${Field} label=${t('Pad naar het stuurprogramma (alleen als het niet in de lijst staat)')} cls="span2" help=${t('Een J2534-bestand (.dll of .so) is programmacode die AutoCAN laadt. Vul dit alleen in voor een bestand dat je zelf vertrouwt, en alleen jij als mens kan dit gebruiken.')}>
        <input class="inp mono" value=${f.libpath || ''} placeholder="C:\\Program Files\\...\\passthru.dll" onInput=${set('libpath')} spellcheck="false" /><//>`}
      ${f.kind === 'j2534' && html`<${Field} label=${t('Bus van de auto')}><select class="inp" value=${f.carproto || ''} onChange=${set('carproto')}>
        <option value="">CAN</option><option value="iso9141">ISO 9141-2</option><option value="iso14230">KWP2000 (K-line)</option><option value="j1850vpw">J1850 VPW</option><option value="j1850pwm">J1850 PWM</option></select><//>`}
      <${Field} label=${t('Extra opties (JSON, optioneel)')} cls="span2" help=${t('Voor gevorderden: bv. eigen BLE-kenmerken of tcp-timeout.')}>
        <input class="inp mono" value=${f.extra} placeholder='{"ble_service": "fff0"}' onInput=${set('extra')} spellcheck="false" /><//>
    </div>
    ${err && html`<${Note} level="crit">${err}<//>`}
    <div class="row"><${Btn} type="submit" kind="primary" icon="plug" busy=${busy}>${t('Verbind')}<//></div>
  </form>`;
}

function Troubleshoot() {
  const [open, setOpen] = useState(false);
  const groups = [
    [t('Altijd eerst'), ['ignition', 'plug']],
    [t('USB-kabel'), ['cu', 'otherApp', 'baud', 'cable']],
    [t('Bluetooth en BLE'), ['bleMac', 'bleNear', 'btPair']],
    [t('WiFi'), ['wifi']],
    [t('Ruwe CAN / eigen adapter'), ['bitrate', 'pins']],
    [t('Beveiligde poort (onder andere Alfa Romeo, Fiat, Jeep)'), ['sgw']],
  ];
  return html`<${Card} title=${t('Lukt verbinden niet?')} icon="bulb" actions=${html`<${Btn} sm kind="ghost" icon=${open ? 'chevDown' : 'chevRight'} onClick=${() => setOpen(!open)}>${open ? t('Verberg') : t('Toon tips')}<//>`}>
    ${!open ? html`<p class="small muted" style="margin:0">${t('Contact aan, juiste poort, Bluetooth-toegang, baudrate en de Security Gateway bij FCA-wagens.')}</p>`
      : html`<div class="grid g2">${groups.map(([t, keys]) => html`<div key=${t}><div class="sec-h" style="margin:0 0 6px">${t}</div>
          <ul class="small" style="margin:0;padding-left:18px;color:var(--text-2)">${keys.map((k) => html`<li style="margin:4px 0">${TIP[k]}</li>`)}</ul></div>`)}</div>`}
  <//>`;
}

function DoctorEntry() {
  return html`<${Card} title=${t('Lukt het niet, of gaat het traag?')} icon="checkCircle">
    <div class="row wrap"><span class="grow small muted">${t('Laat AutoCAN stap voor stap uitzoeken waar het hapert en of je adapter echt is.')}</span>
      <a class="btn sm" href="#connect?tab=test"><${Icon} name="search" />${t('Adapter testen')}</a></div>
  <//>`;
}

/** The three things to do before AutoCAN can see the car. The one place this is written out as steps: Adapter testen and the empty search result use it. */
export function ConnectSteps() {
  return html`<ol class="small muted" id="connect-steps" style="margin:0;padding-left:18px">
    <li>${t('Steek de adapter in de OBD-poort van de auto (meestal onder het dashboard aan de kant van de bestuurder).')}</li>
    <li>${t('Zet het contact aan.')}</li>
    <li>${t('Kies je adapter bij')} <a href="#connect?tab=verbinden">${t('Verbinden')}</a> ${t('en druk op Verbind.')}</li>
  </ol>`;
}

/** The first-run guide, folded: open by itself only for someone who never connected and for whom nothing was found. Gone once a car is there. */
function GuideFold({ nothingFound, expert }) {
  const s = useStore(appState);
  const connected = !!(s && s.conn && s.conn.state === 'connected');
  useEffect(() => { if (connected) savePref('startDone', true); }, [connected]);
  if (connected || (s && s.vehicle)) return null;
  const open = !expert && !loadPref('startDone', false) && nothingFound;
  return html`<div key=${open ? 'open' : 'closed'}><${Disclosure} defaultOpen=${open} summary=${expert ? t('Hoe sluit ik een adapter aan? Stappen voor kabel, Bluetooth en wifi') : t('Nieuw hier? Zo begin je')}>
    <${StartGuide} title=${expert ? t('Aan de slag') : t('Zo begin je')} />
  <//></div>`;
}

export function ConnectScreen({ go }) {
  const expert = useExpert();
  const s = useStore(appState);
  const disc = useStore(discoverStore);
  const att = useStore(connAttempt);
  const [ble, setBle] = useState(() => loadPref('discoverBle', true));
  useEffect(() => { if (!disc.result && !disc.loading && !disc.error) runDiscover(ble); }, []);
  const bitrate = s && s.settings ? s.settings.default_bus_bitrate : 500000;
  const dev = !!(s && s.dev_tools);
  const groups = disc.result ? groupDiscovered(disc.result, bitrate, dev) : [];
  const connected = s && s.conn && (s.conn.state === 'connected' || s.conn.state === 'connecting');
  // Found = what really answered on this computer. Standard addresses (wifi presets) are something to try, not something found.
  const found = groups.filter((g) => expert || g.simple)
    .map((g) => ({ ...g, items: g.items.filter((it) => !it.preset && (expert || !it.unlikely)) }))
    .filter((g) => g.items.length);
  const presets = groups.filter((g) => expert || g.simple).flatMap((g) => g.items.filter((it) => it.preset).map((it) => ({ it, g })));
  const hidden = groups.reduce((n, g) => n + g.items.filter((it) => it.unlikely).length, 0);
  const nothingFound = !!disc.result && !found.length;
  const card = (it, g) => html`<${AdapterCard} key=${it.key} it=${it} group=${g}
    busy=${att.pending && att.pending.address === it.address} disabled=${!!att.pending || connected} />`;
  return html`<div class="page p-form">
    <div class="ph"><div><h1>${t('Verbinden')}</h1><p>${expert ? t('Kies je OBD-adapter. Kabel, Bluetooth, BLE, WiFi en ruwe CAN-adapters werken allemaal.') : t('Koppel AutoCAN aan je auto met een adapter in de diagnosepoort.')}</p></div></div>
    <${ConnectionCard} go=${go} />
    <${Card} title=${t('Gevonden adapters')} icon="search" sub=${disc.at ? t('Gezocht om {toLocaleTimeString}', { toLocaleTimeString: new Date(disc.at).toLocaleTimeString(localeTag(), { hour: '2-digit', minute: '2-digit' }) }) : null}
      actions=${!nothingFound && html`<${Btn} sm icon="refresh" busy=${disc.loading} onClick=${() => runDiscover(ble)}>${disc.loading ? (disc.ble && expert ? t('Zoeken (BLE 5 s)…') : t('Zoeken…')) : t('Zoek opnieuw')}<//>`}>
      <div class="col" style="gap:14px">
        ${disc.error && html`<${ErrorNote} title=${t('Zoeken lukte niet')} error=${disc.error} onRetry=${() => runDiscover(ble)} />`}
        ${disc.loading && !disc.result && html`<div class="col" style="gap:8px"><div class="prog ind"><i></i></div><span class="small muted">${t('Poorten, Bluetooth en CAN-adapters doorzoeken…')}</span></div>`}
        ${nothingFound && html`<${Empty} icon="search" title=${t('Nog geen adapter gevonden')} action=${html`<${Btn} kind="primary" icon="refresh" busy=${disc.loading} onClick=${() => runDiscover(ble)}>${t('Zoek opnieuw')}<//>`}>
          ${t('Steek de adapter in de diagnosepoort en zet het contact aan. Bij Bluetooth: koppel de adapter eerst op je computer. Bij wifi: verbind je computer met het wifi-netwerk van de adapter.')}<//>`}
        ${found.length > 0 && html`<div class="ad-groups">${found.map((g) => html`<div class="ad-group" key=${g.id}>
          <h3><${Icon} name=${g.icon} size=${16} />${expert ? g.title : g.simple}</h3>
          <div class="ad-cards">${g.items.map((it) => card(it, g))}</div>
        </div>`)}</div>`}
        ${presets.length > 0 && html`<div class="ad-group ad-presets">
          <h3 class="small muted">${t('Of probeer een standaardadres')}</h3>
          <p class="tiny faint" style="margin:0 0 6px">${t('Dit zijn adressen die veel wifi-adapters gebruiken. Ze zijn niet gevonden, je kunt ze alleen proberen.')}</p>
          <div class="ad-cards">${presets.map(({ it, g }) => card(it, g))}</div>
        </div>`}
        ${!expert && hidden > 0 && html`<p class="tiny faint" style="margin:0">${hidden === 1 ? t('Eén andere poort') : t('{hidden} andere poorten', { hidden })} ${t('op deze computer (bv. een koptelefoon')}) ${hidden === 1 ? 'is' : 'zijn'} ${t('weggelaten: dat')} ${hidden === 1 ? 'is' : 'zijn'} ${t('geen adapters')}.</p>`}
        <${Toggle} checked=${ble} onChange=${(v) => { setBle(v); savePref('discoverBle', v); }} title=${expert ? t('Ook Bluetooth LE zoeken') : t('Ook draadloze adapters zoeken')} sub=${t('Duurt ongeveer 5 seconden extra.')} />
        ${connected && found.length > 0 && html`<span class="small faint">${t('Verbreek eerst de huidige verbinding om een andere adapter te kiezen.')}</span>`}
      </div>
    <//>
    <${GuideFold} nothingFound=${nothingFound} expert=${expert} />
    <${DoctorEntry} />
    ${expert ? html`<${SgwCard} />` : s && s.sgw && (s.sgw.state === 'waarschijnlijk' || s.sgw.state === 'aanwezig') && html`<${Note} level="info" icon="shield" title=${t('Beveiligde poort (Security Gateway)')}>${t('Je auto heeft waarschijnlijk een beveiligde poort. Uitlezen werkt meestal, wissen of instellen soms niet.')}<//>`}
    ${expert && html`<${Card} title=${t('Handmatig verbinden')} icon="terminal" sub=${t('Als je adapter niet in de lijst staat')}>
      <${ManualForm} busy=${!!att.pending} />
    <//>`}
    ${expert && html`<${Troubleshoot} />`}
  </div>`;
}
