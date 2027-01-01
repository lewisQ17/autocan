// Alle waarden (tab of Mijn scherm; formerly the screen Live): every value the car gives right now, a rolling chart of a few of them and
// the list with an explanation per value. WHICH values are measured is chosen on Mijn scherm (Aanpassen): this tab polls the PIDs of
// the tiles of that layout and starts by itself; here the person only chooses what is in the chart. Start/Stop is a pause button.
import { html, useState, useEffect, useMemo, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore, loadPref, savePref } from '../store.js';
import { appState, vehicle, pidsStore, refreshPids, liveTick, liveSeries, get, post, put, del, api, toast, errText, attempt, refreshState, clearLive, ensureMfrPolling, freshSignal, applyState } from '../api.js';
import * as API from '../api.js';
import { Card, Btn, AsyncBtn, Empty, Note, ErrorNote, Field, Disclosure, SearchInput, useConfirm } from '../ui.js';
import { useHashParam } from '../nav.js';
import { Spark } from '../charts.js';
import { DEFAULT_FAVS, CHART_COLORS, autoNum, DASH } from '../format.js';
import { useExpert, ExportButton, useAssessor, VerdictLine, STALE_VERDICT, situationFrom, hzPlain, batteryVerdict, isBatteryKey } from '../widgets.js';
import { openHelp, Help } from '../help.js';
import { useBattery } from '../battery.js';
import { INTERVALS, intervalLabel, NAMES, countNum } from '../names.js';
import { listOf, usePoll, confidenceText, PickFile, saveFile } from './export.js';
import { layoutStore } from './dashboards.js';
import { t } from '../i18n.js';
import { ValueGraph } from './obdx/graph.js';
import { Numbers } from './v9/health.js';
import { decSep } from '../i18n-data.js';

const isBitmapPid = (p) => p % 0x20 === 0 && p <= 0xe0;
const pidHex = (p) => p.toString(16).toUpperCase().padStart(2, '0');

/** Measured updates per second over the last 5 s of real samples; null when there is too little to say. */
export function measuredHz(pts) {
  if (!pts || pts.length < 3) return null;
  const end = pts[pts.length - 1][0];
  const recent = pts.filter((p) => end - p[0] <= 5);
  if (recent.length < 3) return null;
  const span = end - recent[0][0];
  return span > 0 ? (recent.length - 1) / span : null;
}
const hzText = hzPlain;   // the same plain words as the tiles of Mijn scherm (widgets.js)

/** A live value counts for a verdict only while it is recent: an old number says nothing about the car now. */
const FRESH_S = 5;
function freshLive(s) {
  const p = s && s.pts && s.pts[s.pts.length - 1];
  return !!p && s.last && s.last.ok !== false && typeof s.last.value === 'number' && API.liveLastT - p[0] <= FRESH_S;
}
/** rpm, speed, coolant and run time as the car reports them now (null = unknown): the situation every verdict is judged in. */
function liveSituation(byPid) {
  const key = new Map();
  for (const s of liveSeries.values()) if (s.last && s.last.pid != null) key.set(s.last.pid, s);
  return situationFrom((pid) => {
    const s = key.get(pid);
    if (s) return freshLive(s) ? s.last.value : null;
    const m = byPid.get(pid);
    const g = m && freshSignal([m.key]);
    return g && typeof g.v === 'number' ? g.v : null;
  });
}
const verdictOf = (assessor, k, s, byPid, vals, batt) => {
  if (!freshLive(s)) return STALE_VERDICT;
  const v = s.last, m = byPid.get(v.pid);
  // The 12 V battery: the one judgement of the whole app (the live reading while it is fresh, same as the status bar).
  if (batt && (v.pid === 0x42 || isBatteryKey(k) || (m && isBatteryKey(m.key)))) return batteryVerdict(batt.source === 'live' ? batt.v : v.value);
  return assessor.assess((m && m.key) || k, v.pid, v.value, vals);
};
const isBatteryRow = (k, v, m) => v.pid === 0x42 || isBatteryKey(k) || (m && isBatteryKey(m.key));

function useMeta() {
  const st = useStore(pidsStore);
  useEffect(() => { if (!st.pids) refreshPids(); }, []);
  const byPid = useMemo(() => new Map((st.pids || []).map((m) => [m.pid, m])), [st.pids]);
  const byKey = useMemo(() => new Map((st.pids || []).map((m) => [m.key, m])), [st.pids]);
  return { list: st.pids, error: st.error, byPid, byKey };
}

function ValueRow({ k, meta, inChart, toggleChart, colour, now, assessor, vals, batt }) {
  const expert = useExpert();
  const [open, setOpen] = useState(false);
  const s = liveSeries.get(k);
  if (!s) return null;
  const v = s.last;
  const m = meta.byKey.get(k) || meta.byPid.get(v.pid);
  const bad = v.ok === false;
  const a = assessor && typeof v.value === 'number' && !bad ? verdictOf(assessor, k, s, meta.byPid, vals, batt) : null;
  const isBatt = isBatteryRow(k, v, m);
  const name = isBatt ? NAMES.accu : v.label_nl;
  const shownValue = isBatt && batt && typeof batt.v === 'number' && !bad ? batt.v : v.value;   // the battery row says what the status bar and the tiles say
  // A car owner sees a status only when there IS a judgement; "no judgement" is said once in the detail, not on every row.
  const showVerdict = a && (expert || a.verdict !== 'onbekend');
  return html`<div>
    <button class="lv-row lv-row-a" aria-expanded=${open} onClick=${() => setOpen(!open)}>
      <span class="col" style="gap:1px;min-width:0"><span class="lbl ellipsis" title=${name}>${name}</span>
        ${showVerdict && html`<${VerdictLine} plain a=${a} />`}
        ${expert && html`<span class="tiny faint">PID ${pidHex(v.pid)}${hzText(measuredHz(s.pts)) ? ` · ${hzText(measuredHz(s.pts))}` : ''}</span>`}</span>
      <${Spark} pts=${s.pts} w=${56} h=${24} now=${now} colour=${inChart ? colour : 'var(--text-3)'} />
      <span class=${`v ${bad ? 'c-warn' : ''}`}>${bad ? v.text || t('Fout') : typeof shownValue === 'number' ? html`${autoNum(shownValue)}<small>${v.unit || ''}</small>` : v.text ?? DASH}</span>
      <span class=${`chev ${open ? 'open' : ''}`}><${Icon} name="chevRight" size=${16} /></span>
    </button>
    ${open && html`<div class="lv-detail">
      <p>${(m && m.explain_nl) || t('Geen uitleg beschikbaar voor deze waarde.')}</p>
      ${m && m.normal_nl && html`<p class="muted"><b>${t('Normaal:')}</b> ${m.normal_nl}</p>`}
      ${hzText(measuredHz(s.pts)) && html`<p class="tiny faint" style="margin:0" data-hz=${measuredHz(s.pts).toFixed(2)} data-key=${k}>${t('Komt nu {hz} binnen.', { hz: hzText(measuredHz(s.pts)) })}</p>`}
      ${a && html`<div class="col" style="gap:4px"><${VerdictLine} plain a=${a} />
        <p class="small muted" style="margin:0">${a.why_nl}</p>
        ${a.source_nl && html`<p class="tiny faint" style="margin:0">${t('Bron')}: ${a.source_nl} ${t('Het is een richtwaarde, geen grens van de fabrikant')}.</p>`}</div>`}
      <div class="row wrap small muted" style="gap:6px 18px">
        <span>${t('Nu:')} <b class="num" style="color:var(--text)">${v.text || autoNum(v.value)}</b></span>
        <span>${t('Min (60 s):')} <span class="num">${autoNum(s.min)}</span></span><span>${t('Max:')} <span class="num">${autoNum(s.max)}</span></span>
      </div>
      <div class="row wrap">
        <${Btn} sm icon="activity" kind=${inChart ? '' : 'ghost'} onClick=${() => toggleChart(k)}>${inChart ? t('Uit grafiek') : t('In grafiek')}<//>
      </div>
    </div>`}
  </div>`;
}

// Manufacturer values (GET /api/vehicle/values): what this car really answers. Wrong-engine formulas give plausible wrong numbers, so say so.
// Eenvoudig mode shows only what the car answered in the probe ("Wat antwoordt mijn auto echt?"), one row per name; Expert shows every candidate.
function MfrValues({ expert }) {
  const [items, setItems] = useState(null);
  const [err, setErr] = useState(null);
  const [showAll, setShowAll] = useState(false);
  const [extraTotal, setExtraTotal] = useState(null);
  usePoll(async () => {
    try { const r = await get('/api/vehicle/values', { timeout: 8000 }); ensureMfrPolling(r); setItems(listOf(r, 'values')); setExtraTotal(typeof r.extra_total === 'number' ? r.extra_total : null); setErr(null); } catch (e) { if (e.status !== 404) setErr(e); }
  }, 3000);
  if (!items && !err) return null;
  // Standard values (mode 01: speed, rpm, torque...) are already in the normal list above: "extra" values are the others. One count everywhere.
  const all = (items || []).filter((v) => expert || !v.standard);
  const standardAnswered = (items || []).filter((v) => v.standard && (v.available === true || (v.available == null && v.value != null))).length;
  const answered = all.filter((v) => v.available === true || (v.available == null && v.value != null));
  const everything = expert || showAll;
  const pool = everything ? all : answered;
  // The same name often exists for several variants (four tyres, repeated lists): one row per name, the answered one first.
  const rank = (v) => (v.available === true ? 0 : v.value != null ? 1 : 2);
  const shown = expert ? pool : [...pool].sort((a, b) => rank(a) - rank(b)).filter((v, i, arr) => arr.findIndex((w) => (w.group || '') === (v.group || '') && w.label_nl === v.label_nl) === i);
  const groups = [...new Set(shown.map((v) => v.group || t('Overig')))];
  const probed = all.some((v) => v.available != null);
  return html`<${Card} title=${t('Waarden van de fabrikant')} icon="layers" flush sub=${shown.length ? t('{countNum} waarden{v}', { countNum: countNum(shown.length), v: everything ? t(' voor deze auto') : t(' die jouw auto geeft') }) : null}
    actions=${html`<span class="row wrap" style="gap:6px"><a class="btn sm ghost" href="#discover" id="probe-link">${t('Onderzoek mijn auto ›')}</a>
      ${shown.length > 0 && html`<${ExportButton} filename="autocan-fabrikantswaarden" rows=${() => shown.map((v) => ({ naam: v.label_nl, groep: v.group || '', waarde: v.value, eenheid: v.unit || '', bron: v.source || '' }))} />`}</span>`}>
    ${err && html`<div style="padding:0 16px 14px"><${ErrorNote} error=${err} /></div>`}
    ${all.length === 0 && html`<${Empty} icon="layers" title=${t('Nog geen fabrikantswaarden')}>${t('Voor deze auto kennen we er nog geen.')}<//>`}
    ${all.length > 0 && !everything && answered.length === 0 && html`<${Empty} icon="layers" title=${probed ? t('Je auto geeft hier niets op') : t('Nog niet onderzocht')}>
      ${probed ? t('Je auto geeft geen extra waarden op naast de gewone lijst hierboven{v}.', { v: standardAnswered ? t(' ({standardAnswered} antwoorden zijn dezelfde als daar)', { standardAnswered }) : '' }) : t('We kennen {countNum} mogelijke extra waarden, maar weten pas wat jouw auto echt geeft na het onderzoek bij Ontdekken.', { countNum: countNum(extraTotal != null ? extraTotal : all.length) })}<//>`}
    ${shown.length > 0 && html`<div style="padding:8px 16px 4px"><${Note} level="info">${t('Deze waarden komen uit gedeelde lijsten. Staat er een verkeerde motor in de auto, dan kan een getal er goed uitzien en toch fout zijn.')}<//></div>
      ${groups.map((g) => html`<div key=${g}><div class="group-h"><span>${g}</span></div>
        <div class="list">${shown.filter((v) => (v.group || t('Overig')) === g).map((v) => html`<div class="li" key=${v.key}>
          <span class="grow col" style="gap:1px"><span class="t">${v.label_nl}</span>
            <span class="s">${confidenceText(v.confidence)}${expert ? ` · ${v.source || ''}${v.ecu ? ` · ${v.ecu}` : ''} · ${v.key}` : ''}</span></span>
          <span class="num nowrap">${v.available === false || v.value == null ? html`<span class="muted">${t('Onbekend')}</span>` : `${typeof v.value === 'number' ? autoNum(v.value) : v.value}${v.unit ? ` ${v.unit}` : ''}`}</span>
        </div>`)}</div></div>`)}`}
    ${!expert && all.length > answered.length && html`<div style="padding:8px 16px 14px"><${Btn} sm kind="ghost" onClick=${() => setShowAll(!showAll)}>${showAll ? t('Toon alleen wat mijn auto geeft') : t('Toon ook de {countNum} waarden die niet bevestigd zijn', { countNum: countNum((extraTotal != null && !expert ? extraTotal : all.length) - answered.length) })}<//></div>`}
  <//>`;
}

// DPF / regeneratie for diesels. General explanation + what the car itself answers. Which values a given diesel gives for its particulate
// filter is NOT verified (docs/research/wishes.md section 10), so only values the car really answered are shown, never a made-up level.
const DPF_PID_KEYS = new Set(['dpf_temp', 'dpf_diff_pressure_b1', 'dpf_b2']);
const isDpfValue = (v) => /dpf|roet|regenera|particulate|soot/i.test(`${v.key || ''} ${v.label_nl || ''}`);
function DpfCard({ fuel, assessor, vals, byPid }) {
  const [mfr, setMfr] = useState([]);
  usePoll(async () => {
    try { const r = await get('/api/vehicle/values', { timeout: 8000 }); setMfr(listOf(r, 'values').filter(isDpfValue)); } catch (e) { if (e.status !== 404) console.debug('roetfilterwaarden', e.message); }
  }, 4000);
  if (fuel !== 'diesel' && fuel != null) return null;      // petrol, hybrid, electric: no particulate filter story
  const std = [...liveSeries.entries()].filter(([k, s]) => DPF_PID_KEYS.has(k) || /^dpf_/.test(k) || (s.last && [0x7a, 0x7b, 0x7c].includes(s.last.pid)));
  const answered = mfr.filter((v) => v.value != null && v.available !== false);
  // What the scan already read (PID 7C and friends) counts too, also before Live is started: the car did answer it.
  const veh = useStore(vehicle);
  const fromScan = ((veh && veh.values) || []).filter((v) => /^dpf_/.test(v.key || '') && v.value != null && !std.some(([k]) => k === v.key));
  const body = html`<div class="col" style="gap:12px">
    ${fuel == null && html`<${Note} level="info">${t('We weten niet of je auto op diesel rijdt. Dit stuk is alleen nuttig voor een diesel met roetfilter.')}<//>`}
    <p style="margin:0">${t('Een dieselauto heeft in de uitlaat een roetfilter. Het raakt langzaam vol en brandt zichzelf regelmatig schoon.')} <${Help} term="dpf" label=${t('Wat is een roetfilter?')} /> <${Help} term="regeneratie" label=${t('Wat is regeneratie?')} /></p>
    <div><h4>${t('Wat kun je doen?')}</h4><ul>
      <li>${t('Rij af en toe een langere rit op een vaste, hogere snelheid (bijvoorbeeld op de snelweg), zodat de auto de tijd heeft om schoon te branden.')}</li>
      <li>${t('Zet de motor niet telkens af midden in een regeneratie als je het kunt vermijden.')}</li>
      <li>${t('Blijft het roetfilterlampje branden na een langere rit, of verschijnt een foutcode (bijvoorbeeld P2002 of P2463), laat het dan nakijken.')}</li></ul></div>
    <div><h4>${t('Wat laat AutoCAN zien?')}</h4>
      ${std.length === 0 && answered.length === 0 && fromScan.length === 0 ? html`<p class="muted">${t('Nog niets: jouw auto heeft hier (nog) geen waarde over gegeven. AutoCAN toont alleen wat de auto zelf antwoordt.')}</p>`
        : html`<div class="list">${std.map(([k, s]) => { const a = verdictOf(assessor, k, s, byPid, vals); return html`<div class="li" key=${k} style="padding-left:0;padding-right:0"><span class="grow col" style="gap:1px"><span class="t">${s.last.label_nl}</span><${VerdictLine} plain a=${a} /></span><span class="num nowrap">${autoNum(s.last.value)} ${s.last.unit || ''}</span></div>`; })}
          ${fromScan.map((v) => html`<div class="li" key=${`scan-${v.key}`} style="padding-left:0;padding-right:0"><span class="grow col" style="gap:1px"><span class="t">${v.label_nl}</span><span class="s">${t('Bij het uitlezen gemeten')}</span></span><span class="num nowrap">${v.text}</span></div>`)}
          ${answered.map((v) => html`<div class="li" key=${v.key} style="padding-left:0;padding-right:0"><span class="grow col" style="gap:1px"><span class="t">${v.label_nl}</span><span class="s">${confidenceText(v.confidence)}</span></span><span class="num nowrap">${typeof v.value === 'number' ? autoNum(v.value) : v.value}${v.unit ? ` ${v.unit}` : ''}</span></div>`)}</div>`}
      <p class="small muted" style="margin:8px 0 0">${t('Welke waarden jouw auto precies over het roetfilter geeft, is niet bevestigd. De lijsten die we kennen komen van eigenaren en zijn niet bevestigd. AutoCAN start zelf geen regeneratie.')} <button type="button" class="help-link" onClick=${() => openHelp('regeneratie')}>${t('wat betekent dit?')}</button></p>
      <p class="small" style="margin:8px 0 0">${t('Een oordeel, de geschiedenis en een waarschuwing tijdens het rijden vind je op Thuis:')} <a href="#home?tab=details">${t('Details van de scan')}</a>.</p></div>
  </div>`;
  return html`<${Card} title=${t('Roetfilter en regeneratie')} icon="info" sub=${t('Voor dieselauto\'s')}>${fuel === 'diesel' ? body : html`<${Disclosure} summary=${html`<span class="small">${t('Heb je een diesel? Lees over het roetfilter')}</span>`}>${body}<//>`}<//>`;
}

const EMPTY_PID = { name: '', header: '', rax: '', init: '', request: '', expr: '', unit: '', t: '', a: '', b: '' };
const EMPTY_COND = { signal: '', op: '>', value: '' };
const COND_OPS = () => ([['>', 'boven'], ['>=', 'minstens'], ['<', 'onder'], ['<=', 'hoogstens'], ['==', 'precies'], ['!=', t('niet gelijk aan')]]);
const condBody = (c) => (c && c.signal && String(c.value).trim() !== '' ? { signal: c.signal, op: c.op, value: String(c.value).trim() } : null);
const condFrom = (c) => (c ? { signal: c.signal, op: c.op, value: String(c.value) } : EMPTY_COND);
const condPhrase = (c, name) => { const op = COND_OPS().find((o) => o[0] === c.op); return t('alleen als {v} {v2} {replace} is', { v: name || c.signal, v2: op ? op[1] : c.op, replace: String(c.value).replace('.', decSep()) }); };

/** "Alleen lezen als <waarde> <boven/onder/…> <getal>": one plain sentence in three fields; empty = always read. */
function ConditionFields({ c, setC, options }) {
  const known = options.some((o) => o.key === c.signal);
  return html`<div class="row wrap" style="gap:8px;align-items:flex-end">
    <${Field} label=${t('Alleen lezen als')}><select class="inp" value=${c.signal} onChange=${(e) => setC({ ...c, signal: e.currentTarget.value })}>
      <option value="">${t('Altijd lezen')}</option>
      ${!known && c.signal && html`<option value=${c.signal}>${c.signal}</option>`}
      ${options.map((o) => html`<option key=${o.key} value=${o.key}>${o.label}</option>`)}</select><//>
    ${c.signal && html`<${Field} label=${t('is')}><select class="inp" value=${c.op} onChange=${(e) => setC({ ...c, op: e.currentTarget.value })}>
      ${COND_OPS().map(([v, t]) => html`<option key=${v} value=${v}>${t}</option>`)}</select><//>
    <${Field} label=${t('Getal')}><input class="inp" inputmode="decimal" style="max-width:120px" value=${c.value} placeholder="500" onInput=${(e) => setC({ ...c, value: e.currentTarget.value })} /><//>`}
  </div>`;
}
const pidShare = (p) => `${p.header || ''}|${p.rax || ''}|${String(p.command || '').toUpperCase()}`;

function CustomPids() {
  const [items, setItems] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState(null);
  const [f, setF] = useState(EMPTY_PID);
  const [cond, setCond] = useState(EMPTY_COND);
  const [editId, setEditId] = useState(null);
  const [ec, setEc] = useState(EMPTY_COND);
  const [ask, dlg] = useConfirm();
  const meta = useMeta();
  // The values a condition can look at: what the car reports as standard, and the person's own values (a value that depends on another).
  const options = useMemo(() => {
    const std = (meta.list || []).filter((m) => m.key && m.name_nl && m.category !== 'status').sort((a, b) => (b.supported ? 1 : 0) - (a.supported ? 1 : 0))
      .map((m) => ({ key: m.key, label: m.name_nl }));
    const own = (items || []).map((p) => ({ key: t('mfr.cp_{id}', { id: p.id }), label: t('{name} (eigen waarde)', { name: p.name }) }));
    return [...std, ...own];
  }, [meta.list, items]);
  const labelOf = (key) => { const o = options.find((x) => x.key === key); return o ? o.label : key; };
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  const load = async () => { try { setItems(listOf(await get('/api/custom-pids'), 'pids')); setErr(null); } catch (e) { setErr(e); } };
  useEffect(() => { load(); }, []);
  const add = async () => {
    const body = { name: f.name.trim(), header: f.header.trim(), command: f.request.trim(), expression: twoWay ? `if(${f.t.trim()}, ${f.a.trim()}, ${f.b.trim()})` : f.expr.trim(), unit: f.unit.trim() };
    if (f.rax.trim()) body.rax = f.rax.trim();
    if (f.init.trim()) body.init = f.init.trim();
    const cb = condBody(cond);
    if (cb) body.condition = cb;
    const r = await attempt(() => post('/api/custom-pids', body), t('Eigen waarde toegevoegd.'));
    if (r !== undefined) { setF(EMPTY_PID); setCond(EMPTY_COND); load(); }
  };
  const saveCond = async (id) => {
    const r = await attempt(() => put(`/api/custom-pids/${encodeURIComponent(id)}`, { condition: condBody(ec) }), condBody(ec) ? t('Voorwaarde bewaard.') : t('Voorwaarde weggehaald.'));
    if (r !== undefined) { setEditId(null); load(); }
  };
  const remove = async (id) => {
    const ok = await ask({ title: t('Eigen waarde verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p style="margin:0">${t('Deze waarde wordt uit AutoCAN gehaald.')}</p>` });
    if (!ok) return;
    const r = await attempt(() => del(`/api/custom-pids/${encodeURIComponent(id)}`), t('Verwijderd.'));
    if (r !== undefined) load();
  };
  const importFile = async (file) => {
    setBusy(true);
    const form = new FormData();
    form.append('file', file);
    const r = await attempt(() => api('/api/custom-pids/import', { method: 'POST', form, timeout: 30000 }));
    setBusy(false);
    if (r) {
      const added = r.added != null ? r.added : r.count != null ? r.count : null;
      setReport({ added, skipped: Array.isArray(r.skipped) ? r.skipped : [], notes: Array.isArray(r.notes) ? r.notes : [], format: r.format });
      toast(added === 0 ? 'warn' : 'ok', added != null ? t('{added} waarden geïmporteerd.', { added }) : t('Geïmporteerd.'));
      load();
    }
  };
  const exportAs = async (fmt) => {
    try {
      const info = await get(`/api/custom-pids/export?format=${fmt}&dry=1`);
      await saveFile(`/api/custom-pids/export?format=${fmt}`, info.name);
      const left = Array.isArray(info.skipped) ? info.skipped : [];
      toast(left.length ? 'warn' : 'ok', left.length
        ? t('{exported} waarden bewaard. {length} kon niet in dit formaat: {join}{v}.', { exported: info.exported, length: left.length, join: left.slice(0, 3).map((x) => x.name).join(', '), v: left.length > 3 ? '…' : '' })
        : t('{exported} waarden bewaard. Kijk bij je downloads.', { exported: info.exported }));
    } catch (e) { toast('error', errText(e)); }
  };
  const sameAnswer = (p) => { setF({ ...EMPTY_PID, header: p.header || '', rax: p.rax || '', init: p.init || '', request: p.command || '' }); toast('info', t('Vul een naam en formule in. Dezelfde vraag wordt gebruikt: er komt geen extra verzoek bij.')); };
  const shareCount = {};
  (items || []).forEach((p) => { const k = pidShare(p); shareCount[k] = (shareCount[k] || 0) + 1; });
  const twoWay = !f.expr.trim() && f.t.trim() && f.a.trim() && f.b.trim();
  const canAdd = f.name.trim() && f.request.trim() && (f.expr.trim() || twoWay) && (!cond.signal || String(cond.value).trim() !== '');
  const skippedShown = report ? report.skipped.slice(0, 8) : [];
  return html`<${Card} title=${t('Eigen waarden')} icon="code" sub=${t('Torque-CSV, Car Scanner, WiCAN-profiel, OBDb of zelf intypen')}
    actions=${html`<span class="row wrap" style="gap:6px"><${PickFile} accept=".csv,.csp,.json" busy=${busy} onFile=${importFile}>${t('Importeren')}<//>
      ${items && items.length > 0 && html`<${AsyncBtn} sm kind="ghost" icon="download" onClick=${() => exportAs('torque')}>${t('Torque-CSV')}<//><${AsyncBtn} sm kind="ghost" icon="download" onClick=${() => exportAs('autocan')}>${t('AutoCAN-bestand')}<//>`}</span>`}>
    <div class="col" style="gap:12px">
      ${err && html`<${ErrorNote} error=${err} onRetry=${load} />`}
      ${report && html`<${Note} level=${report.skipped.length || report.added === 0 ? 'warn' : 'ok'} title=${t('{v} waarden geïmporteerd{v2}', { v: report.added != null ? report.added : 0, v2: report.skipped.length ? `, ${report.skipped.length} overgeslagen` : '' })}>
        ${skippedShown.length > 0 && html`<ul style="margin:4px 0 0;padding-left:18px">${skippedShown.map((x, i) => html`<li key=${i}><b>${x.name}</b>: ${x.reason}</li>`)}</ul>`}
        ${report.skipped.length > skippedShown.length && html`<p class="small" style="margin:4px 0 0">${t('En nog')} ${report.skipped.length - skippedShown.length} ${t('andere')}.</p>`}
        ${report.notes.map((n, i) => html`<p class="small" style="margin:6px 0 0" key=${i}>${n}</p>`)}
        <div style="margin-top:8px"><${Btn} sm kind="ghost" onClick=${() => setReport(null)}>${t('Sluiten')}<//></div>
      <//>`}
      ${items && items.length > 0 && html`<div class="list">${items.map((p) => { const n = shareCount[pidShare(p)] || 1; return html`<div class="li" key=${p.id} style="padding-left:0;padding-right:0">
        <span class="grow col" style="gap:1px"><span class="t">${p.name}</span><span class="s mono">${p.header ? `${p.header}${p.rax ? `>${p.rax}` : ''} · ` : ''}${p.command || ''} · ${p.expression || ''}${p.unit ? ` · ${p.unit}` : ''}</span>
          ${p.condition && html`<span class="s">${condPhrase(p.condition, labelOf(p.condition.signal))}. ${t('Is die waarde niet bekend, dan vraagt AutoCAN niets aan de auto')}.</span>`}
          ${n > 1 && html`<span class="s">${t('Deelt één vraag met')} ${n - 1} ${t('andere')} ${n - 1 === 1 ? 'waarde' : 'waarden'}.</span>`}
          ${editId === p.id && html`<div class="col" style="gap:8px;margin-top:6px"><${ConditionFields} c=${ec} setC=${setEc} options=${options} />
            <div class="row" style="gap:6px"><${AsyncBtn} sm kind="primary" icon="check" disabled=${!!ec.signal && String(ec.value).trim() === ''} onClick=${() => saveCond(p.id)}>${t('Bewaar')}<//><${Btn} sm kind="ghost" onClick=${() => setEditId(null)}>${t('Annuleer')}<//></div></div>`}</span>
        <${Btn} sm kind="ghost" icon="filter" label=${t('Voorwaarde')} title=${t('Voorwaarde')} onClick=${() => { setEc(condFrom(p.condition)); setEditId(editId === p.id ? null : p.id); }} />
        <${Btn} sm kind="ghost" icon="layers" label=${t('Nog een waarde uit dit antwoord')} title=${t('Nog een waarde uit dit antwoord')} onClick=${() => sameAnswer(p)} />
        <${Btn} sm kind="ghost" icon="trash" label=${t('Verwijder')} title=${t('Verwijder')} onClick=${() => remove(p.id)} />
      </div>`; })}</div>`}
      ${items && !items.length && html`<p class="small muted" style="margin:0">${t('Nog geen eigen waarden. Typ er een in of importeer een bestand van jezelf.')}</p>`}
      <div class="form-grid">
        <${Field} label=${t('Naam')}><input class="inp" value=${f.name} onInput=${set('name')} /><//>
        <${Field} label=${t('Eenheid')}><input class="inp" value=${f.unit} onInput=${set('unit')} /><//>
        <${Field} label=${t('Module (hex, mag leeg)')} help=${t('Het adres van het onderdeel dat antwoordt, bijvoorbeeld 7E0. Leeg mag alleen bij een gewone vraag die met 01 begint.')}><input class="inp mono" value=${f.header} placeholder="7E0" spellcheck="false" onInput=${set('header')} /><//>
        <${Field} label=${t('Vraag (hex)')}><input class="inp mono" value=${f.request} placeholder="221940" spellcheck="false" onInput=${set('request')} /><//>
        <${Field} label=${t('Antwoord-adres (hex, mag leeg)')} help=${t('Alleen invullen als het antwoord van een ander adres komt dan gewoonlijk (module + 8), bijvoorbeeld 694.')}><input class="inp mono" value=${f.rax} placeholder="7E8" spellcheck="false" onInput=${set('rax')} /><//>
        <${Field} label=${t('Start-instelling (mag leeg)')} help=${t('Uit een WiCAN-profiel, bijvoorbeeld ATSH6B4;ATCRA694. Alleen het adres telt mee; AutoCAN stuurt deze tekst nooit naar de auto.')}><input class="inp mono" value=${f.init} placeholder=${t('ATSH6B4;ATCRA694')} spellcheck="false" onInput=${set('init')} /><//>
        <${Field} label=${t('Formule')} cls="span2" help=${t('Bytes: A, B, C… of B4, [B4:B5] (WiCAN-stijl: B0 is het eerste byte van het antwoord, nog niet bevestigd). Met + - * / ( ).')}><input class="inp mono" value=${f.expr} placeholder="(A*256+B)/10" spellcheck="false" onInput=${set('expr')} /><//>
      </div>
      <${Disclosure} summary=${html`<span class="small">${t('Kies tussen twee uitkomsten (mag leeg)')}</span>`}>
        <div class="col" style="gap:8px">
          <p class="small muted" style="margin:0">${t('Voor als de uitkomst afhangt van het antwoord zelf, bijvoorbeeld een min-teken: als de test klopt geldt de eerste formule, anders de tweede. Laat de gewone formule hierboven dan leeg. Een byte die in de andere formule ontbreekt, geeft geen probleem.')}</p>
          <div class="form-grid">
            <${Field} label=${t('Als (test)')} help=${t('Bijvoorbeeld A>127. Vergelijken kan met < <= > >= == !=')}><input class="inp mono" value=${f.t} placeholder="A>127" spellcheck="false" onInput=${set('t')} /><//>
            <${Field} label=${t('dan')}><input class="inp mono" value=${f.a} placeholder="A-256" spellcheck="false" onInput=${set('a')} /><//>
            <${Field} label=${t('anders')}><input class="inp mono" value=${f.b} placeholder="A" spellcheck="false" onInput=${set('b')} /><//>
          </div>
          ${twoWay && html`<p class="small muted mono" style="margin:0">${t('Wordt: if')}(${f.t.trim()}, ${f.a.trim()}, ${f.b.trim()})</p>`}
        </div>
      <//>
      <div class="col" style="gap:6px"><${ConditionFields} c=${cond} setC=${setCond} options=${options} />
        <p class="small muted" style="margin:0">${t('Met een voorwaarde vraagt AutoCAN deze waarde alleen aan de auto zolang die voorwaarde klopt. Is de andere waarde nog niet bekend (bijvoorbeeld omdat de metingen niet lopen), dan wordt er niets gevraagd en blijft deze waarde leeg.')}</p></div>
      <div class="row"><${AsyncBtn} kind="primary" sm icon="check" disabled=${!canAdd} onClick=${add}>${t('Toevoegen')}<//></div>
    </div>
    ${dlg}
  <//>`;
}

/** The PIDs behind the tiles of Mijn scherm (all pages of this car's layout): what the person chose to follow. Derived values are not PIDs and stay out. */
export function layoutPids(layout, list) {
  const byKey = new Map((list || []).map((m) => [m.key, m]));
  const anySupported = (list || []).some((m) => m.supported);
  const out = [];
  for (const page of (layout && layout.pages) || []) {
    for (const t of page.tiles || []) {
      for (const k of t.keys || [t.key]) {
        const m = byKey.get(isBatteryKey(k) ? 'ecu_voltage' : k);
        if (m && m.pid != null && !isBitmapPid(m.pid) && (!anySupported || m.supported) && !out.includes(m.pid)) out.push(m.pid);
      }
    }
  }
  return out;
}

const START_TRIES = 5, START_AGAIN_MS = 2000;
let paused = false;   // the person pressed Stop here: do not start again by ourselves until Start is pressed

export function LiveScreen() {
  const s = useStore(appState);
  useStore(liveTick);
  const layout = useStore(layoutStore);
  const meta = useMeta();
  const assessor = useAssessor();
  const batt = useBattery();
  const expert = useExpert();
  const live = (s && s.live) || { running: false, pids: [], interval_ms: 250 };
  const connected = s && s.conn && s.conn.state === 'connected';
  const [chartKeys, setChartKeys] = useState(() => loadPref('liveChart', null));
  const [, setPausedTick] = useState(0);
  const hashQ = useHashParam('q');                 // #dash?tab=waarden&q=motor (a click on the car picture) fills the search of the list
  const [q, setQ] = useState(hashQ || '');
  useEffect(() => { if (hashQ != null) setQ(hashQ); }, [hashQ]);

  // What to measure: the values on Mijn scherm; before any of them is a PID, the general starting set of this car.
  const defPids = useMemo(() => {
    const list = meta.list || [];
    if (!list.some((m) => m.supported)) return DEFAULT_FAVS;
    const fit = DEFAULT_FAVS.filter((p) => { const m = meta.byPid.get(p); return m && m.supported; });
    return fit.length ? fit : list.filter((m) => m.supported && m.category !== 'status' && m.pid > 0x03).slice(0, 6).map((m) => m.pid);
  }, [meta.list, meta.byPid]);
  const fromLayout = useMemo(() => layoutPids(layout, meta.list), [layout, meta.list]);
  const wanted = fromLayout.length ? fromLayout : defPids;
  const wantedKey = wanted.join(',');
  // One refresh rate for the whole app: the setting (Instellingen). Expert may change it here; that writes the same setting.
  const settingsMs = (s && s.settings && s.settings.live_interval_ms) || 250;
  const intervalMs = (live.running && live.interval_ms) || settingsMs;

  async function restart(pids, ms) {
    if (!pids.length) return;
    const r = await attempt(() => post('/api/live', { pids, interval_ms: ms }));
    if (r) refreshState();
  }
  const start = () => { paused = false; setPausedTick((n) => n + 1); return restart(wanted, intervalMs); };
  async function stop() { paused = true; setPausedTick((n) => n + 1); const r = await attempt(() => del('/api/live')); if (r) refreshState(); }
  // This tab starts the measurements itself (Mijn scherm and Rijden fill themselves too); it never takes over a measurement that already runs.
  // A start that got lost, or that a late stop of the previous screen undid, is tried again a few times: otherwise the list stays empty.
  const [again, setAgain] = useState(0);
  const tries = useRef(0);
  useEffect(() => { if (live.running || !connected) tries.current = 0; }, [live.running, connected]);
  useEffect(() => {
    if (!connected || paused || live.running || !meta.list || !wanted.length) return undefined;
    let cancelled = false, timer = 0;
    // The state in the browser can lag a moment behind (a measurement was started a second ago from somewhere else): ask the server first,
    // and never replace a measurement that already runs.
    (async () => {
      await refreshState();
      const cur = appState.get();
      if (cancelled || (cur && cur.live && cur.live.running)) return;
      await post('/api/live', { pids: wanted, interval_ms: settingsMs }, { timeout: 12000 });
      if (!cancelled) await refreshState();
    })().catch((e) => console.debug('alle waarden starten', e.message)).then(() => {
      if (!cancelled && ++tries.current < START_TRIES) timer = setTimeout(() => setAgain((n) => n + 1), START_AGAIN_MS);
    });
    return () => { cancelled = true; clearTimeout(timer); };
  }, [connected, !!meta.list, live.running, wantedKey, again]);
  const changeInterval = async (ms) => {
    try {
      const next = await put('/api/settings', { live_interval_ms: ms });
      const cur = appState.get();
      if (cur) applyState({ ...cur, settings: next || { ...cur.settings, live_interval_ms: ms } });
      if (live.running) restart(wanted, ms);
    } catch (e) { toast('error', errText(e)); }
  };

  const now = API.liveLastT || Date.now() / 1000;
  const keys = [...liveSeries.keys()];
  keys.sort((a, b) => ((liveSeries.get(a).last.pid ?? 0) - (liveSeries.get(b).last.pid ?? 0)) || a.localeCompare(b));
  const defChart = wanted.map((p) => meta.byPid.get(p)).filter(Boolean).map((m) => m.key);
  const chartList = (chartKeys || defChart).slice(0, 6);
  const toggleChart = (key) => {
    const next = chartList.includes(key) ? chartList.filter((k) => k !== key) : [...chartList, key].slice(-6);
    setChartKeys(next); savePref('liveChart', next);
  };
  const series = chartList.filter((k) => liveSeries.has(k)).map((k, i) => {
    const x = liveSeries.get(k);
    return { key: k, label: isBatteryRow(k, x.last, meta.byKey.get(k)) ? NAMES.accu : x.last.label_nl, unit: x.last.unit || k, colour: CHART_COLORS[i % CHART_COLORS.length], pts: x.pts };
  });
  const colourOf = (k) => { const i = series.findIndex((x) => x.key === k); return i < 0 ? null : series[i].colour; };
  // Re-evaluate once per second: when values stop arriving there is no other re-render.
  const [, setNowTick] = useState(0);
  useEffect(() => {
    if (!live.running) return undefined;
    const id = setInterval(() => setNowTick((n) => n + 1), 1000);
    return () => clearInterval(id);
  }, [live.running]);
  const stale = live.running && API.liveLastRx && Date.now() / 1000 - API.liveLastRx > Math.max(3, (intervalMs / 1000) * 8);
  const vals = liveSituation(meta.byPid);
  const tally = { normaal: 0, afwijkend: 0, onbekend: 0 };
  for (const k of keys) {
    const sr = liveSeries.get(k);
    if (sr && typeof sr.last.value === 'number' && sr.last.ok !== false) { const v = verdictOf(assessor, k, sr, meta.byPid, vals, batt).verdict; tally[v === 'kritiek' ? 'afwijkend' : v]++; }
  }
  // Search in the list: the name, the key, the unit and the group of the value (a PID has a group such as "motor" or "uitlaat/emissie").
  const term = q.trim().toLowerCase();
  const searchText = (k) => {
    const x = liveSeries.get(k);
    if (!x) return '';
    const m = meta.byKey.get(k) || meta.byPid.get(x.last.pid);
    const name = isBatteryRow(k, x.last, m) ? NAMES.accu : x.last.label_nl;
    return `${name || ''} ${k} ${x.last.unit || ''} ${(m && (m.category || m.name_nl)) || ''}`.toLowerCase();
  };
  const shownKeys = term ? keys.filter((k) => searchText(k).includes(term)) : keys;
  const bookmark = async () => {
    try { await post('/api/log/bookmark', { note: t('Gemarkeerd tijdens live kijken') }); toast('ok', t('Moment gemarkeerd in het logboek.')); }
    catch (e) { toast('error', errText(e)); }
  };

  return html`<div class="page">
    <div class="ph"><div><h1>${t('Alle waarden')}</h1><p id="waarden-uitleg">${t('De waarden die je auto nu doorgeeft, met uitleg. Tik op een waarde voor meer.')} <${Help} icon term=${{ t: t('Welke waarden staan hier?'), x: t('De waarden van je tegels op Mijn scherm: welke dat zijn kies je daar onder Aanpassen. Hier kies je alleen wat in de grafiek staat. Berekende waarden zoals verbruik staan alleen op Mijn scherm. AutoCAN vraagt ze {intervalLabel} aan de auto; dat stel je in bij Instellingen.', { intervalLabel: intervalLabel(intervalMs, false) }) }} /></p></div>
      <div class="actions">
        ${expert && html`<select class="inp" style="width:auto;height:40px" value=${String(intervalMs)} aria-label=${t('Interval')} onChange=${(e) => changeInterval(Number(e.currentTarget.value))}>
          ${INTERVALS.map((ms) => html`<option value=${ms}>${intervalLabel(ms, true)}</option>`)}
        </select>`}
        <${AsyncBtn} icon="flag" disabled=${!connected} title=${t('Markeer dit moment om het later terug te vinden')} onClick=${bookmark}>${t('Markeer')}<//>
        ${live.running ? html`<${AsyncBtn} icon="stop" onClick=${stop}>${t('Stop')}<//>`
          : html`<${AsyncBtn} kind="primary" icon="play" onClick=${start} disabled=${!connected || !wanted.length}>${t('Start')}<//>`}
      </div></div>
    ${!connected && html`<${Note} level="info" title=${t('Geen adapter verbonden')}>${t('Waarden komen pas binnen na verbinden.')} <a href="#connect">${t('Naar Verbinden ›')}</a><//>`}
    ${stale && html`<${Note} level="warn" title=${t('Geen nieuwe waarden')}>${t('Al enkele seconden geen antwoord. Staat het contact aan? Een trage adapter? Zet het interval lager.')}<//>`}
    ${live.running && s && s.conn && s.conn.adapter && (s.conn.adapter.capabilities || []).includes('exclusive_monitor') && s.monitor && s.monitor.running &&
      html`<${Note} level="info">${t('Deze adapter kan niet tegelijk meelezen en vragen: het meelezen pauzeert telkens kort.')}<//>`}

    <${Card} title=${t('Grafiek')} icon="activity" sub=${t('Pauzeer, zoom en lees af met de aanwijzer')}>
      ${series.length ? html`<${ValueGraph} series=${series} />
        <div class="legend-row" style="margin-top:8px">${series.map((x) => html`<span key=${x.key}><i style=${`background:${x.colour}`}></i>${x.label}</span>`)}</div>
        <${Numbers} head=${[t('Waarde'), t('Nu'), t('Laagste'), t('Hoogste')]} rows=${series.map((x) => { const sr = liveSeries.get(x.key); return [x.label, `${autoNum(sr.last.value)} ${sr.last.unit || ''}`, autoNum(sr.min), autoNum(sr.max)]; })} />`
        : html`<div class="small muted" style="height:80px;display:grid;place-items:center;text-align:center">${live.running ? t('Tik op een waarde hieronder en kies “In grafiek”.') : t('Druk op Start om de grafiek te zien.')}</div>`}
    <//>

    <${Card} title=${t('Lijst met waarden')} icon="list" flush sub=${keys.length ? t('{v} waarden · tik voor uitleg', { v: term ? t('{length} van {length2}', { length: shownKeys.length, length2: keys.length }) : keys.length }) : null}
      actions=${keys.length > 0 && !live.running && html`<${Btn} sm kind="ghost" icon="trash" onClick=${clearLive}>${t('Wis')}<//>`}>
      ${keys.length > 0 && html`<p class="small muted" id="verdict-tally" style="margin:6px 16px 0">${tally.afwijkend ? html`<b class="c-warn">${tally.afwijkend} ${tally.afwijkend === 1 ? t('waarde is') : t('waarden zijn')} ${t('afwijkend')}</b> · ` : ''}${tally.normaal} ${tally.normaal === 1 ? t('ziet er normaal uit') : t('zien er normaal uit')}${expert ? t(' · {onbekend} zonder oordeel (geen richtwaarde of de situatie is niet bekend). Richtwaarden gelden voor een gezonde auto en zijn geen grenzen van de fabrikant.', { onbekend: tally.onbekend }) : '.'}</p>`}
      ${(keys.length > 0 || term) && html`<div style="margin:8px 16px 0"><${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek een waarde: motor, accu, snelheid…')} label=${t('Zoek in de waarden')} /></div>`}
      ${keys.length && !shownKeys.length ? html`<${Empty} icon="search" title=${t('Niets gevonden')} action=${html`<${Btn} kind="primary" onClick=${() => setQ('')}>${t('Toon alle waarden')}<//>`}>${t('Geen waarde past bij')} “${q.trim()}”. ${t('Waarden die je auto niet geeft, staan hier niet')}.<//>`
        : keys.length ? html`<div class="list" style="margin-top:8px">${shownKeys.map((k) => html`<${ValueRow} key=${k} k=${k} meta=${meta} batt=${batt}
          inChart=${chartList.includes(k)} toggleChart=${toggleChart} colour=${colourOf(k)} now=${now} assessor=${assessor} vals=${vals} />`)}</div>`
        : html`<${Empty} icon="activity" title=${t('Nog geen waarden')}>${connected ? t('Druk op Start. Welke waarden dat zijn kies je bij Mijn scherm.') : t('Verbind een adapter en druk op Start.')}<//>`}
    <//>
    <${DpfCard} fuel=${assessor.fuel} assessor=${assessor} vals=${vals} byPid=${meta.byPid} />
    <${MfrValues} expert=${expert} />
    ${expert && html`<${CustomPids} />`}
  </div>`;
}
