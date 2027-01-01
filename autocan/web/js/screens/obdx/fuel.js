// Garage: the form of the fuel log (full tank to full tank gives the real consumption). Shown inside the card "Kosten en verbruik".
import { html, useState } from '../../lib.js';
import { post, toast, errText } from '../../api.js';
import { AsyncBtn, Field } from '../../ui.js';
import { autoNum } from '../../format.js';
import { t } from '../../i18n.js';

const F = '/api/v8/obdx/fuel';
const EMPTY = { km: '', liters: '', price: '', date: '', shown: '', full: true };

/** `price`: the usual price of this car, filled in beforehand. */
export function FuelForm({ price, onSaved }) {
  const start = { ...EMPTY, price: price == null ? '' : autoNum(price) };
  const [f, setF] = useState(start);
  const n = (v) => (v.trim() === '' ? null : Number(v.replace(',', '.')));
  const save = async () => {
    try { await post(F, { km: n(f.km), liters: n(f.liters), price: n(f.price), date: f.date || null, shown: n(f.shown), full: f.full }); setF({ ...start, price: f.price }); await onSaved(); }
    catch (e) { toast('error', errText(e)); }
  };
  const input = (k, label, extra = {}) => html`<${Field} label=${label}><input class="inp" inputmode="decimal" value=${f[k]} onInput=${(e) => setF({ ...f, [k]: e.currentTarget.value })} ...${extra} /><//>`;
  return html`<div class="col" style="gap:10px"><div class="form-grid">
      ${input('km', t('Kilometerstand'))}${input('liters', t('Liter getankt'))}${input('price', t('Prijs per liter (€, mag leeg)'))}${input('date', t('Datum (leeg = vandaag)'), { type: 'date' })}${input('shown', t('Verbruik volgens het dashboard (mag leeg)'))}</div>
    <label class="row"><input type="checkbox" checked=${f.full} onChange=${(e) => setF({ ...f, full: e.currentTarget.checked })} />${t('Tank helemaal vol')}</label>
    <div><${AsyncBtn} sm kind="primary" disabled=${!f.km.trim() || !f.liters.trim()} onClick=${save}>${t('Tankbeurt bewaren')}<//></div></div>`;
}
