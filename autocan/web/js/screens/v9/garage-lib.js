// Shared by the garage parts: amounts in whole cents, typed numbers, downloads with the page's own token (customers' data is the human's).
import { toast, errText, UI_HEADER } from '../../api.js';
import { saveBlob } from '../../widgets.js';
import { getLang, t } from '../../i18n.js';
import { localeTag, decSep } from '../../i18n-data.js';

export const G = '/api/v9/garage';

/** "12,5" with 2 digits -> 1250. Anything that is not a plain number with at most that many decimals -> null. */
export function toUnits(text, digits) {
  const m = /^(\d{1,9})(?:[.,](\d+))?$/.exec(String(text ?? '').replace(/\s/g, ''));
  const frac = m && (m[2] || '').replace(/0+$/, '');
  return !m || frac.length > digits ? null : Number(m[1]) * 10 ** digits + Number(frac.padEnd(digits, '0') || 0);
}
/** 1250 with 2 digits -> "12,5" (for an input field: no needless zeros). */
export function fromUnits(v, digits) {
  if (v == null) return '';
  const s = String(Math.abs(v)).padStart(digits + 1, '0');
  const frac = s.slice(-digits).replace(/0+$/, '');
  return `${v < 0 ? '-' : ''}${s.slice(0, -digits)}${frac ? `${decSep()}${frac}` : ''}`;
}
export const euro = (cents) => (cents == null ? '–' : (cents / 100).toLocaleString(localeTag(), { style: 'currency', currency: 'EUR' }));
export const numOrNull = (s) => { const v = String(s ?? '').trim().replace(',', '.'); return v === '' || !Number.isFinite(Number(v)) ? null : Number(v); };
export const day = (iso) => (iso ? new Date(`${iso}T12:00:00`).toLocaleDateString(localeTag(), { day: 'numeric', month: 'short', year: 'numeric' }) : '–');
export const stamp = (s) => new Date(s * 1000).toLocaleString(localeTag(), { dateStyle: 'short', timeStyle: 'short' });
export const enc = encodeURIComponent;

/** Same amounts as the server (v9/garage/money.py): half a cent rounds up, discount after rounding. */
export const half = (n, d) => Math.floor((2 * n + d) / (2 * d));
export function lineNet(l) { const g = half(l.qty * l.price, 1000); return g - half(g * (l.disc || 0), 10000); }

export async function grab(path, filename) {
  try {
    const token = document.querySelector('meta[name="autocan-ui-token"]')?.content || '1';
    const res = await fetch(path.startsWith('/') ? path : `${G}/${path}`, { headers: { [UI_HEADER]: token, 'X-AutoCAN-Lang': getLang() }, cache: 'no-store' });
    if (!res.ok) {
      let msg = null;
      try { msg = JSON.parse(await res.text()).error; } catch { /* the general text below */ }
      toast('error', msg || t('Downloaden lukte niet (fout {status}).', { status: res.status }));
      return null;
    }
    saveBlob(await res.blob(), filename);
    toast('ok', t('Bestand gedownload. Kijk bij je downloads.'));
    return res.headers;
  } catch (e) { toast('error', errText(e)); return null; }
}
