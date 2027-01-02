// Shared pieces of the v7 screens (docs/V7.md): the second confirmation for drive-critical modules, a small status line and the
// plain-language "not tested" note. Same look as the v6 tools screens (hairlines, b-* classes, no colour pills).
import { html, useState, useEffect, useRef } from '../../lib.js';
import { Sheet } from '../../ui.js';
import { t } from '../../i18n.js';

export { api, useGet, Sec, PageHead, Err, useAction, when, refreshTree } from '../v6tools/common.js';
export const enc = encodeURIComponent;
export function go(hash) { const h = hash.startsWith('#') ? hash : `#${hash}`; if (location.hash !== h) location.hash = h; }

export const NOT_TESTED_NL = 'Niets hiervan is op een echte auto getest.';   // Dutch source
export const notTested = () => t('Niets hiervan is op een echte auto getest.');

/** Normalised comparison of what the owner typed with the module name (case and spaces do not matter). */
export const sameName = (typed, name) => {
  const n = (s) => String(s || '').trim().toLowerCase().replace(/\s+/g, '');
  return n(name).length > 0 && n(typed) === n(name);
};

/**
 * Second confirmation for a write to a drive-critical module (motor, gearbox, brakes, steering, airbag, radar, camera). The owner has to
 * type the module's name. The first confirmation (checkbox in the wizard, "bevestigen" in coding) stays; this one is on top of it.
 * onConfirm(typedName) is called only when the typed text matches `module`.
 */
export function CriticalDialog({ open, module, what_nl, busy, own, onCancel, onConfirm }) {
  const head = own ? t('Even bevestigen') : t('Rijkritisch: tweede bevestiging');
  const [typed, setTyped] = useState('');
  const [tick, setTick] = useState({ still: false, power: false, wired: false });
  const ref = useRef(null);
  // reset when it closes (not when it opens: a fast typist would otherwise be wiped by the effect)
  useEffect(() => { if (!open) { setTyped(''); setTick({ still: false, power: false, wired: false }); } else setTimeout(() => ref.current && ref.current.focus(), 50); }, [open]);
  const all = tick.still && tick.power && tick.wired;
  const ready = all && sameName(typed, module) && !busy;
  const box = (k, text) => html`<label class="b-field v6-check"><input type="checkbox" checked=${tick[k]} onChange=${(e) => setTick({ ...tick, [k]: e.currentTarget.checked })} /><span>${text}</span></label>`;
  return html`<${Sheet} open=${open} onClose=${onCancel} label=${head}>
    <div class="v7-crit" data-critical-dialog>
      <h2>${head}</h2>
      <p><b>${module}</b>${own ? '. ' : ` ${t('is een rijkritische module.')} `}${what_nl || t('Je gaat iets in deze module wijzigen.')}${' '}${own ? t('Gaat het mis, dan kan een functie in de auto niet meer werken tot je de back-up terugzet.') : t('Een fout kan de auto onrijdbaar maken of de veiligheidssystemen aantasten.')}</p>
      <div class="b-note warn"><p>${t('AutoCAN maakt eerst een back-up, leest achteraf terug en bewaart een weg terug. Wat de bytes betekenen weet AutoCAN niet: dat moet jij weten. Niets hiervan is op een echte auto getest.')}</p></div>
      ${box('still', t('De auto staat stil en blijft stilstaan.'))}
      ${box('power', t('De accu is vol of er hangt een lader aan.'))}
      ${box('wired', t('De adapter zit met een kabel vast (niet draadloos).'))}
      <label class="b-field">${t('Typ de naam van de module om te bevestigen:')} <b>${module}</b>
        <input ref=${ref} class="mono" value=${typed} autocomplete="off" spellcheck="false" aria-label=${t('Naam van de module')} onInput=${(e) => setTyped(e.currentTarget.value)} /></label>
      <div class="row v7-row">
        <button class="b-btn" onClick=${onCancel}>${t('Annuleren')}</button>
        <span class="sp"></span>
        <button class="b-btn danger" disabled=${!ready} onClick=${() => onConfirm(typed.trim())}>${t('Ja, uitvoeren')}</button>
      </div>
    </div>
  <//>`;
}

/** One key/value line. */
export const KV = ({ k, v, mono }) => html`<div class="v7-kv"><span class="d">${k}</span><span class=${mono ? 'm' : ''}>${v}</span></div>`;

/** The verdict as shape + text (never colour alone). */
export function Verdict({ state, label }) {
  const sym = state === 'klopt' ? '\u2713' : state === 'wijkt_af' ? '!' : '?';
  return html`<span class=${`v7-verdict s-${state}`} role="status"><i aria-hidden="true">${sym}</i><b>${label}</b></span>`;
}

export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* val terug op een tijdelijk tekstvak */ }
  const ta = document.createElement('textarea');
  ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
  document.body.appendChild(ta); ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch { ok = false; }
  ta.remove();
  return ok;
}
