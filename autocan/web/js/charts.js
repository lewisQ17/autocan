// Graphics: arc gauge, sparkline, rolling multi-series chart (uPlot).
import { html, useEffect, useRef } from './lib.js';
import uPlot from '../vendor/uPlot.esm.js';
import { autoNum, num, DASH } from './format.js';
import { t } from './i18n.js';
import { localeTag } from './i18n-data.js';

const CX = 60, CY = 58, R = 46, A0 = 150, SWEEP = 240;
const pt = (deg, r = R) => {
  const a = (deg * Math.PI) / 180;
  return [CX + r * Math.cos(a), CY + r * Math.sin(a)];
};
function arcPath(f0, f1, r = R) {
  const a0 = A0 + SWEEP * Math.max(0, Math.min(1, f0));
  const a1 = A0 + SWEEP * Math.max(0, Math.min(1, f1));
  if (a1 - a0 < 0.01) return '';
  const [x0, y0] = pt(a0, r), [x1, y1] = pt(a1, r);
  return `M${x0.toFixed(2)} ${y0.toFixed(2)}A${r} ${r} 0 ${a1 - a0 > 180 ? 1 : 0} 1 ${x1.toFixed(2)} ${y1.toFixed(2)}`;
}

/**
 * Arc meter. zones: [[from, to, 'ok'|'warn'|'crit']] drawn as a thin outer ring; the value arc takes the
 * colour of the zone it is in (meaning), otherwise the accent colour.
 */
export function ArcGauge({ value, min = 0, max = 100, unit, text, zones = [], size }) {
  const has = typeof value === 'number' && Number.isFinite(value);
  const span = max - min || 1;
  const f = has ? (value - min) / span : 0;
  let colour = 'var(--accent)';
  if (has) for (const [a, b, lvl] of zones) if (value >= a && value <= b) colour = `var(--${lvl})`;
  const shown = text != null ? text : has ? autoNum(value) : DASH;
  return html`<svg class="arc" viewBox="0 0 120 92" style=${size ? `max-width:${size}px` : ''} role="img" aria-label=${`${shown} ${unit || ''}`}>
    <path d=${arcPath(0, 1)} stroke="var(--track)" stroke-width="7" fill="none" stroke-linecap="round" />
    ${zones.map(([a, b, lvl]) => html`<path d=${arcPath((a - min) / span, (b - min) / span, R + 8)} stroke=${`var(--${lvl})`} stroke-width="2" fill="none" opacity="0.7" />`)}
    ${has && html`<path d=${arcPath(0, Math.max(f, 0.004))} stroke=${colour} stroke-width="7" fill="none" stroke-linecap="round" style="transition: d .25s ease" />`}
    <text x="60" y="62" text-anchor="middle" fill="var(--text)" style="font: 300 25px var(--display); font-variant-numeric: tabular-nums; letter-spacing:-.5px">${shown}</text>
    <text x="60" y="78" text-anchor="middle" fill="var(--text-2)" style="font: 400 10px var(--sans)">${unit || ''}</text>
    <text x=${pt(A0, R)[0]} y="90" text-anchor="middle" fill="var(--text-3)" style="font: 400 8px var(--sans)">${autoNum(min)}</text>
    <text x=${pt(A0 + SWEEP, R)[0]} y="90" text-anchor="middle" fill="var(--text-3)" style="font: 400 8px var(--sans)">${autoNum(max)}</text>
  </svg>`;
}

/**
 * Sparkline of [[t, v]] points. The line fills the width from the first sample on, and only starts sliding once
 * `window` seconds of data exist; fewer than three samples show a calm dashed line instead of a 1 px tick.
 */
export function Spark({ pts, w = 108, h = 28, window = 60, now, colour = 'var(--accent)' }) {
  const tEnd = now || (pts && pts.length ? pts[pts.length - 1][0] : 0);
  const shown = (pts || []).filter((p) => p[0] >= tEnd - window && p[0] <= tEnd && typeof p[1] === 'number');
  if (shown.length < MIN_POINTS) return html`<svg width=${w} height=${h} aria-hidden="true"><line x1="0" x2=${w} y1=${h / 2} y2=${h / 2} stroke="var(--track)" stroke-dasharray="2 3" /></svg>`;
  const t0 = shown[0][0];
  const span = Math.max(tEnd - t0, 1e-6);
  let lo = Infinity, hi = -Infinity;
  for (const [, v] of shown) { if (v < lo) lo = v; if (v > hi) hi = v; }
  if (hi - lo < 1e-9) { hi += 1; lo -= 1; }
  const pad = 2;
  const d = shown.map(([t, v], i) => {
    const x = ((t - t0) / span) * w;
    const y = pad + (1 - (v - lo) / (hi - lo)) * (h - pad * 2);
    return `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`;
  }).join('');
  return html`<svg width=${w} height=${h} aria-hidden="true"><path d=${d} fill="none" stroke=${colour} stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" /></svg>`;
}

/** Horizontal bar for a value within [min, max]. */
export function MiniBar({ value, min = 0, max = 100 }) {
  const f = typeof value === 'number' ? Math.max(0, Math.min(1, (value - min) / (max - min || 1))) : 0;
  return html`<div class="bar"><i style=${`width:${(f * 100).toFixed(1)}%`}></i></div>`;
}

function cssVar(name, fallback) {
  try {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  } catch { return fallback; }
}

const MIN_POINTS = 3;                                     // fewer samples than this do not make a readable line
const SECOND_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400];
const NICE_STEPS = (() => { const out = []; for (let e = -3; e <= 6; e++) for (const m of [1, 2, 5]) out.push(+(m * 10 ** e).toPrecision(3)); return out; })();
const AXIS_FONT = '11px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';

/** Tick labels with just enough decimals for the step, so two ticks never read the same ("117, 117, 116"). */
function tickLabels(vals) {
  const step = vals.length > 1 ? Math.abs(vals[1] - vals[0]) : 1;
  const dec = step >= 1 || !(step > 0) ? 0 : Math.min(3, Math.ceil(-Math.log10(step) - 1e-9));
  return vals.map((v) => (v == null ? '' : num(v, dec)));
}
function clockLabel(t) {
  const d = new Date(t * 1000);
  return d.toLocaleTimeString(localeTag(), { minute: '2-digit', second: '2-digit' });
}

/** What a screen reader says instead of the lines: per line the latest, lowest and highest value. */
function spoken(series) {
  return series.map((s) => {
    const v = s.pts.map((p) => p[1]).filter((x) => typeof x === 'number');
    return v.length ? t('{naam}: nu {v}, laagste {a}, hoogste {b} {u}', { naam: s.label, v: autoNum(v[v.length - 1]), a: autoNum(Math.min(...v)), b: autoNum(Math.max(...v)), u: s.unit || '' }) : s.label;
  }).join('. ');
}

/** One uPlot panel: one y-axis, one unit. x0/x1 come in through a ref so new data does not rebuild the plot. */
function Panel({ series, x0, x1, height, sync }) {
  const box = useRef(null);
  const plot = useRef(null);
  const range = useRef([x0, x1]);
  range.current = [x0, x1];
  const sig = series.map((s) => `${s.key}|${s.unit}|${s.colour}`).join(',');

  useEffect(() => {
    const el = box.current;
    if (!el || !series.length) return undefined;
    const grid = cssVar('--line', 'rgba(165,190,235,.11)');
    const tick = cssVar('--text-3', '#8592aa');
    const opts = {
      width: Math.max(160, el.clientWidth), height,
      legend: { show: false },
      cursor: { drag: { x: false, y: false }, points: { size: 6 }, sync: { key: sync || 'autocan' } },
      scales: {
        x: { time: true, range: () => range.current },
        y: { auto: true, range: (self, lo, hi) => {
          if (lo == null || hi == null) return [0, 1];
          if (hi - lo < 1e-9) { const p = Math.max(Math.abs(hi) * 0.05, 1); return [lo - p, hi + p]; }
          const p = (hi - lo) * 0.12; return [lo - p, hi + p];
        } },
      },
      axes: [
        { stroke: tick, grid: { stroke: grid, width: 1 }, ticks: { show: false }, font: AXIS_FONT, space: 64, incrs: SECOND_STEPS,
          values: (u, vals) => vals.map(clockLabel) },
        { stroke: tick, grid: { stroke: grid, width: 1 }, ticks: { show: false }, font: AXIS_FONT, size: 50, space: 24, incrs: NICE_STEPS,
          values: (u, vals) => tickLabels(vals) },
      ],
      series: [{}, ...series.map((s) => ({ label: s.label, scale: 'y', stroke: s.colour, width: 1.8, spanGaps: true, points: { show: false } }))],
    };
    let u;
    try {
      u = new uPlot(opts, buildData(series), el);
    } catch (e) {
      console.error('grafiek kon niet starten', e);
      return undefined;
    }
    plot.current = u;
    const ro = new ResizeObserver(() => { const w = el.clientWidth; if (w > 0 && Math.abs(w - u.width) > 2) u.setSize({ width: w, height }); });
    ro.observe(el);
    return () => { ro.disconnect(); u.destroy(); plot.current = null; };
  }, [sig, height]);

  useEffect(() => {
    const u = plot.current;
    if (u) u.setData(buildData(series));
  });

  return html`<div class="chart-wrap" style=${`height:${height}px`} ref=${box} role="img" aria-label=${spoken(series)}></div>`;
}

/**
 * Rolling chart. series: [{key, label, unit, colour, pts: [[t, v]]}], same order every tick.
 * Series with different units never share an axis: each unit gets its own small chart with its own scale (small multiples).
 * The time axis starts at the first sample and only slides once `window` seconds exist, so a fresh chart is not a spike on
 * the right edge. Under three samples it shows a short wait message instead of a line.
 */
export function LiveChart({ series, window = 60, now, height = 260 }) {
  const syncKey = useRef(`c${Math.random().toString(36).slice(2, 8)}`);
  if (!series.length) return null;
  const groups = [];
  for (const s of series) {
    const u = s.unit || s.key;
    let g = groups.find((x) => x.unit === u);
    if (!g) { g = { unit: u, series: [] }; groups.push(g); }
    g.series.push(s);
  }
  let first = Infinity, last = -Infinity, most = 0;
  for (const s of series) {
    if (!s.pts.length) continue;
    first = Math.min(first, s.pts[0][0]);
    last = Math.max(last, s.pts[s.pts.length - 1][0]);
    most = Math.max(most, s.pts.length);
  }
  if (most < MIN_POINTS || !Number.isFinite(first)) {
    return html`<div class="chart-wait small muted" style=${`height:${Math.min(height, 140)}px`}>${t('Even geduld: de grafiek verschijnt na een paar metingen.')}</div>`;
  }
  const end = Number.isFinite(now) && now ? now : last;
  let x0 = Math.max(first, end - window);
  if (end - x0 < 1) x0 = end - 1;
  if (groups.length === 1) {
    return html`<div class="charts"><${Panel} series=${groups[0].series} x0=${x0} x1=${end} height=${height} sync=${syncKey.current} /></div>`;
  }
  const each = groups.length === 2 ? Math.round(height * 0.62) : Math.max(116, Math.round(height * 0.5));
  return html`<div class="charts multi">
    ${groups.map((g) => html`<div class="chart-panel" key=${g.unit}>
      <div class="chart-h">
        ${g.series.map((s) => html`<span class="chart-s" key=${s.key}><i style=${`background:${s.colour}`}></i><span class="ellipsis">${s.label}</span></span>`)}
        <span class="chart-u">${g.unit}</span>
      </div>
      <${Panel} series=${g.series} x0=${x0} x1=${end} height=${each} sync=${syncKey.current} />
    </div>`)}
  </div>`;
}

function buildData(series) {
  const ts = new Set();
  for (const s of series) for (const p of s.pts) ts.add(p[0]);
  const xs = [...ts].sort((a, b) => a - b);
  const idx = new Map(xs.map((t, i) => [t, i]));
  const ys = series.map((s) => {
    const arr = new Array(xs.length).fill(null);
    for (const [t, v] of s.pts) arr[idx.get(t)] = v;
    return arr;
  });
  return [xs, ...ys];
}
