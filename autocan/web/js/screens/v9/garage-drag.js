// Extras of the acceleration timer (performance.js): own speed range, start light with reaction time, splits, slope and the time slip.
// Backend: session/drive.py PerfTimers and autocan/v9/garage/drag.py.
import { html, useState, useEffect } from '../../lib.js';
import { AsyncBtn, Field } from '../../ui.js';
import { num } from '../../format.js';
import { t } from '../../i18n.js';
import { grab } from './garage-lib.js';

export const RANGE = /^(\d{1,3})-(\d{1,3})$/;
/** Same rule as perf_range in session/drive.py. */
export function goodRange(a, b) {
  return Number.isInteger(a) && Number.isInteger(b) && a >= 0 && b >= 0 && Math.max(a, b) <= 350 && (a === 0 ? b >= 20 : b === 0 ? a >= 20 : a >= 20 && b - a >= 10);
}
export const standing = (kind) => kind === 'kwartmijl' || kind === 'achtste' || /^0-/.test(kind);
export const rangeLabel = (kind) => { const m = RANGE.exec(kind); return m ? (m[2] === '0' ? t('{a} tot 0 km/u (remmen)', { a: m[1] }) : t('{a} tot {b} km/u', { a: m[1], b: m[2] })) : kind; };
const SPLIT = (m) => (m < 1 ? null : m < 20 ? t('60 voet (18 m)') : m < 300 ? t('Achtste mijl (201 m)') : t('Kwart mijl (402 m)'));

export function RangeInput({ value, onChange }) {
  const m = RANGE.exec(value) || [null, '60', '140'];
  const [f, setF] = useState({ a: m[1], b: m[2] });
  const set = (k) => (e) => { const n = { ...f, [k]: e.currentTarget.value }; setF(n); onChange(goodRange(Number(n.a || NaN), Number(n.b || NaN)) ? `${Number(n.a)}-${Number(n.b)}` : null); };
  const bad = !goodRange(Number(f.a || NaN), Number(f.b || NaN));
  return html`<div class="form-grid"><${Field} label=${t('Van (km/u)')}><input class="inp" inputmode="numeric" value=${f.a} onInput=${set('a')} /><//><${Field} label=${t('Tot (km/u)')} help=${bad ? t('Van 0 naar minstens 20, van minstens 20 naar 0, of minstens 10 km/u verschil.') : null}><input class="inp" inputmode="numeric" value=${f.b} onInput=${set('b')} /><//></div>`;
}

/** Start light: three amber lights, then green. `at` is performance.now() of green. */
export function StartLight({ at }) {
  const [now, setNow] = useState(() => performance.now());
  useEffect(() => { const id = setInterval(() => setNow(performance.now()), 40); return () => clearInterval(id); }, [at]);
  const left = at - now;
  if (left < -4000) return null;
  const green = left <= 0;
  const lamp = (on, colour) => html`<i style=${`width:26px;height:26px;border-radius:50%;border:1px solid var(--line);background:${on ? colour : 'transparent'}`}></i>`;
  return html`<div class="row" role="status" aria-live="assertive" style="gap:10px">${[1500, 1000, 500].map((ms) => lamp(left <= ms && !green, 'var(--warn)'))}${lamp(green, 'var(--ok)')}<b>${green ? t('Groen: rijden') : left > 1500 ? t('Wacht op het licht') : t('Klaar')}</b></div>`;
}

export function RunDetails({ r }) {
  const splits = (r.splits || []).filter((s) => SPLIT(s.m) && !(r.kind === 'kwartmijl' && s.m > 300) && !(r.kind === 'achtste' && s.m > 100));
  const facts = [r.reaction_s != null ? (r.reaction_s < 0 ? t('{s} s te vroeg vertrokken', { s: num(-r.reaction_s, 2) }) : t('reactietijd {s} s', { s: num(r.reaction_s, 2) })) : null,
    ...splits.map((s) => `${SPLIT(s.m)}: ${num(s.s, 2)} s, ${num(s.kmh)} km/u`), r.slope_pct != null && !r.slope_note ? t('helling {p} % (gps, ruw)', { p: num(r.slope_pct, 1) }) : null].filter(Boolean);
  return html`${facts.length > 0 && html`<span class="s">${facts.join(' · ')}</span>`}${r.slope_note && html`<span class="s c-warn">${r.slope_note}</span>`}`;
}
export const SlipBtn = ({ r }) => html`<${AsyncBtn} sm kind="ghost" icon="download" label=${t('Tijdbriefje als pdf')} title=${t('Tijdbriefje als pdf')} onClick=${() => grab(`drag/slip.pdf?t=${Math.round(r.t * 1000) / 1000}`, 'autocan-tijdbriefje.pdf')} />`;
