// Pure logic of the write screen's extra parts (tests/v8_flashtools/pure.mjs). No DOM, no requests.

/** What may be chosen as blocks: null = everything. An empty choice is also everything, never "nothing". */
export function blockChoice(blocks, picked) {
  const ids = (blocks || []).map((b) => b.id).filter((id) => picked.includes(id));
  return ids.length === 0 || ids.length === (blocks || []).length ? null : ids;
}
export const sameChoice = (a, b) => JSON.stringify(a || null) === JSON.stringify(b || null);

/** Is the last dry run about exactly this image and these blocks? */
export const dryRunCounts = (fl, image, blocks) => !!(fl && image && fl.dry_run_done_for === image && sameChoice(fl.blocks, blocks));

/** Does the typed serial number open the recovery? */
export const serialMatches = (typed, serial) => !!serial && String(typed || '').trim() === String(serial);

/** Rows of 16 bytes: {addr, hex, ascii}. The address is the one in the computer. */
export function hexRows(hex, start, per = 16) {
  const out = [];
  for (let i = 0; i < hex.length; i += per * 2) {
    const part = hex.slice(i, i + per * 2).match(/../g) || [];
    out.push({
      addr: (start + i / 2).toString(16).toUpperCase().padStart(8, '0'),
      hex: part.map((b) => b.toUpperCase()).join(' '),
      ascii: part.map((b) => { const c = parseInt(b, 16); return c >= 32 && c < 127 ? String.fromCharCode(c) : '.'; }).join(''),
    });
  }
  return out;
}
export const hexToBytes = (hex) => Uint8Array.from(hex.match(/../g) || [], (b) => parseInt(b, 16));

/** "0x80000000" or "256" -> number, anything else null. Same rule as the server, so the button can say what is missing. */
export function parseCount(text) {
  const s = String(text || '').trim();
  if (!/^(0x[0-9a-f]+|\d+)$/i.test(s)) return null;
  const n = Number(s);
  return Number.isSafeInteger(n) ? n : null;
}

/** A voltage a person typed: "13,4" or "13.4" -> 13.4; anything a 12 V car cannot have -> null. */
export function typedVolts(text) {
  const s = String(text || '').trim().replace(',', '.');
  const v = /^\d{1,2}(\.\d{1,2})?$/.test(s) ? Number(s) : NaN;
  return v >= 9 && v <= 16 ? v : null;
}

/** Voltage line during a transfer: null when the adapter cannot measure, else {level, v, low}. */
export function voltage(b) {
  if (!b || typeof b.v !== 'number') return null;
  return { v: b.v, low: b.low === true, level: b.low === true ? 'warn' : 'ok' };
}
