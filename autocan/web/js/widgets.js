// Shared v3 building blocks: Eenvoudig/Expert mode, export button, and the dashboard tile kinds (gauge, number, bar, graph).
// Anything on any screen can use these; nothing here talks to the car.
import { html, useState, useEffect, useRef, useMemo } from './lib.js';
import { Icon } from './icons.js';
import { createStore, useStore, loadPref, savePref } from './store.js';
import { UI_HEADER, toast, errText, ApiError, appState, vehicle, pidsStore, refreshPids, get } from './api.js';
import { Btn, AsyncBtn, Seg, Toggle } from './ui.js';
import { ArcGauge, MiniBar } from './charts.js';
import { num, autoNum, DASH, CHART_COLORS, batteryInfo } from './format.js';
import { openHelp } from './help.js';
import { t } from './i18n.js';
import { tx, decSep } from './i18n-data.js';

// ---------------------------------------------------------------- Eenvoudig / Expert (docs/V3.md UI principles)
export const uiMode = createStore(loadPref('mode', 'eenvoudig') === 'expert' ? 'expert' : 'eenvoudig', 'mode');
export function setMode(m) { const v = m === 'expert' ? 'expert' : 'eenvoudig'; uiMode.set(v); savePref('mode', v); }
export const useExpert = () => useStore(uiMode, (m) => m === 'expert');
export const isExpert = () => uiMode.get() === 'expert';

/** Eenvoudig/Expert switch. Expert shows CAN, UDS, modules and raw values. */
export function ModeToggle() {
  const m = useStore(uiMode);
  return html`<${Seg} label=${t('Weergave')} value=${m} onChange=${setMode}
    options=${[{ value: 'eenvoudig', label: t('Eenvoudig') }, { value: 'expert', label: t('Expert') }]} />`;
}

// ---------------------------------------------------------------- export
function uiToken() {
  try { return document.querySelector('meta[name="autocan-ui-token"]')?.content || '1'; } catch { return '1'; }
}

/** Save a Blob as a file; a phone browser that cannot save still gets a readable message. */
export function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename; a.rel = 'noopener';
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 15000);
}

function csvCell(v) {
  if (v == null) return '';
  let s = typeof v === 'number' ? v.toLocaleString('nl-BE', { useGrouping: false, maximumFractionDigits: 6 }) : String(v);
  // A leading = + - @ starts a formula in Excel: quote those so an exported value is never executed.
  if (/^[=+\-@]/.test(s) && typeof v !== 'number') s = `'${s}`;
  return /[;"\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/** rows = [{kolom: waarde}]; semicolon + comma decimals so Excel in nl-BE opens it correctly. */
export function rowsToCsv(rows) {
  const cols = [];
  for (const r of rows) for (const k of Object.keys(r)) if (!cols.includes(k)) cols.push(k);
  const lines = [cols.map(csvCell).join(';')];
  for (const r of rows) lines.push(cols.map((c) => csvCell(r[c])).join(';'));
  return '\uFEFF' + lines.join('\r\n') + '\r\n';
}

/** Ask the server for a zip (`what`: list from GET /api/export/catalog). The timeout keeps the button from spinning forever. */
export async function serverExport(what, format, filename = 'autocan-export.zip') {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 120000);
  try {
    let res;
    try {
      res = await fetch('/api/export', {
        method: 'POST', cache: 'no-store', signal: ctl.signal,
        headers: { [UI_HEADER]: uiToken(), 'Content-Type': 'application/json' },
        body: JSON.stringify({ what, format }),
      });
    } catch (e) {
      throw new ApiError(e.name === 'AbortError' ? t('Exporteren duurde te lang.') : t('De AutoCAN-server antwoordt niet.'), e.name === 'AbortError' ? 'timeout' : 'network');
    }
    const type = res.headers.get('Content-Type') || '';
    if (!res.ok) {
      let msg = t('Exporteren lukte niet (fout {status}).', { status: res.status });
      try { const j = JSON.parse(await res.text()); if (typeof j.error === 'string' && j.error.length < 300) msg = j.error; } catch { /* keep generic text */ }
      throw new ApiError(msg, 'internal', res.status);
    }
    if (type.includes('json')) {
      const j = await res.json();
      // The server answers {file, download: '/api/export/file/<name>.zip', ...}: fetch that file (it is sent as an attachment).
      const href = j && (j.download || j.url);
      if (typeof href === 'string' && href.startsWith('/')) {
        const a = document.createElement('a');
        a.href = href; a.download = j.file || filename; a.style.display = 'none';
        document.body.appendChild(a); a.click(); a.remove();
        return j;
      }
      saveBlob(new Blob([JSON.stringify(j, null, 2)], { type: 'application/json' }), filename.replace(/\.zip$/, '.json'));
      return j;
    }
    const disposition = res.headers.get('Content-Disposition') || '';
    const named = /filename="?([^";]+)"?/.exec(disposition);
    saveBlob(await res.blob(), named ? named[1] : filename);
    return null;
  } finally { clearTimeout(timer); }
}

/**
 * Export button for any screen. Pass `rows` (array or function returning [{kolom: waarde}]) for a CSV of what is on the screen,
 * or `what` (+ optional `format`) to get a zip from the server's export center.
 */
export function ExportButton({ rows, what, format, filename = 'autocan', label = t('Exporteren'), sm = true, kind = 'ghost', title }) {
  const run = async () => {
    try {
      if (what) {
        await serverExport(what, format, `${filename}.zip`);
        toast('ok', t('Export klaar. Kijk bij je downloads.'));
        return;
      }
      const data = typeof rows === 'function' ? rows() : rows;
      if (!data || !data.length) { toast('warn', t('Er is nog niets om te exporteren.')); return; }
      saveBlob(new Blob([rowsToCsv(data)], { type: 'text/csv;charset=utf-8' }), `${filename}.csv`);
      toast('ok', t('Bestand gedownload. Kijk bij je downloads.'));
    } catch (e) { toast('error', errText(e)); }
  };
  return html`<${AsyncBtn} sm=${sm} kind=${kind} icon="download" title=${title || label} onClick=${run}>${label}<//>`;
}

// ---------------------------------------------------------------- understanding: "ziet er normaal uit / afwijkend / onbekend"
// Mirror of autocan/kb/ranges.py (the documented richtwaarden and the situation they apply to). tests/kb + tests/web_v31c run the
// same cases through both. A verdict exists only when a documented range applies to a KNOWN situation; otherwise it is "onbekend".
export const VERDICT_TEXT = tx({ normaal: 'Ziet er normaal uit', afwijkend: 'Afwijkend', onbekend: 'Onbekend' });
const VERDICT_LOOK = { normaal: ['ok', 'checkCircle'], afwijkend: ['warn', 'alert'], kritiek: ['crit', 'alert'], onbekend: ['off', 'minusCircle'] };
export const SITUATION = { engine_running_rpm: 400, engine_off_rpm: 50, idle_max_rpm: 1300, idle_max_kmh: 1, driving_min_kmh: 5, warm_coolant_c: 75, warm_runtime_s: 900 };
export const SITUATION_PIDS = { rpm: 0x0c, speed: 0x0d, coolant: 0x05, run_time: 0x1f };
const STATE_NL = tx({ draait: 'de motor draait', opgewarmd: 'de motor is warm', stationair: 'de motor draait stationair', rijdt: 'de auto rijdt', motor_uit: 'de motor staat uit (contact aan)' });
const CONTEXT_PHRASE = tx({
  'draait,opgewarmd': 'een warme motor', 'stationair,opgewarmd': 'een warme motor in stationair',
  draait: 'een draaiende motor', motor_uit: 'een motor die uit staat (contact aan)',
});
const finite = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null);

/** Which situations hold, from {rpm, speed, coolant, run_time} (null = unknown). Unknown inputs never create a state. */
export function contextStates(vals, k = SITUATION) {
  const out = new Set();
  const rpm = finite(vals && vals.rpm), speed = finite(vals && vals.speed), coolant = finite(vals && vals.coolant), run = finite(vals && vals.run_time);
  if (rpm == null) return out;
  if (rpm <= k.engine_off_rpm) { out.add('motor_uit'); return out; }
  if (rpm < k.engine_running_rpm) return out;
  out.add('draait');
  if ((coolant != null && coolant >= k.warm_coolant_c) || (run != null && run >= k.warm_runtime_s)) out.add('opgewarmd');
  if (speed != null) {
    if (speed <= k.idle_max_kmh && rpm <= k.idle_max_rpm) out.add('stationair');
    if (speed >= k.driving_min_kmh) out.add('rijdt');
  }
  return out;
}
const fmtNum = (v) => (Number.isInteger(v) ? String(v) : v.toFixed(1).replace(/0+$/, '').replace(/\.$/, '').replace('.', decSep()));
export function rangeText(rule, unit) {
  const { lo, hi } = rule;
  const u = unit ? ` ${unit}` : '';
  if (lo != null && hi != null) return t('{lo} tot {hi}{unit}', { lo: fmtNum(lo), hi: fmtNum(hi), unit: u });
  if (hi != null) return t('hoogstens {hi}{unit}', { hi: fmtNum(hi), unit: u });
  return t('minstens {lo}{unit}', { lo: fmtNum(lo), unit: u });
}
const contextNl = (when) => CONTEXT_PHRASE[when.join(',')] || (when.length ? when.map((w) => STATE_NL[w]).join(` ${t('en')} `) : t('elke situatie'));

/**
 * Verdict for one value against one range entry (kb/ranges.py shape) in a known situation.
 * entry null = no documented range. fuel: 'benzine' | 'diesel' | 'hybride' | 'elektrisch' | null. Returns {verdict, label_nl, why_nl, range_nl, context_nl, direction, source_nl}.
 */
// kb/ranges.py PETROL_ONLY_WHY: why a range for a plain petrol engine says nothing for another kind of car
export const PETROL_ONLY_WHY = tx({
  diesel: 'Deze richtwaarde geldt voor een benzinemotor. Bij een diesel ziet dit er anders uit, dus we oordelen niet.',
  hybride: 'Deze richtwaarde geldt voor een gewone benzinemotor. Bij een hybride staat de motor regelmatig stil of loopt hij anders, dus we oordelen niet.',
  elektrisch: 'Een elektrische auto heeft geen verbrandingsmotor, dus deze richtwaarde geldt niet.',
  '': 'Deze richtwaarde geldt voor een benzinemotor en we weten niet zeker of dit een benzine of diesel is, dus we oordelen niet.',
});
export function assessValue(entry, value, vals, fuel = null, k = SITUATION) {
  const out = { verdict: 'onbekend', label_nl: VERDICT_TEXT.onbekend, why_nl: '', range_nl: null, context_nl: null, direction: null, source_nl: null };
  if (!entry) { out.why_nl = t('Hiervoor hebben we geen richtwaarde, dus we zeggen er niets over.'); return out; }
  out.source_nl = entry.source_nl || null;
  const v = finite(value);
  if (v == null) { out.why_nl = t('Er is nog geen waarde.'); return out; }
  const rules = entry.rules || [];
  if (!rules.length) { out.why_nl = entry.why_none_nl || t('Hiervoor hebben we geen vaste richtwaarde.'); return out; }
  if (entry.petrol_only && fuel !== 'benzine') {
    out.why_nl = PETROL_ONLY_WHY[fuel] || PETROL_ONLY_WHY[''];
    return out;
  }
  const states = contextStates(vals || {}, k);
  const rule = rules.find((r) => r.when.every((w) => states.has(w)));
  if (!rule) {
    const first = rules[0];
    out.context_nl = contextNl(first.when);
    out.range_nl = rangeText(first, entry.unit);
    out.why_nl = t('De richtwaarde ({range}) geldt voor {context}. {zin}', { range: out.range_nl, context: out.context_nl, zin: states.size ? t('Dat is nu niet het geval.') : t('We weten nu niet of dat zo is.') });
    return out;
  }
  out.context_nl = contextNl(rule.when);
  out.range_nl = rangeText(rule, entry.unit);
  if (rule.lo != null && v < rule.lo) { out.verdict = 'afwijkend'; out.direction = 'laag'; }
  else if (rule.hi != null && v > rule.hi) { out.verdict = 'afwijkend'; out.direction = 'hoog'; }
  else out.verdict = rule.inside || 'normaal';
  out.label_nl = VERDICT_TEXT[out.verdict];
  if (out.verdict === 'afwijkend') {
    const side = out.direction === 'laag' ? rule.low_nl : rule.high_nl;
    out.why_nl = t('Richtwaarde {range} voor {context}. Dit is {richting}. {zijde} Een richtwaarde is geen grens van de fabrikant: licht afwijken hoeft niets te betekenen.', { range: out.range_nl, context: out.context_nl, richting: out.direction === 'laag' ? t('lager') : t('hoger'), zijde: side || '' }).replace(/ {2}/g, ' ');
  } else if (out.verdict === 'normaal') out.why_nl = t('Binnen de richtwaarde ({range}) voor {context}. {note}', { range: out.range_nl, context: out.context_nl, note: rule.note_nl || '' }).trim();
  else out.why_nl = t('{note} Daarom zeggen we nog niet of dit normaal is.', { note: rule.note_nl || '' }).trim();
  return out;
}

/** Brandstof of the connected car: 'benzine' | 'diesel' | null (unknown). From the vehicle profile; never guessed. */
export function fuelFromProfile(p) {
  if (!p || typeof p !== 'object') return null;
  if (p.fuel === 'diesel' || p.fuel === 'benzine') return p.fuel;
  const t = String(p.engine || '');
  if (/diesel|multijet|jtd|tdi|cdti|dci|hdi/i.test(t)) return 'diesel';
  if (/benzine|petrol|gasoline/i.test(t)) return 'benzine';
  return null;
}

const understandStore = createStore({ loaded: false, data: null }, 'understand');
let understandAsked = false;
/** One fetch of GET /api/kb/understanding (ranges + "wat dit niet betekent"). Missing route = null; PID/DTC fields then carry the same data. */
export function loadUnderstanding() {
  if (understandAsked) return;
  understandAsked = true;
  get('/api/kb/understanding', { timeout: 8000 }).then((d) => understandStore.set({ loaded: true, data: d && Array.isArray(d.ranges) ? d : null }),
    (e) => { console.debug('geen /api/kb/understanding', e && e.message); understandStore.set({ loaded: true, data: null }); });
}
const fuelStore = createStore({ car: null, fuel: null }, 'fuel');
function loadFuel(car) {
  if (fuelStore.get().car === car) return;
  fuelStore.set({ car, fuel: null });
  get('/api/vehicle/profile', { timeout: 8000 }).then((p) => { if (fuelStore.get().car === car) fuelStore.set({ car, fuel: fuelFromProfile(p) }); },
    (e) => console.debug('geen voertuigprofiel', e && e.message));
}

/** Builds the lookup functions from the server data (or, when the route is missing, from the `ranges` field on each PID). */
export function makeAssessor(data, pids, fuel) {
  const byPid = new Map(), byKey = new Map();
  if (data && Array.isArray(data.ranges)) for (const r of data.ranges) { if (r.pid != null) byPid.set(r.pid, r); byKey.set(r.key, r); }
  else for (const m of pids || []) if (m && m.ranges) { byPid.set(m.pid, m.ranges); byKey.set(m.ranges.key, m.ranges); }
  const aliases = (data && data.aliases) || { 'afgeleid.accu': 'ecu_voltage', module_voltage: 'ecu_voltage' };
  const k = (data && data.constants) || SITUATION;
  const entry = (key, pid) => (pid != null && byPid.get(pid)) || byKey.get(aliases[key] || key) || null;
  return {
    fuel, entry, constants: k,
    assess: (key, pid, value, vals) => assessValue(entry(key, pid), value, vals, fuel, k),
    notMeaning: (code, d) => (d && d.not_meaning) || (data && data.not_meaning && data.not_meaning[code]) || null,
  };
}

/** Hook: {assess(key, pid, value, vals), fuel, notMeaning(code, dtc)}. Loads what it needs once. */
export function useAssessor() {
  const u = useStore(understandStore);
  const p = useStore(pidsStore);
  const f = useStore(fuelStore);
  const connected = useStore(appState, (s) => !!(s && s.conn && s.conn.state === 'connected'));
  useEffect(() => { loadUnderstanding(); if (!pidsStore.get().pids) refreshPids(); }, []);
  const vin = useStore(vehicle, (v) => (v && v.vin) || null);
  const powertrain = useStore(appState, (s) => (s && s.car && (s.car.powertrain || (s.car.likely_ev ? 'ev' : null))) || null);    // what the car itself says it is (PID 51)
  useEffect(() => { if (connected) loadFuel(vin || 'car'); }, [connected, vin]);
  const fuel = powertrain === 'ev' ? 'elektrisch' : powertrain === 'hybrid' ? 'hybride' : f.fuel;
  return useMemo(() => makeAssessor(u.data, p.pids, fuel), [u.data, p.pids, fuel]);
}

/** The situation inputs for assess(): getPid(pid) returns the fresh number of that PID or null. */
export function situationFrom(getPid) {
  const out = {};
  for (const [name, pid] of Object.entries(SITUATION_PIDS)) { const v = getPid(pid); out[name] = finite(v); }
  return out;
}
/**
 * The 12 V battery has ONE judgement and ONE set of words in the whole app (format.js batteryInfo: Goed / Let op / Te laag of te hoog),
 * also on Mijn scherm and in the list of all values, instead of the general "ziet er normaal uit" of the range table.
 * `source` 'scan' = the voltage of the last scan (see battery.js), said in the explanation. Unknown stays "Geen oordeel".
 */
export function batteryVerdict(v, source = 'live') {
  const info = batteryInfo(v);
  const verdict = info.level === 'ok' ? 'normaal' : info.level === 'warn' ? 'afwijkend' : info.level === 'crit' ? 'kritiek' : 'onbekend';
  const why = info.level === 'off' ? t('Er is geen spanning van de accu bekend, dus we oordelen niet.')
    : t('Dit is hetzelfde oordeel over de accu als op elk ander scherm. Het is een richtwaarde, geen grens van de fabrikant.') + (source === 'scan' ? ` ${t('De spanning komt van de laatste scan.')}` : '');
  return { verdict, label_nl: info.text, why_nl: why, range_nl: null, context_nl: null, direction: null, source_nl: null };
}
/** True for the tile or list key that is the 12 V battery (same aliases as battery.js). */
export const isBatteryKey = (key) => key === 'afgeleid.accu' || key === 'ecu_voltage' || key === 'module_voltage';

/** What to show for a value that is not fresh: no verdict on old data. */
export const STALE_VERDICT = tx({ verdict: 'onbekend', label_nl: 'Onbekend', why_nl: 'Er is geen recente waarde, dus we oordelen niet.', range_nl: null, context_nl: null, direction: null, source_nl: null }, ['verdict', 'direction']);

/** Hook: (code, dtc) => {not_nl:[str], often_nl, source_nl} | null. The DTC's own `not_meaning` wins; the understanding route fills in the rest. */
export function useNotMeaning() {
  const u = useStore(understandStore);
  useEffect(() => { loadUnderstanding(); }, []);
  return (code, d) => (d && d.not_meaning) || (u.data && u.data.not_meaning && u.data.not_meaning[code]) || null;
}

/** One plain line "Ziet er normaal uit / Afwijkend / Onbekend"; a tap opens why, the range and the source (plain: text only, for use inside a button). */
// "Onbekend" next to a number that is plainly known ("862 tpm - Onbekend") reads as if the value is unknown. It is the VERDICT that is missing.
export const verdictLabel = (a) => (a.verdict !== 'onbekend' ? t(a.label_nl) : (/geen richtwaarde|no reference/i.test(a.why_nl || '') || a.why_nl === t('Hiervoor hebben we geen richtwaarde, dus we zeggen er niets over.')) ? t('Geen richtwaarde') : t('Geen oordeel'));
export function VerdictLine({ a, name, plain = false }) {
  if (!a) return null;
  a = { ...a, label_nl: verdictLabel(a) };
  const [cls, icon] = VERDICT_LOOK[a.verdict] || VERDICT_LOOK.onbekend;
  if (plain) return html`<span class=${`st tiny verdict ${cls}`} style="font-size:12px"><${Icon} name=${icon} size=${13} />${a.label_nl}</span>`;
  const x = [t(a.why_nl), a.range_nl ? t('Richtwaarde: {range}{context}.', { range: a.range_nl, context: a.context_nl ? ` (${a.context_nl})` : '' }) : '', a.source_nl ? t('Bron: {bron}', { bron: a.source_nl }) : ''].filter(Boolean).join(' ');
  return html`<button type="button" class=${`st tiny verdict ${cls}`} aria-label=${t('{naam}{label}. Tik voor uitleg.', { naam: name ? `${name}: ` : '', label: a.label_nl })}
    style="background:none;border:0;padding:0;cursor:pointer;font:inherit;font-size:12px;text-align:left"
    onClick=${(e) => { e.stopPropagation(); e.preventDefault(); openHelp({ t: `${name ? `${name}: ` : ''}${a.label_nl}`, x }); }}>
    <${Icon} name=${icon} size=${13} />${a.label_nl}
  </button>`;
}

/** Several values in one graph. Each line is scaled to its own min-max (units differ); the legend names every line with its range. */
export function MultiGraph({ series, span = 60, now, height = 56, labelled = true }) {
  const W = 100, H = 40;
  const clean = (series || []).map((s) => ({ ...s, pts: (s.pts || []).filter((p) => typeof p[1] === 'number' && Number.isFinite(p[1])) }));
  // The window is `span` seconds, but while less data exists than that the lines use the full width instead of hugging the right edge.
  const end = now || Math.max(0, ...clean.map((s) => (s.pts.length ? s.pts[s.pts.length - 1][0] : 0)));
  const first = Math.min(Infinity, ...clean.map((s) => (s.pts.length ? s.pts[0][0] : Infinity)));
  const start = Number.isFinite(first) ? Math.min(end - 5, Math.max(end - span, first)) : end - span;
  const width = end - start;
  const lines = clean.map((s, i) => {
    const colour = s.colour || CHART_COLORS[i % CHART_COLORS.length];
    const win = s.pts.filter((p) => p[0] >= start);
    let lo = Infinity, hi = -Infinity;
    for (const [, v] of win) { if (v < lo) lo = v; if (v > hi) hi = v; }
    const flat = win.length && hi - lo < 1e-9;
    const L = flat ? lo - 1 : lo, Hh = flat ? hi + 1 : hi;
    const d = win.length >= 2 ? win.map(([t, v], j) => `${j ? 'L' : 'M'}${(((t - start) / width) * W).toFixed(2)} ${(2 + (1 - (v - L) / (Hh - L)) * (H - 4)).toFixed(2)}`).join('') : '';
    return { ...s, colour, d, lo: win.length ? lo : null, hi: win.length ? hi : null, last: s.value != null ? s.value : win.length ? win[win.length - 1][1] : null };
  });
  const any = lines.some((l) => l.d);
  return html`<div class="mgraph" style="width:100%;min-width:0">
    ${any ? html`<svg viewBox="0 0 100 40" preserveAspectRatio="none" role="img" style=${`width:100%;height:${height}px;display:block`}
        aria-label=${t('Grafiek met {n} waarden: {namen}', { n: lines.length, namen: lines.map((l) => l.label).join(', ') })}>
      ${lines.map((l) => l.d && html`<path key=${l.key} d=${l.d} fill="none" stroke=${l.colour} stroke-width="1.6" vector-effect="non-scaling-stroke"
        stroke-linejoin="round" stroke-linecap="round" stroke-dasharray=${l.dashed ? '4 3' : undefined} />`)}
    </svg>` : html`<div class="dg-empty faint tiny" style=${`height:${height}px`}>${t('Nog te weinig gegevens')}</div>`}
    ${labelled && html`<div class="legend-row" style="margin-top:4px">${lines.map((l) => html`<span key=${l.key} title=${l.label}>
      <i style=${`background:${l.colour}${l.dashed ? ';opacity:.7' : ''}`}></i><span class="ellipsis" style="max-width:11em">${l.label}</span>
      ${l.last != null && html`<b class="num" style="color:var(--text);font-weight:500">${autoNum(l.last)}${l.unit ? ` ${l.unit}` : ''}</b>`}
      ${l.lo != null && html`<span class="faint num">${t('({lo} tot {hi})', { lo: autoNum(l.lo), hi: autoNum(l.hi) })}</span>`}</span>`)}</div>`}
  </div>`;
}

// ---------------------------------------------------------------- tile rendering
export const TILE_KINDS = tx([
  { value: 'getal', label: 'Getal', icon: 'list' },
  { value: 'meter', label: 'Meter', icon: 'gauge' },
  { value: 'balk', label: 'Balk', icon: 'more' },
  { value: 'grafiek', label: 'Grafiek', icon: 'activity' },
  { value: 'multi', label: 'Meerdere', icon: 'layers' },
], ['value']);
export const MULTI_MAX = 4;

/** Compact line graph of [[t, v]] over `span` seconds; no uPlot so many tiles stay cheap on a phone. */
export function GraphLine({ pts, span = 60, now }) {
  const usable = (pts || []).filter((p) => typeof p[1] === 'number');
  if (usable.length < 2) return html`<div class="dg-empty faint tiny">${t('Nog te weinig gegevens')}</div>`;
  const end = now || usable[usable.length - 1][0];
  const start = end - span;
  let lo = Infinity, hi = -Infinity;
  for (const [, v] of usable) { if (v < lo) lo = v; if (v > hi) hi = v; }
  if (hi - lo < 1e-9) { hi += 1; lo -= 1; }
  const W = 100, H = 40;
  const d = usable.filter((p) => p[0] >= start).map(([t, v], i) => {
    const x = ((t - start) / span) * W, y = 2 + (1 - (v - lo) / (hi - lo)) * (H - 4);
    return `${i ? 'L' : 'M'}${x.toFixed(2)} ${y.toFixed(2)}`;
  }).join('');
  return html`<svg class="dg-line" viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true">
    <path d=${d} fill="none" stroke="var(--accent)" stroke-width="1.6" vector-effect="non-scaling-stroke" stroke-linejoin="round" stroke-linecap="round" />
  </svg>
  <div class="dg-range tiny faint num"><span>${autoNum(lo)}</span><span>${autoNum(hi)}</span></div>`;
}

/** How often a value really arrives, in plain words ("2× per seconde", "1× per 4 s"); null when it has not been measured. */
export function hzPlain(hz) {
  if (typeof hz !== 'number' || !Number.isFinite(hz) || hz <= 0) return null;
  if (hz >= 0.95) return t('{n}× per seconde', { n: num(hz, hz >= 10 ? 0 : 1) });
  const every = 1 / hz;
  return t('1× per {n} s', { n: num(every, every >= 10 ? 0 : 1) });
}

/**
 * One value on a dashboard. `value` null means unknown: always a dash, never a fake number.
 * min/max: meter range from the car/catalogue; when absent the observed range is used (and said so).
 */
export function Tile({ kind, label, value, unit, min, max, pts, now, hz, expert, keyName, source, stale, help, onRemove, actions, series, verdict, note }) {
  const has = typeof value === 'number' && Number.isFinite(value);
  const shown = has ? (Math.abs(value) >= 100 ? autoNum(Math.round(value)) : autoNum(value)) : (typeof value === 'string' || typeof value === 'boolean' ? String(value === true ? t('ja') : value === false ? t('nee') : value) : DASH);
  const rangeKnown = typeof min === 'number' && typeof max === 'number' && max > min;
  let lo = rangeKnown ? min : null, hi = rangeKnown ? max : null;
  if (!rangeKnown && pts) {
    const vals = pts.map((p) => p[1]).filter((v) => typeof v === 'number');
    if (vals.length) { lo = Math.min(...vals); hi = Math.max(...vals); if (hi - lo < 1e-9) { lo -= 1; hi += 1; } }
  }
  return html`<div class=${`dtile k-${kind}`} role="group" aria-label=${label} style=${kind === 'multi' ? 'grid-column:span 2' : undefined}>
    <div class="dt-head">
      <span class="dt-name ellipsis" title=${label}>${label}</span>
      ${help}
      ${onRemove && html`<button class="dt-x" title=${t('Verwijderen')} aria-label=${t('{label} verwijderen', { label })} onClick=${onRemove}><${Icon} name="x" size=${15} /></button>`}
    </div>
    ${actions && html`<div class="dt-edit">${actions}</div>`}
    ${kind === 'meter' ? html`<div class="dt-arc"><${ArcGauge} value=${has ? value : undefined} min=${lo == null ? 0 : lo} max=${hi == null ? 1 : hi} unit=${unit} text=${has ? shown : DASH} /></div>`
      : kind === 'balk' ? html`<div class="dt-bar"><span class="dt-num">${shown}${unit && html`<small>${unit}</small>`}</span><${MiniBar} value=${has ? value : undefined} min=${lo == null ? 0 : lo} max=${hi == null ? 1 : hi} /></div>`
      : kind === 'grafiek' ? html`<div class="dt-graph"><span class="dt-num sm">${shown}${unit && html`<small>${unit}</small>`}</span><${GraphLine} pts=${pts} now=${now} /></div>`
      : kind === 'multi' ? html`<div class="dt-graph"><${MultiGraph} series=${series} now=${now} height=${50} /></div>`
      : html`<div class="dt-big"><span class="dt-num xl">${shown}${unit && html`<small>${unit}</small>`}</span></div>`}
    <div class="dt-foot tiny">
      ${kind === 'multi' ? html`<span class="faint"> </span>` : stale ? html`<span class="faint">${t('geen recente waarde')}</span>` : !has && value == null ? html`<span class="faint">${t('onbekend')}</span>`
        : verdict ? html`<${VerdictLine} a=${verdict} name=${label} />${note && html`<span class="faint">${note}</span>`}` : html`<span class="faint"> </span>`}
      ${!rangeKnown && kind !== 'getal' && kind !== 'grafiek' && lo != null && expert && html`<span class="faint">${t('schaal = gemeten bereik')}</span>`}
      ${expert && html`<span class="faint mono" data-hz=${hz == null ? '' : hz.toFixed(2)}>${keyName}${source ? ` · ${source}` : ''} · ${hz == null ? `${DASH}/s` : `${num(hz, 1)}/s`}</span>`}
    </div>
  </div>`;
}

/** Runs fn every `ms` while mounted; returns a counter usable as a render tick. */
export function useTicker(ms, fn) {
  const [n, setN] = useState(0);
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    const t = setInterval(() => { try { if (ref.current) ref.current(); } catch (e) { console.warn('ticker', e); } setN((x) => (x + 1) % 1e6); }, ms);
    return () => clearInterval(t);
  }, [ms]);
  return n;
}

export { Btn, Toggle };
