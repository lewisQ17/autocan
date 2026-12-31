// The send list as the screen edits it (text fields) and as the server wants it (numbers). Pure logic, tested in node.
import { parseIdHex, cleanHex, isHex } from '../../format.js';
import { t } from '../../i18n.js';

export const ALGOS = ['xor', 'sum', 'crc8_j1850', 'crc8_autosar'];
export const algoName = (a) => ({ xor: 'XOR', sum: t('Som (8 bit)'), crc8_j1850: 'CRC-8 J1850', crc8_autosar: 'CRC-8 AUTOSAR' })[a] || a;
export const isCrc = (a) => a === 'crc8_j1850' || a === 'crc8_autosar';
let last = 0;
export const newId = () => { last = Math.max(last + 1, Date.now()); return `b${last.toString(36)}`; };

export function newRow(bus = 0) {
  return { id: newId(), label: '', bus, idText: '', extended: false, data: '', mode: 'once', every_ms: 500, count: 10, delay_ms: 0, on: { bus, idText: '' }, mods: [], dbc: null };
}
export function fromApi(r, id = newId()) {
  const hex = (n) => (n == null ? '' : n.toString(16).toUpperCase());
  return { ...newRow(r.bus), ...r, id, idText: hex(r.can_id), data: (r.data || '').toUpperCase().replace(/(..)(?=.)/g, '$1 '),
    on: r.on ? { bus: r.on.bus, idText: hex(r.on.id), extended: r.on.extended } : { bus: r.bus, idText: '' } };
}
export const dataBytes = (d) => cleanHex(d.data).length / 2;
const whole = (v) => (v === '' || v == null ? NaN : Math.round(Number(v)));

/** -> {row} for the server or {error}: one sentence. The server checks everything again. */
export function toApi(d) {
  const row = { id: d.id, label: (d.label || '').trim(), bus: Number(d.bus) || 0, extended: !!d.extended, mode: d.mode, mods: [], dbc: d.dbc || null };
  if (d.dbc) { row.can_id = 0; row.data = ''; row.extended = false; } else {
    const id = parseIdHex(d.idText);
    if (id == null || id > (d.extended ? 0x1fffffff : 0x7ff)) {
      return { error: d.extended ? t('ID moet tussen 0 en 1FFFFFFF liggen (hex).') : t('ID moet tussen 0 en 7FF liggen (hex). Vink 29-bit aan voor langere ID’s.') };
    }
    const data = cleanHex(d.data);
    if (data && !isHex(data)) return { error: t('Data moet hex zijn, bv. 02 10 03 of 021003.') };
    row.can_id = id;
    row.data = data;
  }
  if (d.mode === 'every' || d.mode === 'count') {
    row.every_ms = whole(d.every_ms);
    if (!(row.every_ms >= 10 && row.every_ms <= 600000)) return { error: t('Kies een tijd van 10 ms tot 10 minuten (600000 ms).') };
  }
  if (d.mode === 'count') {
    row.count = whole(d.count);
    if (!(row.count >= 1 && row.count <= 100000)) return { error: t('Kies een aantal van 1 tot 100000.') };
  }
  if (d.mode === 'on') {
    const id = parseIdHex((d.on && d.on.idText) || '');
    if (id == null || id > 0x1fffffff) return { error: t('Vul het ID in van het bericht waarop je wacht.') };
    row.on = { bus: Number(d.on.bus) || 0, id, extended: id > 0x7ff || !!d.on.extended };
    row.delay_ms = whole(d.delay_ms || 0) || 0;
  }
  for (const m of d.mods || []) {
    const n = Object.fromEntries(Object.entries(m).map(([k, v]) => [k, k === 'kind' || k === 'algo' ? v : whole(v)]));
    if (Object.values(n).some((v) => Number.isNaN(v))) return { error: t('Vul alle velden van de tellers en checksums in.') };
    row.mods.push(n);
  }
  return { row };
}

/** One line that says when this message leaves. */
export function modeText(d) {
  if (d.mode === 'every') return t('elke {ms} ms', { ms: d.every_ms });
  if (d.mode === 'count') return t('{n} keer, elke {ms} ms', { n: d.count, ms: d.every_ms });
  if (d.mode === 'on') return t('als {id} binnenkomt', { id: (d.on && d.on.idText) || '?' });
  return t('één keer');
}

/** Signals of a DBC message that exist with the values chosen now (a multiplexed message holds different signals per page). */
export function visibleSignals(signals, values) {
  return signals.filter((s) => {
    if (!s.mux_ids || !s.mux_signal) return true;
    const sel = signals.find((x) => x.name === s.mux_signal);
    const v = values[s.mux_signal] ?? (sel ? sel.initial : 0);
    return s.mux_ids.includes(Number(v));
  });
}
