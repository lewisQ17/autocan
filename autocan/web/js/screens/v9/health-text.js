// Text size of the whole app, kept on this device. The stylesheet does the work (html[data-text] in css/app.css): everything grows together, so nothing
// falls out of line, and the charts keep their own scale so that the pointer still reads the right moment.
import { html, useState } from '../../lib.js';
import { Field } from '../../ui.js';
import { loadPref, savePref } from '../../store.js';
import { t } from '../../i18n.js';

export const SIZES = ['100', '115', '130'];
const clean = (v) => (SIZES.includes(String(v)) ? String(v) : '100');
export const textSize = () => clean(loadPref('tekstgrootte', '100'));

/** Called once at the start (main.js) and after every choice. */
export function applyTextSize(v = textSize()) {
  const size = clean(v);
  if (size === '100') delete document.documentElement.dataset.text; else document.documentElement.dataset.text = size;
  return size;
}

export function TextSizeField() {
  const [v, setV] = useState(textSize);
  const pick = (e) => { const n = clean(e.currentTarget.value); savePref('tekstgrootte', n); setV(applyTextSize(n)); };
  return html`<${Field} label=${t('Tekstgrootte')}><select class="inp" value=${v} onChange=${pick}>
    <option value="100">${t('Gewoon')}</option><option value="115">${t('Groter')}</option><option value="130">${t('Grootst')}</option></select><//>`;
}
