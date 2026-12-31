// Schrijven > after an interruption: go on with the same image, or put the back-up back. The person confirms the serial number of the
// computer first; after that the ordinary dry run and checklist decide.
import { html, useState } from '../../lib.js';
import { Btn, Note, Field } from '../../ui.js';
import { bytesText, dateTime } from '../../format.js';
import { toast, errText } from '../../api.js';
import { t } from '../../i18n.js';
import { F } from './api.js';
import { serialMatches, typedVolts } from './pure.js';

/** The half-written engine computer is the one that reports speed, engine speed and often the voltage. `ask` (preflight): what the person
 *  has to see or measure instead. Nothing is shown when the car still says it. */
export function SilentCar({ ask, still, setStill, volts, setVolts, busy }) {
  if (!ask || (!ask.standstill && !ask.battery)) return null;
  const bad = volts.trim() !== '' && typedVolts(volts) === null;
  return html`<div class="stack" style="gap:10px" data-tune-silent>
    <p style="margin:0">${t('De motorcomputer is maar half beschreven en meldt daarom niet alles meer. Kijk en meet dit zelf.')}</p>
    ${ask.standstill && html`<label class="check"><input type="checkbox" checked=${still} disabled=${busy} onChange=${(e) => setStill(e.currentTarget.checked)} /> ${t('Ik zie dat de auto stilstaat, met de handrem vast en de motor uit, en dat niemand hem duwt of sleept')}</label>`}
    ${ask.battery && html`<${Field} label=${t('Spanning van de accu, met een multimeter gemeten (volt)')} help=${bad ? t('Vul een spanning tussen 9 en 16 volt in.') : t('Je adapter kan dit niet meten. Meet op de polen van de accu terwijl de lader aanstaat.')}>
      <input class="inp mono" inputmode="decimal" value=${volts} disabled=${busy} onInput=${(e) => setVolts(e.currentTarget.value)} autocomplete="off" aria-invalid=${bad ? 'true' : undefined} /><//>`}
  </div>`;
}

/** `rec`: recovery of GET status. `onStart({image, def, serial})`: chosen and checked by the server. */
export function RecoverPanel({ rec, onStart, busy }) {
  const [typed, setTyped] = useState('');
  const [going, setGoing] = useState(null);
  const [note, setNote] = useState(null);
  if (!rec) return null;
  if (!rec.trusted) return html`<p style="margin:8px 0 0">${rec.text}</p>`;
  const ok = serialMatches(typed, rec.serial);
  const start = async (action) => {
    setGoing(action);
    try {
      const r = await F.recover(action, typed.trim());
      setNote(r.note || null);
      onStart({ image: r.image, def: r.def, serial: typed.trim() });
      toast('ok', t('Het beeld staat klaar. Doe nu de proefrun en loop de checklist door.'));
    } catch (e) { toast('error', errText(e)); } finally { setGoing(null); }
  };
  const why = !ok ? t('Typ eerst het serienummer van die computer.') : undefined;
  return html`<div class="stack" style="gap:12px;margin-top:8px" data-tune-recover=${rec.active || 'open'}>
    <p style="margin:0">${t('Computer {serial}, begonnen op {when}. Zeker geschreven: {done} van {total}.', { serial: rec.serial, when: dateTime(rec.at), done: bytesText(rec.done_bytes), total: bytesText(rec.total_bytes) })}</p>
    ${rec.active ? html`<p style="margin:0"><b>${rec.active === 'continue' ? t('Je gaat verder met hetzelfde beeld.') : t('Je zet de back-up terug.')}</b> ${t('Wat al goed in de computer staat, slaat AutoCAN over.')}</p>${note && html`<p class="small" style="margin:0">${note}</p>`}`
    : rec.options.length === 0 ? html`<p style="margin:0">${t('Het beeld en de back-up van deze schrijfactie zijn er niet meer. AutoCAN kan dit niet zelf herstellen.')}</p>`
      : html`<${Field} label=${t('Serienummer van die computer, om te bevestigen')}><input class="inp mono" value=${typed} onInput=${(e) => setTyped(e.currentTarget.value)} autocomplete="off" spellcheck="false" disabled=${busy} /><//>
      <div class="row wrap" style="gap:8px">
        ${rec.options.includes('continue') && html`<${Btn} kind="primary" icon="play" disabled=${busy || !ok || !!going} busy=${going === 'continue'} why=${why} onClick=${() => start('continue')}>${t('Verdergaan met dit beeld')}<//>`}
        ${rec.options.includes('backup') && html`<${Btn} icon="backup" disabled=${busy || !ok || !!going} busy=${going === 'backup'} onClick=${() => start('backup')}>${t('Back-up terugzetten')}<//>`}
      </div>`}
  </div>`;
}
