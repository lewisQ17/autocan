// ZonePanel: what is going on in one part of the car (a zone of the digital car, carviz.js), in plain words.
// Wide screen: a panel beside the car. Phone: a bottom sheet with a drag handle and a close button; Escape closes, focus goes back to the zone.
// Everything shown comes from useZoneStates().details; a part that is unknown says so. Nothing here changes the car: the buttons are links.
import { html, useState, useEffect, useLayoutEffect, useRef } from '../lib.js';
import { StatusMark } from '../shell/marks.js';
import { Icon } from '../icons.js';
import { Status } from '../ui.js';
import { num, DASH } from '../format.js';
import { zoneById, isSafetyZone, linksFor } from '../zones.js';
import { t, tn } from '../i18n.js';
import { trText } from '../i18n-server.js';

/** The side panel needs room: below this width the panel is a bottom sheet. Thuis uses the same switch for its two-column layout. */
export const WIDE_QUERY = '(min-width: 1040px)';
const STATE_WORD = () => ({ ok: t('In orde'), warn: t('Let op'), crit: t('Aandacht nodig'), info: t('Info'), none: t('Nog onbekend') });
const RANK = { none: 0, ok: 1, info: 2, warn: 3, crit: 4 };
const SAFE_NOTE = 'Alleen om te bekijken: AutoCAN wijzigt of codeert hier niets.';

/** true while the screen is wide enough for a panel beside the car. */
export function useWide() {
  const get = () => (typeof matchMedia === 'function' ? matchMedia(WIDE_QUERY).matches : true);
  const [wide, setWide] = useState(get);
  useEffect(() => {
    if (typeof matchMedia !== 'function') return undefined;
    const mq = matchMedia(WIDE_QUERY);
    const on = () => setWide(mq.matches);
    on();
    mq.addEventListener('change', on);
    return () => mq.removeEventListener('change', on);
  }, []);
  return wide;
}

// Was the last input a key? A keyboard user who opens a part must land in its panel; a mouse user keeps looking at the car.
let lastWasKey = false;
if (typeof window !== 'undefined') {
  window.addEventListener('keydown', () => { lastWasKey = true; }, true);
  window.addEventListener('pointerdown', () => { lastWasKey = false; }, true);
}

const reducedMotion = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

/** The state of the zone when the caller did not pass one: the worst thing we know about it. */
function stateFrom(details) {
  let st = 'none';
  const up = (s) => { if ((RANK[s] || 0) > RANK[st]) st = s; };
  for (const c of details.codes || []) up(c.level || 'warn');
  for (const v of details.values || []) up(v.state || 'none');
  return st;
}

const fmtValue = (v) => (v.value == null || v.value === '' ? DASH : typeof v.value === 'number' ? num(v.value, Number.isInteger(v.value) ? 0 : (Math.abs(v.value) < 100 ? 1 : 0)) : String(v.value));

function Dot({ state }) {
  return html`<${StatusMark} kind=${({ ok: 'ok', warn: 'warn', crit: 'err' })[state] || 'unknown'} />`;
}

/** The most useful button first: the fault codes when there are some, else the live values, else whatever comes first. */
export function pickPrimary(links, details) {
  if (!links.length) return -1;
  const byPrefix = (p) => links.findIndex((l) => l.href.startsWith(p));
  if (details && details.codes && details.codes.length) { const i = byPrefix('#dtc'); if (i >= 0) return i; }
  if (details && details.values && details.values.length) { const i = byPrefix('#dash'); if (i >= 0) return i; }
  const fn = byPrefix('#functions'); if (fn >= 0) return fn;
  return 0;
}

/** Phone with the 3D car: a part is picked, so scroll the car to the top of the screen where the half-height sheet leaves it in view (the x-ray is the point). */
export function useRevealCar(sel, active, selector) {
  useEffect(() => {
    if (!sel || !active) return;
    const el = document.querySelector(selector);
    if (el && el.scrollIntoView) el.scrollIntoView({ block: 'start', behavior: reducedMotion() ? 'auto' : 'smooth' });
  }, [sel, active, selector]);
}

/** peek: the sheet leaves the top half of the screen free and does not dim it, so the 3D car stays visible, lit up, and can still be turned. */
export function ZonePanel({ zoneId, details, onClose, state = null, count = null, peek = false }) {
  const z = zoneById(zoneId);
  const wide = useWide();
  const sheet = !wide;
  peek = peek && sheet;
  const ref = useRef(null);
  const headRef = useRef(null);
  const zoneRef = useRef(zoneId);
  zoneRef.current = zoneId;
  const d = details || { codes: [], values: [], notes: [] };
  const st = state || stateFrom(d);
  const safety = isSafetyZone(zoneId);
  const links = linksFor(zoneId, { details: d });
  const primary = pickPrimary(links, d);
  const codeCount = count != null ? count : d.codes.length;

  // Escape closes; focus returns to the zone on the car. A layout effect: it listens from the moment the panel is there, not a paint later.
  useLayoutEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') { e.preventDefault(); onClose(); } };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);
  useEffect(() => () => {
    const el = document.querySelector(t('[data-zone="{current}"]', { current: zoneRef.current }));
    if (el && typeof el.focus === 'function') { try { el.focus({ preventScroll: true }); } catch (e) { console.debug('focus terug', e.message); } }
  }, []);

  // A new zone: a sheet or a keyboard user lands on the title; make sure the panel is in view on a wide screen.
  useEffect(() => {
    const h = headRef.current;
    if (h && (sheet || lastWasKey)) h.focus({ preventScroll: true });
    const el = ref.current;
    if (el && !sheet && el.scrollIntoView) el.scrollIntoView({ block: 'nearest', behavior: reducedMotion() ? 'auto' : 'smooth' });
  }, [zoneId, sheet]);

  // Phone: drag the handle down to close.
  const drag = useRef(null);
  const onDown = (e) => {
    drag.current = { y: e.clientY, t: Date.now(), dy: 0 };
    try { e.currentTarget.setPointerCapture(e.pointerId); } catch (err) { console.debug('pointer capture', err.message); }
  };
  const onMove = (e) => {
    const g = drag.current;
    if (!g || !ref.current) return;
    g.dy = Math.max(0, e.clientY - g.y);
    ref.current.style.transform = t('translateY({dy}px)', { dy: g.dy });
    ref.current.style.transition = 'none';
  };
  const onUp = () => {
    const g = drag.current;
    drag.current = null;
    if (!g || !ref.current) return;
    const fast = g.dy > 30 && Date.now() - g.t < 250;
    if (g.dy > 90 || fast) { onClose(); return; }
    ref.current.style.transition = '';
    ref.current.style.transform = '';
  };

  if (!z) return null;
  const notes = d.notes.filter((n) => n !== SAFE_NOTE && n !== t(SAFE_NOTE));
  const nothing = !d.codes.length && !d.values.length && !notes.length;

  const body = html`
    <section class=${`zp ${sheet ? 'zp--sheet' : 'zp--side'}${peek ? ' zp--peek' : ''} s-${st}`} ref=${ref} data-zone-panel=${zoneId} data-state=${st}
        role=${sheet ? 'dialog' : 'region'} aria-modal=${sheet && !peek ? 'true' : undefined} aria-label=${t('Onderdeel: {name}', { name: z.name })}>
      ${sheet && html`<div class="zp-grab" onPointerDown=${onDown} onPointerMove=${onMove} onPointerUp=${onUp} onPointerCancel=${onUp} aria-hidden="true"><i></i></div>`}
      <header class="zp-head">
        <div class="zp-title">
          <h2 ref=${headRef} tabindex="-1">${z.name}</h2>
          <${Status} level=${st}>${STATE_WORD()[st]}${codeCount > 0 ? ` · ${tn('{n} foutcode', '{n} foutcodes', codeCount)}` : ''}<//>
        </div>
        <button type="button" class="zp-x" onClick=${onClose} aria-label=${t('{name} sluiten', { name: z.name })} title=${t('Sluiten')}><${Icon} name="x" size=${18} /></button>
      </header>
      <div class="zp-body">
        <p class="zp-explain">${z.explain}</p>

        <div class="zp-sec">
          <h3>${t('Wat er nu gebeurt')}</h3>
          ${notes.length > 0 && html`<ul class="zp-notes">${notes.map((n, i) => html`<li key=${i}>${n}</li>`)}</ul>`}
          ${d.codes.length > 0 && html`<ul class="zp-codes" aria-label=${t('Foutcodes van dit onderdeel')}>
            ${d.codes.map((c) => html`<li key=${c.code} class=${`s-${c.level || 'warn'}`}>
              <${Status} level=${c.level || 'warn'}><b class="mono">${c.code}</b><//>
              <span class="zp-ctext">${c.text}${c.module ? html` <span class="faint">(${trText(c.module)})</span>` : ''}</span>
            </li>`)}
          </ul>`}
          ${d.values.length > 0 && html`<dl class="zp-vals">
            ${d.values.map((v, i) => html`<div key=${i}><dt>${v.state && v.state !== 'none' ? html`<${Dot} state=${v.state} />` : ''}${v.label}</dt>
              <dd class="num">${fmtValue(v)}${v.unit ? html`<small>${v.unit}</small>` : ''}</dd></div>`)}
          </dl>`}
          ${nothing && html`<p class="zp-none">${t('Hier is nog niets over bekend.')}</p>`}
        </div>

        ${safety && html`<div class="zp-safe"><${Icon} name="lock" size=${16} /><span><b>${t('Alleen bekijken.')}</b> ${t(SAFE_NOTE)} ${t('Dit onderdeel is belangrijk voor je veiligheid')}.</span></div>`}

        ${links.length > 0 && html`<nav class="zp-links" aria-label=${t('Wat je met {toLowerCase} kunt doen', { toLowerCase: z.name.toLowerCase() })}>
          ${links.map((l, i) => html`<a key=${l.href} class=${`btn ${i === primary ? 'primary' : 'ghost'}`} href=${l.href}>${l.label}<${Icon} name="chevRight" size=${15} /></a>`)}
        </nav>`}
        <p class="zp-foot">${t('Een inschatting op basis van wat de auto zelf meldt.')}</p>
      </div>
    </section>`;

  if (!sheet) return body;
  return html`<div class="zp-layer"><div class=${`zp-bg${peek ? ' zp-bg--clear' : ''}`} onClick=${onClose}></div>${body}</div>`;
}
