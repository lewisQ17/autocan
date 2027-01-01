// Pure logic of the analyse screens (no DOM): bit fields in DBC numbering (bit = byte*8 + bit), undo, small drawings.

/** The bits of a field from most to least significant, or null when it does not fit in `dlc` bytes. */
export function cellsOf(start, length, order, dlc) {
  const out = [];
  if (!Number.isInteger(start) || !Number.isInteger(length) || start < 0 || length < 1) return null;
  if (order === 'little') {
    if (start + length > dlc * 8) return null;
    for (let k = start + length - 1; k >= start; k--) out.push(k);
    return out;
  }
  let byte = Math.floor(start / 8), bit = start % 8;
  for (let i = 0; i < length; i++) {
    if (byte >= dlc) return null;
    out.push(byte * 8 + bit);
    if (bit === 0) { byte += 1; bit = 7; } else bit -= 1;
  }
  return out;
}

/** The start bit and length of the stretch between two cells dragged over in the grid (in reading order: byte, bit 7..0). */
export function rangeOf(cellA, cellB, order) {
  const seq = (c) => Math.floor(c / 8) * 8 + (7 - (c % 8));       // position in reading order
  const cell = (s) => Math.floor(s / 8) * 8 + (7 - (s % 8));
  const [lo, hi] = [seq(cellA), seq(cellB)].sort((x, y) => x - y);
  if (order === 'big') return { start: cell(lo), length: hi - lo + 1 };
  const [a, b] = [cellA, cellB].sort((x, y) => x - y);            // little endian counts in bit numbers
  return { start: a, length: b - a + 1 };
}

/** Raw and scaled value of a signal in `bytes` (array of numbers); null when it does not fit. */
export function valueOf(sig, bytes) {
  const cells = cellsOf(sig.start, sig.length, sig.order, bytes.length);
  if (!cells) return null;
  let raw = 0n;
  for (const c of cells) raw = (raw << 1n) | BigInt((bytes[Math.floor(c / 8)] >> (c % 8)) & 1);
  if (sig.float && (sig.length === 32 || sig.length === 64)) {
    const view = new DataView(new ArrayBuffer(8));
    view.setBigUint64(0, raw, true);
    const v = sig.length === 32 ? view.getFloat32(0, true) : view.getFloat64(0, true);
    return Number.isFinite(v) ? { raw: v, value: v * sig.factor + sig.offset } : null;
  }
  if (sig.signed && raw >> BigInt(sig.length - 1)) raw -= 1n << BigInt(sig.length);
  const n = Number(raw);
  return { raw: n, value: n * sig.factor + sig.offset };
}

export function hexToBytes(text) {
  const clean = String(text || '').replace(/[\s,:-]/g, '');
  if (clean.length % 2 || /[^0-9a-f]/i.test(clean)) return null;
  return clean ? clean.match(/../g).map((x) => parseInt(x, 16)) : [];
}

/** Undo: a list of earlier states, newest last, at most 100. */
export function remember(history, state) {
  const out = history.concat([JSON.stringify(state)]);
  return out.length > 100 ? out.slice(out.length - 100) : out;
}
export function undo(history) {
  if (!history.length) return null;
  return { history: history.slice(0, -1), state: JSON.parse(history[history.length - 1]) };
}

/** SVG path of a small line over `values`. */
export function sparkPath(values, w, h) {
  if (!values || values.length < 2) return '';
  const lo = Math.min(...values), hi = Math.max(...values), span = hi - lo || 1;
  return values.map((v, i) => `${i ? 'L' : 'M'}${((i / (values.length - 1)) * w).toFixed(1)} ${(1 + (1 - (v - lo) / span) * (h - 2)).toFixed(1)}`).join('');
}

/** Graphs are named A to H so that a formula can use them. */
export const LETTERS = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H'];
const lettersIn = (formula) => (String(formula).match(/[A-Za-z_][A-Za-z_0-9]*/g) || []).filter((w) => w.length === 1).map((w) => w.toUpperCase());

/** The list with one graph more: the first free letter, and the oldest one makes room when there are eight. */
export function addSpec(specs, spec) {
  const list = specs.length >= 8 ? dropSpec(specs, 0) : specs;
  if (spec.formula) return list.concat([spec]);
  const used = new Set(list.map((s) => s.key));
  return list.concat([{ ...spec, key: LETTERS.find((l) => !used.has(l)) }]);
}

/** The list without graph i; a calculated graph that used it goes along. */
export function dropSpec(specs, i) {
  const gone = specs[i];
  return specs.filter((s, n) => n !== i && !(s.formula && gone.key && lettersIn(s.formula).includes(gone.key)));
}

/** Index of the point closest to x in a sorted list, or -1. */
export function nearest(xs, x) {
  if (!xs.length) return -1;
  let lo = 0, hi = xs.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (xs[m] < x) lo = m; else hi = m; }
  return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi;
}

export const idText = (id, x) => id.toString(16).toUpperCase().padStart(x ? 8 : 3, '0');
