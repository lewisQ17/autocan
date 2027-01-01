// Tunen > Logs: record a datalog, see a verdict (goed / let op / stop) with findings, and a chart per unit (uPlot).
// The verdict and every finding come from the backend. Findings that compare with a stock log say so; thresholds without one are labelled "indicatief".
import { html, useState, useEffect, useRef } from '../../lib.js';
import uPlot from '../../../vendor/uPlot.esm.js';
import { Card, Btn, AsyncBtn, Status, Note, Empty, Field, Disclosure } from '../../ui.js';
import { useExpert } from '../../widgets.js';
import { CHART_COLORS, durText, num } from '../../format.js';
import { usePoll } from '../export.js';
import { T, list, useTuneBase, LoadError, when, toast, errText } from './common.js';
import { verdictOf, FINDING_LVL, signalName, signalUnit, DEFAULT_CHART_KEYS, sampleCount } from './pure.js';

import { LogsPro, ProSlot } from './pro/slots.js';
import { TT } from './tt/api.js';
import { t } from '../../i18n.js';
const HZ = [5, 10, 20];
const cssVar = (n, fb) => { try { return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb; } catch { return fb; } };
const secLabel = (v) => `${Math.round(v * 10) / 10} s`;

/** One uPlot panel: x is seconds since the start of the log. Bands (WOT windows and findings) are drawn behind the lines. */
function Panel({ t, rows, bands, height }) {
  const box = useRef(null);
  const sig = rows.map((r) => r.key).join('|') + t.length;
  useEffect(() => {
    const el = box.current;
    if (!el || !rows.length) return undefined;
    const grid = cssVar('--line', 'rgba(165,190,235,.11)');
    const tick = cssVar('--text-3', '#8592aa');
    const accent = cssVar('--accent', '#52d0c3');
    const font = '11px -apple-system, system-ui, sans-serif';
    const u = new uPlot({
      width: Math.max(160, el.clientWidth), height, legend: { show: false },
      cursor: { drag: { x: false, y: false }, points: { size: 6 }, sync: { key: 'tune-log' } },
      scales: { x: { time: false }, y: { auto: true, range: (self, lo, hi) => { if (lo == null || hi == null) return [0, 1]; const p = Math.max((hi - lo) * 0.12, 0.5); return [lo - p, hi + p]; } } },
      axes: [
        { stroke: tick, grid: { stroke: grid, width: 1 }, ticks: { show: false }, font, values: (s, vals) => vals.map(secLabel) },
        { stroke: tick, grid: { stroke: grid, width: 1 }, ticks: { show: false }, font, size: 50 },
      ],
      series: [{}, ...rows.map((r) => ({ label: r.label, stroke: r.colour, width: 1.8, spanGaps: true, points: { show: false } }))],
      hooks: { drawClear: [(self) => {
        const { ctx, bbox } = self;
        ctx.save();
        for (const b of bands) {
          const x0 = self.valToPos(b[0], 'x', true), x1 = self.valToPos(b[1], 'x', true);
          ctx.fillStyle = b[2] === 'wot' ? `color-mix(in srgb, ${accent} 10%, transparent)` : b[2] === 'crit' ? 'rgba(255,112,112,.14)' : 'rgba(243,181,68,.14)';
          try { ctx.fillRect(x0, bbox.top, Math.max(1, x1 - x0), bbox.height); } catch { /* color-mix not supported by this canvas: skip the band */ }
        }
        ctx.restore();
      }] },
    }, [t, ...rows.map((r) => r.values)], el);
    const ro = new ResizeObserver(() => { const w = el.clientWidth; if (w > 0 && Math.abs(w - u.width) > 2) u.setSize({ width: w, height }); });
    ro.observe(el);
    return () => { ro.disconnect(); u.destroy(); };
  }, [sig, height]);
  return html`<div class="chart-wrap" style=${`height:${height}px`} ref=${box}></div>`;
}

export function LogChart({ series, findings }) {
  const keys = Object.keys((series && series.keys) || {});
  const [on, setOn] = useState(() => DEFAULT_CHART_KEYS.filter((k) => keys.includes(k)).slice(0, 5));
  if (!series || !series.t || !series.t.length || !keys.length) return html`<p class="small muted" style="margin:0">${t('Voor dit log is geen grafiek beschikbaar.')}</p>`;
  const rows = keys.filter((k) => on.includes(k)).map((k) => ({ key: k, label: signalName(k), unit: signalUnit(k) || k, values: series.keys[k], colour: CHART_COLORS[keys.indexOf(k) % CHART_COLORS.length] }));
  const units = [];
  for (const r of rows) { let g = units.find((u) => u.unit === r.unit); if (!g) { g = { unit: r.unit, rows: [] }; units.push(g); } g.rows.push(r); }
  const bands = [...(series.wot || []).map((w) => [w[0], w[1], 'wot']),
    ...(findings || []).filter((f) => f.t_from != null && f.t_to != null && f.level !== 'goed').map((f) => [f.t_from, f.t_to, f.level === 'stop' ? 'crit' : 'warn'])];
  const toggle = (k) => setOn((l) => (l.includes(k) ? l.filter((x) => x !== k) : [...l, k]));
  return html`<div class="stack" data-tune-chart>
    <div class="chips" role="group" aria-label=${t('Signalen in de grafiek')}>${keys.map((k, i) => html`<button key=${k} type="button" class="chip" aria-pressed=${String(on.includes(k))} onClick=${() => toggle(k)}>
      <i style=${`display:inline-block;width:9px;height:9px;border-radius:2px;background:${CHART_COLORS[i % CHART_COLORS.length]}`}></i> ${signalName(k)}</button>`)}</div>
    ${!units.length && html`<p class="small muted" style="margin:0">${t('Kies een signaal om te tonen.')}</p>`}
    ${units.map((g) => html`<div class="chart-panel" key=${g.unit}>
      <div class="chart-h">${g.rows.map((r) => html`<span class="chart-s" key=${r.key}><i style=${`background:${r.colour}`}></i><span class="ellipsis">${r.label}</span></span>`)}<span class="chart-u">${g.unit}</span></div>
      <${Panel} t=${series.t} rows=${g.rows} bands=${bands} height=${units.length > 2 ? 120 : 150} />
    </div>`)}
    <p class="small muted tn-legend" style="margin:0">${t('Vlakken op de achtergrond: volgas-stukken (accentkleur) en bevindingen (oranje of rood). De klopindicatie is indirect, afgeleid uit de ontstekingsvoorsprong; er is geen klopsensor uitgelezen.')}</p>
  </div>`;
}

function Findings({ findings, expert }) {
  if (!findings || !findings.length) return html`<p class="small muted" style="margin:0">${t('Geen bevindingen.')}</p>`;
  const order = { stop: 0, let_op: 1, goed: 2 };
  const sorted = [...findings].sort((a, b) => (order[a.level] ?? 3) - (order[b.level] ?? 3));
  return html`<div class="list tn-list" data-tune-findings>${sorted.map((f, i) => html`<div class="li" key=${i}>
    <${Status} level=${FINDING_LVL[f.level] || 'off'} icon=${f.level === 'stop' ? 'octagon' : f.level === 'let_op' ? 'alert' : 'checkCircle'}><span class="sr">${verdictOf(f.level).text}: </span><//>
    <div class="col grow" style="gap:1px"><span class="t">${f.text}</span>
      <span class="s">${f.basis ? t('Gebaseerd op: {basis}', { basis: f.basis }) : ''}${expert && f.signal ? ` · ${signalName(f.signal)}` : ''}${expert && f.t_from != null ? ` · ${t('{van} tot {tot}', { van: secLabel(f.t_from), tot: secLabel(f.t_to) })}` : ''}</span></div>
  </div>`)}</div>`;
}

function Health({ log, logs }) {
  const expert = useExpert();
  const others = logs.filter((l) => l.id !== log.id);
  const [baseline, setBaseline] = useState('');
  const [res, setRes] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => {
    let alive = true;
    setRes(null); setErr(null);
    T.health(log.id, baseline).then((r) => { if (alive) setRes(r); }).catch((e) => { if (alive) setErr(e); });
    return () => { alive = false; };
  }, [log.id, baseline]);
  const h = res && res.health;
  const v = verdictOf(h && h.verdict);
  return html`<${Card} title=${t('Gezondheid: {name}', { name: log.name })} icon="activity" sub=${`${durText(log.duration_s)} · ${t('{n} metingen', { n: sampleCount(log) })}${log.hz ? ` · ${t('{hz} per seconde', { hz: log.hz })}` : ''}`} id="tn-health">
    <div class="stack">
      <${Field} label=${t('Vergelijk met een log van je stock-beeld')} help=${t('Met een vergelijkingslog zegt AutoCAN wat er veranderd is. Zonder dat zijn het alleen richtwaarden uit forums.')}>
        <select class="inp" value=${baseline} onChange=${(e) => setBaseline(e.currentTarget.value)} aria-label=${t('Vergelijkingslog')}>
          <option value="">${t('Geen vergelijking')}</option>${others.map((l) => html`<option key=${l.id} value=${l.id}>${l.name}</option>`)}</select><//>
      ${err && html`<${LoadError} error=${err} />`}
      ${!res && !err && html`<div class="prog ind"><i></i></div>`}
      ${h && html`<div class="stack" data-tune-verdict=${h.verdict}>
        <div class="row" style="gap:10px"><${Status} level=${v.lvl} icon=${v.icon}><b>${v.text}</b><//>
          ${h.wot_windows != null && html`<span class="small muted">${h.wot_windows === 0 ? 'Geen volgas-stuk gevonden' : `${h.wot_windows} ${h.wot_windows === 1 ? 'volgas-stuk' : 'volgas-stukken'} gevonden`}</span>`}</div>
        ${h.summary_nl && html`<p style="margin:0">${h.summary_nl}</p>`}
        ${h.verdict === 'stop' && html`<${Note} level="crit" title=${t('Stop')}>${t('Rij niet verder met dit beeld voor je weet wat er aan de hand is. Zet het stock-beeld terug als je het kan.')}<//>`}
        <${Findings} findings=${h.findings} expert=${expert} />
        <${LogChart} series=${res.series} findings=${h.findings} />
      </div>`}
    </div>
  <//>`;
}

export function TuneLogs() {
  const base = useTuneBase();
  const [data, setData] = useState({ items: [], running: null });
  const [loaded, setLoaded] = useState(false);
  const [err, setErr] = useState(null);
  const [name, setName] = useState('');
  const [hz, setHz] = useState(10);
  const [pick, setPick] = useState(null);
  const refresh = async () => { try { const r = await T.logs(); setData({ items: list(r), running: (r && r.running) || null }); setErr(null); } catch (e) { setErr(e); } finally { setLoaded(true); } };
  usePoll(refresh, data.running ? 1500 : 6000, [!!data.running]);
  const start = async () => {
    try { await T.logStart(name.trim() || `log-${new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '')}`, hz); toast('ok', t('Opname gestart.')); setName(''); await refresh(); } catch (e) { toast('error', errText(e)); }
  };
  const stop = async () => {
    try { const r = await T.logStop(); toast('ok', t('Opname bewaard.')); await refresh(); if (r && r.id) setPick(r.id); } catch (e) { toast('error', errText(e)); }
  };
  const importFile = async (file) => {
    if (!file) return;
    try {
      const r = await TT.importFile(file);
      toast('ok', t('Log geïmporteerd.'));
      for (const w of r.warnings || []) toast('warn', w);
      await refresh(); setPick(r.id);
    } catch (e) { toast('error', errText(e)); }
  };
  const logs = data.items;
  const chosen = logs.find((l) => l.id === pick) || null;
  const run = data.running;
  return html`<div class="page" data-tune="logs">
    <div class="ph"><div><h1>${t('Logs')}</h1><p>${t('Neem een rit op en laat AutoCAN kijken of de motor gezond blijft. Maak een log vóór en na een wijziging om ze te vergelijken.')}</p></div></div>
    ${err && html`<${LoadError} error=${err} onRetry=${refresh} />`}
    <${Card} title=${t('Opnemen')} icon="record" sub=${run ? t('Een opname loopt') : t('Alleen lezen: dit vraagt de auto alleen om waarden')}>
      ${run ? html`<div class="row wrap" style="gap:10px"><${Status} level="crit" icon="record"><b>${run.name}</b><//><span class="small muted num">${t('{n} metingen', { n: sampleCount(run) })} · ${t('{hz} per seconde', { hz: run.hz })}</span><span class="grow"></span>
        <${AsyncBtn} icon="stop" kind="danger" onClick=${stop}>${t('Stop en bewaar')}<//></div>`
    : html`<div class="row wrap" style="gap:10px;align-items:flex-end">
        <${Field} label=${t('Naam van het log')} cls="grow"><input class="inp" value=${name} onInput=${(e) => setName(e.currentTarget.value)} placeholder=${t('bijvoorbeeld: stock, 3e versnelling')} aria-label=${t('Naam van het log')} /><//>
        <${Field} label=${t('Metingen per seconde')}><select class="inp" value=${hz} onChange=${(e) => setHz(Number(e.currentTarget.value))} aria-label=${t('Metingen per seconde')}>${HZ.map((h) => html`<option key=${h} value=${h}>${h}</option>`)}</select><//>
        <${AsyncBtn} icon="record" kind="primary" onClick=${start}>${t('Opname starten')}<//></div>`}
    <//>
    <${Card} title=${t('Opgenomen logs')} icon="list" flush actions=${html`<label class="btn sm" style="cursor:pointer" title=${t('MF4, MDF, .ld, MegaSquirt, VBO, GPX, NMEA of CSV')}>${t('Log importeren')}
      <input type="file" class="sr" accept=".msl,.mlg,.mf4,.mdf,.dat,.ld,.vbo,.gpx,.nmea,.csv,.txt,.log" onChange=${(e) => { importFile(e.currentTarget.files[0]); e.currentTarget.value = ''; }} /></label>`}>
      ${!loaded ? html`<div class="prog ind"><i></i></div>` : !logs.length ? html`<${Empty} icon="activity" title=${t('Nog geen logs')}>${t('Start een opname en rij een stuk. Een volgas-stuk in een lage versnelling geeft het meeste te zien.')}<//>`
    : html`<div class="list" data-tune-loglist>${logs.map((l) => html`<button type="button" class=${`li btnlike ${pick === l.id ? 'tn-on' : ''}`} key=${l.id} onClick=${() => setPick(l.id)} aria-pressed=${String(pick === l.id)}>
        <span class="col grow" style="gap:1px"><span class="t ellipsis">${l.name}</span><span class="s">${when(l.started)} · ${durText(l.duration_s)} · ${t('{n} metingen', { n: num(sampleCount(l)) })}</span></span>
        <span class="small muted">${t('Bekijken')}</span></button>`)}</div>`}
    <//>
    ${chosen && html`<${Health} key=${chosen.id} log=${chosen} logs=${logs} />`}
    ${chosen && html`<${ProSlot} part="logview" key=${`view-${chosen.id}`} log=${chosen} logs=${logs} onDeleted=${() => { setPick(null); refresh(); }} onNew=${async (id) => { await refresh(); setPick(id); }} />`}
    ${logs.length > 0 && !chosen && html`<p class="small muted" style="margin:0">${t('Kies een log om de gezondheid te zien.')}</p>`}
    <${LogsPro} />
  </div>`;
}
