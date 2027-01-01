// Pure logic of the V9 file parts (no DOM).
import { t } from '../../i18n.js';

const hex = (v, n) => `0x${v.toString(16).toUpperCase().padStart(n, '0')}`;

/** The query of the CSV route from the form, the graphs and the zoomed stretch. */
export function csvQuery(f, specs, zoom) {
  const q = new URLSearchParams();
  q.set('specs', f.what === 'all' ? 'all' : JSON.stringify(specs));
  q.set('layout', f.layout);
  if (f.layout === 'wide') q.set('step', String(Number(String(f.step).replace(',', '.')) || 0.1));
  if (f.sheet) q.set('sheet', '1');
  if (zoom) { q.set('t0', String(zoom[0])); q.set('t1', String(zoom[1])); }
  return q.toString();
}

/** What was found about a checksum, in short lines. */
export function crcLines(h) {
  const wide = h.size * 2;
  const out = [];
  if (h.name !== 'XOR') out.push(`${t('Polynoom {p}', { p: hex(h.poly, wide) })}${h.mirrored ? `, ${t('gespiegeld')}` : ''}${h.size === 2 ? `, ${h.order === 'little' ? t('lage byte eerst') : t('hoge byte eerst')}` : ''}`);
  out.push({ all: t('Rekent over alle andere bytes'), before: t('Rekent over de bytes ervoor'), after: t('Rekent over de bytes erna') }[h.covers]);
  if (h.tail) out.push(t('Na het bericht telt nog een vast getal van {n} byte mee (de data-ID)', { n: h.tail }));
  if (h.per_counter) out.push(t('Daarna XOR met een vast getal per tellerstand: {lijst}', { lijst: h.extra.map((v) => hex(v, wide)).join(' ') }));
  else if (h.extra[0]) out.push(t('Startwaarde 0, daarna XOR met {v}', { v: hex(h.extra[0], wide) }));
  else out.push(t('Startwaarde 0, zonder XOR erna'));
  if (!h.sure) out.push(t('Waarschijnlijk, niet zeker: de inhoud verandert weinig. Neem langer op om zeker te zijn.'));
  if (h.any_byte) out.push(t('Bij XOR over alle bytes kan elke byte de controlesom zijn; meestal is het de laatste.'));
  return out;
}
