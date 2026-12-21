// Tunen > AI > logging: what the next log records, start/stop, and a live view that polls the backend's cursor (GET /logs/live).
// Rows with an unknown value stay empty (null), never 0. An outside agent can start and read the same log; this view only watches.
import { html, useState, useEffect, useRef } from '../../lib.js';
import uPlot from '../../../vendor/uPlot.esm.js';
import { Card, Btn, AsyncBtn, Status, Note, Field, Seg, Disclosure } from '../../ui.js';
import { useExpert } from '../../widgets.js';
import { CHART_COLORS } from '../../format.js';
import { usePoll } from '../export.js';
import { T, list, LoadError, toast, errText } from './common.js';
import { emptyLive, mergeLive, eventText, LIVE_HZ, DEFAULT_CHART_KEYS, signalName, signalUnit } from './pure.js';
import { t, tn } from '../../i18n.js';
import { decSep } from '../../i18n-data.js';

const cssVar = (n, fb) => { try { return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb; } catch { return fb; } };
const secLabel = (v) => `${Math.round(v * 10) / 10} s`;
const fmtVal = (v) => (v == null ? '—' : Math.abs(v) >= 100 ? String(Math.round(v)) : String(Math.round(v * 100) / 100).replace('.', decSep()));

/** One uPlot panel that is made once and then only fed new data (the live view updates several times a second). */
function LivePanel({ t, rows, height }) {
  const box = useRef(null);
  const plot = useRef(null);
  const sig = rows.map((r) => r.key).join('|');
  useEffect(() => {
    const el = box.current;
    if (!el || !rows.length) return undefined;
    const grid = cssVar('--line', 'rgba(165,190,235,.11)');
    const tick = cssVar('--text-3', '#8592aa');
    const font = '11px -apple-system, system-ui, sans-serif';
    const u = new uPlot({
      width: Math.max(160, el.clientWidth), height, legend: { show: false },
      cursor: { drag: { x: false, y: false }, points: { size: 6 } },
      scales: { x: { time: false }, y: { auto: true, range: (self, lo, hi) => { if (lo == null || hi == null) return [0, 1]; const p = Math.max((hi - lo) * 0.12, 0.5); return [lo - p, hi + p]; } } },
      axes: [
        { stroke: tick, grid: { stroke: grid, width: 1 }, ticks: { show: false }, font, values: (s, vals) => vals.map(secLabel) },
        { stroke: tick, grid: { stroke: grid, width: 1 }, ticks: { show: false }, font, size: 50 },
      ],
      series: [{}, ...rows.map((r) => ({ label: r.label, stroke: r.colour, width: 1.8, spanGaps: true, points: { show: false } }))],
    }, [t, ...rows.map((r) => r.values)], el);
    plot.current = u;
    const ro = new ResizeObserver(() => { const w = el.clientWidth; if (w > 0 && Math.abs(w - u.width) > 2) u.setSize({ width: w, height }); });
    ro.observe(el);
    return () => { ro.disconnect(); u.destroy(); plot.current = null; };
  }, [sig, height]);
  useEffect(() => { if (plot.current) plot.current.setData([t, ...rows.map((r) => r.values)]); });
  return html`<div class="chart-wrap" style=${`height:${height}px`} ref=${box}></div>`;
}

function LiveView({ running }) {
  const expert = useExpert();
  const [buf, setBuf] = useState(emptyLive);
  const bufRef = useRef(buf);
  const [rate, setRate] = useState(2);
  const [paused, setPaused] = useState(false);
  const [on, setOn] = useState(null);
  const [err, setErr] = useState(null);
  const tick = async () => {
    if (paused) return;
    try {
      const r = await T.logLive(bufRef.current.cursor || 0, 300, 0);
      const next = mergeLive(bufRef.current, r);
      bufRef.current = next; setBuf(next); setErr(null);
    } catch (e) { setErr(e); }
  };
  // Asks as often as chosen while a log runs; once a minute-ish otherwise (the backend answers "active: false" cheaply).
  usePoll(tick, buf.active || running ? Math.round(1000 / rate) : 3000, [rate, paused, !!running, buf.active]);
  const keys = buf.columns;
  const dflt = DEFAULT_CHART_KEYS.filter((k) => keys.includes(k)).slice(0, 4);
  const shown = on || (dflt.length ? dflt : keys.slice(0, 3));
  const rows = keys.filter((k) => shown.includes(k)).map((k) => ({ key: k, label: signalName(k), unit: signalUnit(k) || buf.units[k] || k, values: buf.cols[k], colour: CHART_COLORS[keys.indexOf(k) % CHART_COLORS.length] }));
  const units = [];
  for (const r of rows) { let g = units.find((u) => u.unit === r.unit); if (!g) { g = { unit: r.unit, rows: [] }; units.push(g); } g.rows.push(r); }
  const toggle = (k) => setOn((cur) => { const l = cur || shown; return l.includes(k) ? l.filter((x) => x !== k) : [...l, k]; });
  const last = (k) => { const a = buf.cols[k] || []; return a.length ? a[a.length - 1] : null; };
  const t0 = buf.t.length ? buf.t[buf.t.length - 1] : null;
  return html`<div class="stack" data-tune-live>
    <div class="row wrap" style="gap:10px;align-items:center">
      ${buf.active ? html`<${Status} level="crit" icon="record"><b>${t('Er loopt een log')}</b><//>` : html`<${Status} level="off" icon="info">${t('Er loopt geen log')}<//>`}
      ${t0 != null && html`<span class="small muted num">${secLabel(t0)} · ${t('{n} metingen in beeld', { n: buf.t.length })}${buf.hz ? ` · ${t('{hz} per seconde', { hz: buf.hz })}` : ''}</span>`}
      <span class="grow"></span>
      <${Seg} label=${t('Hoe vaak verversen')} value=${rate} onChange=${setRate} options=${LIVE_HZ.map((h) => ({ value: h, label: `${h}×` }))} />
      <${Btn} sm icon=${paused ? 'play' : 'pause'} onClick=${() => setPaused((p) => !p)}>${paused ? t('Verder') : t('Pauze')}<//>
    </div>
    ${err && html`<${LoadError} error=${err} />`}
    ${buf.lost > 0 && html`<p class="small muted" style="margin:0">${t('{n} metingen zijn uit beeld geraakt. Ze staan wel in het opgeslagen log.', { n: buf.lost })}</p>`}
    ${!keys.length ? html`<p class="small muted" style="margin:0">${t('Start een log (hierboven, of laat je AI het doen) om de metingen live te zien.')}</p>` : html`
      <div class="chips" role="group" aria-label=${t('Signalen in de live grafiek')}>${keys.map((k, i) => html`<button key=${k} type="button" class="chip" aria-pressed=${String(shown.includes(k))} onClick=${() => toggle(k)}>
        <i style=${`display:inline-block;width:9px;height:9px;border-radius:2px;background:${CHART_COLORS[i % CHART_COLORS.length]}`}></i> ${signalName(k)}</button>`)}</div>
      <div class="tn-now" data-tune-now>${rows.map((r) => html`<span class="tn-now-i" key=${r.key}><span class="small muted">${r.label}</span> <b class="num">${fmtVal(last(r.key))}</b> <span class="small muted">${r.unit}</span></span>`)}</div>
      ${units.map((g) => html`<div class="chart-panel" key=${g.unit}>
        <div class="chart-h">${g.rows.map((r) => html`<span class="chart-s" key=${r.key}><i style=${`background:${r.colour}`}></i><span class="ellipsis">${r.label}</span></span>`)}<span class="chart-u">${g.unit}</span></div>
        <${LivePanel} t=${buf.t} rows=${g.rows} height=${units.length > 2 ? 110 : 140} />
      </div>`)}
      ${buf.events.length > 0 && html`<div class="list tn-list" data-tune-events>${buf.events.slice(-5).reverse().map((e) => html`<div class="li" key=${e.seq}>
        <span class="col grow" style="gap:1px"><span class="t">${eventText(e)}</span><span class="s">${secLabel(e.t)}${expert && e.value != null ? ` · ${t('waarde {v}', { v: fmtVal(e.value) })}` : ''}</span></span></div>`)}</div>`}
      <p class="small muted tn-legend" style="margin:0">${t('Lege plekken zijn onbekend, geen nul. De klopindicatie is indirect, afgeleid uit de ontstekingsvoorsprong; er is geen klopsensor uitgelezen.')}</p>`}
  </div>`;
}

/** Choose what a log records and start/stop it. Changing the setup only happens when you press "Instelling bewaren". */
function LoggerSetup({ running, onChanged }) {
  const expert = useExpert();
  const [cfg, setCfg] = useState(null);
  const [err, setErr] = useState(null);
  const [cols, setCols] = useState(null);       // null = every column
  const [hz, setHz] = useState(10);
  const [dirty, setDirty] = useState(false);
  const [name, setName] = useState('');
  const load = async () => {
    try { const c = await T.logConfig(); setCfg(c || {}); setCols(c && c.columns ? c.columns : null); setHz(c && c.hz ? c.hz : 10); setDirty(false); setErr(null); } catch (e) { setErr(e); }
  };
  useEffect(() => { load(); }, []);
  const avail = list(cfg, 'available');
  const range = (cfg && cfg.hz_range) || [1, 20];
  const picked = (c) => !cols || cols.includes(c);
  const toggle = (c) => { setDirty(true); setCols((cur) => { const all = avail.map((a) => a.column); const l = cur || all; const n = l.includes(c) ? l.filter((x) => x !== c) : [...l, c]; return n.length === all.length ? null : n; }); };
  const save = async () => {
    if (cols && !cols.length) { toast('warn', t('Kies minstens één waarde om op te nemen.')); return false; }
    try {
      await T.setLogConfig({ ...(cols ? { columns: cols } : {}), hz: Number(hz), ...(cfg && cfg.extra && Object.keys(cfg.extra).length ? { extra: cfg.extra } : {}), ...(cfg && cfg.dids && cfg.dids.length ? { dids: cfg.dids } : {}) });
      await load(); return true;
    } catch (e) { toast('error', errText(e)); return false; }
  };
  const start = async () => {
    if (dirty && !(await save())) return;
    try { const r = await T.logStart(name.trim() || `log-${new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '')}`, Number(hz)); toast('ok', t('Opname gestart.')); (r && r.warnings || []).forEach((w) => toast('warn', w)); setName(''); onChanged(); } catch (e) { toast('error', errText(e)); }
  };
  const stop = async () => { try { await T.logStop(); toast('ok', t('Opname bewaard.')); onChanged(); } catch (e) { toast('error', errText(e)); } };
  const dids = list(cfg, 'dids');
  return html`<div class="stack" data-tune-logger>
    ${err && html`<${LoadError} error=${err} onRetry=${load} />`}
    ${cfg && html`<div class="stack" style="gap:10px">
      <div><div class="tn-h">${t('Wat neemt het log op?')}</div>
        <div class="chips" role="group" aria-label=${t('Waarden in het log')}>${avail.map((a) => html`<button key=${a.column} type="button" class="chip" aria-pressed=${String(picked(a.column))} onClick=${() => toggle(a.column)} title=${a.label || ''}>${signalName(a.column) !== a.column ? signalName(a.column) : (a.label || a.column)}</button>`)}</div></div>
      <div class="row wrap" style="gap:10px;align-items:flex-end">
        <${Field} label=${t('Metingen per seconde')} help=${t('Tussen {min} en {max}. De auto antwoordt vaak trager dan je vraagt.', { min: range[0], max: range[1] })}><input class="inp num" type="number" min=${range[0]} max=${range[1]} value=${hz} style="max-width:110px" onInput=${(e) => { setHz(e.currentTarget.value); setDirty(true); }} aria-label=${t('Metingen per seconde')} /><//>
        <${Btn} sm icon="check" disabled=${!dirty} onClick=${save}>${t('Instelling bewaren')}<//>
      </div>
      ${(dids.length > 0 || (expert && cfg.extra && Object.keys(cfg.extra).length > 0)) && html`<${Note} level="info" title=${t('Extra waarden van je AI')}>
        ${dids.length > 0 ? tn('{n} extra waarde van de fabrikant: {namen}. AutoCAN leest ze alleen, hoogstens één keer per seconde, met de formule die je AI uit zijn bron gaf. AutoCAN verzint zelf geen formule.', '{n} extra waarden van de fabrikant: {namen}. AutoCAN leest ze alleen, hoogstens één keer per seconde, met de formule die je AI uit zijn bron gaf. AutoCAN verzint zelf geen formule.', dids.length, { namen: dids.map((d) => d.name).join(', ') }) : ''}
        ${expert && cfg.extra && Object.keys(cfg.extra).length > 0 ? ` ${t('Extra kolommen uit de bus: {cols}.', { cols: Object.entries(cfg.extra).map(([c, k]) => `${c} (${k})`).join(', ') })}` : ''}<//>`}
      ${cfg.text && expert && html`<p class="small muted" style="margin:0">${cfg.text}</p>`}
    </div>`}
    ${running ? html`<div class="row wrap" style="gap:10px"><${Status} level="crit" icon="record"><b>${running.name}</b><//><span class="grow"></span><${AsyncBtn} icon="stop" kind="danger" onClick=${stop}>${t('Stop en bewaar')}<//></div>`
    : html`<div class="row wrap" style="gap:10px;align-items:flex-end">
        <${Field} label=${t('Naam van het log')} cls="grow"><input class="inp" value=${name} onInput=${(e) => setName(e.currentTarget.value)} placeholder=${t('bijvoorbeeld: basislog, 3e versnelling')} aria-label=${t('Naam van het log')} /><//>
        <${AsyncBtn} icon="record" kind="primary" onClick=${start}>${t('Opname starten')}<//></div>`}
  </div>`;
}

export function LoggingCard() {
  const [running, setRunning] = useState(null);
  const [err, setErr] = useState(null);
  const refresh = async () => { try { const r = await T.logs(); setRunning((r && r.running) || null); setErr(null); } catch (e) { setErr(e); } };
  usePoll(refresh, running ? 2500 : 6000, [!!running]);
  return html`<${Card} title=${t('Loggen en live meekijken')} icon="activity" sub=${t('Alleen lezen: dit vraagt de auto alleen om waarden')} id="tn-ai-logging">
    <div class="stack">
      ${err && html`<${LoadError} error=${err} onRetry=${refresh} />`}
      <${LoggerSetup} running=${running} onChanged=${refresh} />
      <${Disclosure} summary=${html`<span class="small">${t('Live meekijken')}</span>`} defaultOpen=${true}><${LiveView} running=${running} /><//>
    </div>
  <//>`;
}
