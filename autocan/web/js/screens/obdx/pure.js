// Pure logic of the obdx screens (no DOM): graph window and cursor, playback sampling, tile options, history buffer.

export const WINDOWS = [30, 60, 300, 900];
export const HISTORY_S = 900;
const HISTORY_POINTS = 6000;

/** Append the samples of pts that are newer than what buf has; drop what is older than 15 minutes. */
export function extend(buf, pts) {
  const last = buf.length ? buf[buf.length - 1][0] : -Infinity;
  for (const p of pts || []) if (p[0] > last && typeof p[1] === 'number') buf.push(p);
  const end = buf.length ? buf[buf.length - 1][0] : 0;
  let cut = Math.max(0, buf.length - HISTORY_POINTS);
  while (cut < buf.length && buf[cut][0] < end - HISTORY_S) cut++;
  if (cut) buf.splice(0, cut);
  return buf;
}

/** The visible part: [x0, x1] for a window of `win` seconds ending `back` seconds before `end`. */
export function viewOf(end, win, back) {
  const x1 = end - Math.max(0, back || 0);
  return [x1 - win, x1];
}

/** Last sample at or before t (binary search), null when there is none. */
export function sampleAt(pts, t) {
  let lo = 0, hi = (pts || []).length - 1, found = null;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (pts[mid][0] <= t) { found = pts[mid]; lo = mid + 1; } else hi = mid - 1;
  }
  return found;
}

/** SVG path of the samples inside [x0, x1] on a W x H panel, with the y range used. */
export function pathOf(pts, x0, x1, W, H) {
  const vis = (pts || []).filter((p) => typeof p[1] === 'number' && p[0] >= x0 && p[0] <= x1);
  if (!vis.length) return { d: '', lo: null, hi: null };
  let lo = Infinity, hi = -Infinity;
  for (const p of vis) { if (p[1] < lo) lo = p[1]; if (p[1] > hi) hi = p[1]; }
  const min = lo, max = hi;
  if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
  const d = vis.map((p, i) => `${i ? 'L' : 'M'}${(((p[0] - x0) / (x1 - x0)) * W).toFixed(1)} ${(2 + (1 - (p[1] - lo) / (hi - lo)) * (H - 4)).toFixed(1)}`).join('');
  return { d, lo: min, hi: max };
}

export const TILE_COLOURS = ['#4f8cff', '#2fbf71', '#f5a524', '#b06cff', '#14b8c4'];

/** Only known, sane tile options survive (a stored layout may be old or damaged). */
export function cleanOpt(o) {
  if (!o || typeof o !== 'object') return undefined;
  const out = {};
  for (const k of ['min', 'max', 'red']) if (typeof o[k] === 'number' && Number.isFinite(o[k])) out[k] = o[k];
  if ('min' in out && 'max' in out && out.max <= out.min) { delete out.min; delete out.max; }
  if (TILE_COLOURS.includes(o.colour)) out.colour = o.colour;
  if (o.wide === true) out.wide = true;
  return Object.keys(out).length ? out : undefined;
}
