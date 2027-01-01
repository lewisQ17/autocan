// Bandenspanning (TPMS): druk, temperatuur en batterij per sensor lezen. Alleen lezen. Backend: autocan/service/tpms.py (/api/v7/tpms/*).
// Sensor opnieuw aanleren staat er als beschrijving ("leren nodig"), niet als knop: AutoCAN kan dat in v7 niet starten.
import { html, useState } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { t } from '../../i18n.js';
import { useExpert } from '../../widgets.js';
import { api, useGet, Sec, PageHead, Err, useAction, notTested, go } from './common.js';
import { decSep } from '../../i18n-data.js';
import { TyreTools } from '../v9/garage-tyres.js';

const bar = (kpa) => (kpa == null ? '\u2013' : `${(kpa / 100).toFixed(2).replace('.', decSep())} bar`);
const ST = { gelezen: 'Gelezen', leren_nodig: 'Leren nodig', niet_gevonden: 'Module niet gevonden', niet_ondersteund: 'Geen antwoord', geen_antwoord: 'Geen antwoord', ongeldig: 'Ongeldig antwoord' };   // Dutch source, shown via t(ST[..])

export function TpmsScreen() {
  const expert = useExpert();
  const last = useGet('/api/v7/tpms/last');
  const src = useGet('/api/v7/tpms/sources');
  const relearn = useGet(expert ? '/api/v7/tpms/relearn' : null);
  const act = useAction();
  const [res, setRes] = useState(null);
  const r = res || (last.data && last.data.sensors && last.data.sensors.length ? last.data : null);
  const learnNeeded = (r ? r.sensors : []).some((s) => s.status === 'leren_nodig');
  useProps({
    title: t('Bandenspanning'),
    explain_nl: t('AutoCAN leest per wiel de bandenspanning, de temperatuur en de batterij van de sensor. De juiste spanning staat op een sticker in de deurpost of de tankklep. AutoCAN verandert niets aan de sensoren en leest de sleutelmodule nooit.'),
    groups: [{ h: t('Meting'), rows: [[t('Soort'), t('alleen lezen')], [t('Bron'), src.data ? (src.data.status === 'simulatie' ? t('simulator') : src.data.status === 'geleerd' ? t('door jou geleerd') : t('leren nodig')) : '\u2013']] }],
  }, [src.data && src.data.status]);
  const read = () => act.run(async () => { setRes(await api.post('/api/v7/tpms/read', {})); });
  return html`<div class="b-scroll v6t v7" data-v7-tpms>
    <${PageHead} title=${t('Bandenspanning')} sub=${t('Druk, temperatuur en batterij van de bandensensoren.')} />
    <${Err} e=${act.err || last.err} />
    <div class="b-note info"><p>${notTested()} ${t('Voor veel auto\'s is het nummer van deze waarden niet openbaar. Zolang jij het niet geleerd hebt, staat er "leren nodig".')}</p></div>
    <div class="row v7-row"><button class="b-btn pri" disabled=${act.busy} onClick=${read}>${act.busy ? t('Bezig met lezen\u2026') : t('Bandenspanning lezen')}</button></div>
    ${r ? html`<div class="v7-tablewrap"><table class="b-t"><thead><tr><th>${t('Wiel')}</th><th class="r">${t('Druk')}</th><th class="r">${t('Temp.')}</th><th class="r">${t('Batterij')}</th><th>${t('Toestand')}</th>${expert ? html`<th>${t('Sensor-id')}</th>` : null}</tr></thead>
      <tbody>${r.sensors.map((s) => html`<tr key=${s.wheel}><td>${s.label_nl}</td><td class="r m">${bar(s.pressure_kpa)}</td>
        <td class="r m">${s.temperature_c == null ? '\u2013' : `${s.temperature_c} \u00b0C`}</td><td class="r m">${s.battery_pct == null ? '\u2013' : `${s.battery_pct} %`}</td>
        <td>${ST[s.status] ? t(ST[s.status]) : s.status_nl}</td>${expert ? html`<td class="m d">${s.sensor_id == null ? '\u2013' : s.sensor_id}</td>` : null}</tr>`)}</tbody></table></div>
      ${r.simulation ? html`<p class="d">${t('Dit komt uit de simulator.')}</p>` : null}`
      : html`<p class="d">${t('Nog niet gelezen.')}</p>`}
    ${learnNeeded && src.data && src.data.how_to_learn_nl ? html`<div class="b-note warn"><p><b>${t('Leren nodig.')}</b> ${src.data.how_to_learn_nl}</p>
      <p><a href="#leren" onClick=${(e) => { e.preventDefault(); go('leren'); }}>${t('Naar Meekijken en leren')}</a></p></div>` : null}
    <${TyreTools} own=${!!src.data && src.data.status !== 'leren_nodig'} />
    ${expert && relearn.data ? html`<div><${Sec} title=${t('Sensor opnieuw aanleren')} /><p class="d">${relearn.data.what_nl || relearn.data.name_nl || t('Beschrijving van het recept.')}</p>
      <div class="b-note warn"><p>${t('Dit recept staat op "leren nodig" en kan niet gestart worden. AutoCAN heeft in v7 geen schrijfpad voor sensoren.')}</p></div></div>` : null}
  </div>`;
}
