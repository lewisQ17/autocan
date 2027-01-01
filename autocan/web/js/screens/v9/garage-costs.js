// Garage: what the active car costs. One card for refuelling (the fuel log), charging and other expenses, with totals per year, kWh per 100 km and
// CO2 from a stated factor. Also the business/private choice of a trip. Backend: autocan/v9/garage/costs.py.
import { html, useState, useEffect } from '../../lib.js';
import { get, post, put, del, attempt } from '../../api.js';
import { Card, AsyncBtn, Field, Seg, Disclosure } from '../../ui.js';
import { autoNum, num } from '../../format.js';
import { t } from '../../i18n.js';
import { FuelForm } from '../obdx/fuel.js';
import { G, toUnits, numOrNull, euro, day, grab } from './garage-lib.js';

const KIND = () => ({ tanken: t('Tanken'), laden: t('Laden'), onderhoud: t('Onderhoud'), banden: t('Banden'), verzekering: t('Verzekering'), belasting: t('Wegenbelasting'), keuring: t('Keuring'), parkeren: t('Parkeren en tol'), andere: t('Andere kosten') });
const EMPTY = { kind: 'onderhoud', date: '', cents: '', km: '', kwh: '', soc_from: '', soc_to: '', note: '' };

function Entry({ charge, save }) {
  const [f, setF] = useState(EMPTY);
  const inp = (k, label, extra = {}) => html`<${Field} label=${label}><input class="inp" inputmode="decimal" value=${f[k]} onInput=${(e) => setF({ ...f, [k]: e.currentTarget.value })} ...${extra} /><//>`;
  const go = async () => {
    const b = { kind: charge ? 'laden' : f.kind, date: f.date || null, cents: f.cents.trim() ? toUnits(f.cents, 2) : null, km: numOrNull(f.km), note: f.note,
      ...(charge ? { kwh: numOrNull(f.kwh), soc_from: numOrNull(f.soc_from), soc_to: numOrNull(f.soc_to) } : {}) };
    if (await save(b)) setF({ ...EMPTY, kind: f.kind });
  };
  return html`<div class="col" style="gap:10px"><div class="form-grid">
    ${!charge && html`<${Field} label=${t('Soort')}><select class="inp" value=${f.kind} onChange=${(e) => setF({ ...f, kind: e.currentTarget.value })}>${Object.entries(KIND()).slice(2).map(([v, l]) => html`<option key=${v} value=${v}>${l}</option>`)}</select><//>`}
    ${charge && inp('kwh', t('Geladen (kWh)'))}${inp('cents', charge ? t('Betaald (€, mag leeg)') : t('Bedrag (€)'))}
    ${charge && inp('soc_from', t('Lading bij het begin (%)'))}${charge && inp('soc_to', t('Lading op het einde (%)'))}
    ${inp('km', t('Kilometerstand (mag leeg)'))}${inp('date', t('Datum (leeg = vandaag)'), { type: 'date' })}${!charge && inp('note', t('Notitie (mag leeg)'), { inputmode: 'text', maxlength: 200 })}</div>
    <div><${AsyncBtn} sm kind="primary" disabled=${charge ? !f.kwh.trim() : !f.cents.trim()} onClick=${go}>${t('Bewaar')}<//></div></div>`;
}

const facts = (e) => [e.liters != null ? `${autoNum(e.liters)} L` : null, e.kwh != null ? `${autoNum(e.kwh)} kWh` : null, e.soc_to != null ? t('tot {p} %', { p: autoNum(e.soc_to) }) : null, e.km != null ? `${num(e.km)} km` : null, e.l100 != null ? t('{v} L per 100 km', { v: autoNum(e.l100) }) : null, e.note].filter(Boolean).join(' · ');

export function CostCard({ car }) {
  const [d, setD] = useState(null);
  const [tab, setTab] = useState(null);
  const [all, setAll] = useState(false);
  const [g, setG] = useState('');
  const q = car ? `?car=${encodeURIComponent(car.id)}` : '';
  const load = () => get(`${G}/costs${q}`).then((r) => { setD(r); setTab((x) => x || (r.electric ? 'laden' : 'tanken')); setG(r.g_kwh == null ? '' : autoNum(r.g_kwh)); }).catch((e) => console.debug('kosten', e.message));
  useEffect(() => { load(); }, [q, car && car.fuel_type]);
  if (!d || (!car && !d.entries.length)) return null;      // no car yet: first add one, then there is something to keep track of
  const save = async (b) => { const r = await attempt(() => post(`${G}/costs`, { ...b, car: car ? car.id : null }), t('Opgeslagen.')); if (r) setD(r); return !!r; };
  const remove = async (e) => { const r = await attempt(() => (e.kind === 'tanken' ? del(`/api/v8/obdx/fuel/${e.id}`).then(() => get(`${G}/costs${q}`)) : del(`${G}/costs/${e.id}${q}`))); if (r) setD(r); };
  const factor = async () => { const r = await attempt(() => put(`${G}/costs/factor${q}`, { g_kwh: numOrNull(g) }), t('Opgeslagen.')); if (r) setD(r); };
  const sub = [d.l100 != null ? t('{v} L per 100 km in werkelijkheid', { v: autoNum(d.l100) }) : null, d.kwh100 != null ? t('{v} kWh per 100 km, met het verlies bij het laden erbij', { v: autoNum(d.kwh100) }) : null, d.per_km_cents != null ? t('{v} per km zonder afschrijving', { v: euro(d.per_km_cents) }) : null].filter(Boolean).join(' · ');
  const shown = all ? d.entries : d.entries.slice(0, 5);
  return html`<${Card} title=${t('Kosten en verbruik')} icon="fuel" sub=${[car && car.name, sub].filter(Boolean).join(' · ') || null}>
    <div class="col" style="gap:14px">
      <${Seg} label=${t('Wat wil je noteren?')} value=${tab} onChange=${setTab} options=${[{ value: 'tanken', label: t('Tanken') }, { value: 'laden', label: t('Laden') }, { value: 'andere', label: t('Andere kosten') }]} />
      ${tab === 'tanken' ? html`<${FuelForm} price=${car && car.fuel_price_eur_l} onSaved=${load} />
        ${d.factor != null && html`<p class="small" style="margin:0">${t('Correctiefactor {f}: het echte verbruik is zoveel keer het getoonde.', { f: autoNum(d.factor) })}</p>`}
        ${d.l100 == null && html`<p class="small muted" style="margin:0">${t('Na twee volle tanks zie je het echte verbruik.')}</p>`}` : html`<${Entry} key=${tab} charge=${tab === 'laden'} save=${save} />`}
      ${shown.length > 0 && html`<div class="list" style="margin:0">${shown.map((e) => html`<div class="li" key=${e.id} style="padding-left:0;padding-right:0"><span class="grow col" style="gap:1px;min-width:0"><span class="t">${KIND()[e.kind]}</span><span class="s">${[day(e.date), facts(e)].filter(Boolean).join(' · ')}</span></span>
        <span class="num nowrap">${e.cents == null ? html`<span class="muted small">${t('geen prijs')}</span>` : euro(e.cents)}</span><${AsyncBtn} sm kind="ghost" icon="x" label=${t('{what} van {d} verwijderen', { what: KIND()[e.kind], d: day(e.date) })} onClick=${() => remove(e)} /></div>`)}</div>`}
      ${d.entries.length > 5 && html`<div><button type="button" class="btn sm ghost" onClick=${() => setAll(!all)}>${all ? t('Minder tonen') : t('Alles tonen ({n})', { n: d.entries.length })}</button></div>`}
      ${d.years.length > 0 && html`<${Disclosure} summary=${t('Per jaar')}><div class="col" style="gap:10px">
        <div style="overflow-x:auto"><table class="tbl small"><thead><tr><th scope="col">${t('Jaar')}</th><th scope="col">${t('Betaald')}</th><th scope="col">km</th><th scope="col">${t('Gebruikt')}</th><th scope="col">CO2</th></tr></thead>
          <tbody>${d.years.map((y) => html`<tr key=${y.year}><th scope="row">${y.year}</th><td class="num">${euro(y.cents)}${y.no_price ? html`<div class="tiny muted">${t('{n} zonder prijs', { n: y.no_price })}</div>` : ''}</td><td class="num">${y.km == null ? '–' : num(y.km)}</td>
            <td class="num">${[y.liters ? `${autoNum(y.liters)} L` : null, y.kwh ? `${autoNum(y.kwh)} kWh` : null].filter(Boolean).join(' + ') || '–'}</td><td class="num">${y.co2_kg == null ? '–' : `${num(y.co2_kg)} kg`}</td></tr>`)}</tbody></table></div>
        <p class="small muted" style="margin:0">${d.co2_note}</p>
        ${d.years.some((y) => y.kwh) && html`<div class="row wrap" style="align-items:flex-end"><${Field} label=${t('Uitstoot van je stroom (gram CO2 per kWh)')}><input class="inp" inputmode="decimal" value=${g} onInput=${(e) => setG(e.currentTarget.value)} /><//><${AsyncBtn} sm onClick=${factor}>${t('Bewaar')}<//></div>`}
        <div><${AsyncBtn} sm kind="ghost" icon="download" onClick=${() => grab('costs.csv', 'autocan-kosten.csv')}>${t('Alle auto\'s als lijst (csv)')}<//></div></div><//>`}
    </div><//>`;
}

export const TRIP_KIND = () => ({ zakelijk: t('Zakelijk'), prive: t('Privé'), woonwerk: t('Woon-werk') });

/** In a trip: was it for business? Pressing the chosen one again takes it away. */
export function TripTag({ id }) {
  const [tag, setTag] = useState(null);
  useEffect(() => { get(`${G}/trips`).then((r) => setTag(r.tags[id] || { kind: null, note: '' })).catch((e) => console.debug('ritsoort', e.message)); }, [id]);
  if (!tag) return null;
  const save = async (b) => { const r = await attempt(() => put(`${G}/trips/${encodeURIComponent(id)}`, { ...tag, ...b })); if (r) setTag(r); };
  return html`<div class="row wrap"><${Seg} label=${t('Soort rit')} value=${tag.kind} options=${Object.entries(TRIP_KIND()).map(([value, label]) => ({ value, label }))} onChange=${(v) => save({ kind: v === tag.kind ? null : v })} />
    ${tag.kind && html`<input class="inp grow" style="min-width:160px" value=${tag.note} maxlength="200" aria-label=${t('Waarvoor was deze rit?')} placeholder=${t('Waarvoor was deze rit?')} onChange=${(e) => save({ note: e.currentTarget.value })} />`}</div>`;
}
export const tripsCsv = (year) => grab(`trips.csv?year=${year}`, `autocan-ritten-${year}.csv`);
