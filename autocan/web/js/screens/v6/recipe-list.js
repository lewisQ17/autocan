// Recipes of one module (Actuatoren / Service tabs): status per recipe and a button that opens the wizard.
import { html, useState } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { t, tn } from '../../i18n.js';
import { CATEGORY_NL, KIND_NL, recipeBadge, RISK_NL, tm } from './model.js';
import { useGet, Sec, Badge, ErrorLine, enc, go } from './common.js';

export function RecipeList({ mod, kind, explain }) {
  const res = useGet(`/api/v6/recipes?module=${enc(mod.key)}&kind=${kind}`);
  const items = (res.data && res.data.items) || [];
  const [sel, setSel] = useState(null);
  const r = items.find((x) => x.id === sel) || null;
  const open = (x) => go(`service?recipe=${enc(x.id)}&ecu=${enc(mod.key)}`);
  useProps(r ? {
    title: r.name_nl, subtitle: `${tm(KIND_NL, r.kind, r.kind)} · ${tm(CATEGORY_NL, r.category, r.category)}`,
    explain_nl: r.explain_nl || r.what_nl,
    groups: [{ h: t('Recept'), rows: [[t('Status'), recipeBadge(r).text_nl], [t('Zekerheid'), r.confidence_nl || r.confidence], [t('Risico'), tm(RISK_NL, r.risk, r.risk || t('onbekend'))],
      [t('Max. duur'), `${r.max_seconds} s`], [t('Rijkritisch'), r.critical ? t('ja') : t('nee')], [t('Sleutelbestand nodig'), r.security && r.security.needs_key_file ? t('ja') : t('nee')]] }],
    actions: r.status === 'leren_nodig' ? [{ label: t('Naar Leren'), kind: 'normal', onClick: () => go('leren') }] : [{ label: t('Openen'), kind: 'pri', onClick: () => open(r) }],
  } : { title: kind === 'actuator' ? t('{name}: actuatoren', { name: mod.name }) : t('{name}: service', { name: mod.name }), explain_nl: explain }, [mod.key, kind, sel, items.length]);

  return html`<div class="v6-pane">
    <${Sec} title=${kind === 'actuator' ? t('Actuatortests') : t('Servicefuncties')}><span>${tn('{n} recept', '{n} recepten', items.length)}</span></${Sec}>
    <${ErrorLine} err=${res.err} />
    ${res.data && res.data.disclaimer_nl ? html`<div class="b-note info">${res.data.disclaimer_nl}</div>` : null}
    ${res.loading && !res.data ? html`<div class="b-empty">${t('Laden…')}</div>` : !items.length ? html`<div class="b-empty">${t('Er is nog geen recept voor deze module.')}
      <a href="#leren">${t('Leer er een')}</a> ${t('door AlfaOBD, MultiECUScan of wiTECH op je eigen auto op te nemen.')}</div>`
      : html`<div class="b-scroll"><table class="b-t">
        <thead><tr><th>${t('Status')}</th><th>${t('Naam')}</th><th>${t('Wat het doet')}</th><th></th></tr></thead>
        <tbody>${items.map((x) => html`<tr key=${x.id} class=${sel === x.id ? 'on' : ''} tabindex="0" onClick=${() => setSel(x.id)} onKeyDown=${(e) => { if (e.key === 'Enter') setSel(x.id); }}>
          <td><${Badge} recipe=${x} /></td><td>${x.name_nl}</td><td class="d">${x.what_nl}</td>
          <td class="r">${x.status === 'leren_nodig' ? html`<a href="#leren">${t('Leren')}</a>` : html`<button class="b-btn" onClick=${(e) => { e.stopPropagation(); open(x); }}>${t('Openen')}</button>`}</td></tr>`)}</tbody>
      </table></div>`}
  </div>`;
}
