// Pure logic of the v6 tools screens (leren, vervangen, rapport, displays). No DOM, no network: testable in node.

import { t } from '../../i18n.js';

const HEX = /^([0-9a-f]{2})*$/i;

/** Decode one display channel from a hex string. Linear on a byte slice (optionally signed); without scale the raw hex. null = no/too short data. */
export function decodeChannel(ch, hex) {
  if (typeof hex !== 'string' || !HEX.test(hex.replace(/\s+/g, ''))) return null;
  const h = hex.replace(/\s+/g, '').toUpperCase();
  const sc = ch && ch.scale;
  if (!sc) return h;
  const { start, len } = sc;
  if (!(len >= 1) || !(start >= 0) || (start + len) * 2 > h.length) return null;
  let raw = 0n;
  for (let i = 0; i < len; i += 1) raw = (raw << 8n) | BigInt(parseInt(h.slice((start + i) * 2, (start + i) * 2 + 2), 16));
  if (sc.signed) {
    const bits = BigInt(len * 8);
    if (raw >= (1n << (bits - 1n))) raw -= (1n << bits);
  }
  const v = Number(raw) * Number(sc.factor ?? 1) + Number(sc.offset ?? 0);
  return Math.round(v * 1e6) / 1e6;
}

/** Index of the last sample with sample.t <= t (-1 before the first one). Samples are ordered by t. */
export function playbackIndex(samples, t) {
  if (!Array.isArray(samples) || !samples.length || !(t >= samples[0].t)) return -1;
  let lo = 0;
  let hi = samples.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (samples[mid].t <= t) lo = mid; else hi = mid - 1;
  }
  return lo;
}

const codes = (snap) => new Set(((snap && snap.modules) || []).flatMap((m) => (m.dtcs || []).map((d) => d.code)));

/** Fixed / new / still-present DTC codes between a before and an after snapshot (after null = nothing known yet). */
export function reportDiff(before, after) {
  const b = codes(before);
  const a = after ? codes(after) : new Set();
  const sort = (s) => [...s].sort();
  if (!after) return { fixed: [], new: [], still: [] };
  return { fixed: sort([...b].filter((c) => !a.has(c))), new: sort([...a].filter((c) => !b.has(c))), still: sort([...a].filter((c) => b.has(c))) };
}

/** One-line label of a transaction for the table. */
export function txLabel(tx) {
  const addr = tx.ext ? tx.tx_id.toString(16).toUpperCase().padStart(8, '0') : tx.tx_id.toString(16).toUpperCase().padStart(3, '0');
  const req = (tx.req_hex || '').split(' ').slice(0, 4).join(' ');
  return `${addr}  ${tx.service_nl}  ${req}${tx.blocked_reason_nl ? `  ${t('(geweigerd)')}` : ''}`;
}

/** Plain explanation of the step the learn wizard is on. */
export function learnStage({ status, traceId, picked }) {
  if (status && status.active) return 'opnemen';
  if (!traceId) return 'kiezen';
  if (picked && picked.from != null && picked.to != null) return 'concept';
  return 'selecteren';
}

/** Selected range between two clicked sequence numbers, in either order. */
export function pickRange(a, b) {
  if (a == null) return { from: null, to: null };
  if (b == null) return { from: a, to: a };
  return { from: Math.min(a, b), to: Math.max(a, b) };
}

/** [[t, v]] series per channel for the chart from samples [{t, values}], numbers only. */
export function seriesFromSamples(display, samples) {
  return (display.channels || []).map((c) => ({
    key: c.id, label: c.label_nl, unit: c.unit || c.id,
    pts: samples.filter((s) => typeof s.values[c.id] === 'number').map((s) => [s.t, s.values[c.id]]),
  }));
}

/** Cost of a display in requests per second (distinct modules x rate); the server allows 20 in total. */
export function requestRate(display) {
  const mods = new Set((display.channels || []).filter((c) => c.source === 'did').map((c) => c.module_key));
  return mods.size * (display.rate_hz || 0);
}

export const MAX_REQ_PER_S = 20;
export const MAX_CHANNELS = 16;

export function fmtValue(v, unit) {
  if (v == null) return '\u2013';
  if (typeof v === 'number') return `${Math.round(v * 100) / 100}${unit ? ` ${unit}` : ''}`;
  return String(v);
}
