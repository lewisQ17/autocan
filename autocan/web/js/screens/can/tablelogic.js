// Pure logic of the CAN table: which bytes to highlight, the "ignore what moves now" notch with undo, and which rows to hide.
// Nothing here touches the page; tests/v8_can/can_units.mjs runs it in node.
export const NOTCH_S = 5;             // how long the notch listens for bits that move by themselves
export const RECENT_S = 10;           // "changed" for the hide switch: within this many seconds
export const SILENT_S = 5;            // an id is silent after this long, or after three of its own intervals

export const keyOf = (r) => `${r.bus}:${r.id}:${r.x ? 1 : 0}`;
const bytesOf = (hex) => (String(hex || '').match(/../g) || []).map((b) => parseInt(b, 16) || 0);
const toHex = (list) => list.map((b) => b.toString(16).padStart(2, '0')).join('');

export class Tracker {
  constructor() { this.clear(); }

  clear() {
    this.seen = new Map();            // key -> {d: [byte], chg: [count per byte], last: time of the last change that counts}
    this.masks = new Map();           // key -> [bits per byte that no longer count]
    this.history = [];                // earlier masks, newest last
    this.learning = null;             // {until, masks}
  }

  /** rows: the table rows; now: server time in seconds. */
  update(rows, now) {
    if (this.learning && now >= this.learning.until) this.finishNotch();
    for (const r of rows) {
      const key = keyOf(r);
      const d = bytesOf(r.d), moved = bytesOf(r.changed);
      let s = this.seen.get(key);
      if (!s || s.d.length !== d.length) { s = { d, chg: d.map(() => 0), last: s ? now : null }; this.seen.set(key, s); }
      if (this.learning) {
        const m = this.learning.masks.get(key) || [];
        d.forEach((b, i) => { m[i] = (m[i] || 0) | (moved[i] || 0) | (b ^ s.d[i]); });
        this.learning.masks.set(key, m);
      }
      const mask = this.masks.get(key) || [];
      d.forEach((b, i) => { if ((b ^ s.d[i]) & ~(mask[i] || 0) & 0xff) { s.chg[i] += 1; s.last = now; } });
      if (moved.some((b, i) => b & ~(mask[i] || 0) & 0xff)) s.last = now;
      s.d = d;
    }
  }

  startNotch(now, seconds = NOTCH_S) { this.learning = { until: now + seconds, masks: new Map() }; }
  finishNotch() {
    if (!this.learning) return;
    this.history.push(this.masks);
    const next = new Map([...this.masks].map(([k, m]) => [k, [...m]]));
    for (const [k, m] of this.learning.masks) {
      const cur = next.get(k) || [];
      m.forEach((b, i) => { cur[i] = (cur[i] || 0) | b; });
      next.set(k, cur);
    }
    this.masks = next;
    this.learning = null;
    for (const s of this.seen.values()) s.last = null;       // from here on only something new counts as a change
  }
  undoNotch() {
    if (this.learning) { this.learning = null; return; }
    if (this.history.length) this.masks = this.history.pop();
  }

  /** Bits that stopped counting, over all ids. */
  get ignored() {
    let n = 0;
    for (const m of this.masks.values()) for (const b of m) for (let v = b || 0; v; v &= v - 1) n += 1;
    return n;
  }
  changes(r) { const s = this.seen.get(keyOf(r)); return s ? s.chg : []; }
  /** r.changed without the bits of the notch. */
  changed(r) { const m = this.masks.get(keyOf(r)) || []; return toHex(bytesOf(r.changed).map((b, i) => b & ~(m[i] || 0) & 0xff)); }
  isQuiet(r, now) { const s = this.seen.get(keyOf(r)); return !s || s.last == null || now - s.last > RECENT_S; }
}

export function isSilent(r, now) {
  const own = r.count > 1 ? (r.last - r.first) / (r.count - 1) : 0;
  return now - r.last > Math.max(SILENT_S, 3 * own);
}
