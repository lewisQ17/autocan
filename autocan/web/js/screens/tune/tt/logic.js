// Pure logic of the table tools screens (no DOM, no i18n): keys in a table grid, undo history, paste special, nearest cell,
// log playback, two logs with a time shift, scatter points. Tested in tests/v8_tabletools/logic_units.mjs.

/** Parse one typed or pasted number; comma or point. null when it is not a number. */
export function toNumber(s) {
  const c = String(s ?? '').trim().replace(/\s/g, '').replace(',', '.').replace(/%$/, '');
  return c !== '' && /^[-+]?(\d+(\.\d*)?|\.\d+)([eE][-+]?\d+)?$/.test(c) ? Number(c) : null;
}

/**
 * What a key press in the grid means. {type: 'undo'|'redo'|'step'|'type'|'commit'|'cancel', ...} or null.
 * + and - change the selection by one step of the shown decimals; with Shift ten times that. Typing digits builds a new value.
 */
export function keyAction(e, typed = '') {
  const mod = e.ctrlKey || e.metaKey;
  if (mod) {
    const k = String(e.key).toLowerCase();
    if (k === 'z') return { type: e.shiftKey ? 'redo' : 'undo' };
    if (k === 'y') return { type: 'redo' };
    return null;
  }
  if (e.altKey) return null;
  const plus = e.key === '+' || e.key === '=' || e.code === 'NumpadAdd';
  const minus = e.key === '-' || e.key === '_' || e.code === 'NumpadSubtract';
  // a minus with nothing typed yet lowers the cells; a negative value is typed as a number first ("5" then the sign is not needed)
  if ((plus || minus) && !typed) return { type: 'step', sign: plus ? 1 : -1, coarse: !!e.shiftKey };
  if (/^[0-9.,]$/.test(e.key) || (minus && typed)) return { type: 'type', text: typed + e.key };
  if (typed && e.key === 'Enter') return { type: 'commit' };
  if (typed && e.key === 'Escape') return { type: 'cancel' };
  if (typed && e.key === 'Backspace') return { type: 'type', text: typed.slice(0, -1) };
  return null;
}

export const stepSize = (decimals, coarse) => 10 ** -decimals * (coarse ? 10 : 1);

/** Undo history of immutable states: {past, now, future}. */
export const history = (now) => ({ past: [], now, future: [] });
export function push(h, next) {
  if (next === h.now) return h;
  return { past: [...h.past, h.now].slice(-200), now: next, future: [] };
}
export const undo = (h) => (h.past.length ? { past: h.past.slice(0, -1), now: h.past[h.past.length - 1], future: [h.now, ...h.future] } : h);
export const redo = (h) => (h.future.length ? { past: [...h.past, h.now], now: h.future[0], future: h.future.slice(1) } : h);

/** Clipboard text (tab separated) to rows of numbers, or null when a cell is not a number or the rows differ in length. */
export function parseBlock(text) {
  const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
  while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
  if (!lines.length) return null;
  const rows = lines.map((l) => l.split('\t').map(toNumber));
  return rows.every((r) => r.length === rows[0].length && r.every((v) => v != null)) ? rows : null;
}

/**
 * The cells a paste changes: [{r, c, value}], or null when it does not fit. mode: replace | add | multiply | percent.
 * One pasted number fills the whole selection rect {r0,c0,r1,c1}.
 */
export function pasteCells(current, rect, block, mode) {
  const rows = current.length, cols = rows ? current[0].length : 0;
  const one = block.length === 1 && block[0].length === 1;
  const r1 = one ? rect.r1 : rect.r0 + block.length - 1, c1 = one ? rect.c1 : rect.c0 + block[0].length - 1;
  if (r1 >= rows || c1 >= cols) return null;
  const out = [];
  for (let r = rect.r0; r <= r1; r++) {
    for (let c = rect.c0; c <= c1; c++) {
      const v = one ? block[0][0] : block[r - rect.r0][c - rect.c0];
      const a = current[r][c];
      out.push({ r, c, value: mode === 'add' ? a + v : mode === 'multiply' ? a * v : mode === 'percent' ? a * (1 + v / 100) : v });
    }
  }
  return out;
}

/** Index of the axis point for v; null when v is more than half a step outside the axis (same rule as the server). */
export function nearest(axis, v) {
  if (!axis || !axis.length || v == null || !Number.isFinite(v)) return null;
  const n = axis.length;
  if (n === 1) return 0;
  const rev = axis[n - 1] < axis[0];
  const a = rev ? [...axis].reverse() : axis;
  if (v < a[0] - (a[1] - a[0]) / 2 || v > a[n - 1] + (a[n - 1] - a[n - 2]) / 2) return null;
  let best = 0;
  for (let i = 1; i < n; i++) if (Math.abs(a[i] - v) < Math.abs(a[best] - v)) best = i;
  return rev ? n - 1 - best : best;
}

/** The active cell of a table for the current x/y values, or null when unknown or outside the axes. */
export function activeCell(xs, ys, x, y) {
  const c = nearest(xs, x);
  const r = ys && ys.length > 1 ? nearest(ys, y) : 0;
  return c == null || r == null ? null : { r, c };
}

/** Index of the last sample at or before time t (times ascending); 0 before the start. */
export function indexAt(times, t) {
  let lo = 0, hi = times.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (times[mid] <= t) lo = mid; else hi = mid - 1;
  }
  return Math.max(0, lo);
}

/** Two logs on one time axis, the second shifted by `shift` seconds: [t[], a[], b[]] with null where a log has no sample. */
export function shiftMerge(ta, va, tb, vb, shift) {
  const at = new Map();
  ta.forEach((t, i) => at.set(Math.round(t * 1000), [va[i], null]));
  tb.forEach((t, i) => {
    const k = Math.round((t + shift) * 1000);
    const cur = at.get(k);
    if (cur) cur[1] = vb[i]; else at.set(k, [null, vb[i]]);
  });
  const keys = [...at.keys()].sort((a, b) => a - b);
  return [keys.map((k) => k / 1000), keys.map((k) => at.get(k)[0]), keys.map((k) => at.get(k)[1])];
}

/** Scatter points {x, y, z} from rows, skipping unknown values; ranges for scaling. z is 0..1 of its range (or null without colour). */
export function scatterPoints(rows, xi, yi, zi) {
  const pts = rows.filter((r) => r[xi] != null && r[yi] != null && (zi == null || r[zi] != null)).map((r) => ({ x: r[xi], y: r[yi], z: zi == null ? null : r[zi] }));
  const range = (k) => pts.reduce((m, p) => [Math.min(m[0], p[k]), Math.max(m[1], p[k])], [Infinity, -Infinity]);
  const xr = range('x'), yr = range('y'), zr = zi == null ? null : range('z');
  return { pts: pts.map((p) => ({ ...p, f: zr ? (zr[1] === zr[0] ? 0.5 : (p.z - zr[0]) / (zr[1] - zr[0])) : null })), x: xr, y: yr, z: zr };
}

/** The column that probably belongs to a table axis, from its name and unit. null when unsure. */
export function guessColumn(axis, columns) {
  const s = `${(axis && axis.name) || ''} ${(axis && axis.unit) || ''}`.toLowerCase();
  const rules = [[/rpm|toeren|drehzahl|1\/min/, ['rpm']], [/pedal|pedaal/, ['pedal', 'throttle']], [/throttle|gasklep/, ['throttle', 'pedal']],
    [/load|belasting|last/, ['load']], [/kpa|map|druk|boost/, ['map', 'boost']], [/coolant|koelvloeistof/, ['coolant']]];
  for (const [re, cols] of rules) if (re.test(s)) return cols.find((c) => columns.includes(c)) || null;
  return null;
}

/** "0x1A2B" or "6699" to a number, or null. */
export function parseAddress(s) {
  const c = String(s ?? '').trim();
  if (/^0x[0-9a-f]+$/i.test(c)) return parseInt(c.slice(2), 16);
  return /^\d+$/.test(c) ? Number(c) : null;
}
export const hexAddr = (n) => `0x${Number(n).toString(16).toUpperCase().padStart(4, '0')}`;

/** The column of another log that holds the same as `name`: the same name, or the speed of a GPS next to the speed of the car. */
export function partner(name, names) {
  if (names.includes(name)) return name;
  const speed = ['speed', 'gps_speed'];
  return speed.includes(name) ? names.find((n) => speed.includes(n)) || '' : '';
}
