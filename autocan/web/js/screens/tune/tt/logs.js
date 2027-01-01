// Tunen > Logs, under the chosen log: look at it (zoom, read-out, play, notes, filter, own channels), a scatter plot, a second log
// next to it with a time shift, and the log in the axes of a table (histogram, active cell, lambda correction).
// Line colours are the chart colours of the rest of the app; one panel per unit, never two y-axes.
import { html, useState, useEffect, useRef } from '../../../lib.js';
import uPlot from '../../../../vendor/uPlot.esm.js';
import { Card, Btn, AsyncBtn, Seg, Note, Field, Disclosure, useConfirm } from '../../../ui.js';
import { CHART_COLORS } from '../../../format.js';
import { TT } from './api.js';
import { activeCell, indexAt, shiftMerge, scatterPoints, guessColumn, toNumber, partner } from './logic.js';
import { T, useSel, useProfile, refreshTune, setSel, toast, errText } from '../common.js';
import { fmt, decimalsFor, heatT, heatMix, minMax } from '../pure.js';
import { t, tn } from '../../../i18n.js';

const css = (n, fb) => { try { return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb; } catch { return fb; } };
const show = (v) => (v == null ? '—' : fmt(v, Math.abs(v) >= 100 ? 0 : 2));

const ids = new WeakMap();
let lastId = 0;
const idOf = (o) => { if (!o) return 0; if (!ids.has(o)) ids.set(o, ++lastId); return ids.get(o); };

/** One chart: x values, lines [{label, values, colour}], drag to zoom, a mark at the read-out time.
 * `sig` names the data: the chart is only rebuilt when it changes, not on every move of the read-out. */
function Lines({ sig, x, lines, mark, onHover, onZoom, height = 140 }) {
  const box = useRef(null);
  const chart = useRef(null);
  const cb = useRef({});
  cb.current = { onHover, onZoom, mark };
  useEffect(() => {
    const el = box.current;
    if (!el) return undefined;
    const axis = { stroke: css('--text-3', '#8592aa'), grid: { stroke: css('--line', 'rgba(165,190,235,.11)'), width: 1 }, ticks: { show: false }, font: '11px -apple-system, system-ui, sans-serif' };
    const u = new uPlot({
      width: Math.max(160, el.clientWidth), height, legend: { show: false }, cursor: { drag: { x: !!onZoom, y: false, setScale: false } },
      scales: { x: { time: false } },
      axes: [{ ...axis, values: (s, v) => v.map((n) => `${Math.round(n * 10) / 10} s`) }, { ...axis, size: 50 }],
      series: [{}, ...lines.map((l) => ({ label: l.label, stroke: l.colour, width: 2, spanGaps: true, points: { show: false } }))],
      hooks: {
        setCursor: [(s) => { const i = s.cursor.idx; if (i != null && s.cursor.left >= 0 && cb.current.onHover) cb.current.onHover(x[i]); }],
        setSelect: [(s) => { if (s.select.width > 4 && cb.current.onZoom) cb.current.onZoom([s.posToVal(s.select.left, 'x'), s.posToVal(s.select.left + s.select.width, 'x')]); }],
        draw: [(s) => {
          const m = cb.current.mark;
          if (m == null || m < s.scales.x.min || m > s.scales.x.max) return;
          s.ctx.save(); s.ctx.fillStyle = css('--text', '#fff'); s.ctx.fillRect(s.valToPos(m, 'x', true), s.bbox.top, 1.5, s.bbox.height); s.ctx.restore();
        }],
      },
    }, [x, ...lines.map((l) => l.values)], el);
    chart.current = u;
    const ro = new ResizeObserver(() => { if (el.clientWidth > 0 && Math.abs(el.clientWidth - u.width) > 2) u.setSize({ width: el.clientWidth, height }); });
    ro.observe(el);
    return () => { ro.disconnect(); u.destroy(); chart.current = null; };
  }, [sig, height]);
  useEffect(() => { if (chart.current) chart.current.redraw(false, false); }, [mark]);
  return html`<div class="chart-wrap" style=${`height:${height}px`} ref=${box}></div>`;
}

const Legend = ({ lines, unit }) => html`<div class="chart-h">${lines.map((l) => html`<span class="chart-s" key=${l.label}><i style=${`background:${l.colour}`}></i><span class="ellipsis">${l.label}</span></span>`)}<span class="chart-u">${unit}</span></div>`;

const Pick = ({ label, value, onChange, options, none }) => html`<${Field} label=${label}><select class="inp" value=${value || ''} onChange=${(e) => onChange(e.currentTarget.value)} aria-label=${label}>
  ${none != null && html`<option value="">${none}</option>`}${options.map((o) => html`<option key=${o} value=${o}>${o}</option>`)}</select><//>`;

function Scatter({ data }) {
  const cols = data.columns;
  const [x, setX] = useState(cols.includes('rpm') ? 'rpm' : cols[0]);
  const [y, setY] = useState(cols.includes('load') ? 'load' : cols[1] || cols[0]);
  const [z, setZ] = useState('');
  const ref = useRef(null);
  const at = (c) => data.columns.indexOf(c) + 1;
  const pts = scatterPoints(data.rows, at(cols.includes(x) ? x : cols[0]), at(cols.includes(y) ? y : cols[0]), cols.includes(z) ? at(z) : null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const w = el.clientWidth || 600, h = 260, r = window.devicePixelRatio || 1;
    el.width = w * r; el.height = h * r;
    const g = el.getContext('2d');
    g.scale(r, r);
    const accent = css('--accent', '#52d0c3');
    const px = (v) => 8 + ((v - pts.x[0]) / (pts.x[1] - pts.x[0] || 1)) * (w - 16);
    const py = (v) => h - 8 - ((v - pts.y[0]) / (pts.y[1] - pts.y[0] || 1)) * (h - 16);
    for (const p of pts.pts) {
      g.globalAlpha = p.f == null ? 0.75 : 0.15 + 0.85 * p.f;        // one hue, low = faint, high = full
      g.fillStyle = accent;
      g.beginPath(); g.arc(px(p.x), py(p.y), 3, 0, 6.3); g.fill();
    }
  }, [data, x, y, z]);
  return html`<div class="stack" data-tt-scatter>
    <div class="row wrap" style="gap:8px"><${Pick} label=${t('X-as')} value=${x} onChange=${setX} options=${cols} /><${Pick} label=${t('Y-as')} value=${y} onChange=${setY} options=${cols} />
      <${Pick} label=${t('Kleur')} value=${z} onChange=${setZ} options=${cols} none=${t('Geen')} /></div>
    <canvas ref=${ref} style="width:100%;height:260px;display:block" role="img" aria-label=${t('Puntenwolk van {y} tegen {x}', { x, y })}></canvas>
    <p class="small muted num" style="margin:0">${x}: ${show(pts.pts.length ? pts.x[0] : null)} – ${show(pts.pts.length ? pts.x[1] : null)} · ${y}: ${show(pts.pts.length ? pts.y[0] : null)} – ${show(pts.pts.length ? pts.y[1] : null)}${pts.z && pts.pts.length ? ` · ${z}: ${t('vaag is {lo}, vol is {hi}', { lo: show(pts.z[0]), hi: show(pts.z[1]) })}` : ''}</p>
  </div>`;
}

function Compare({ data, log, logs, onNew }) {
  const cols = data.columns;
  const others = logs.filter((l) => l.id !== log.id);
  const [other, setOther] = useState('');
  const [col, setCol] = useState(cols.includes('rpm') ? 'rpm' : cols[0]);
  const [shift, setShift] = useState('0');
  const [b, setB] = useState(null);
  const c = cols.includes(col) ? col : cols[0];
  const theirs = Object.keys((others.find((l) => l.id === other) || {}).columns || {});
  const c2 = partner(c, theirs);                       // a route of another logger calls the same thing gps_speed
  const choose = (id) => {
    setOther(id);
    const names = Object.keys((others.find((l) => l.id === id) || {}).columns || {});
    if (names.length && !partner(c, names)) setCol(cols.find((x) => partner(x, names)) || c);
  };
  useEffect(() => {
    let alive = true;
    setB(null);
    if (other && c2) TT.logData(other, { columns: c2 }).then((r) => { if (alive) setB(r); }).catch((e) => toast('error', errText(e)));
    return () => { alive = false; };
  }, [other, c2]);
  const guess = async () => {
    try {
      const r = await TT.shiftOf(log.id, other);
      const best = r.speed != null ? r.speed : r.clock;
      if (best == null) { toast('warn', t('AutoCAN vindt geen verschuiving: de snelheid staat niet in beide logs, of de ritten lijken niet op elkaar.')); return; }
      setShift(String(best));
      toast('ok', r.speed != null ? t('Gevonden door de snelheid in beide logs te vergelijken.') : t('Gevonden met de begintijd van beide logs.'));
    } catch (e) { toast('error', errText(e)); }
  };
  const join = async () => {
    try { const r = await TT.merge(log.id, other, toNumber(shift) || 0); toast('ok', t('Samengevoegd tot een nieuw log.')); for (const w of r.warnings || []) toast('warn', w); if (onNew) onNew(r.id); } catch (e) { toast('error', errText(e)); }
  };
  const reach = Math.max(60, Math.ceil(data.rows.length ? data.rows[data.rows.length - 1][0] : 60), Math.ceil(Math.abs(toNumber(shift) || 0)));
  const i = data.columns.indexOf(c) + 1, j = b ? b.columns.indexOf(c2) + 1 : 0;
  const merged = b && j > 0 ? shiftMerge(data.rows.map((r) => r[0]), data.rows.map((r) => r[i]), b.rows.map((r) => r[0]), b.rows.map((r) => r[j]), toNumber(shift) || 0) : null;
  const lines = merged ? [{ label: log.name, values: merged[1], colour: CHART_COLORS[0] }, { label: (others.find((l) => l.id === other) || {}).name || other, values: merged[2], colour: CHART_COLORS[1] }] : [];
  if (!others.length) return html`<p class="small muted" style="margin:0">${t('Er is nog geen tweede log om mee te vergelijken.')}</p>`;
  return html`<div class="stack" data-tt-compare>
    <div class="row wrap" style="gap:8px">
      <${Field} label=${t('Tweede log')}><select class="inp" value=${other} onChange=${(e) => choose(e.currentTarget.value)} aria-label=${t('Tweede log')}><option value="">${t('Kies een log')}</option>${others.map((l) => html`<option key=${l.id} value=${l.id}>${l.name}</option>`)}</select><//>
      <${Pick} label=${t('Signaal')} value=${c} onChange=${setCol} options=${cols} />
      <${Field} label=${t('Verschuiving in seconden')}><input class="inp num" style="width:7em" inputmode="decimal" value=${shift} onInput=${(e) => setShift(e.currentTarget.value)} aria-label=${t('Verschuiving in seconden')} /><//>
    </div>
    ${other && html`<div class="row wrap" style="gap:8px;align-items:center">
      <input type="range" class="grow" style="min-width:180px" min=${-reach} max=${reach} step="0.1" value=${toNumber(shift) || 0} onInput=${(e) => setShift(e.currentTarget.value)} aria-label=${t('Schuif het tweede log in de tijd')} />
      <${AsyncBtn} sm onClick=${guess}>${t('Zoek de verschuiving')}<//>
      <${AsyncBtn} sm onClick=${join}>${t('Voeg samen tot één log')}<//></div>`}
    ${other && (!c2 || (b && j === 0)) && html`<p class="small muted" style="margin:0">${t('Het tweede log heeft dit signaal niet.')}</p>`}
    ${merged && html`<div class="chart-panel"><${Legend} lines=${lines} unit=${data.units[c] || c} /><${Lines} sig=${`${idOf(data)}|${idOf(b)}|${c}|${shift}`} x=${merged[0]} lines=${lines} height=${170} /></div>`}
  </div>`;
}

function Channels({ onChange }) {
  const [items, setItems] = useState([]);
  const [f, setF] = useState({ name: '', expr: '', unit: '' });
  useEffect(() => { TT.channels().then((r) => setItems(r.items)).catch(() => {}); }, []);
  const save = async (name, expr, unit) => {
    try { const r = await TT.setChannel(name, expr, unit); setItems(r.items); setF({ name: '', expr: '', unit: '' }); onChange(); } catch (e) { toast('error', errText(e)); }
  };
  const inp = (k, label, cls, ph) => html`<${Field} label=${label} cls=${cls}><input class="inp mono" value=${f[k]} placeholder=${ph} onInput=${(e) => setF({ ...f, [k]: e.currentTarget.value })} aria-label=${label} /><//>`;
  return html`<div class="stack" data-tt-channels>
    <p class="small muted" style="margin:0">${t('Een eigen kanaal rekent met de kolommen van het log: + − × ÷, haakjes, abs, min en max.')}</p>
    ${items.map((c) => html`<div class="row" key=${c.name} style="gap:8px"><span class="grow mono small" style="overflow-wrap:anywhere">${c.name} = ${c.expr}${c.unit ? ` (${c.unit})` : ''}</span>
      <${Btn} sm kind="ghost" onClick=${() => setF(c)}>${t('Wijzigen')}<//><${Btn} sm kind="ghost" icon="trash" label=${t('Kanaal {name} verwijderen', { name: c.name })} title=${t('Kanaal {name} verwijderen', { name: c.name })} onClick=${() => save(c.name, '', '')} /></div>`)}
    <div class="row wrap" style="gap:8px;align-items:flex-end">${inp('name', t('Naam'), '', 'vermogen')}${inp('expr', t('Formule'), 'grow', 'rpm * torque / 7023')}${inp('unit', t('Eenheid'), '', 'pk')}
      <${AsyncBtn} sm disabled=${!f.name || !f.expr} onClick=${() => save(f.name, f.expr, f.unit)}>${t('Bewaren')}<//></div>
  </div>`;
}

/** A grid of one number per cell, heat-coloured, with the active cell outlined. */
function CellGrid({ xs, ys, cells, sub, active, label }) {
  const flat = cells.filter(Boolean);
  const [lo, hi] = minMax(flat.length ? flat : [[0]]);
  const dec = decimalsFor(cells.map((r) => r.filter((v) => v != null)));
  const xd = decimalsFor([xs]), yd = ys ? decimalsFor([ys]) : 0;
  return html`<div class="tn-gridwrap"><table class="tn-grid" aria-label=${label}><thead><tr><th></th>${xs.map((v, i) => html`<th key=${i} class="tn-ax">${fmt(v, xd)}</th>`)}</tr></thead>
    <tbody>${cells.map((row, r) => html`<tr key=${r}><th class="tn-ax">${ys ? fmt(ys[r], yd) : ''}</th>${row.map((v, c) => {
      const on = active && active.r === r && active.c === c;
      return html`<td key=${c}><span class=${`tn-c heat ${on ? 'on' : ''}`} data-active=${on ? '1' : undefined} style=${`display:flex;flex-direction:column;justify-content:center;align-items:flex-end;--m:${v == null ? 0 : heatMix(heatT(v, lo, hi))}%`}>
        <span>${v == null ? '—' : fmt(v, dec)}</span>${sub && sub[r][c] ? html`<span class="faint" style="font-size:11px">${sub[r][c]}×</span>` : ''}</span></td>`;
    })}</tr>`)}</tbody></table></div>`;
}

function TableView({ log, data, cursor }) {
  const sel = useSel();
  const profile = useProfile(sel.base);
  const cols = data.columns;
  const [tables, setTables] = useState([]);
  const [name, setName] = useState('');
  const [axes, setAxes] = useState({ x: '', y: '', z: '' });
  const [where, setWhere] = useState('');
  const [stat, setStat] = useState('mean');
  const [hist, setHist] = useState(null);
  const [live, setLive] = useState(false);
  const [now, setNow] = useState(null);                    // {cell, hits}
  const [cfg, setCfg] = useState({ measured: cols.includes('lambda_meas') ? 'lambda_meas' : '', target: cols.includes('lambda_cmd') ? 'lambda_cmd' : '1', min_hits: '20', max_pct: '8', warm_c: '70', warm: true, steady: true, trims: true });
  const [fix, setFix] = useState(null);
  const [issues, setIssues] = useState(null);
  useEffect(() => {
    let alive = true;
    setTables([]); setName(''); setHist(null); setFix(null);
    if (sel.image && sel.def) T.tables(sel.image, sel.def).then((r) => { if (alive) setTables((r.items || []).filter((x) => !x.forbidden)); }).catch((e) => toast('error', errText(e)));
    return () => { alive = false; };
  }, [sel.image, sel.def]);
  const choose = async (n) => {
    setName(n); setHist(null); setFix(null); setNow(null);
    if (!n) return;
    try {
      const tv = await T.table(sel.image, sel.def, n);
      setAxes((a) => ({ x: guessColumn(tv.x_axis, cols) || a.x, y: guessColumn(tv.y_axis, cols) || a.y, z: a.z || (cols.includes('lambda_meas') ? 'lambda_meas' : cols[0]) }));
    } catch (e) { toast('error', errText(e)); }
  };
  const base = { log: log.id, image: sel.image, def: sel.def, table: name, x: axes.x, y: axes.y, where: where.trim() || undefined };
  const run = async () => { try { setHist(await TT.histogram({ ...base, z: axes.z })); setNow(null); } catch (e) { toast('error', errText(e)); setHist(null); } };
  const xi = data.columns.indexOf(axes.x) + 1, yi = data.columns.indexOf(axes.y) + 1;
  const row = cursor == null ? null : data.rows[indexAt(data.rows.map((r) => r[0]), cursor)];
  const replay = hist && row && xi ? activeCell(hist.x, hist.y, row[xi], yi ? row[yi] : null) : null;
  useEffect(() => {
    if (!live || !hist) return undefined;
    let alive = true, timer = null, seen = null;
    setNow({ cell: null, hits: hist.count.map((r) => r.map(() => 0)) });
    const tick = async () => {
      try {
        const r = await T.logNow();
        if (!alive) return;
        const val = (c) => (r.values && r.values[c] ? r.values[c].value : null);
        const cell = r.active ? activeCell(hist.x, hist.y, val(axes.x), val(axes.y)) : null;
        const fresh = r.cursor !== seen;
        seen = r.cursor;
        setNow((n) => ({ cell, idle: !r.active, hits: cell && fresh ? n.hits.map((l, i) => l.map((v, j) => (i === cell.r && j === cell.c ? v + 1 : v))) : n.hits }));
      } catch (e) { console.warn('live cel', e); }
      if (alive) timer = setTimeout(tick, 400);
    };
    tick();
    return () => { alive = false; clearTimeout(timer); };
  }, [live, hist]);
  const correct = async () => {
    const target = toNumber(cfg.target);
    try {
      setFix(await TT.correction({ ...base, measured: cfg.measured, target: target != null ? target : cfg.target, min_hits: toNumber(cfg.min_hits), max_pct: toNumber(cfg.max_pct),
        warm_c: cfg.warm ? toNumber(cfg.warm_c) : null, steady_rpm: cfg.steady ? 300 : null, steady_load: cfg.steady ? 10 : null, trims: cfg.trims }));
      setIssues(null);
    } catch (e) { toast('error', errText(e)); setFix(null); }
  };
  const applyFix = async () => {
    try {
      const chk = await T.check(sel.image, sel.def, fix.edits, profile);
      setIssues(chk.issues || []);
      if ((chk.issues || []).some((i) => i.severity === 'blok')) return;
      const r = await T.apply(sel.image, sel.def, fix.edits, profile);
      await refreshTune();
      setSel({ image: (r.image || r).id });
      setFix(null);
      toast('ok', t('Nieuw beeld opgeslagen. Er is niets naar de auto geschreven.'));
    } catch (e) { toast('error', errText(e)); }
  };
  const set = (k) => (v) => setCfg({ ...cfg, [k]: v });
  const num = (k, label) => html`<${Field} label=${label}><input class="inp num" style="width:7em" inputmode="decimal" value=${cfg[k]} onInput=${(e) => set(k)(e.currentTarget.value)} aria-label=${label} /><//>`;
  const box = (k, label) => html`<label class="check"><input type="checkbox" checked=${cfg[k]} onChange=${(e) => set(k)(e.currentTarget.checked)} /> ${label}</label>`;
  if (!sel.image || !sel.def) return html`<${Note} level="info">${t('Kies eerst een beeld en een kaartdefinitie bij Kaarten; dan legt AutoCAN dit log in de assen van een tabel.')}<//>`;
  const grid = now && live ? now.hits : hist && hist[stat];
  return html`<div class="stack" data-tt-histogram>
    <div class="row wrap" style="gap:8px">
      <${Field} label=${t('Tabel')}><select class="inp" value=${name} onChange=${(e) => choose(e.currentTarget.value)} aria-label=${t('Tabel')}><option value="">${t('Kies een tabel')}</option>${tables.map((x) => html`<option key=${x.name} value=${x.name}>${x.name}</option>`)}</select><//>
      <${Pick} label=${t('X-as')} value=${axes.x} onChange=${(v) => setAxes({ ...axes, x: v })} options=${cols} none=${t('Kies')} />
      <${Pick} label=${t('Y-as')} value=${axes.y} onChange=${(v) => setAxes({ ...axes, y: v })} options=${cols} none=${t('Kies')} />
      <${Pick} label=${t('Waarde')} value=${axes.z} onChange=${(v) => setAxes({ ...axes, z: v })} options=${cols} none=${t('Kies')} />
      <${Field} label=${t('Filter')}><input class="inp mono" value=${where} placeholder="pedal>90 and rpm>=3000" onInput=${(e) => setWhere(e.currentTarget.value)} aria-label=${t('Filter op de metingen')} /><//>
    </div>
    <div class="row"><${AsyncBtn} disabled=${!name || !axes.x || !axes.z} onClick=${run}>${t('Leg in de tabel')}<//></div>
    ${hist && html`<${Seg} label=${t('Waarde per cel')} value=${stat} onChange=${setStat} options=${[{ value: 'mean', label: t('Gemiddelde') }, { value: 'min', label: t('Laagste') }, { value: 'max', label: t('Hoogste') }, { value: 'count', label: t('Aantal') }, { value: 'table_values', label: t('Tabel zelf') }]} />
      <label class="check"><input type="checkbox" checked=${live} onChange=${(e) => setLive(e.currentTarget.checked)} /> ${t('Volg de lopende opname: actieve cel en aantal treffers')}</label>
      ${live && now && now.idle && html`<p class="small muted" style="margin:0">${t('Er loopt geen opname.')}</p>`}
      <${CellGrid} xs=${hist.x} ys=${hist.y} cells=${grid} sub=${live ? null : stat === 'count' || stat === 'table_values' ? null : hist.count} active=${live ? now && now.cell : replay} label=${t('Log in de assen van de tabel')} />
      <p class="small muted" style="margin:0">${t('{used} van {total} metingen in een cel, {outside} buiten de assen.', { used: hist.used, total: hist.total, outside: hist.outside })}</p>`}
    ${name && html`<${Disclosure} summary=${t('Voorstel voor brandstof- of luchtcorrectie')}><div class="stack">
      <p class="small muted" style="margin:0">${t('Per cel: gemeten lambda gedeeld door gewenste lambda. Alleen een voorstel; jij past het toe via de gewone grenscontrole.')}</p>
      <div class="row wrap" style="gap:8px"><${Pick} label=${t('Gemeten lambda')} value=${cfg.measured} onChange=${set('measured')} options=${cols} none=${t('Kies')} />
        <${Field} label=${t('Gewenste lambda (kolom of getal)')}><input class="inp mono" style="width:9em" value=${cfg.target} onInput=${(e) => set('target')(e.currentTarget.value)} aria-label=${t('Gewenste lambda (kolom of getal)')} /><//>
        ${num('min_hits', t('Minste metingen'))}${num('max_pct', t('Grens in %'))}${num('warm_c', t('Warm vanaf °C'))}</div>
      <div class="row wrap" style="gap:12px">${box('warm', t('Alleen warme motor'))}${box('steady', t('Alleen rustig rijden'))}${box('trims', t('Brandstoftrims meetellen'))}</div>
      <div class="row"><${AsyncBtn} disabled=${!cfg.measured || !axes.x} onClick=${correct}>${t('Bereken voorstel')}<//></div>
      ${fix && html`<div class="stack" data-tt-correction>
        ${fix.warning && html`<${Note} level="warn">${fix.warning}<//>`}
        ${fix.notes.map((n, i) => html`<p key=${i} class="small muted" style="margin:0">${n}</p>`)}
        <${CellGrid} xs=${fix.x} ys=${fix.y} cells=${fix.pct} sub=${fix.count} active=${null} label=${t('Voorgestelde verandering in procent')} />
        <p class="small muted" style="margin:0">${t('Verandering in %. Gebruikt: {used} van {total} metingen. Weggelaten: {cold} koud, {moving} niet rustig, {sensor} zonder geldige lambda, {outside} buiten de assen, {filter} door het filter.', { used: fix.used, total: fix.total, ...fix.rejected })} ${fix.limited ? tn('{n} cel is op de grens afgekapt.', '{n} cellen zijn op de grens afgekapt.', fix.limited) : ''}</p>
        ${!fix.edits.length ? html`<p class="small" style="margin:0">${t('Geen cel met genoeg metingen en een verschil van 0,5 % of meer.')}</p>`
    : html`<div class="row"><${AsyncBtn} kind="primary" onClick=${applyFix}>${tn('Controleer en pas {n} cel toe als nieuw beeld', 'Controleer en pas {n} cellen toe als nieuw beeld', fix.edits.length)}<//></div>`}
        ${issues && issues.map((i, k) => html`<p key=${k} class="small" style="margin:0"><b>${i.severity === 'blok' ? t('Geblokkeerd') : t('Let op')}</b> ${i.table ? `(${i.table}) ` : ''}${i.message}</p>`)}
      </div>`}
    </div><//>`}
  </div>`;
}

export function LogView({ log, logs, onDeleted, onNew }) {
  const [signals, setSignals] = useState(null);
  const [range, setRange] = useState(null);
  const [where, setWhere] = useState('');
  const [applied, setApplied] = useState('');
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [cursor, setCursor] = useState(null);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [note, setNote] = useState('');
  const [rev, setRev] = useState(0);
  const [part, setPart] = useState('lijnen');
  const [ask, confirmEl] = useConfirm();
  useEffect(() => {
    let alive = true;
    TT.logData(log.id, { from: range && range[0], to: range && range[1], where: applied, max: 2000 })
      .then((r) => { if (alive) { setData(r); setErr(null); } }).catch((e) => { if (alive) setErr(e); });
    return () => { alive = false; };
  }, [log.id, range && range.join(':'), applied, rev]);
  const rows = data ? data.rows : [];
  const last = rows.length ? rows[rows.length - 1][0] : 0;
  useEffect(() => {
    if (!playing) return undefined;
    const id = setInterval(() => setCursor((c) => {
      const next = (c == null ? (rows[0] ? rows[0][0] : 0) : c) + 0.1 * speed;
      if (next >= last) { setPlaying(false); return last; }
      return next;
    }), 100);
    return () => clearInterval(id);
  }, [playing, speed, last]);
  if (err && !data) return html`<${Card} title=${t('Log bekijken')} icon="activity"><${Note} level="warn">${errText(err)}<//><//>`;
  if (!data) return html`<div class="prog ind"><i></i></div>`;
  const cols = data.columns;
  const on = (signals || ['rpm', 'load', 'boost', 'lambda_meas'].filter((c) => cols.includes(c))).filter((c) => cols.includes(c));
  const picked = on.length ? on : cols.slice(0, 3);
  const times = rows.map((r) => r[0]);
  const at = cursor != null && rows.length ? rows[indexAt(times, cursor)] : null;
  const all = data.all_columns || cols;
  const units = [];
  for (const c of picked) {
    const unit = data.units[c] || c;
    let g = units.find((u) => u.unit === unit);
    if (!g) { g = { unit, lines: [] }; units.push(g); }
    const i = cols.indexOf(c) + 1;
    g.lines.push({ label: c, values: rows.map((r) => r[i]), colour: CHART_COLORS[all.indexOf(c) % CHART_COLORS.length] });
  }
  const toggle = (c) => setSignals(picked.includes(c) ? picked.filter((x) => x !== c) : [...picked, c]);
  const hover = playing ? null : setCursor;
  const addNote = async () => {
    try { await T.logNote(log.id, Math.max(0, cursor || 0), note.trim()); setNote(''); setRev(rev + 1); } catch (e) { toast('error', errText(e)); }
  };
  const remove = async () => {
    if (!(await ask({ title: t('Log verwijderen?'), body: t('“{naam}” en zijn notities worden gewist. Dat kan niet ongedaan.', { naam: log.name }), confirmText: t('Verwijderen'), danger: true }))) return;
    try { await TT.deleteLog(log.id); toast('ok', t('Log verwijderd.')); onDeleted(); } catch (e) { toast('error', errText(e)); }
  };
  return html`<${Card} title=${t('Log bekijken')} icon="activity" id="tn-logview">
    <div class="stack">
      ${confirmEl}
      <div class="row wrap" style="gap:8px">
        <${Seg} label=${t('Weergave van het log')} value=${part} onChange=${setPart} options=${[{ value: 'lijnen', label: t('Lijnen') }, { value: 'punten', label: t('Puntenwolk') }, { value: 'twee', label: t('Twee logs') }, { value: 'tabel', label: t('In een tabel') }, { value: 'kanalen', label: t('Eigen kanalen') }]} />
        <span class="grow"></span>
        <a class="btn sm" href=${TT.csvUrl(log.id)} download>${t('CSV downloaden')}</a>
        <a class="btn sm" href=${TT.ldUrl(log.id)} download title=${t('Voor MoTeC i2. Onofficieel formaat, niet in dat programma geprobeerd.')}>${t('Als .ld')}</a>
        <${Btn} sm kind="ghost" icon="trash" onClick=${remove}>${t('Verwijderen')}<//>
      </div>
      <div class="row wrap" style="gap:8px;align-items:flex-end">
        <${Field} label=${t('Filter')} cls="grow"><input class="inp mono" value=${where} placeholder="pedal>90 and rpm>=3000" onInput=${(e) => setWhere(e.currentTarget.value)} aria-label=${t('Filter op de metingen')} onKeyDown=${(e) => { if (e.key === 'Enter') setApplied(where.trim()); }} /><//>
        <${Btn} sm onClick=${() => setApplied(where.trim())}>${t('Filter toepassen')}<//>
        ${range && html`<${Btn} sm kind="ghost" onClick=${() => setRange(null)}>${t('Hele log tonen')}<//>`}
      </div>
      ${err && html`<${Note} level="warn">${errText(err)}<//>`}
      ${(data.uncalculated || []).map((u) => html`<p key=${u.name} class="small muted" style="margin:0">${t('Kanaal {name} kan niet voor dit log: {reden}', { name: u.name, reden: u.reason })}</p>`)}
      ${part === 'lijnen' && html`<div class="chips" role="group" aria-label=${t('Signalen in de grafiek')}>${cols.map((c) => html`<button key=${c} type="button" class="chip" aria-pressed=${String(picked.includes(c))} onClick=${() => toggle(c)}>${c}</button>`)}</div>
        ${units.map((g) => html`<div class="chart-panel" key=${g.unit}><${Legend} lines=${g.lines} unit=${g.unit} /><${Lines} sig=${`${idOf(data)}|${g.lines.map((l) => l.label).join(',')}`} x=${times} lines=${g.lines} mark=${cursor} onHover=${hover} onZoom=${setRange} height=${units.length > 2 ? 120 : 150} /></div>`)}
        <p class="small muted" style="margin:0">${t('Sleep over een grafiek om in te zoomen.')}</p>`}
      ${part !== 'twee' && part !== 'kanalen' && html`<div class="row wrap" style="gap:8px">
        <${Btn} sm icon=${playing ? 'pause' : 'play'} onClick=${() => { if (!playing && cursor >= last) setCursor(null); setPlaying(!playing); }}>${playing ? t('Pauze') : t('Afspelen')}<//>
        <${Seg} label=${t('Snelheid')} value=${speed} onChange=${setSpeed} options=${[{ value: 1, label: '1×' }, { value: 5, label: '5×' }, { value: 20, label: '20×' }]} />
        <input type="range" class="grow" min=${times[0] || 0} max=${last} step="0.1" value=${cursor == null ? times[0] || 0 : cursor} onInput=${(e) => { setPlaying(false); setCursor(Number(e.currentTarget.value)); }} aria-label=${t('Tijd in het log')} />
      </div>
      ${at && html`<div class="row wrap num small" style="gap:4px 14px" data-tt-readout><b>${fmt(at[0], 1)} s</b>${picked.map((c) => html`<span key=${c}>${c} <b>${show(at[cols.indexOf(c) + 1])}</b>${data.units[c] ? ` ${data.units[c]}` : ''}</span>`)}</div>`}`}
      ${part === 'punten' && html`<${Scatter} data=${data} />`}
      ${part === 'twee' && html`<${Compare} data=${data} log=${log} logs=${logs} onNew=${onNew} />`}
      ${part === 'tabel' && html`<${TableView} log=${log} data=${data} cursor=${cursor} />`}
      ${part === 'kanalen' && html`<${Channels} onChange=${() => setRev(rev + 1)} />`}
      <${Disclosure} summary=${tn('{n} notitie', '{n} notities', (data.annotations || []).length)}><div class="stack" style="gap:6px">
        ${(data.annotations || []).map((a, i) => html`<div class="row" key=${i} style="gap:8px"><${Btn} sm kind="ghost" onClick=${() => { setPlaying(false); setCursor(a.t); }}>${fmt(a.t, 1)} s<//><span class="grow" style="overflow-wrap:anywhere">${a.text}</span></div>`)}
        <div class="row wrap" style="gap:8px"><input class="inp grow" value=${note} onInput=${(e) => setNote(e.currentTarget.value)} placeholder=${t('Notitie op de gekozen tijd')} aria-label=${t('Notitie op de gekozen tijd')} />
          <${AsyncBtn} sm disabled=${!note.trim()} onClick=${addNote}>${t('Notitie bewaren')}<//></div>
      </div><//>
    </div>
  <//>`;
}
