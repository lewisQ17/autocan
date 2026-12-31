// The id filter of the CAN screen: "7E8, 100-1FF, !3C0". Same syntax as autocan/can/filters.py (tests/v8_can compares the two).
// "!" leaves something out, "x" behind an id means 29-bit only, "1:" in front means bus 1 only.
const TERM = /^(!?)(?:(\d{1,2}):)?(?:0x)?([0-9a-f]{1,8})(x?)(?:-(?:0x)?([0-9a-f]{1,8})(x?))?$/i;

/** -> {include, exclude, bad}: bad is the first word that is not understood, or null. */
export function parseIds(text) {
  const out = { include: [], exclude: [], bad: null };
  for (const w of String(text || '').split(/[\s,;]+/).filter(Boolean)) {
    const m = TERM.exec(w);
    if (!m) { out.bad = out.bad || w; continue; }
    let lo = parseInt(m[3], 16), hi = m[5] ? parseInt(m[5], 16) : lo;
    if (hi < lo) [lo, hi] = [hi, lo];
    (m[1] ? out.exclude : out.include).push({ bus: m[2] ? Number(m[2]) : null, lo, hi, x: !!(m[4] || m[6]) });
  }
  return out;
}
const inside = (terms, bus, id, x) => terms.some((r) => id >= r.lo && id <= r.hi && (r.bus == null || r.bus === bus) && (x || !r.x));
export function idPasses(f, bus, id, x) {
  return (!f.include.length || inside(f.include, bus, id, !!x)) && !inside(f.exclude, bus, id, !!x);
}
export function idTerm(row, everyRow = []) {
  const same = [...everyRow].filter((r) => r.id === row.id);
  const bus = same.some((r) => r.bus !== row.bus) ? `${row.bus}:` : '';
  return `${bus}${row.id.toString(16).toUpperCase()}${row.x && same.some((r) => !r.x) ? 'x' : ''}`;
}
/** The filter text with this id left out as well. An "only this" term for the same id disappears instead of contradicting it. */
export function withHidden(text, term) {
  const words = String(text || '').split(/[\s,;]+/).filter(Boolean);
  const had = words.length;
  const rest = words.filter((w) => w.toUpperCase() !== term.toUpperCase());
  if (rest.length < had && rest.some((w) => !w.startsWith('!'))) return rest.join(', ');
  return [...rest.filter((w) => w.toUpperCase() !== `!${term}`.toUpperCase()), `!${term}`].join(', ');
}
