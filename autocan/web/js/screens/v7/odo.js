// Kilometerstand-check: vergelijkt de kilometerstand van de motorcomputer, het instrumentenpaneel en andere modules. Alleen lezen.
// Backend: autocan/service/odocheck.py (GET/POST /api/v7/odocheck/*). Het zegt nooit "veilig": het toont wat het ziet en wat niet.
import { html, useState } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { t } from '../../i18n.js';
import { useExpert } from '../../widgets.js';
import { api, useGet, Sec, PageHead, Err, useAction, when, notTested, Verdict, go } from './common.js';
import { localeTag } from '../../i18n-data.js';

const km = (v) => (v == null ? '\u2013' : `${Math.round(v).toLocaleString(localeTag())} km`);
const ST_NL = {   // Dutch source, shown via t(ST_NL[..])
  gelezen: 'Gelezen', leren_nodig: 'Leren nodig', niet_ondersteund: 'Geen antwoord op dit nummer', geen_antwoord: 'Geen antwoord', ongeldig: 'Ongeldig antwoord', niet_gevonden: 'Module niet gevonden' };
const SRC_KIND = { kilometerstand: 'Kilometerstand', afstand_na_wissen: 'Afstand sinds het wissen', vriesbeeld: 'Meetwaarden bij een foutcode' };
const SRC_ST = { publiek: 'Algemeen bekend', geleerd: 'Geleerd', simulatie: 'Simulatie', leren_nodig: 'Leren nodig' };

export function OdoScreen() {
  const expert = useExpert();
  const last = useGet('/api/v7/odocheck/last');
  const src = useGet('/api/v7/odocheck/sources');
  const act = useAction();
  const [res, setRes] = useState(null);
  const r = res || (last.data && last.data.readings && last.data.readings.length ? last.data : null);
  const v = r && r.verdict;
  useProps({
    title: t('Kilometerstand-check'),
    explain_nl: t('AutoCAN leest de kilometerstand op meer dan een plek in de auto en zet ze naast elkaar. Als ze niet hetzelfde zeggen, is er iets om uit te zoeken. Klopt alles, dan is dat geen bewijs dat er niets is aangepast. AutoCAN leest alleen en verandert niets in de auto. In België helpt het Car-Pass-document.'),
    groups: [{ h: t('Check'), rows: [[t('Soort'), t('alleen lezen')], [t('Marge'), v ? `${Math.round(v.tolerance_km)} km` : t('100 km of 1 %')]] }],
  }, [v && v.state]);
  const run = () => act.run(async () => { setRes(await api.post('/api/v7/odocheck/run', {})); });
  return html`<div class="b-scroll v6t v7" data-v7-odo>
    <${PageHead} title=${t('Kilometerstand-check')} sub=${t('Vergelijk de kilometerstand van de motorcomputer, het paneel en andere modules.')} />
    <${Err} e=${act.err || last.err} />
    <div class="b-note info"><p>${notTested()} ${t('AutoCAN leest alleen. Waar een nummer niet openbaar is, staat er "leren nodig" en geen gok.')}</p></div>
    <div class="row v7-row"><button class="b-btn pri" disabled=${act.busy} onClick=${run}>${act.busy ? t('Bezig met lezen\u2026') : t('Kilometerstanden lezen en vergelijken')}</button></div>
    ${v ? html`<div class="v7-result">
      <${Verdict} state=${v.state} label=${v.label_nl} />
      <p>${v.text_nl}</p>
      ${(v.problems_nl || []).length ? html`<ul>${v.problems_nl.map((p, i) => html`<li key=${i}>${p}</li>`)}</ul>` : null}
      ${(v.notes_nl || []).map((n, i) => html`<p key=${i} class="d">${n}</p>`)}
      ${expert ? html`<p class="d">${v.tolerance_nl}</p>` : null}
    </div>` : html`<p class="d">${t('Nog niet gelezen.')}</p>`}
    ${r ? html`<div><${Sec} title=${t('Wat AutoCAN las')} />
      <div class="v7-tablewrap"><table class="b-t"><thead><tr><th>${t('Bron')}</th><th class="r">${t('Stand')}</th><th>${t('Toestand')}</th>${expert ? html`<th>${t('Gelezen om')}</th>` : null}</tr></thead>
      <tbody>${r.readings.map((x) => html`<tr key=${x.id}><td class="v7-wrap">${x.label_nl}${x.status === 'leren_nodig' && x.how_to_learn_nl ? html`<div class="d">${x.how_to_learn_nl}</div>` : null}</td>
        <td class="r m">${km(x.km)}</td><td>${x.status === 'gelezen' ? t('Gelezen') : ST_NL[x.status] ? t(ST_NL[x.status]) : x.status_nl}</td>${expert ? html`<td class="d">${x.read_at || '\u2013'}</td>` : null}</tr>`)}</tbody></table></div>
      ${r.simulation ? html`<p class="d">${t('Dit komt uit de simulator.')}</p>` : null}</div>` : null}
    ${r && (r.cannot_see_nl || []).length ? html`<div><${Sec} title=${t('Wat AutoCAN niet kan zien')} /><ul>${r.cannot_see_nl.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul>
      <p><a href="#leren" onClick=${(e) => { e.preventDefault(); go('leren'); }}>${t('Meer modules leren met Meekijken en leren')}</a></p></div>` : null}
    ${expert && src.data ? html`<div><${Sec} title=${t('Bronnen')} /><div class="v7-tablewrap"><table class="b-t"><thead><tr><th>${t('Bron')}</th><th>${t('Soort')}</th><th>${t('Status')}</th></tr></thead>
      <tbody>${(src.data.items || []).map((s) => html`<tr key=${s.id}><td class="v7-wrap">${s.label_nl}</td><td class="d">${SRC_KIND[s.kind] ? t(SRC_KIND[s.kind]) : s.kind}</td><td>${SRC_ST[s.status] ? t(SRC_ST[s.status]) : s.status}</td></tr>`)}</tbody></table></div></div>` : null}
  </div>`;
}
