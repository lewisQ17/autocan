// Garage: fuel log with real consumption (full tank to full tank) and the correction factor.
import { html, useState, useEffect } from '../../lib.js';
import { get, post, del, toast, errText } from '../../api.js';
import { Card, AsyncBtn, Field } from '../../ui.js';
import { autoNum, DASH } from '../../format.js';
import { t } from '../../i18n.js';

const F = '/api/v8/obdx/fuel';
const EMPTY = { km: '', liters: '', shown: '', full: true };

export function FuelCard() {
  const [d, setD] = useState(null);
  const [f, setF] = useState(EMPTY);
  const load = () => get(F).then(setD, (e) => console.debug('tankboek', e.message));
  useEffect(() => { load(); }, []);
  if (!d) return null;
  const n = (v) => (v === '' ? null : Number(String(v).replace(',', '.')));
  const save = async () => {
    try { await post(F, { km: n(f.km), liters: n(f.liters), shown: n(f.shown), full: f.full }); setF(EMPTY); await load(); }
    catch (e) { toast('error', errText(e)); }
  };
  const remove = async (id) => { try { await del(`${F}/${id}`); await load(); } catch (e) { toast('error', errText(e)); } };
  const input = (k, label) => html`<${Field} label=${label}><input class="inp" inputmode="decimal" value=${f[k]} onInput=${(e) => setF({ ...f, [k]: e.currentTarget.value })} /><//>`;
  return html`<${Card} title=${t('Tankboek')} icon="list" sub=${d.l100 != null ? t('{v} L per 100 km in werkelijkheid', { v: autoNum(d.l100) }) : t('Na twee volle tanks zie je het echte verbruik')}>
    <div class="col" style="gap:8px">
      ${input('km', t('Kilometerstand'))}${input('liters', t('Liter getankt'))}${input('shown', t('Verbruik volgens het dashboard (mag leeg)'))}
      <label class="row"><input type="checkbox" checked=${f.full} onChange=${(e) => setF({ ...f, full: e.currentTarget.checked })} />${t('Tank helemaal vol')}</label>
      <div><${AsyncBtn} sm kind="primary" onClick=${save}>${t('Tankbeurt bewaren')}<//></div>
      ${d.factor != null && html`<p class="small" style="margin:0">${t('Correctiefactor {f}: het echte verbruik is zoveel keer het getoonde.', { f: autoNum(d.factor) })}</p>`}
      ${d.entries.length > 0 && html`<table class="tbl small"><thead><tr><th>${t('Datum')}</th><th>km</th><th>L</th><th>L/100 km</th><th><span class="sr-only">${t('Verwijderen')}</span></th></tr></thead>
        <tbody>${d.entries.map((e) => html`<tr key=${e.id}><td>${e.date}</td><td class="num">${autoNum(e.km)}</td><td class="num">${autoNum(e.liters)}</td><td class="num">${e.l100 != null ? autoNum(e.l100) : DASH}</td>
          <td><button class="btn sm ghost" aria-label=${t('Tankbeurt van {d} verwijderen', { d: e.date })} onClick=${() => remove(e.id)}>×</button></td></tr>`)}</tbody></table>`}
    </div>
  <//>`;
}
