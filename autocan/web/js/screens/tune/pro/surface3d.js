// Tunen > editor: 3D surface of a table and 2D graph of one row/column, drawn on a plain <canvas> (no vendor library).
// Painter's algorithm: quads are sorted far to near. Nothing here changes data; it only shows the working values.
import { html, useRef, useEffect, useState } from '../../../lib.js';
import { t } from '../../../i18n.js';

/** Rotate (x,y,z in -1..1) by yaw (around the vertical axis) then pitch; return screen x, y and depth. */
export function project(x, y, z, yaw, pitch) {
  const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
  const x1 = x * cy - y * sy, y1 = x * sy + y * cy;
  return { sx: x1, sy: z * cp - y1 * sp, depth: y1 * cp + z * sp };
}

/** Normalised grid points: x,y in -1..1 over columns/rows, z in -1..1 over [lo,hi] (flat table = 0). */
export function surfacePoints(values) {
  const rows = values.length, cols = rows ? values[0].length : 0;
  let lo = Infinity, hi = -Infinity;
  for (const row of values) for (const v of row) { if (v < lo) lo = v; if (v > hi) hi = v; }
  const span = hi - lo;
  const pts = values.map((row, r) => row.map((v, c) => ({
    x: cols > 1 ? (c / (cols - 1)) * 2 - 1 : 0, y: rows > 1 ? (r / (rows - 1)) * 2 - 1 : 0, z: span > 0 ? ((v - lo) / span) * 2 - 1 : 0, v, t: span > 0 ? (v - lo) / span : 0.5 })));
  return { pts, lo, hi, rows, cols };
}

/** Projected quads sorted far to near: [{p:[4 {sx,sy}], t, depth, r, c}]. */
export function surfaceQuads(values, yaw, pitch) {
  const { pts, rows, cols } = surfacePoints(values);
  const pr = pts.map((row) => row.map((p) => ({ ...project(p.x, p.y, p.z * 0.7, yaw, pitch), t: p.t })));
  const quads = [];
  for (let r = 0; r + 1 < rows; r++) for (let c = 0; c + 1 < cols; c++) {
    const q = [pr[r][c], pr[r][c + 1], pr[r + 1][c + 1], pr[r + 1][c]];
    quads.push({ p: q, t: q.reduce((a, b) => a + b.t, 0) / 4, depth: q.reduce((a, b) => a + b.depth, 0) / 4, r, c });
  }
  quads.sort((a, b) => b.depth - a.depth);
  return quads;
}

const css = (el, name, fb) => (getComputedStyle(el).getPropertyValue(name) || '').trim() || fb;

/** 3D surface. Drag to rotate, buttons to reset. `selection` = {r0,c0,r1,c1}|null is outlined on the surface. */
export function Surface3D({ values, unit = '', height = 280, label = t('Oppervlak van de tabel') }) {
  const ref = useRef(null);
  const [view, setView] = useState({ yaw: -0.7, pitch: 0.6 });
  const drag = useRef(null);
  useEffect(() => {
    const cv = ref.current;
    if (!cv || !values || !values.length || !values[0].length) return;
    const w = cv.clientWidth || 480, dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(w * dpr); cv.height = Math.round(height * dpr);
    const g = cv.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, height);
    const quads = surfaceQuads(values, view.yaw, view.pitch);
    const sc = Math.min(w, height * 1.25) * 0.36, cx = w / 2, cy = height / 2;
    const accent = css(cv, '--accent', '#3b82f6'), line = css(cv, '--line', 'rgba(128,128,128,.35)');
    g.lineJoin = 'round';
    for (const q of quads) {
      g.beginPath();
      q.p.forEach((p, i) => { const X = cx + p.sx * sc, Y = cy - p.sy * sc; if (i) g.lineTo(X, Y); else g.moveTo(X, Y); });
      g.closePath();
      g.globalAlpha = 0.18 + 0.7 * q.t;
      g.fillStyle = accent; g.fill();
      g.globalAlpha = 1; g.strokeStyle = line; g.lineWidth = 0.6; g.stroke();
    }
  }, [values, view, height]);
  const down = (e) => { drag.current = { x: e.clientX, y: e.clientY, v: view }; e.currentTarget.setPointerCapture(e.pointerId); };
  const move = (e) => {
    const d = drag.current; if (!d) return;
    setView({ yaw: d.v.yaw + (e.clientX - d.x) * 0.01, pitch: Math.max(0.05, Math.min(1.5, d.v.pitch + (e.clientY - d.y) * 0.01)) });
  };
  const up = () => { drag.current = null; };
  return html`<div class="stack" style="gap:6px">
    <canvas ref=${ref} role="img" aria-label=${t('{label}. Sleep om te draaien.', { label })} style=${`width:100%;height:${height}px;touch-action:none;cursor:grab`}
      onPointerDown=${down} onPointerMove=${move} onPointerUp=${up} onPointerCancel=${up} data-pro-surface></canvas>
    <div class="row small muted" style="gap:8px"><span>${t('Sleep om te draaien')}${unit ? ` · ${t('hoogte = {unit}', { unit })}` : ''}</span>
      <button type="button" class="btn sm ghost" onClick=${() => setView({ yaw: -0.7, pitch: 0.6 })}>${t('Terug naar standaard')}</button></div>
  </div>`;
}

/** Line chart of one row or column. series = [{label, values:[]}], xs = axis values (or indices). */
export function Graph2D({ series, xs, unit = '', height = 200, label = t('Grafiek van een rij of kolom') }) {
  const ref = useRef(null);
  useEffect(() => {
    const cv = ref.current;
    if (!cv || !series || !series.length) return;
    const w = cv.clientWidth || 480, dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(w * dpr); cv.height = Math.round(height * dpr);
    const g = cv.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, height);
    const all = series.flatMap((s) => s.values);
    let lo = Math.min(...all), hi = Math.max(...all);
    if (hi === lo) { lo -= 1; hi += 1; }
    const n = series[0].values.length, L = 42, R = 8, Tp = 8, B = 18;
    const X = (i) => L + (n > 1 ? (i / (n - 1)) * (w - L - R) : (w - L - R) / 2), Y = (v) => Tp + (1 - (v - lo) / (hi - lo)) * (height - Tp - B);
    const ink = css(cv, '--muted', '#888'), accent = css(cv, '--accent', '#3b82f6');
    g.strokeStyle = ink; g.fillStyle = ink; g.font = '10px system-ui'; g.lineWidth = 0.5;
    g.beginPath(); g.moveTo(L, Tp); g.lineTo(L, height - B); g.lineTo(w - R, height - B); g.stroke();
    g.fillText(String(Math.round(hi * 100) / 100), 2, Tp + 8); g.fillText(String(Math.round(lo * 100) / 100), 2, height - B);
    (xs || []).forEach((x, i) => { if (n <= 12 || i % Math.ceil(n / 8) === 0) g.fillText(String(x), X(i) - 8, height - 4); });
    series.forEach((s, k) => {
      g.strokeStyle = k === 0 ? accent : ink; g.globalAlpha = k === 0 ? 1 : 0.55; g.lineWidth = k === 0 ? 2 : 1.2;
      g.setLineDash(k === 0 ? [] : [4, 3]);
      g.beginPath(); s.values.forEach((v, i) => { if (i) g.lineTo(X(i), Y(v)); else g.moveTo(X(i), Y(v)); }); g.stroke();
      g.setLineDash([]); g.globalAlpha = 1;
    });
  }, [series, xs, height]);
  return html`<div class="stack" style="gap:4px">
    <canvas ref=${ref} role="img" aria-label=${label} style=${`width:100%;height:${height}px`} data-pro-graph></canvas>
    ${series && series.length > 1 && html`<div class="small muted">${series.map((s, k) => html`<span key=${k} style="margin-right:12px">${k === 0 ? t('Doorgetrokken') : t('Gestippeld')}: ${s.label}</span>`)}${unit ? ` (${unit})` : ''}</div>`}
  </div>`;
}
