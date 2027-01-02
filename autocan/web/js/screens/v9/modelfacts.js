// What is publicly known about the model of a car (GET /api/garage/{id}/facts), folded inside its card in the Garage.
import { html, useState, useEffect } from '../../lib.js';
import { get } from '../../api.js';
import { t, tn } from '../../i18n.js';
import { SearchInput } from '../../ui.js';
import { GiuliaReadings } from './giulia_read.js';

const yearsText = (y) => (!y ? null : y[0] === y[1] ? `${y[0]}` : t('{a} tot {b}', { a: y[0], b: y[1] }));
const SourceLinks = ({ list }) => html`<span class="tiny faint">${t('Bron')}: ${(list || []).map((s, i) => html`${i ? ', ' : ''}${s.url ? html`<a href=${s.url} target="_blank" rel="noreferrer">${s.name}</a>` : s.name}`)}</span>`;

const GIORGIO = ['Giulia', 'Stelvio'];
const Fold = ({ title, n, children }) => html`<details class="disc-native"><summary class="small">${title}${n ? html` <span class="faint">(${n})</span>` : ''}</summary><div class="col" style="gap:12px;margin-top:10px">${children}</div></details>`;

/** Messages of the manufacturer to garages: nothing is listed until something is searched, there are hundreds. */
function Bulletins({ f }) {
  const [q, setQ] = useState(''); const [r, setR] = useState(null);
  useEffect(() => {
    if (q.trim().length < 2) { setR(null); return undefined; }
    const id = setTimeout(() => get(`/api/v9/giulia/bulletins?${new URLSearchParams({ q, model: f.model, year: f.year || '', engine: f.engine || '' })}`).then(setR).catch((e) => console.debug('berichten', e.message)), 250);
    return () => clearTimeout(id);
  }, [q, f.model, f.year, f.engine]);
  return html`<div class="col" style="gap:8px"><b class="small">${t('Berichten van de fabrikant aan garages')}</b>
    <p class="small muted" style="margin:0">${t('Er zijn er {n} voor deze auto. De titels zijn van AutoCAN, het bericht zelf is Engels en vooral voor Noord-Amerika geschreven.', { n: f.bulletins })}</p>
    <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Foutcode of woord, bijvoorbeeld P0300 of radar')} label=${t('Zoek in de berichten')} />
    ${r && html`<span class="small" role="status">${r.total ? tn('{n} bericht gevonden', '{n} berichten gevonden', r.total) : t('Niets gevonden')}${r.total > r.items.length ? `. ${t('Je ziet de nieuwste {n}.', { n: r.items.length })}` : ''}</span>
      ${r.items.map((i) => html`<div class="col" key=${i.id} style="gap:2px"><span class="small">${i.url ? html`<a href=${i.url} target="_blank" rel="noreferrer">${i.title_nl}</a>` : i.title_nl}</span>
        <span class="tiny faint">${[i.date, i.number, yearsText(i.years), ...i.codes.slice(0, 8)].filter(Boolean).join(' · ')}</span></div>`)}`}</div>`;
}

/** What is publicly known about this model (GET /api/garage/{id}/facts). Folded, inside the car's own card; nothing at all for a car we know nothing about. */
export function ModelFacts({ car }) {
  const [f, setF] = useState(null);
  useEffect(() => {
    let stop = false;
    get(`/api/garage/${encodeURIComponent(car.id)}/facts`, { timeout: 8000 }).then((r) => { if (!stop) setF(r.facts || null); }).catch((e) => console.debug('modelkennis', e.message));
    return () => { stop = true; };
  }, [car.id, car.vin]);
  if (!f) return null;
  const only = (x) => [...(x.for_nl || []), yearsText(x.years)].filter(Boolean).join(', ');
  const groups = [...new Set(f.specs.map((s) => s.group_nl))];
  return html`<div class="col model-facts" style="gap:8px">
    <b class="small">${t('Bekend over de {name}', { name: [f.make, f.model, f.engine && t(f.engine)].filter(Boolean).join(' ') })}</b>
    ${GIORGIO.includes(f.model) && html`<${GiuliaReadings} car=${car} engine=${f.engine || ''} />`}
    ${f.issues.length > 0 && html`<${Fold} title=${t('Gekende problemen')} n=${f.issues.length}>
      <p class="small muted" style="margin:0">${t('Dit komt voor bij dit model. Het wil niet zeggen dat jouw auto het heeft.')}</p>
      ${f.issues.map((i) => html`<div class="col" style="gap:3px" key=${i.id}><span class="small"><b>${i.title_nl}</b> <span class="faint">${only(i)}</span></span>
        <span class="small muted">${i.what_nl}</span><span class="small">${i.check_nl}</span>
        ${i.codes.length > 0 && html`<span class="tiny faint mono">${i.codes.join(' ')}</span>`}<${SourceLinks} list=${i.sources} /></div>`)}
      ${f.bulletins > 0 && html`<${Bulletins} f=${f} />`}<//>`}
    ${f.recalls.length > 0 && html`<${Fold} title=${t('Terugroepacties')} n=${f.recalls.length}>
      <p class="small muted" style="margin:0">${t('Of jouw auto erbij hoort, kan alleen de dealer opzoeken, met je chassisnummer. De herstelling is gratis.')}</p>
      ${f.recalls.map((r, k) => html`<div class="col" style="gap:3px" key=${k}><span class="small">${r.text_nl}</span>
        <span class="tiny faint">${[r.date, only(r), REGION().filter(([x]) => r.refs[x]).map(([x, n]) => `${n} ${r.refs[x]}`).join(', ')].filter(Boolean).join(' · ')}</span></div>`)}<//>`}
    ${f.specs.length > 0 && html`<${Fold} title=${t('Vloeistoffen, banden, maten en onderhoud')}>
      ${groups.map((g) => html`<div key=${g}><h4 class="small" style="margin:0 0 4px">${g}</h4>
        <table class="tbl small"><tbody>${f.specs.filter((s) => s.group_nl === g).map((s, k) => html`<tr key=${k}><td class="muted">${s.label_nl}${only(s) ? html` <span class="faint">(${only(s)})</span>` : ''}</td><td>${s.value_nl}</td></tr>`)}</tbody></table></div>`)}
      <p class="small muted" style="margin:0">${t('Het meeste komt uit de handleidingen van de fabrikant; is het van iemand anders, dan staat dat erbij. Wijkt jouw boekje of de sticker in de deur af, volg dan die.')}</p>
      <${SourceLinks} list=${[...new Map(f.specs.flatMap((s) => s.sources).map((s) => [s.name, s])).values()]} /><//>`}
    ${f.do.length > 0 && html`<${Fold} title=${t('Zelf doen zonder gereedschap')} n=${f.do.length}>
      ${f.do.map((d) => html`<div class="col" style="gap:3px" key=${d.id}><b class="small">${d.title_nl}</b>
        <ol class="small" style="margin:0;padding-left:20px">${d.steps_nl.map((s, k) => html`<li key=${k}>${s}</li>`)}</ol>
        ${d.note_nl && html`<span class="small muted">${d.note_nl}</span>`}<${SourceLinks} list=${d.sources} /></div>`)}<//>`}
    ${(f.dealer || []).length > 0 && html`<${Fold} title=${t('Dit kan alleen de dealer')} n=${f.dealer.length}>
      ${f.dealer.map((d) => html`<div class="col" style="gap:3px" key=${d.id}><b class="small">${d.title_nl}</b><span class="small">${d.text_nl}</span>
        ${d.codes.length > 0 && html`<span class="tiny faint mono">${d.codes.join(' ')}</span>`}<${SourceLinks} list=${d.sources} /></div>`)}<//>`}
  </div>`;
}
const REGION = () => [['eu', t('Europa')], ['kba', t('Duitsland')], ['us', t('VS')], ['ca', t('Canada')]];
