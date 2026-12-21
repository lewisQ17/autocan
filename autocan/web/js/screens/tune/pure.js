// Tunen: pure helpers and Dutch name tables. Only imports i18n.js (no DOM), so a node test can load this file as it is (tests/web/test_web_tune.py).
// The tables keep Dutch source text; it is translated where it is looked up (t(table[key])), never at module load.
import { t } from '../../i18n.js';
import { localeTag } from '../../i18n-data.js';
// Nothing here knows anything about a real ECU: names and explanations are generic words for generic kinds of tables.

// ---------------------------------------------------------------- names
export const CATEGORY_NL = {
  brandstof: 'Brandstof', ontsteking: 'Ontsteking', lucht_turbo: 'Lucht en turbo', koppel: 'Koppel', begrenzers: 'Begrenzers',
  pedaal: 'Gaspedaal', versnellingsbak: 'Versnellingsbak', koeling: 'Koeling', diagnose: 'Diagnose', overig: 'Overig',
  verboden_emissie: 'Uitlaat en emissie (geblokkeerd)', verboden_kilometer: 'Kilometerstand (geblokkeerd)',
  verboden_immobilizer: 'Startblokkering en sleutel (geblokkeerd)', verboden_vin: 'Chassisnummer (geblokkeerd)',
};
export const categoryName = (c) => (CATEGORY_NL[c] ? t(CATEGORY_NL[c]) : c ? String(c) : t('Overig'));
export const isForbiddenCategory = (c) => typeof c === 'string' && c.startsWith('verboden_');

export const ROLE_NL = {
  torque_limit: 'Koppelgrens', torque_request: 'Gaspedaal naar koppel', boost_target: 'Boostdoel', boost_limit: 'Boostgrens',
  ignition_base: 'Basisontsteking', ignition_knock: 'Klopgrens', lambda_wot: 'Mengsel bij vol gas', rev_limit: 'Toerenbegrenzer',
  speed_limit: 'Snelheidsbegrenzer', throttle_response: 'Gasreactie', other: 'Overig',
};
export const roleName = (r) => (r ? (ROLE_NL[r] ? t(ROLE_NL[r]) : String(r)) : t('Geen rol bekend'));
/** The generic explanation of a role (translated), '' when there is none. */
export const roleInfo = (r) => (ROLE_INFO[r] ? t(ROLE_INFO[r]) : '');
// What a role means, in generic words. Not a statement about what a given table does in a given ECU.
export const ROLE_INFO = {
  torque_limit: 'Een plafond voor het koppel dat de motor mag leveren.',
  torque_request: 'Vertaalt hoe ver je het gaspedaal intrapt naar gevraagd koppel.',
  boost_target: 'De druk die de turbo moet opbouwen.',
  boost_limit: 'Een plafond voor de turbodruk.',
  ignition_base: 'Wanneer de bougie vonkt, uitgedrukt in graden voor het hoogste punt van de zuiger.',
  ignition_knock: 'Hoeveel de ontsteking terug mag bij kloppen. Alleen minder ingrijpen is veiliger, niet meer.',
  lambda_wot: 'Hoe rijk het mengsel is als je vol gas geeft.',
  rev_limit: 'Het toerental waarop de motor afknijpt.',
  speed_limit: 'De snelheid waarop de motor of auto afknijpt.',
  throttle_response: 'Hoe snel de gasklep op het pedaal reageert.',
  other: 'Een tabel zonder bekende rol. Je kan hem bekijken en met een definitie uitleggen, maar een profiel raakt hem niet aan.',
};
export const PROFILE_FALLBACK = {
  zuinig: { title: 'Zuinig', lead: 'Gericht op minder verbruik.' },
  koppel: { title: 'Meer koppel', lead: 'Gericht op meer koppel en vermogen.' },
  levensduur: { title: 'Lange levensduur', lead: 'Gericht op minder belasting van motor en versnellingsbak.' },
  standaard: { title: 'Standaard', lead: 'Een neutrale uitgangspositie.' },
};
export const PROFILE_ORDER = ['zuinig', 'koppel', 'levensduur', 'standaard'];

// Keys are the datalog column names of the backend (autocan/tune/datalog.py COLUMNS) plus the demo's own names.
export const SIGNAL_NL = {
  boost: ['Turbodruk', 'kPa'], iat: ['Inlaattemperatuur', '°C'], advance: ['Ontstekingsvoorsprong', '°'], retard: ['Ontsteking teruggenomen (indirect)', '°'],
  klop: ['Klopindicatie (indirect)', ''], oil: ['Olietemperatuur', '°C'], pedal: ['Gaspedaal', '%'], lambda_meas: ['Lambda (gemeten)', ''],
  lambda_cmd: ['Lambda (gevraagd)', ''], torque: ['Werkelijk koppel', '%'], baro: ['Luchtdruk', 'kPa'], ambient: ['Buitentemperatuur', '°C'],
  maf: ['Luchtmassa', 'g/s'], power_kw: ['Vermogen (schatting)', 'kW'], fuel_lh: ['Verbruik (schatting)', 'l/u'], volt: ['Accu', 'V'],
  rpm: ['Toerental', 'tpm'], speed: ['Snelheid', 'km/u'], load: ['Motorbelasting', '%'], boost_kpa: ['Turbodruk', 'kPa'], map: ['Inlaatdruk', 'kPa'],
  intake_temp: ['Inlaattemperatuur', '°C'], lambda: ['Lambda', ''], stft: ['Brandstofcorrectie kort', '%'], ltft: ['Brandstofcorrectie lang', '%'],
  ignition: ['Ontstekingsvoorsprong', '°'], klop_indicatie: ['Klopindicatie (indirect)', '°'], coolant: ['Koelvloeistof', '°C'], oil_temp: ['Olietemperatuur', '°C'],
  throttle: ['Gasklep', '%'], gear: ['Versnelling', ''],
};
/** Signals shown first in the log chart (backend names and the demo's), in this order. */
export const DEFAULT_CHART_KEYS = ['rpm', 'boost', 'boost_kpa', 'lambda', 'advance', 'ignition', 'retard', 'klop', 'klop_indicatie'];
/** Number of measurements of a log: the backend calls it rows, the demo samples. */
export const sampleCount = (l) => (l && (l.samples != null ? l.samples : l.rows != null ? l.rows : 0)) || 0;
export const signalName = (k) => (SIGNAL_NL[k] ? t(SIGNAL_NL[k][0]) : String(k));
export const signalUnit = (k) => (SIGNAL_NL[k] && SIGNAL_NL[k][1] ? t(SIGNAL_NL[k][1]) : '');

export const SUPPORT_NL = { true: 'Ja', false: 'Nee', null: 'Onbekend', undefined: 'Onbekend' };
export const supportText = (v) => (v === true ? t('Ja') : v === false ? t('Nee') : t('Onbekend'));
export const CONF_NL = { hoog: 'Vrij zeker', middel: 'Meerdere aanwijzingen', laag: 'Eén bron, onzeker', onbekend: 'Onbekend' };
export const confName = (c) => (CONF_NL[c] ? t(CONF_NL[c]) : t('Onbekend'));

export const VERDICT = {
  goed: { lvl: 'ok', icon: 'checkCircle', text: 'Ziet er goed uit' },
  let_op: { lvl: 'warn', icon: 'alert', text: 'Let op' },
  stop: { lvl: 'crit', icon: 'octagon', text: 'Stop: niet verder rijden zo' },
  onbekend: { lvl: 'off', icon: 'minusCircle', text: 'Nog geen oordeel' },
};
export const verdictOf = (v) => { const x = VERDICT[v] || VERDICT.onbekend; return { ...x, text: t(x.text) }; };
export const FINDING_LVL = { goed: 'ok', let_op: 'warn', stop: 'crit' };
export const SEVERITY_LVL = { blok: 'crit', let_op: 'warn' };
export const severityText = (s) => (s === 'blok' ? t('Geblokkeerd') : t('Let op'));

// Flash phases in the order the backend runs them (docs/V4.md FlashJob).
export const PHASES = [
  ['sessie', 'Sessie openen'], ['beveiliging', 'Beveiliging'], ['wissen', 'Wissen'], ['download', 'Gegevens klaarzetten'],
  ['overdracht', 'Overdracht'], ['controle', 'Controle'], ['reset', 'Herstart'],
];
export const phaseName = (id) => { const p = PHASES.find((x) => x[0] === id); return p ? t(p[1]) : String(id || ''); };

// ---------------------------------------------------------------- numbers
const trimDecimals = (v) => {
  const s = Math.abs(v).toFixed(3).replace(/0+$/, '').replace(/\.$/, '');
  const i = s.indexOf('.');
  return i < 0 ? 0 : s.length - i - 1;
};
/** How many decimals a grid needs so that no value loses what it has (max 3). */
export function decimalsFor(values) {
  let d = 0;
  for (const row of values || []) for (const v of row) if (typeof v === 'number' && Number.isFinite(v)) d = Math.max(d, trimDecimals(v));
  return Math.min(d, 3);
}
export function fmt(v, d = 0) {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return v.toLocaleString(localeTag(), { minimumFractionDigits: d, maximumFractionDigits: d, useGrouping: false });
}
/** "+5,6 %" or "−2 %"; null when there is no stock value or it is zero (a percentage of zero says nothing). */
export function deltaPct(now, stock) {
  if (typeof now !== 'number' || typeof stock !== 'number' || !Number.isFinite(now) || !Number.isFinite(stock) || stock === 0) return null;
  return ((now - stock) / Math.abs(stock)) * 100;
}
export function pctText(p, d = 1) {
  if (p == null) return '—';
  const s = Math.abs(p).toLocaleString(localeTag(), { minimumFractionDigits: 0, maximumFractionDigits: d });
  return `${p > 0.0005 ? '+' : p < -0.0005 ? '−' : ''}${s} %`;
}
export const nearlyEqual = (a, b) => Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a), Math.abs(b));

// ---------------------------------------------------------------- heatmap
/** 0..1 position of v between lo and hi (0.5 when the range is flat). */
export function heatT(v, lo, hi) {
  if (typeof v !== 'number' || !Number.isFinite(v)) return 0;
  if (!(hi > lo)) return 0.5;
  return Math.max(0, Math.min(1, (v - lo) / (hi - lo)));
}
/** One colour ramp (the accent colour, more of it = higher value): never red/green, those colours are kept for meaning. */
export function heatMix(t) { return Math.round(6 + t * 46); }
export function minMax(values) {
  let lo = Infinity, hi = -Infinity;
  for (const row of values || []) for (const v of row) if (typeof v === 'number' && Number.isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; }
  return lo === Infinity ? [0, 0] : [lo, hi];
}

// ---------------------------------------------------------------- selection and edits
export const cellKey = (r, c) => `${r},${c}`;
export function rectOf(a, b) {
  if (!a) return null;
  const e = b || a;
  return { r0: Math.min(a.r, e.r), r1: Math.max(a.r, e.r), c0: Math.min(a.c, e.c), c1: Math.max(a.c, e.c) };
}
export const inRect = (rect, r, c) => !!rect && r >= rect.r0 && r <= rect.r1 && c >= rect.c0 && c <= rect.c1;
export function cellsOf(rect) {
  const out = [];
  if (!rect) return out;
  for (let r = rect.r0; r <= rect.r1; r++) for (let c = rect.c0; c <= rect.c1; c++) out.push([r, c]);
  return out;
}
/** What a cell shows: the typed value when there is one, otherwise the value in the image. */
export const shownValue = (values, edits, r, c) => (edits && edits.has(cellKey(r, c)) ? edits.get(cellKey(r, c)) : values[r][c]);

/** Round to the precision the grid shows (so 12.30000001 from a percentage becomes 12.3). */
export function roundTo(v, d) { const f = 10 ** Math.max(0, Math.min(6, d)); return Math.round(v * f) / f; }

/** New pending edits after "set the selection to value" (value) or "change the selection by pct %" (pct). Cells that end equal to the image are removed. */
export function setSelection(edits, values, rect, { value, pct }, decimals = 3) {
  const next = new Map(edits);
  for (const [r, c] of cellsOf(rect)) {
    const base = shownValue(values, edits, r, c);
    let v = value != null ? value : base * (1 + pct / 100);
    v = roundTo(v, Math.max(decimals, 3));
    if (!Number.isFinite(v)) continue;
    if (nearlyEqual(v, values[r][c])) next.delete(cellKey(r, c)); else next.set(cellKey(r, c), v);
  }
  return next;
}
export function parseNumber(text) {
  const s = String(text == null ? '' : text).trim().replace(/\s/g, '').replace(',', '.');
  if (!s || !/^[-+]?(\d+(\.\d*)?|\.\d+)$/.test(s)) return null;
  const v = Number(s);
  return Number.isFinite(v) ? v : null;
}
/** The request body list for POST /api/tune/check and /apply. */
export function editsBody(table, edits, reason = '') {
  const out = [];
  for (const [k, value] of edits) {
    const [row, col] = k.split(',').map(Number);
    out.push({ table, row, col, value, reason });
  }
  out.sort((a, b) => a.row - b.row || a.col - b.col);
  return out;
}
/** Map "r,c" -> worst severity ("blok" beats "let_op") of the issues of one table. */
export function issueCells(issues, table) {
  const m = new Map();
  for (const is of issues || []) {
    if (is.table !== table) continue;
    for (const cell of is.cells || []) {
      const k = cellKey(cell[0], cell[1]);
      if (m.get(k) !== 'blok') m.set(k, is.severity);
    }
  }
  return m;
}
export const hasBlock = (issues) => (issues || []).some((i) => i.severity === 'blok');

/** Group proposal edits by table, keeping the order of first appearance. */
export function groupByTable(edits) {
  const order = [];
  const map = new Map();
  for (const e of edits || []) {
    if (!map.has(e.table)) { map.set(e.table, []); order.push(e.table); }
    map.get(e.table).push(e);
  }
  return order.map((t) => ({ table: t, edits: map.get(t) }));
}

// ---------------------------------------------------------------- checklist (Schrijven)
/** ok === true is the only thing that counts: unknown (null) fails closed, like the backend. */
export function checklistState(checks) {
  const list = checks || [];
  const bad = list.filter((c) => c.ok !== true);
  return { total: list.length, ok: list.length - bad.length, bad, allOk: list.length > 0 && bad.length === 0 };
}
/** Reasons the start button stays off, in the order a person fixes them. Empty = may start. */
export function startBlockers({ checks, image, serialTyped, serial, charger, running }) {
  const out = [];
  if (running) out.push(t('Er loopt al een schrijfactie.'));
  if (!image) out.push(t('Kies eerst een beeld om te schrijven.'));
  if (!checks || !checks.length) out.push(t('De controles zijn nog niet binnen.'));
  else { const s = checklistState(checks); if (!s.allOk) out.push(t('{bad} van de {total} controles zijn nog niet in orde.', { bad: s.bad.length, total: s.total })); }
  if (!charger) out.push(t('Bevestig dat de acculader aangesloten is.'));
  if (!serial) out.push(t('Het serienummer van de ECU is niet bekend, dus kan het niet bevestigd worden.'));
  else if (String(serialTyped || '').trim() !== String(serial)) out.push(t('Typ het serienummer van de ECU precies zo over.'));
  return out;
}
export const ZIP_NAME = (id, label) => `autocan-tune-${String(label || id || 'beeld').replace(/[^A-Za-z0-9._-]+/g, '-').slice(0, 40)}-${String(id || '').slice(0, 8)}.zip`;
export const shortId = (id) => String(id || '').slice(0, 8);

// ---------------------------------------------------------------- v4.1 AI-lus (docs/V4.md): live view, werkboek, proposals of an outside agent
export const LIVE_CAP = 600;                     // rows kept in the browser per live view
export const LIVE_HZ = [1, 2, 5, 10];            // how often the page asks for new rows (the car's rate is set in the logger config)
export const emptyLive = () => ({ id: null, active: false, hz: null, cursor: 0, lost: 0, columns: [], units: {}, t: [], cols: {}, events: [] });

/** Add the answer of GET /logs/live to the buffer (a new log id starts a new buffer). `null` stays null: unknown is never turned into 0. */
export function mergeLive(buf, r, cap = LIVE_CAP) {
  if (!r || typeof r !== 'object') return buf;
  let b = buf;
  if (r.id && b.id && r.id !== b.id) b = emptyLive();
  const columns = Array.isArray(r.columns) && r.columns.length ? r.columns : b.columns;
  const next = { id: r.id || b.id, active: !!r.active, hz: r.hz ?? b.hz, cursor: r.cursor ?? b.cursor, lost: (b.lost || 0) + (r.lost || 0),
    columns, units: { ...b.units, ...(r.units || {}) }, t: b.t.slice(), cols: {}, events: b.events.slice() };
  for (const c of columns) next.cols[c] = (b.cols[c] || []).slice();
  for (const row of r.rows || []) {
    next.t.push(row[0]);
    columns.forEach((c, i) => next.cols[c].push(row[i + 1] === undefined ? null : row[i + 1]));
  }
  if (next.t.length > cap) {
    const cut = next.t.length - cap;
    next.t = next.t.slice(cut);
    for (const c of columns) next.cols[c] = next.cols[c].slice(cut);
  }
  const seen = new Set(next.events.map((e) => e.seq));
  for (const e of r.events || []) if (!seen.has(e.seq)) next.events.push(e);
  next.events = next.events.slice(-40);
  return next;
}
export const EVENT_NL = { wot_start: 'Volgas begint', wot_end: 'Volgas eindigt', klop_indicatie: 'Klopindicatie (indirect)' };
export const eventText = (e) => (e && (e.text || (EVENT_NL[e.kind] && t(EVENT_NL[e.kind])))) || t('Gebeurtenis');

export const STEP_KIND_NL = { note: 'Notitie', log: 'Log', health: 'Gezondheid', proposal: 'Voorstel', applied: 'Toegepast door jou', verdict: 'Oordeel' };
export const VERDICT_NL = { goed: 'Goed', let_op: 'Let op', stop: 'Stop', onbekend: 'Onbekend' };
export const VERDICT_LVL = { goed: 'ok', let_op: 'warn', stop: 'crit', onbekend: 'off' };
export const stepKindName = (k) => (STEP_KIND_NL[k] ? t(STEP_KIND_NL[k]) : String(k || ''));
export const verdictName = (v) => t(VERDICT_NL[v] || 'Onbekend');

/** The edits of an editset grouped per table: [{table, edits[]}] in order of first appearance. */
export function groupEdits(edits) {
  const out = [];
  for (const e of edits || []) {
    let g = out.find((x) => x.table === e.table);
    if (!g) { g = { table: e.table, edits: [] }; out.push(g); }
    g.edits.push(e);
  }
  return out;
}
/** "12 → 13" with unknown old value as "?". */
export const changeText = (e, fmt = (v) => String(v)) => `${e.old == null ? '?' : fmt(e.old)} → ${fmt(e.value)}`;
/** A proposal can be applied by the human unless the backend lists a blocking issue. */
export const proposalBlocked = (p) => !!p && (p.issues || []).some((i) => i.severity === 'blok');

/** Header names of a CSV text (first line; comma, semicolon or tab). Only to let the person see what was in the file. */
export function csvHeaders(text) {
  const line = String(text || '').split(/\r?\n/).find((l) => l.trim()) || '';
  const sep = [';', '\t', ','].map((s) => [s, line.split(s).length]).sort((a, b) => b[1] - a[1])[0][0];
  return line.split(sep).map((h) => h.trim().replace(/^"|"$/g, '')).filter(Boolean);
}
/** A mapping the person edited: {header: column or ""} only for the headers that changed from the backend's report. */
export function mappingOverride(report, edited) {
  const out = {};
  for (const r of report || []) {
    if (!(r.header in edited)) continue;
    const was = r.column || '';
    if (edited[r.header] !== was) out[r.header] = edited[r.header];
  }
  return out;
}

/** The text a person pastes into Claude (or another agent program) to start. Plain Dutch, no claim that anything was tested. */
export function starterPrompt({ goal = '', car = '' } = {}) {
  const g = String(goal).trim();
  return [
    t('Je helpt me met het tunen van mijn auto via AutoCAN. AutoCAN is aan jou gekoppeld als MCP-programma.'),
    car ? t('De auto: {car}.', { car }) : '',
    '',
    t('Begin zo:'),
    t('1. Lees de handleiding van AutoCAN, sectie "Tunen met een agent", en volg de lus daar.'),
    t('2. Maak een werkboek met als doel: {goal}.', { goal: g || t('(vul hier in wat ik wil bereiken)') }),
    t('3. Herken de motorcomputer, lees de kaarten en maak eerst een basislog van de auto zoals hij nu is.'),
    t('4. Stel pas daarna kleine wijzigingen voor, met een reden per cel. Ik bekijk ze in AutoCAN en pas ze zelf toe.'),
    t('5. Meet opnieuw, vergelijk met de basislog en schrijf je oordeel in het werkboek.'),
    '',
    t('Regels: je past niets toe, je schrijft niets naar de motorcomputer en je raakt uitlaat, emissie, kilometerstand en sleutels nooit aan.'),
    t('Verzin geen waarden, adressen of formules. Als je iets niet weet, zeg "onbekend". Niets hiervan is bewezen op een echte auto.'),
  ].filter((l, i, a) => l !== '' || (a[i - 1] !== '' && i > 0)).join('\n');
}
