// One small uPlot panel per signal (its own scale), a shared cursor and drag to zoom. x = seconds since the start.
import { html, useEffect, useRef, useState } from '../../lib.js';
import uPlot from '../../../vendor/uPlot.esm.js';
import { autoNum, num } from '../../format.js';
import { t } from '../../i18n.js';
import { nearest } from './pure.js';

function cssVar(name, fallback) {
  try { return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback; } catch { return fallback; }
}

function Panel({ s, t0, t1, onZoom, onCursor }) {
  const box = useRef(null);
  useEffect(() => {
    const el = box.current;
    if (!el || !s.t.length) return undefined;
    const grid = cssVar('--line', 'rgba(165,190,235,.11)'), tick = cssVar('--text-3', '#8592aa');
    const axis = { stroke: tick, grid: { stroke: grid, width: 1 }, ticks: { show: false }, font: '11px sans-serif' };
    const u = new uPlot({
      width: Math.max(160, el.clientWidth), height: 130, legend: { show: false },
      cursor: { sync: { key: 'analyse' }, drag: { x: true, y: false, setScale: false }, points: { size: 8 } },
      scales: { x: { time: false, range: () => [t0, t1] } },
      axes: [{ ...axis, values: (_u, vals) => vals.map((v) => `${num(v, t1 - t0 < 5 ? 2 : t1 - t0 < 60 ? 1 : 0)} s`), space: 70 },
        { ...axis, size: 56, values: (_u, vals) => vals.map((v) => autoNum(v)) }],
      series: [{}, { stroke: cssVar('--accent', '#6ea8fe'), width: 2, points: { show: s.t.length < 40 } }],
      hooks: {
        setCursor: [(p) => { const x = p.cursor.left >= 0 ? p.posToVal(p.cursor.left, 'x') : null; onCursor(x); }],
        setSelect: [(p) => {
          if (p.select.width > 4) onZoom(p.posToVal(p.select.left, 'x'), p.posToVal(p.select.left + p.select.width, 'x'));
        }],
      },
    }, [s.t, s.v], el);
    const ro = new ResizeObserver(() => { const w = el.clientWidth; if (w > 0 && Math.abs(w - u.width) > 2) u.setSize({ width: w, height: 130 }); });
    ro.observe(el);
    return () => { ro.disconnect(); u.destroy(); };
  }, [s, t0, t1]);
  return html`<div class="chart-wrap" style="height:130px" ref=${box} role="img" aria-label=${`${s.label}: ${autoNum(Math.min(...s.v))} – ${autoNum(Math.max(...s.v))} ${s.unit}`}></div>`;
}

export function Charts({ series, t0, t1, onZoom, onRemove }) {
  const [cursor, setCursor] = useState(null);
  return html`<div class="col" style="gap:14px">
    <div class="small muted" aria-live="off">${cursor == null ? t('Sleep over een grafiek om in te zoomen.') : t('Aanwijzer op {s} s', { s: num(cursor, 3) })}</div>
    ${series.map((s, i) => {
      const at = cursor == null ? -1 : nearest(s.t, cursor);
      return html`<div key=${`${s.bus}-${s.id}-${s.label}-${i}`} class="col" style="gap:4px">
        <div class="row wrap" style="gap:8px">
          ${s.key && html`<span class="mono small c-acc" title=${t('De letter van deze grafiek in een formule')}>${s.key}</span>`}<b class="small">${s.title}</b><span class="small muted">${s.unit}</span>
          <span class="mono small">${at >= 0 ? autoNum(s.v[at]) : ''}</span>
          <span class="spacer"></span>
          ${s.sampled && html`<span class="tiny faint">${t('steekproef')}</span>`}
          <button type="button" class="btn sm ghost" onClick=${() => onRemove(i)}>${t('Weg')}</button>
        </div>
        ${s.t.length ? html`<${Panel} s=${s} t0=${t0} t1=${t1} onZoom=${onZoom} onCursor=${setCursor} />`
          : html`<div class="small muted">${t('Geen waarden in dit stuk.')}</div>`}
      </div>`;
    })}
  </div>`;
}
