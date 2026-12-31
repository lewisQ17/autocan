// Tunen > Pro-editor: spreadsheet-style table editing for tuners. Selection ranges, set/add/multiply/percent, fill, interpolate,
// smooth, Excel copy/paste, undo/redo, map packs, 3D surface, 2D graph and a compare view over several images.
// All calculating happens on the server in an in-memory session (/api/tune/pro/editor/*); this component only shows it. The result is
// a list of edits that goes through the existing POST /api/tune/check and POST /api/tune/apply (human-only there). No new write path.
// The names live in names.js (PRO_EDITOR).
import { html, useState, useEffect, useRef, useMemo, useCallback } from '../../../lib.js';
import { Card, Btn, AsyncBtn, Seg, Note, Empty, Field } from '../../../ui.js';
import { get, post, errText, toast } from '../../../api.js';
import { fmt, decimalsFor, heatT, heatMix, minMax, cellKey, nearlyEqual } from '../pure.js';
import { Surface3D, Graph2D } from './surface3d.js';
import { keyAction, stepSize } from '../tt/logic.js';

import { PRO_EDITOR } from '../../../names.js';
import { t, tn } from '../../../i18n.js';
export const { OP_NAMES, PRO_CHECKED, AXIS_READONLY, AXIS_RULES } = PRO_EDITOR;
const B = '/api/tune/pro/editor';

export const PRO = {
  packs: (image, def) => get(`${B}/packs?image=${encodeURIComponent(image)}&def=${encodeURIComponent(def)}`),
  start: (body) => post(`${B}/sessions`, body),
  op: (id, body) => post(`${B}/sessions/${id}/op`, body),
  undo: (id) => post(`${B}/sessions/${id}/undo`, {}),
  redo: (id) => post(`${B}/sessions/${id}/redo`, {}),
  reset: (id, table) => post(`${B}/sessions/${id}/reset`, table ? { table } : {}),
  copy: (id, table, sel) => post(`${B}/sessions/${id}/copy`, { table, sel }),
  editset: (id) => get(`${B}/sessions/${id}/editset`),
  check: (id, profile, confirmAxis) => post(`${B}/sessions/${id}/check`, { ...(profile ? { profile } : {}), ...(confirmAxis ? { confirm_axis: true } : {}) }),
  axis: (id, table, axis, index, value) => post(`${B}/sessions/${id}/axis`, { table, axis, index, value }),
  compare: (def, table, images, ref = 0) => get(`${B}/compare?def=${encodeURIComponent(def)}&table=${encodeURIComponent(table)}&images=${images.map(encodeURIComponent).join(',')}&ref=${ref}`),
};

/** {r0,c0,r1,c1} from an anchor and a cursor cell, corners in any order. */
export function selRect(a, b) {
  if (!a) return null;
  const c = b || a;
  return { r0: Math.min(a.r, c.r), c0: Math.min(a.c, c.c), r1: Math.max(a.r, c.r), c1: Math.max(a.c, c.c) };
}
export const inSel = (s, r, c) => !!s && r >= s.r0 && r <= s.r1 && c >= s.c0 && c <= s.c1;
export const selCount = (s) => (s ? (s.r1 - s.r0 + 1) * (s.c1 - s.c0 + 1) : 0);
/** Percent change text, null when the reference is 0. */
export const pctOf = (v, ref) => (ref === 0 || !Number.isFinite(ref) ? null : ((v - ref) / Math.abs(ref)) * 100);
export const pctLabel = (p) => (p == null ? '—' : `${p > 0 ? '+' : p < 0 ? '−' : ''}${fmt(Math.abs(p), 1)} %`);
/** Row or column of the working values as a graph series pair (now vs image). */
export function lineOf(values, base, kind, idx) {
  const pick = (m) => (kind === 'row' ? m[idx] : m.map((r) => r[idx]));
  return [{ label: t('nu'), values: pick(values) }, { label: t('in beeld'), values: pick(base) }];
}

const num = (s) => { const t = String(s).trim().replace(',', '.'); return t !== '' && Number.isFinite(Number(t)) ? Number(t) : null; };

// ---------------------------------------------------------------- the grid
function ProGrid({ tv, sel, onSelect, onPaste, onCopy, disabled, onStep, onSet, onUndo, onRedo }) {
  const { values, base } = tv;
  const rows = values.length, cols = rows ? values[0].length : 0;
  const dec = useMemo(() => decimalsFor(values), [values]);
  const [lo, hi] = useMemo(() => minMax(values), [values]);
  const anchor = useRef(null);
  const [typed, setTyped] = useState('');
  const down = useRef(false);
  const ax = (a, n) => (a && a.length === n ? a.map((v) => fmt(v, decimalsFor([a]))) : Array.from({ length: n }, (_, i) => String(i + 1)));
  const xl = ax(tv.x, cols), yl = ax(tv.y, rows);
  const pick = (r, c, extend) => { if (!extend || !anchor.current) anchor.current = { r, c }; onSelect(selRect(anchor.current, { r, c })); };
  const onKey = (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'c') { e.preventDefault(); onCopy(); return; }
    const a = keyAction(e, typed);
    if (a && (a.type === 'undo' || a.type === 'redo')) { e.preventDefault(); (a.type === 'undo' ? onUndo : onRedo)(); return; }
    if (a && sel && !disabled) {
      e.preventDefault();
      if (a.type === 'step') onStep(a.sign * stepSize(dec, a.coarse));
      else if (a.type === 'type') setTyped(a.text);
      else if (a.type === 'cancel') setTyped('');
      else { const v = num(typed); if (v != null) onSet(v); setTyped(''); }
      return;
    }
    const d = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (!d || !sel) return;
    e.preventDefault();
    const cur = { r: e.shiftKey ? (sel.r0 === anchor.current?.r ? sel.r1 : sel.r0) : sel.r0, c: e.shiftKey ? (sel.c0 === anchor.current?.c ? sel.c1 : sel.c0) : sel.c0 };
    const r = Math.max(0, Math.min(rows - 1, cur.r + d[0])), c = Math.max(0, Math.min(cols - 1, cur.c + d[1]));
    pick(r, c, e.shiftKey);
  };
  return html`<div class="tn-grid-wrap" style="overflow:auto;max-height:420px" tabIndex="0" onKeyDown=${onKey} data-pro-grid
      onPaste=${(e) => { const t = e.clipboardData && e.clipboardData.getData('text'); if (t && !disabled) { e.preventDefault(); onPaste(t); } }}
      onMouseUp=${() => { down.current = false; }} aria-label=${t('Tabel. Pijltjes verplaatsen, shift selecteert, ctrl+c kopieert, ctrl+v plakt.')}>
    ${typed && html`<p class="small" role="status" style="margin:0 0 4px">${t('Nieuwe waarde: {v} (Enter zet, Esc annuleert)', { v: typed })}</p>`}
    <table class="tn-grid" style="border-collapse:collapse;font-variant-numeric:tabular-nums">
      <thead><tr><th></th>${xl.map((l, c) => html`<th key=${c} class="small muted" style="padding:2px 6px;text-align:right">${l}</th>`)}</tr></thead>
      <tbody>${values.map((row, r) => html`<tr key=${r}><th class="small muted" style="padding:2px 6px;text-align:right">${yl[r]}</th>
        ${row.map((v, c) => {
          const ht = heatT(v, lo, hi), on = inSel(sel, r, c), changed = !nearlyEqual(v, base[r][c]);
          return html`<td key=${c} data-rc=${cellKey(r, c)} data-changed=${changed ? '1' : '0'}
            style=${`padding:3px 8px;text-align:right;cursor:cell;user-select:none;background:color-mix(in srgb, var(--accent, #3b82f6) ${heatMix(ht)}%, transparent);${on ? 'outline:2px solid var(--accent, #3b82f6);outline-offset:-2px;' : ''}${changed ? 'text-decoration:underline;' : ''}`}
            title=${changed ? t('Was {v}', { v: fmt(base[r][c], dec) }) : ''}
            onMouseDown=${(e) => { down.current = true; pick(r, c, e.shiftKey); }}
            onMouseEnter=${() => { if (down.current) pick(r, c, true); }}>${fmt(v, dec)}${changed ? html`<sup class="small"> ${pctLabel(pctOf(v, base[r][c]))}</sup>` : ''}</td>`;
        })}</tr>`)}</tbody>
    </table>
  </div>`;
}

// ---------------------------------------------------------------- compare over N images
export function CompareView({ def, table, images, onClose }) {
  const [pick, setPick] = useState(() => images.slice(0, 3).map((i) => i.id));
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [mode, setMode] = useState('pct');
  useEffect(() => {
    if (!pick.length) { setData(null); return undefined; }
    let alive = true;
    PRO.compare(def, table, pick, 0).then((r) => { if (alive) { setData(r); setErr(null); } }).catch((e) => { if (alive) setErr(e); });
    return () => { alive = false; };
  }, [def, table, pick.join(',')]);
  const toggle = (id) => setPick((p) => (p.includes(id) ? p.filter((x) => x !== id) : p.length < 8 ? [...p, id] : p));
  return html`<div class="stack" data-pro-compare>
    <div class="row wrap" style="gap:10px">${images.map((i) => html`<label class="check" key=${i.id}><input type="checkbox" checked=${pick.includes(i.id)} onChange=${() => toggle(i.id)} /> ${i.label || 'Beeld'}${i.stock ? ' (stock)' : ''}</label>`)}</div>
    <${Seg} label=${t('Weergave')} value=${mode} onChange=${setMode} options=${[{ value: 'pct', label: t('Verschil %') }, { value: 'abs', label: t('Verschil absoluut') }, { value: 'val', label: t('Waarden') }]} />
    <p class="small muted" style="margin:0">${t('Het eerste gekozen beeld is de referentie. Een percentage van 0 bestaat niet en toont een streepje.')}</p>
    ${err && html`<${Note} level="warn">${errText(err)}<//>`}
    ${data && data.items.map((it, k) => html`<${Card} key=${it.image + k} title=${k === 0 ? t('{label} (referentie)', { label: it.label }) : it.label} sub=${`${tn('{n} cel anders', '{n} cellen anders', it.changed_cells)}${it.max_pct != null ? ` · ${t('max {max} · min {min}', { max: pctLabel(it.max_pct), min: pctLabel(it.min_pct) })}` : ''}`}>
      <div style="overflow:auto"><table class="tn-grid" style="border-collapse:collapse"><tbody>${it.values.map((row, r) => html`<tr key=${r}>${row.map((v, c) => {
        const p = it.delta_pct[r][c], a = it.delta_abs[r][c];
        const text = mode === 'val' ? fmt(v, 2) : mode === 'abs' ? (Math.abs(a) < 1e-9 ? '0' : `${a > 0 ? '+' : '−'}${fmt(Math.abs(a), 2)}`) : (p == null ? (Math.abs(a) < 1e-9 ? '0' : '—') : pctLabel(p));
        return html`<td key=${c} style=${`padding:3px 8px;text-align:right;${Math.abs(a) > 1e-9 && mode !== 'val' ? 'text-decoration:underline;' : ''}`}>${text}</td>`;
      })}</tr>`)}</tbody></table></div>
    <//>`)}
    ${onClose && html`<${Btn} kind="ghost" sm onClick=${onClose}>${t('Sluiten')}<//>`}
  </div>`;
}

// ---------------------------------------------------------------- axis points
/** One axis as a row of number fields (editable) or as plain text with the reason (read-only). A changed point is underlined and
 * shows the stock value; the server keeps the axis strictly increasing and the apply check limits each point to +-10 % of stock. */
export function AxisRow({ label, which, values, base, editable, reason, onSet }) {
  const [draft, setDraft] = useState({});
  useEffect(() => setDraft({}), [(values || []).join('|')]);
  if (!values || !values.length) return null;
  const dec = decimalsFor([values]);
  const commit = (i) => {
    if (draft[i] == null) return;
    const v = num(draft[i]);
    if (v == null) { toast('warn', t('Typ een getal, bijvoorbeeld 2500.')); return; }
    if (nearlyEqual(v, values[i])) { setDraft((d) => ({ ...d, [i]: undefined })); return; }
    onSet(which, i, v);
  };
  return html`<div class="stack" style="gap:4px" data-pro-axis=${which} data-editable=${editable ? '1' : '0'}>
    <span class="small"><b>${label}</b> ${editable ? html`<span class="muted">${t('aanpasbaar, de as moet oplopen')}</span>` : html`<span class="muted">${t('alleen-lezen: {reden}', { reden: reason || t(AXIS_READONLY) })}</span>`}</span>
    <div class="row wrap" style="gap:4px">${values.map((v, i) => {
      const changed = base && base[i] != null && !nearlyEqual(v, base[i]);
      return editable
        ? html`<input key=${i} class="inp num" style=${`width:6.5em;${changed ? 'text-decoration:underline;' : ''}`} inputmode="decimal" aria-label=${t('{label} punt {n}', { label, n: i + 1 })}
            title=${changed ? t('Was {v}', { v: fmt(base[i], dec) }) : ''} value=${draft[i] != null ? draft[i] : fmt(v, dec)}
            onInput=${(e) => setDraft({ ...draft, [i]: e.currentTarget.value })} onBlur=${() => commit(i)}
            onKeyDown=${(e) => { if (e.key === 'Enter') { e.preventDefault(); commit(i); } }} />`
        : html`<span key=${i} class="small" style="min-width:3em;text-align:right">${fmt(v, dec)}</span>`;
    })}</div>
  </div>`;
}

// ---------------------------------------------------------------- the editor
/** props: image, def (ids), tables (names to start with) or pack (id), images (list, for the compare view), profile (the limits profile
 * the check and the apply are measured against; without one the backend uses the saved profile, "standaard" = no change allowed), onApplied(newImage). */
export function ProEditor({ image, def, tables, pack, images = [], profile, onApplied }) {
  const [sess, setSess] = useState(null);
  const [err, setErr] = useState(null);
  const [name, setName] = useState(null);
  const [sel, setSel] = useState(null);
  const [view, setView] = useState('tabel');
  const [op, setOp] = useState('add_pct');
  const [val, setVal] = useState('5');
  const [dir, setDir] = useState('down');
  const [useAxis, setUseAxis] = useState(true);
  const [applyToPack, setApplyToPack] = useState(false);
  const [kernel, setKernel] = useState('binomial3');
  const [iters, setIters] = useState('1');
  const [issues, setIssues] = useState(null);
  const [lineKind, setLineKind] = useState('row');
  const [checkedOk, setCheckedOk] = useState(false);
  const [axisOk, setAxisOk] = useState(false);
  const [axisNeeds, setAxisNeeds] = useState(false);
  const [pasteMode, setPasteMode] = useState('replace');
  const [from, setFrom] = useState('');
  useEffect(() => {
    let alive = true;
    setSess(null); setErr(null);
    PRO.start({ image, def, ...(pack ? { pack } : { tables }) }).then((s) => { if (alive) { setSess(s); setName(Object.keys(s.tables)[0]); } }).catch((e) => { if (alive) setErr(e); });
    return () => { alive = false; };
  }, [image, def, pack, (tables || []).join('|')]);
  const tv = sess && name ? sess.tables[name] : null;
  const run = useCallback(async (opName, params) => {
    try {
      const names = Object.keys(sess.tables).filter((n) => sess.tables[n].editable);
      const body = { op: opName, sel, params, ...(applyToPack && names.length > 1 ? { tables: names } : { table: name }) };
      setSess(await PRO.op(sess.id, body)); setIssues(null); setCheckedOk(false);
    } catch (e) { toast('error', errText(e)); }
  }, [sess, sel, name, applyToPack]);
  const doCopy = useCallback(async () => {
    if (!sess) return;
    try {
      const r = await PRO.copy(sess.id, name, sel || null);              // no selection: the whole table
      if (navigator.clipboard) await navigator.clipboard.writeText(r.tsv);
      toast('ok', t('{rows} × {cols} cellen gekopieerd', { rows: r.rows, cols: r.cols }));
    } catch (e) { toast('error', errText(e)); }
  }, [sess, sel, name]);
  if (err) return html`<${Note} level="warn" title=${t('De editor kon niet starten')}>${errText(err)}<//>`;
  if (!sess || !tv) return html`<div class="prog ind"><i></i></div>`;
  const names = Object.keys(sess.tables);
  const axisPoints = (t) => Object.values(sess.tables[t].axis_changed || {}).reduce((n, a) => n + a.length, 0);
  const axisTotal = names.reduce((n, t) => n + axisPoints(t), 0);
  const total = names.reduce((n, t) => n + sess.tables[t].changed, 0) + axisTotal;
  const setAxis = async (which, index, value) => {
    try { setSess(await PRO.axis(sess.id, name, which, index, value)); setIssues(null); setCheckedOk(false); setAxisOk(false); }
    catch (e) { toast('error', errText(e)); }
  };
  const submit = () => {
    if (op === 'fill') return run('fill', { direction: dir });
    if (op === 'interp_rows' || op === 'interp_cols' || op === 'interp_bilinear') return run(op, { use_axis: useAxis });
    if (op === 'smooth') return run('smooth', { kernel, iterations: Number(iters) || 1 });
    const v = num(val);
    if (v == null) { toast('warn', t('Typ een getal, bijvoorbeeld 12,5.')); return undefined; }
    return run(op, { value: v });
  };
  const needsValue = ['set', 'add', 'multiply', 'add_pct'].includes(op);
  // The range check always runs before a new image is made: blocking issues stop it, warnings are shown first and need a second click.
  const checkIt = async () => {
    try {
      const r = await PRO.check(sess.id, profile, axisOk);
      setIssues(r.issues || []); setAxisNeeds(!!r.axis_needs_confirm); setCheckedOk(true);
      return r;
    } catch (e) { toast('error', errText(e)); return null; }
  };
  const applyIt = async () => {
    if (!checkedOk) {
      const r = await checkIt();
      if (!r) return;
      if ((r.issues || []).some((i) => i.severity === 'blok' && i.rule !== 'T3-as-bevestig')) { toast('warn', t('De grenscontrole blokkeert dit. Bekijk de punten hieronder.')); return; }
      if ((r.issues || []).length || r.axis_needs_confirm) { toast('info', t('Bekijk eerst de opmerkingen van de grenscontrole; klik daarna opnieuw.')); return; }
    }
    if (axisNeeds && !axisOk) { toast('warn', t('Bevestig eerst de aswijziging.')); return; }
    try {
      const es = await PRO.editset(sess.id);
      const body = { image, def, edits: es.edits, ...(profile ? { profile } : {}), ...(es.axis_edits && es.axis_edits.length ? { axis_edits: es.axis_edits } : {}), ...(axisOk ? { confirm_axis: true } : {}) };
      const r = await post('/api/tune/apply', body, { timeout: 60000 });
      toast('ok', t('Nieuw beeld opgeslagen. Er is niets naar de auto geschreven.'));
      if (onApplied) onApplied(r.image || r);
    } catch (e) { toast('error', errText(e)); }
  };
  const act = async (fn) => { try { setSess(await fn()); setIssues(null); setCheckedOk(false); } catch (e) { toast('error', errText(e)); } };
  const lineIdx = sel ? (lineKind === 'row' ? sel.r0 : sel.c0) : 0;
  return html`<div class="stack" data-pro-editor>
    <${Note} level="info">${t(PRO_CHECKED)}<//>
    ${names.length > 1 && html`<div class="row wrap" style="gap:6px" role="tablist" aria-label=${t('Tabellen in dit pakket')}>${names.map((n) => html`<${Btn} key=${n} sm kind=${n === name ? 'primary' : 'ghost'} onClick=${() => { setName(n); setSel(null); }}>${n}${sess.tables[n].changed ? ` (${sess.tables[n].changed})` : ''}<//>`)}</div>`}
    <${Seg} label=${t('Weergave')} value=${view} onChange=${setView} options=${[{ value: 'tabel', label: t('Tabel') }, { value: '3d', label: t('3D') }, { value: 'grafiek', label: t('Grafiek') }, ...(images.length > 1 ? [{ value: 'vergelijk', label: t('Vergelijk beelden') }] : [])]} />
    ${!tv.editable && html`<${Note} level="warn">${tv.reason || t('Deze tabel is alleen-lezen.')}<//>`}
    ${view === 'tabel' && (tv.x || tv.y) && html`<div class="stack" style="gap:8px" data-pro-axes>
      <${AxisRow} label=${t('X-as (kolommen)')} which="x" values=${tv.x} base=${tv.x_base} editable=${tv.x_editable && tv.editable} reason=${tv.x_reason} onSet=${setAxis} />
      <${AxisRow} label=${t('Y-as (rijen)')} which="y" values=${tv.y} base=${tv.y_base} editable=${tv.y_editable && tv.editable} reason=${tv.y_reason} onSet=${setAxis} />
      ${(tv.x_editable || tv.y_editable) && html`<p class="small muted" style="margin:0">${t(AXIS_RULES)}</p>`}
    </div>`}
    ${view === 'tabel' && html`<${ProGrid} tv=${tv} sel=${sel} onSelect=${setSel} onCopy=${doCopy} disabled=${!tv.editable}
      onStep=${(v) => run('add', { value: v })} onSet=${(v) => run('set', { value: v })} onUndo=${() => act(() => PRO.undo(sess.id))} onRedo=${() => act(() => PRO.redo(sess.id))}
      onPaste=${(t) => (pasteMode === 'replace' ? run('paste', { text: t, row: sel ? sel.r0 : 0, col: sel ? sel.c0 : 0 }) : run('paste_special', { text: t, mode: pasteMode, row: sel ? sel.r0 : 0, col: sel ? sel.c0 : 0 }))} />`}
    ${view === '3d' && html`<${Surface3D} values=${tv.values} unit=${tv.unit || ''} />`}
    ${view === 'grafiek' && html`<div class="stack"><${Seg} label=${t('Rij of kolom')} value=${lineKind} onChange=${setLineKind} options=${[{ value: 'row', label: t('Rij') }, { value: 'col', label: t('Kolom') }]} />
      <${Graph2D} series=${lineOf(tv.values, tv.base, lineKind, Math.min(lineIdx, (lineKind === 'row' ? tv.values.length : tv.values[0].length) - 1))}
        xs=${lineKind === 'row' ? tv.x || tv.values[0].map((_, i) => i + 1) : tv.y || tv.values.map((_, i) => i + 1)} />
      <p class="small muted" style="margin:0">${t('Kies in Tabel een cel; de grafiek toont de rij of kolom van die cel.')}</p></div>`}
    ${view === 'vergelijk' && html`<${CompareView} def=${def} table=${name} images=${images} />`}
    ${view !== 'vergelijk' && html`<${Card} title=${t('Bewerking')} sub=${sel ? t('{n} cellen geselecteerd', { n: selCount(sel) }) : t('Geen selectie: de hele tabel')}>
      <div class="row wrap" style="gap:8px;align-items:end">
        <${Field} label=${t('Wat')}><select class="inp" value=${op} onChange=${(e) => setOp(e.currentTarget.value)} aria-label=${t('Bewerking')}>
          ${Object.keys(OP_NAMES).filter((k) => k !== 'paste').map((k) => html`<option key=${k} value=${k}>${t(OP_NAMES[k])}</option>`)}</select><//>
        ${needsValue && html`<${Field} label=${op === 'add_pct' ? 'Procent' : op === 'multiply' ? 'Factor' : 'Waarde'}><input class="inp" inputmode="decimal" value=${val} onInput=${(e) => setVal(e.currentTarget.value)} aria-label=${t('Waarde')} /><//>`}
        ${op === 'fill' && html`<${Field} label=${t('Richting')}><select class="inp" value=${dir} onChange=${(e) => setDir(e.currentTarget.value)} aria-label=${t('Richting')}>
          <option value="down">${t('Naar onder (eerste rij)')}</option><option value="up">${t('Naar boven (laatste rij)')}</option><option value="right">${t('Naar rechts (eerste kolom)')}</option><option value="left">${t('Naar links (laatste kolom)')}</option></select><//>`}
        ${op.startsWith('interp') && html`<label class="check"><input type="checkbox" checked=${useAxis} onChange=${(e) => setUseAxis(e.currentTarget.checked)} /> ${t('Reken met de aswaarden')}</label>`}
        ${op === 'smooth' && html`<${Field} label=${t('Kernel')}><select class="inp" value=${kernel} onChange=${(e) => setKernel(e.currentTarget.value)} aria-label=${t('Kernel')}><option value="binomial3">${t('Zacht (1-2-1)')}</option><option value="box3">${t('Gemiddelde 3')}</option><option value="binomial5">${t('Breed (1-4-6-4-1)')}</option></select><//>
          <${Field} label=${t('Herhalingen')}><input class="inp" inputmode="numeric" value=${iters} onInput=${(e) => setIters(e.currentTarget.value)} aria-label=${t('Herhalingen')} style="width:5em" /><//>`}
        <${Btn} kind="primary" onClick=${submit} disabled=${!tv.editable}>${t('Toepassen')}<//>
      </div>
      ${names.length > 1 && html`<label class="check"><input type="checkbox" checked=${applyToPack} onChange=${(e) => setApplyToPack(e.currentTarget.checked)} /> ${t('Op alle {n} tabellen van dit pakket tegelijk', { n: names.length })}</label>`}
      <div class="row wrap" style="gap:8px;margin-top:8px;align-items:center"><span class="small muted">${t('Plakken in de tabel')}</span>
        <${Seg} label=${t('Plakken in de tabel')} value=${pasteMode} onChange=${setPasteMode} options=${[{ value: 'replace', label: t('Vervangen') }, { value: 'add', label: t('Optellen') }, { value: 'multiply', label: t('Vermenigvuldigen') }, { value: 'percent', label: t('Procent') }]} /></div>
      ${images.length > 1 && html`<div class="row wrap" style="gap:8px;margin-top:8px;align-items:flex-end">
        <${Field} label=${t('Neem over uit')}><select class="inp" value=${from} onChange=${(e) => setFrom(e.currentTarget.value)} aria-label=${t('Neem over uit')}><option value="">${t('Kies een beeld')}</option>
          ${images.filter((i) => i.id !== image).map((i) => html`<option key=${i.id} value=${i.id}>${i.label || t('Beeld')}${i.stock ? ' (stock)' : ''}</option>`)}</select><//>
        <${Btn} sm disabled=${!from || !tv.editable} onClick=${async () => { try { setSess(await PRO.op(sess.id, { op: 'take', table: name, image: from })); setIssues(null); setCheckedOk(false); } catch (e) { toast('error', errText(e)); } }}>${t('Neem deze tabel over')}<//></div>`}
      <div class="row wrap" style="gap:6px;margin-top:8px">
        <${Btn} sm kind="ghost" icon="undo" onClick=${() => act(() => PRO.undo(sess.id))} disabled=${!sess.can_undo}>${t('Ongedaan')}<//>
        <${Btn} sm kind="ghost" icon="redo" onClick=${() => act(() => PRO.redo(sess.id))} disabled=${!sess.can_redo}>${t('Opnieuw')}<//>
        <${Btn} sm kind="ghost" onClick=${doCopy} title=${sel ? t('Kopieer de selectie') : t('Geen selectie: kopieer de hele tabel')}>${sel ? t('Kopieer (Excel)') : t('Kopieer tabel (Excel)')}<//>
        <${Btn} sm kind="ghost" onClick=${() => act(() => PRO.reset(sess.id, name))}>${t('Tabel terugzetten')}<//>
      </div>
    <//>`}
    <${Card} title=${t('Controleren en toepassen')} sub=${t('{cellen} in {tabellen}', { cellen: axisTotal ? t('{n} gewijzigde cellen en {m} aspunten', { n: total - axisTotal, m: axisTotal }) : tn('{n} gewijzigde cel', '{n} gewijzigde cellen', total - axisTotal), tabellen: tn('{n} tabel', '{n} tabellen', names.filter((n) => sess.tables[n].changed || axisPoints(n)).length) })}>
      <div class="row wrap" style="gap:8px"><${AsyncBtn} onClick=${checkIt} disabled=${!total}>${t('Controleer grenzen')}<//>
        <${AsyncBtn} kind="primary" onClick=${applyIt} disabled=${!total || (issues || []).some((i) => i.severity === 'blok' && i.rule !== 'T3-as-bevestig')}>${checkedOk ? t('Maak nieuw beeld') : t('Controleer en maak nieuw beeld')}<//></div>
      ${axisNeeds && html`<label class="check" data-pro-axis-confirm style="margin-top:8px"><input type="checkbox" checked=${axisOk} onChange=${(e) => { setAxisOk(e.currentTarget.checked); setCheckedOk(false); }} />
        ${t('Ik heb de aswijziging nagekeken: een aspunt verschuift meer dan 10 % van stock. Dat verandert waar elke waarde van de tabel geldt.')}</label>`}
      ${issues && (issues.length ? html`<ul class="small" style="margin:8px 0 0;padding-left:18px">${issues.map((i, k) => html`<li key=${k}><b>${i.severity === 'blok' ? t('Geblokkeerd') : t('Let op')}</b> ${i.table ? `(${i.table}) ` : ''}${i.message}</li>`)}</ul>` : html`<p class="small" style="margin:8px 0 0">${t('Geen bezwaren van de grenscontrole. Dat zegt niets over of de wijziging goed is voor de motor.')}</p>`)}
    <//>
  </div>`;
}
export default ProEditor;
