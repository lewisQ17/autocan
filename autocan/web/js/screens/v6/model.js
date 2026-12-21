// Pure logic of the v6 pro screens (docs/V6.md §7). Only imports the pure i18n.js, no DOM: tested in node (tests/v6_screens).
import { t, tc } from '../../i18n.js';

/** Label from a Dutch map (CATEGORY_NL ...) translated at call time; `fb` is returned as is when the key is unknown. */
export const tm = (map, key, fb) => (map && map[key] != null ? t(map[key]) : fb);

// ---------------------------------------------------------------- DTC status byte (ISO 14229, 8 bits)
export const STATUS_BITS = [
  { name_nl: 'Test nu mislukt', explain_nl: 'Bij de laatste controle zag de module het probleem.' },
  { name_nl: 'Mislukt in deze rit', explain_nl: 'Het probleem is minstens één keer gezien sinds de motor deze keer startte.' },
  { name_nl: 'In afwachting', explain_nl: 'Eén keer gezien; de module wacht op een tweede keer voor ze het zeker weet.' },
  { name_nl: 'Bevestigd', explain_nl: 'De module is zeker: het probleem is vaak genoeg gezien en blijft bewaard.' },
  { name_nl: 'Test niet af sinds wissen', explain_nl: 'Sinds de codes gewist zijn, heeft de module deze controle nog niet helemaal gedaan.' },
  { name_nl: 'Mislukt sinds wissen', explain_nl: 'Sinds de codes gewist zijn, is het probleem al eens gezien.' },
  { name_nl: 'Test niet af in deze rit', explain_nl: 'Deze rit is de controle nog niet helemaal gedaan.' },
  { name_nl: 'Waarschuwingslampje gevraagd', explain_nl: 'De module vraagt om een lampje op het dashboard.' },
];

/** The 8 status bits of a DTC status byte. A missing byte gives 8 times 'onbekend', never 8 zeros. */
export function statusBits(byte) {
  const known = Number.isInteger(byte) && byte >= 0 && byte <= 255;
  return STATUS_BITS.map((b, bit) => {
    const on = known ? ((byte >> bit) & 1) === 1 : null;
    return { bit, name_nl: t(b.name_nl), explain_nl: t(b.explain_nl), on, state_nl: on === null ? t('onbekend') : on ? t('ja') : t('nee') };
  });
}

export const MODULE_STATUS_NL = { ok: 'In orde', warn: 'Heeft foutcodes', err: 'Fout of geen antwoord', lock: 'Beveiligd (gateway)', unknown: 'Nog niet nagekeken' };

export const hex2 = (n) => (Number.isInteger(n) ? `0x${n.toString(16).toUpperCase().padStart(2, '0')}` : '');
export const hexId = (n) => (Number.isInteger(n) ? n.toString(16).toUpperCase().padStart(n > 0x7FF ? 8 : 3, '0') : '');

// ---------------------------------------------------------------- topology layout
export const LAYOUT = { nodeW: 136, nodeH: 46, colW: 152, rowGap: 12, pad: 24, gwW: 120 };

const sortKey = (m) => [Number.isInteger(m.tx_id) ? m.tx_id : Number.MAX_SAFE_INTEGER, String(m.key)];
const cmp = (a, b) => { const x = sortKey(a), y = sortKey(b); return x[0] - y[0] || (x[1] < y[1] ? -1 : x[1] > y[1] ? 1 : 0); };

/**
 * Network drawing: every bus is a horizontal line, the gateway a tall box in the middle column that all lines run through, the modules
 * of a bus sit in a row above and a row below its line, in the free columns left and right of the gateway. Deterministic: the order of
 * the input does not matter (sorted by tx id, then key). Returns {width, height, buses:[{index,name,y,x1,x2}], gateway:{key|null,x,y,w,h},
 * nodes:[{key,bus,x,y,w,h}]}.
 */
export function topologyLayout(modules, buses) {
  const L = LAYOUT;
  const mods = (Array.isArray(modules) ? modules : []).filter((m) => m && m.key != null);
  const gw = mods.find((m) => m.role === 'sgw') || null;
  const rest = mods.filter((m) => m !== gw).map((m) => ({ ...m, bus: Number.isInteger(m.bus) ? m.bus : null })).sort(cmp);
  let bl = (Array.isArray(buses) ? buses : []).filter((b) => b && Number.isInteger(b.index)).map((b) => ({ index: b.index, name: b.name || t('Bus {n}', { n: b.index }) }));
  if (!bl.length) {
    const idx = [...new Set(rest.map((m) => m.bus).filter((b) => b !== null))].sort((a, b) => a - b);
    bl = (idx.length ? idx : [0]).map((i) => ({ index: i, name: t('Bus {n}', { n: i }) }));
  }
  bl.sort((a, b) => a.index - b.index);
  const known = new Set(bl.map((b) => b.index));
  for (const m of rest) if (m.bus === null || !known.has(m.bus)) m.bus = bl[0].index;
  const perBus = bl.map((b) => rest.filter((m) => m.bus === b.index));
  const rowMax = Math.max(1, ...perBus.map((l) => Math.ceil(l.length / 2)));
  const cols = Math.max(2, rowMax + (rowMax % 2));   // even: same number of slots left and right of the gateway
  const centre = cols / 2;
  const slotsX = [];
  for (let c = 0; c <= cols; c++) if (c !== centre) slotsX.push(L.pad + c * L.colW + (L.colW - L.nodeW) / 2);
  const width = L.pad * 2 + (cols + 1) * L.colW;
  const busH = 2 * (L.nodeH + L.rowGap) + 2 * L.rowGap;
  const outBuses = [], nodes = [];
  bl.forEach((b, i) => {
    const y = L.pad + i * busH + L.nodeH + 2 * L.rowGap;
    outBuses.push({ index: b.index, name: b.name, y, x1: L.pad / 2, x2: width - L.pad / 2 });
    const list = perBus[i];
    const top = Math.ceil(list.length / 2);
    list.forEach((m, j) => {
      const above = j < top;
      const slot = above ? j : j - top;
      nodes.push({ key: m.key, bus: b.index, x: slotsX[slot], y: above ? y - L.rowGap - L.nodeH : y + L.rowGap, w: L.nodeW, h: L.nodeH });
    });
  });
  const height = L.pad * 2 + bl.length * busH;
  const gx = L.pad + centre * L.colW + (L.colW - L.gwW) / 2;
  const gy = L.pad + L.rowGap;
  const gateway = { key: gw ? gw.key : null, x: gx, y: gy, w: L.gwW, h: height - 2 * L.pad - 2 * L.rowGap };
  return { width, height, buses: outBuses, gateway, nodes };
}

// ---------------------------------------------------------------- parameters, DIDs
/** Problems with the wizard parameters (Dutch sentences, [] = fine). Hex values are compared in capitals. */
export function paramProblems(recipe, values) {
  const out = [];
  for (const p of (recipe && recipe.params) || []) {
    let v = values ? values[p.name] : undefined;
    v = v == null ? '' : String(v).trim();
    if (p.type === 'hex') v = v.toUpperCase().replace(/\s+/g, '');
    const label = p.label_nl || p.name;
    if (!v) { out.push(t('{label}: vul dit in.', { label })); continue; }
    if (p.pattern) {
      let re = null;
      try { re = new RegExp(p.pattern); } catch { re = null; }
      if (re && !re.test(v)) out.push(t('{label}: dit heeft niet de juiste vorm.', { label }));
    }
  }
  return out;
}
export function normalParams(recipe, values) {
  const o = {};
  for (const p of (recipe && recipe.params) || []) {
    let v = values ? values[p.name] : '';
    v = v == null ? '' : String(v).trim();
    if (p.type === 'hex') v = v.toUpperCase().replace(/\s+/g, '');
    o[p.name] = v;
  }
  return o;
}

/** "F190, 0xf18c 22" -> {dids:[0xF190, 0xF18C, 0x22], bad:[]}. 1-4 hex digits per DID. */
export function parseDidList(text) {
  const dids = [], bad = [];
  for (const tok of String(text || '').split(/[\s,;]+/).filter(Boolean)) {
    const hx = tok.replace(/^0x/i, '');
    if (/^[0-9a-f]{1,4}$/i.test(hx)) { const n = parseInt(hx, 16); if (!dids.includes(n)) dids.push(n); } else bad.push(tok);
  }
  return { dids, bad };
}
export const didLabel = (n) => `0x${Number(n).toString(16).toUpperCase().padStart(4, '0')}`;

/** A number for the graph from a DID answer {hex, text}: the text when it is a number, else up to 4 raw bytes unsigned. Otherwise null. */
export function didNumber(v) {
  if (!v) return null;
  if (typeof v.text === 'string') {
    const txt = v.text.trim().replace(',', '.');
    if (/^-?\d+(\.\d+)?$/.test(txt)) return Number(txt);
  }
  if (typeof v.hex === 'string') {
    const h = v.hex.replace(/\s+/g, '');
    if (/^[0-9a-f]{2,8}$/i.test(h) && h.length % 2 === 0) return parseInt(h, 16);
  }
  return null;
}

// ---------------------------------------------------------------- recipes
export const CATEGORY_NL = {
  olie: 'Olie en onderhoud', remmen: 'Remmen', stuur: 'Stuur', motor: 'Motor', uitlaat: 'Uitlaat en roetfilter', banden: 'Banden',
  adas: 'Rijhulp (camera en radar)', bak: 'Versnellingsbak', accu: 'Accu', verlichting: 'Verlichting', comfort: 'Comfort', module: 'Module',
};
export const KIND_NL = { service: 'Servicefunctie', actuator: 'Actuatortest' };
export const RISK_NL = { laag: 'Laag', middel: 'Middel', hoog: 'Hoog' };

/** Status label of a recipe: {kind, mark (StatusMark kind), text_nl}. */
export function recipeBadge(r) {
  if (!r) return { kind: 'unknown', mark: 'unknown', text_nl: t('Onbekend') };
  if (r.source === 'eigen' || r.confidence === 'eigen') return { kind: 'eigen', mark: r.tested_by_owner ? 'ok' : 'warn', text_nl: r.tested_by_owner ? t('Eigen recept') : t('Eigen recept, nog niet getest') };
  if (r.status === 'leren_nodig') return { kind: 'leren_nodig', mark: 'unknown', text_nl: t('Leren nodig') };
  if (r.confidence === 'onbevestigd') return { kind: 'onbevestigd', mark: 'warn', text_nl: t('Onbevestigd') };
  if (r.status === 'klaar') return { kind: 'klaar', mark: 'ok', text_nl: tc('recept', 'Klaar') };
  return { kind: 'unknown', mark: 'unknown', text_nl: t('Onbekend') };
}

/** Group recipes by category in the order of CATEGORY_NL: [{id, label, items}]. */
export function groupRecipes(items) {
  const order = Object.keys(CATEGORY_NL);
  const map = new Map();
  for (const r of items || []) { const c = order.includes(r.category) ? r.category : 'module'; if (!map.has(c)) map.set(c, []); map.get(c).push(r); }
  return order.filter((c) => map.has(c)).map((c) => ({ id: c, label: t(CATEGORY_NL[c]), items: map.get(c).slice().sort((a, b) => String(a.name_nl).localeCompare(String(b.name_nl), 'nl')) }));
}

/** Key of the module in the topology this recipe is for (same role, else a name match), or null. */
export function moduleForRecipe(recipe, modules) {
  const m = recipe && recipe.module;
  if (!m) return null;
  const list = Array.isArray(modules) ? modules : [];
  const byRole = list.find((x) => m.role && x.role === m.role);
  if (byRole) return byRole.key;
  const names = (m.names || []).map((n) => String(n).toLowerCase());
  const byName = list.find((x) => names.some((n) => n && (String(x.name || '').toLowerCase().includes(n) || String(x.short || '').toLowerCase() === n)));
  return byName ? byName.key : null;
}

/** May the Wissen button be used? {enabled, why_nl}. The server decides in the end; this only avoids a useless click. */
export function clearState(mod, list) {
  if (mod && mod.status === 'lock') return { enabled: false, why_nl: t('Deze module zit achter de gateway of is zelf de gateway: wissen kan niet zonder bypass-kabel of eigen aftakking.') };
  if (!list || !Array.isArray(list.dtcs)) return { enabled: false, why_nl: t('Lees eerst de foutcodes van deze module.') };
  if (!list.dtcs.length) return { enabled: false, why_nl: t('Er staan geen foutcodes in deze module.') };
  return { enabled: true, why_nl: '' };
}

/** Should the Foutcodes tab open the confirm step by itself? Only for the wissen=1 handoff, once, and only when clearing is allowed. */
export function autoAskClear(param, cs, done) {
  return param === '1' && !!(cs && cs.enabled) && !done;
}

// ---------------------------------------------------------------- identification
/** Rows of the Identificatie table: the server sends `identification` [{did,name,value}]; `ident` is the summary object. */
export function identRows(mod) {
  if (!mod) return [];
  if (Array.isArray(mod.identification)) return mod.identification;
  return Array.isArray(mod.ident) ? mod.ident : [];
}

/** The ident summary object {part,hw,sw,supplier} as property rows; [] when it is not that object. */
export function identSummary(ident) {
  if (!ident || typeof ident !== 'object' || Array.isArray(ident)) return [];
  const v = (x) => (x == null || x === '' ? t('geen antwoord') : String(x));
  return [[t('Onderdeelnummer'), v(ident.part), { mono: true }], [t('Hardware'), v(ident.hw), { mono: true }],
    [t('Software'), v(ident.sw), { mono: true }], [t('Leverancier'), v(ident.supplier)]];
}

// ---------------------------------------------------------------- wizard
export const STAGES = [
  { id: 'uitleg', label: 'Uitleg' }, { id: 'parameters', label: 'Gegevens' }, { id: 'controle', label: 'Controle' },
  { id: 'loopt', label: 'Uitvoeren' }, { id: 'klaar', label: 'Resultaat' },
];
export const ONBEVESTIGD_SENTENCE = 'De nummers van dit recept zijn niet bewezen voor jouw auto';   // Dutch source; translate with t(ONBEVESTIGD_SENTENCE)
export const onbevestigdSentence = () => t('De nummers van dit recept zijn niet bewezen voor jouw auto');
const RUN_ACTIVE = new Set(['wacht_op_mens', 'loopt']);
const RUN_FINAL = new Set(['gelukt', 'niet_gelukt', 'niet_te_controleren', 'gestopt', 'fout']);

/**
 * Where the wizard is and whether Start may be pressed.
 * confirm = {step: 'uitleg'|'parameters'|'controle' (the page the person chose), approve, onbevestigd_ok, params, now (s)}.
 * preflight._at = when the answer arrived (s); its run_token expires after expires_in seconds.
 */
export function wizardStage(recipe, preflight, run, confirm) {
  const c = confirm || {};
  if (run && (RUN_ACTIVE.has(run.state))) return { stage: 'loopt', startEnabled: false, reasons_nl: [] };
  if (run && RUN_FINAL.has(run.state)) return { stage: 'klaar', startEnabled: false, reasons_nl: [] };
  if (!recipe) return { stage: 'uitleg', startEnabled: false, reasons_nl: [t('Het recept is nog niet geladen.')] };
  let stage = ['uitleg', 'parameters', 'controle'].includes(c.step) ? c.step : 'uitleg';
  const hasParams = Array.isArray(recipe.params) && recipe.params.length > 0;
  if (stage === 'parameters' && !hasParams) stage = 'controle';
  const reasons = [];
  if (recipe.runnable === false) reasons.push(...((recipe.why_not_nl && recipe.why_not_nl.length) ? recipe.why_not_nl : [t('Dit recept kan nu niet uitgevoerd worden.')]));
  if (hasParams) reasons.push(...paramProblems(recipe, c.params));
  if (!preflight) reasons.push(t('Voer eerst de controles uit.'));
  else {
    const checks = Array.isArray(preflight.checks) ? preflight.checks : [];
    for (const ch of checks) {
      if (ch.state === 'fout') reasons.push(ch.detail_nl ? t('{label}: niet in orde ({detail}).', { label: ch.label_nl, detail: ch.detail_nl }) : t('{label}: niet in orde.', { label: ch.label_nl }));
      else if (ch.state !== 'ok') reasons.push(t('{label}: kon niet nagekeken worden.', { label: ch.label_nl }));
    }
    if (!checks.length) reasons.push(t('Er kwamen geen controles terug.'));
    if (!preflight.ok && !checks.some((ch) => ch.state !== 'ok')) reasons.push(t('De controle zegt dat starten nu niet mag.'));
    if (!preflight.run_token) reasons.push(t('Er is geen startsleutel gegeven. Alleen jij kan starten, niet een agent.'));
    const exp = Number(preflight.expires_in) || 120;
    if (Number.isFinite(preflight._at) && Number.isFinite(c.now) && c.now - preflight._at > exp) reasons.push(t('De controle is verlopen. Voer ze opnieuw uit.'));
    if (preflight.onbevestigd && !c.onbevestigd_ok) reasons.push(t('Vink aan: {zin}.', { zin: onbevestigdSentence() }));
  }
  if (!c.approve) reasons.push(t('Keur deze run goed.'));
  const startEnabled = stage === 'controle' && reasons.length === 0;
  return { stage, startEnabled, reasons_nl: reasons };
}

export const RUN_STATE_NL = {
  wacht_op_mens: 'Wacht op jou', loopt: 'Loopt', gelukt: 'Gelukt', niet_gelukt: 'Niet gelukt',
  niet_te_controleren: 'Niet te controleren', gestopt: 'Gestopt', fout: 'Fout',
};
export const RUN_STATE_MARK = { wacht_op_mens: 'run', loopt: 'run', gelukt: 'ok', niet_gelukt: 'err', niet_te_controleren: 'warn', gestopt: 'warn', fout: 'err' };
export const STEP_STATE_NL = { wacht: 'Wacht', loopt: 'Bezig', ok: 'Klaar', fout: 'Fout', overgeslagen: 'Overgeslagen' };

/** "1:05", "1:00:05"; '' when unknown. */
export function fmtCountdown(s) {
  if (!Number.isFinite(s)) return '';
  const tot = Math.max(0, Math.round(s));
  const h = Math.floor(tot / 3600), m = Math.floor((tot % 3600) / 60), sec = tot % 60;
  const ss = String(sec).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

/** View of a RunJob at time `now` (s). success is true only when the API said 'gelukt'. */
export function runView(run, now) {
  if (!run) return { state: null, state_nl: t('Geen run'), mark: 'unknown', final: false, success: false, can_stop: false, remaining_s: null, countdown_nl: '', progress: { done: 0, total: 0 } };
  const st = run.state;
  const final = RUN_FINAL.has(st);
  const active = RUN_ACTIVE.has(st);
  const steps = Array.isArray(run.steps) ? run.steps : [];
  const done = steps.filter((s) => s.state === 'ok' || s.state === 'overgeslagen').length;
  let remaining = null;
  if (!final && Number.isFinite(run.deadline) && Number.isFinite(now)) remaining = Math.max(0, Math.round(run.deadline - now));
  return {
    state: st, state_nl: tm(RUN_STATE_NL, st, t('Onbekende toestand')), mark: RUN_STATE_MARK[st] || 'unknown',
    final, success: st === 'gelukt', can_stop: !final,
    active, remaining_s: remaining, countdown_nl: remaining === null ? '' : fmtCountdown(remaining),
    progress: { done, total: steps.length },
  };
}
