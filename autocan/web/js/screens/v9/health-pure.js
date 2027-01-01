// Calculations for the charts of health.js, without a browser (tests/v9_health/units.mjs).
/** Middle value of a list (the average of the middle two). */
export function middle(list) {
  const s = [...list].sort((a, b) => a - b), n = s.length;
  return n ? (s[(n - 1) >> 1] + s[n >> 1]) / 2 : null;
}
/** {label: value} -> bars that stand above or below the middle: [{no, value, off, size}] with size -1..1 of the largest distance (at least `least`). */
export function around(values, least = 0) {
  const rows = Object.entries(values || {});
  const mid = middle(rows.map(([, v]) => v));
  const far = Math.max(least, ...rows.map(([, v]) => Math.abs(v - mid)));
  return { mid, far, rows: rows.map(([no, value]) => ({ no, value, off: value - mid, size: far ? (value - mid) / far : 0 })) };
}
/** Bars from zero: size 0..1 of the largest. */
export function fromZero(values) {
  const rows = Object.entries(values || {});
  const top = Math.max(0, ...rows.map(([, v]) => Math.abs(v)));
  return rows.map(([no, value]) => ({ no, value, size: top ? Math.abs(value) / top : 0 }));
}
/** SVG path of a trace in a box of w x h, with the places of the marked tops. */
export function tracePath(trace, w, h) {
  const v = trace.values, lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1, dx = w / Math.max(1, v.length - 1);
  const y = (x) => h - 4 - ((x - lo) / span) * (h - 20);
  return { d: v.map((x, i) => `${i ? 'L' : 'M'}${(i * dx).toFixed(1)} ${y(x).toFixed(1)}`).join(''),
    tops: trace.tops.map(([t, slot]) => { const i = Math.min(v.length - 1, Math.round(t / trace.step)); return { x: i * dx, y: y(v[i]), slot }; }) };
}
/** The first `n` marked tops of a trace with a little around them: a whole start of ten seconds is too much for a phone. */
export function firstPart(trace, n) {
  const tops = trace.tops.slice(0, n), pad = tops.length > 1 ? tops[1][0] - tops[0][0] : 0.1;
  if (!tops.length) return trace;
  const a = Math.max(0, Math.floor((tops[0][0] - pad) / trace.step)), b = Math.min(trace.values.length, Math.ceil((tops[tops.length - 1][0] + pad) / trace.step));
  return { step: trace.step, values: trace.values.slice(a, b), tops: tops.map(([t, s]) => [t - a * trace.step, s]) };
}
