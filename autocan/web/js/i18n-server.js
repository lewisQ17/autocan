// English for text that the server sends (docs/I18N.md, "Server data"). The server and its data files speak Dutch; every JSON answer and
// every WebSocket message passes through trData() once, so no screen has to think about it. Pure module (runs in node for the unit test).
//
// Only DISPLAY fields are touched: everything ending in _nl, plus the names in DISPLAY. Codes that drive logic (state, status, severity,
// category, kind, id, key ...) are never translated. A text is looked up
//   1. as a whole, 2. through a catalog entry with {placeholders} ("{n} modules gevonden" matches "10 modules gevonden"),
//   3. sentence by sentence. Unknown text stays Dutch.
import { getLang, catalogEntries, catalogText, catalogVersion, ownText, form } from './i18n.js';

const DISPLAY = new Set(['label', 'name', 'title', 'text', 'summary', 'description', 'desc', 'notes', 'note', 'hint', 'help', 'why', 'what', 'reason', 'reden',
  'detail', 'details', 'lines', 'tips', 'group', 'unit', 'u', 'tool', 'tools', 'advice', 'effect', 'effects', 'does', 'not_promised', 'legal', 'steps', 'after_steps',
  'first_checks', 'causes', 'checks', 'category_label', 'severity_label', 'confidence_label', 'status_label', 'state_label', 'kind_label', 'level_name', 'subtitle', 'message',
  'warning', 'warnings', 'error', 'step', 'stop_reason', 'needs', 'missing', 'prerequisites', 'hardware_needed', 'how_known', 'rationale', 'honesty', 'refusal', 'explain',
  'explanation', 'evidence', 'disclaimer', 'oil_advice', 'design_note', 'usage', 'readiness_text', 'naam', 'uitleg', 'log', 'reported_for', 'question', 'answer',
  'bluetooth', 'ble', 'tcp', 'serial', 'python_can', 'mqtt', 'http', 'influx', 'value_text', 'display', 'bron', 'then', 'confidence', 'recovery', 'problems']);
const isDisplay = (k) => typeof k === 'string' && (DISPLAY.has(k) || k.endsWith('_nl'));

let index = null;       // {byPrefix: Map(4 letters -> [tpl]), loose: [tpl]}
let builtFor = -1;      // catalog version the index was built for
let cache = new Map();

const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const PH = /\{(\w+)\}/g;

function build(cat) {
  const byPrefix = new Map(); const loose = [];
  const add = (nl, en) => {
    const letters = nl.replace(PH, '').replace(/[^\p{L}]/gu, '').length;
    if (letters < 6) return;                                    // "{a} van {b}" would match anything
    const names = []; let re = '^'; let last = 0;
    for (const m of nl.matchAll(PH)) { re += `${esc(nl.slice(last, m.index))}(.+?)`; names.push(m[1]); last = m.index + m[0].length; }
    re += `${esc(nl.slice(last))}$`;
    const tpl = { re: new RegExp(re, 'su'), names, en, letters };
    const p = nl.indexOf('{');
    if (p >= 4) { const k = nl.slice(0, 4); if (!byPrefix.has(k)) byPrefix.set(k, []); byPrefix.get(k).push(tpl); } else if (letters >= 8) loose.push(tpl);
  };
  for (const [nl, en] of Object.entries(cat)) {
    if (!nl.includes('{')) continue;
    if (typeof en === 'string' && en) add(nl, en);
    else if (Array.isArray(en) ? en[0] && en[1] : en && typeof en === 'object') add(nl, en);
  }
  const best = (a, b) => b.letters - a.letters;                 // most literal text first
  byPrefix.forEach((l) => l.sort(best)); loose.sort(best);
  return { byPrefix, loose };
}

function viaTemplate(s, depth) {
  for (const tpl of [...(index.byPrefix.get(s.slice(0, 4)) || []), ...index.loose]) {
    const m = tpl.re.exec(s);
    if (!m) continue;
    const val = {}; let same = true;
    tpl.names.forEach((n, i) => { if (n in val && val[n] !== m[i + 1]) same = false; val[n] = m[i + 1]; });
    if (!same) continue;
    const en = typeof tpl.en === 'string' ? tpl.en : form(tpl.en, Array.isArray(tpl.en) ? 'en' : getLang(), /^\d+$/.test(val.n) ? Number(val.n) : val.n);
    if (!en) continue;
    return en.replace(PH, (x, n) => (n in val ? (depth < 2 ? look(val[n], depth + 1) : val[n]) : x));
  }
  return null;
}

function look(s, depth = 0) {
  const exact = catalogText(s);
  if (exact) return exact;
  if (s.length < 6 || !/\p{L}{2}/u.test(s)) return s;
  const tp = viaTemplate(s, depth);
  if (tp != null) return tp;
  const parts = s.split(/(?<=[.!?])(\s+)(?=[\p{Lu}\d"'(])/u);
  if (parts.length > 1) return parts.map((x) => (/^\s*$/.test(x) ? x : (catalogText(x) || viaTemplate(x, depth) || x))).join('');
  return s;
}

/** One server text in the language of the viewer. */
export function trText(s) {
  if (getLang() === 'nl' || typeof s !== 'string' || !s) return s;
  if (catalogVersion() !== builtFor) { builtFor = catalogVersion(); index = build(catalogEntries()); cache = new Map(); }
  let r = cache.get(s);
  if (r === undefined) {
    r = s.length > 4000 ? s : look(s);
    if (cache.size > 8000) cache = new Map();
    cache.set(s, r);
  }
  return r;
}

function walk(v, key) {
  if (typeof v === 'string') return isDisplay(key) ? trText(v) : v;
  if (Array.isArray(v)) { for (let i = 0; i < v.length; i++) { const x = v[i]; if (x && (typeof x === 'object' || typeof x === 'string')) v[i] = walk(x, key); } return v; }
  if (v && typeof v === 'object') {
    for (const k of Object.keys(v)) {
      const x = v[k];
      if (typeof x === 'string' && k.endsWith('_nl')) {         // a hand-made English sibling wins (fault code titles: title_nl + title_en)
        const stem = k.slice(0, -3); const mine = v[`${stem}_${getLang()}`]; const en = v[`${stem}_en`];
        v[k] = (typeof mine === 'string' && mine) || ownText(x) || (typeof en === 'string' && en) || trText(x);
      } else if (x && (typeof x === 'object' || typeof x === 'string')) v[k] = walk(x, k);
    }
  }
  return v;
}

/** Translate the display fields of a freshly parsed answer, in place. Dutch viewers: returned untouched at no cost. */
export function trData(data) {
  return getLang() !== 'nl' && data && typeof data === 'object' ? walk(data, '') : data;
}
