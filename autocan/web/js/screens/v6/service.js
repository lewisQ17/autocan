// Servicefuncties + Actuatortests: the catalogue per category (#service?cat=C|kind=actuator) or, with ?recipe=ID&ecu=K, the wizard.
import { html, useState } from '../../lib.js';
import * as NAV from '../../nav.js';
import { useProps } from '../../shell/props.js';
import { t, tn, tc } from '../../i18n.js';
import { groupRecipes, moduleForRecipe, recipeBadge, CATEGORY_NL, KIND_NL, RISK_NL, tm } from './model.js';
import { useGet, Sec, PageHead, Badge, ErrorLine, enc, go } from './common.js';
import { Wizard } from './wizard.js';
import { useStore } from '../../store.js';
import { vehicle } from '../../api.js';
import { makeOf } from '../../format.js';
import { CalibrationList, Procedures } from '../v9/knowledge_help.js';

const explain = () => t('Dit zijn de klusjes die een werkplaatstablet kan: onderhoud terugzetten, remmen in servicemodus, kalibreren, onderdelen testen. Elk recept zegt hoe zeker het is: "Klaar" (getest op de simulator), "Onbevestigd" (de nummers zijn niet bewezen voor jouw auto), "Leren nodig" (AutoCAN kan dit nog niet: laat een garage het één keer doen terwijl AutoCAN meeluistert) of "Eigen recept" (door jou geleerd).');
const statusFilters = () => [['', t('Alle')], ['klaar', tc('recept', 'Klaar')], ['onbevestigd', t('Onbevestigd')], ['leren_nodig', t('Leren nodig')], ['eigen', t('Eigen')]];

export function ServiceScreen() {
  const recipe = NAV.useHashParam('recipe');
  const ecu = NAV.useHashParam('ecu');
  const run = NAV.useHashParam('run');
  if (recipe) return html`<${Wizard} key=${recipe} recipeId=${recipe} ecuKey=${ecu} runId=${run} />`;
  return html`<${Catalogue} />`;
}

const key = (x) => String(x || '').toLowerCase().replace(/[^a-z]/g, '');

function Catalogue() {
  const cat = NAV.useHashParam('cat') || '';
  const kind = NAV.useHashParam('kind') || '';
  const [status, setStatus] = useState('');
  const [sel, setSel] = useState(null);
  const qs = new URLSearchParams();
  if (kind) qs.set('kind', kind);
  if (cat) qs.set('category', cat);
  const res = useGet(`/api/v6/recipes${qs.toString() ? `?${qs}` : ''}`);
  const topo = useGet('/api/v6/topology');
  const modules = (topo.data && topo.data.modules) || [];
  const every = (res.data && res.data.items) || [];
  // a recipe of another make can never run here: only on request, and only when we know which make this is
  const make = key(makeOf(useStore(vehicle)));
  const [others, setOthers] = useState(false);
  const own = make ? every.filter((r) => r.source === 'eigen' || !(r.makes || []).length || r.makes.some((m) => make.startsWith(key(m)))) : every;
  const all = others ? every : own;
  const items = status ? all.filter((r) => recipeBadge(r).kind === status) : all;
  const groups = groupRecipes(items);
  const r = all.find((x) => x.id === sel) || null;
  const ecuOf = (x) => moduleForRecipe(x, modules);
  const open = (x) => { const k = ecuOf(x); if (k) go(`service?recipe=${enc(x.id)}&ecu=${enc(k)}`); };
  const setParam = (n, v) => NAV.setHashParam(n, v || null);

  useProps(r ? {
    title: r.name_nl, subtitle: `${tm(KIND_NL, r.kind, r.kind)} · ${tm(CATEGORY_NL, r.category, r.category)}`,
    explain_nl: r.explain_nl || r.what_nl,
    groups: [{ h: t('Recept'), rows: [[t('Status'), recipeBadge(r).text_nl], [t('Module'), (r.module && r.module.names && r.module.names.join(', ')) || (r.module && r.module.role) || t('onbekend')],
      [t('Gevonden in scan'), ecuOf(r) ? t('ja') : t('nee')], [t('Risico'), tm(RISK_NL, r.risk, r.risk || t('onbekend'))], [t('Max. duur'), `${r.max_seconds} s`], [t('Rijkritisch'), r.critical ? t('ja') : t('nee')]] }],
    actions: r.status === 'leren_nodig' ? [{ label: t('Naar Leren'), kind: 'normal', onClick: () => go('leren') }]
      : [{ label: t('Openen'), kind: 'pri', disabled: !ecuOf(r), onClick: () => open(r) }],
  } : { title: '', explain_nl: explain(),
    groups: [{ h: t('Catalogus'), rows: [[t('Recepten'), String(all.length)], [tc('recept', 'Klaar'), String(all.filter((x) => recipeBadge(x).kind === 'klaar').length)],
      [t('Leren nodig'), String(all.filter((x) => x.status === 'leren_nodig').length)]] }] }, [sel, all.length, modules.length, kind, cat]);

  return html`<section class="v6 v6-catalogue">
    <${PageHead} title=${kind === 'actuator' ? t('Actuatortests') : t('Servicefuncties')} sub=${kind === 'actuator' ? t('Laat een onderdeel even werken om te zien of het reageert, stap voor stap en met een stopknop.') : t('Onderhoudstaken zoals service-intervallen terugzetten of de handrem in onderhoudsstand zetten, stap voor stap.')} />
    <${Sec}><span>${tn('{n} recept', '{n} recepten', items.length)}</span></${Sec}>
    <div class="b-toolbar v6-filters">
      <div class="b-tabs" role="tablist" aria-label=${t('Soort')}>
        ${[['', t('Alles')], ['service', t('Service')], ['actuator', t('Actuatoren')]].map(([k, l]) => html`<button key=${k} role="tab" aria-selected=${kind === k} onClick=${() => setParam('kind', k)}>${l}</button>`)}
      </div>
      <label class="b-field inline"><span>${t('Categorie')}</span><select value=${cat} onChange=${(e) => setParam('cat', e.currentTarget.value)}>
        <option value="">${t('Alle')}</option>${Object.entries(CATEGORY_NL).map(([k, l]) => html`<option key=${k} value=${k}>${t(l)}</option>`)}</select></label>
      <label class="b-field inline"><span>${t('Status')}</span><select value=${status} onChange=${(e) => setStatus(e.currentTarget.value)}>
        ${statusFilters().map(([k, l]) => html`<option key=${k} value=${k}>${l}</option>`)}</select></label>
      ${own.length < every.length && html`<label class="b-field inline"><input type="checkbox" checked=${others} onChange=${(e) => setOthers(e.currentTarget.checked)} /><span>${t('Ook andere merken')}</span></label>`}
    </div>
    ${!kind && html`<${Procedures} /><${CalibrationList} />`}
    <${ErrorLine} err=${res.err} />
    ${res.data && res.data.disclaimer_nl ? html`<div class="b-note info">${res.data.disclaimer_nl}</div>` : null}
    ${res.loading && !res.data ? html`<div class="b-empty">${t('Catalogus laden…')}</div>`
      : !groups.length ? html`<div class="b-empty">${t('Geen recepten voor deze keuze.')}</div>`
      : html`<div class="b-scroll v6-group"><table class="b-t v6-cat"><thead><tr><th>${t('Status')}</th><th>${t('Naam')}</th><th class="c-kind">${t('Soort')}</th><th class="c-ex">${t('Uitleg')}</th><th class="r"><span class="b-sr">${t('Actie')}</span></th></tr></thead>
        ${groups.map((g) => html`<tbody key=${g.id}><tr class="v6-grp"><th colspan="5" scope="colgroup">${g.label}</th></tr>
        ${g.items.map((x) => { const k = ecuOf(x); return html`<tr key=${x.id} class=${sel === x.id ? 'on' : ''} tabindex="0" onClick=${() => setSel(x.id)} onKeyDown=${(e) => { if (e.key === 'Enter') setSel(x.id); }}>
          <td><${Badge} recipe=${x} /></td><td>${x.name_nl}</td><td class="d c-kind">${tm(KIND_NL, x.kind, x.kind)}</td><td class="d c-ex"><div class="v6-clip2" title=${x.explain_nl || x.what_nl}>${x.explain_nl || x.what_nl}</div></td>
          <td class="r">${x.status === 'leren_nodig' ? html`<a class="b-btn" href="#leren">${t('Leren')}</a>`
            : k ? html`<button class="b-btn" onClick=${(e) => { e.stopPropagation(); open(x); }}>${t('Openen')}</button>`
            : html`<a class="d" href="#topologie" onClick=${(e) => e.stopPropagation()}>${t('Niet in de laatste scan. Scan opnieuw')}</a>`}</td></tr>`; })}
        </tbody>`)}</table></div>`}
  </section>`;
}
