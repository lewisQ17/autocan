// Garage: all cars in one table (two cars or more), the calendar file, cars from a spreadsheet; and the small "due" line for the start screen.
// Backend: autocan/v9/garage/fleet.py.
import { html, useState, useEffect, useRef } from '../../lib.js';
import { get, post, attempt } from '../../api.js';
import { Card, AsyncBtn, Btn, Status, Note } from '../../ui.js';
import { num, autoNum, DASH } from '../../format.js';
import { Icon } from '../../icons.js';
import { loadPref, savePref } from '../../store.js';
import { t, tn } from '../../i18n.js';
import { G, euro, grab, stamp } from './garage-lib.js';

const BATT = () => ({ goed: ['ok', t('Goed')], 'let op': ['warn', t('Let op')], slecht: ['crit', t('Slecht')] });

function dueCell(due) {
  if (!due.length) return null;
  const late = due.some((d) => d.status === 'te_laat');
  return html`<${Status} level=${late ? 'crit' : 'warn'} icon=${late ? 'octagon' : 'clock'}>${due.map((d) => d.title).join(', ')}<//>`;
}
const use = (c) => (c.l100 != null ? `${autoNum(c.l100)} L` : c.kwh100 != null ? `${autoNum(c.kwh100)} kWh` : DASH);

export function FleetCard({ cars, selected, onSelect, version }) {
  const [d, setD] = useState(null);
  useEffect(() => { let on = true; get(`${G}/fleet`).then((r) => on && setD(r)).catch((e) => console.debug('vloot', e.message)); return () => { on = false; }; }, [version, cars.length]);
  if (!d) return null;
  const calendar = async () => {
    const h = await grab('calendar.ics', 'autocan-onderhoud.ics');
    if (h) setD({ ...d, skipped: Number(h.get('X-AutoCAN-Skipped') || 0) });
  };
  const facts = (c) => [[t('km'), c.km == null ? DASH : num(c.km)], [t('Foutcodes'), c.codes == null ? t('niet gescand') : c.codes.length ? c.codes.slice(0, 4).join(', ') : t('geen')],
    [t('Accu'), c.battery && BATT()[c.battery] ? BATT()[c.battery][1] : DASH], [t('Per 100 km'), use(c)], [t('Per km'), c.per_km_cents == null ? DASH : euro(c.per_km_cents)]];
  return html`<${Card} title=${t('Alle auto\'s')} icon="list" sub=${d.due ? tn('{n} ding is aan de beurt of bijna', '{n} dingen zijn aan de beurt of bijna', d.due) : t('Nu is er niets aan de beurt')}>
    <div class="list v9-fleet" style="margin:0">${d.cars.map((c) => html`<div class="li" key=${c.id} style=${`padding-left:0;padding-right:0;align-items:flex-start;flex-wrap:wrap;${onSelect ? 'cursor:pointer' : ''}`}
      role=${onSelect ? 'button' : undefined} tabindex=${onSelect ? 0 : undefined} aria-pressed=${onSelect ? String(selected === c.id) : undefined}
      onClick=${onSelect && (() => onSelect(c.id))} onKeyDown=${onSelect && ((e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect(c.id); } })}>
      <span class="col grow" style="gap:2px;min-width:160px"><span class="t">${c.name}${selected === c.id ? html` <${Icon} name="check" size=${14} />` : ''}</span><span class="s">${[c.plate, c.scanned ? t('gescand {d}', { d: stamp(c.scanned) }) : null].filter(Boolean).join(' · ')}</span>${dueCell(c.due)}</span>
      <dl class="small" style="display:flex;flex-wrap:wrap;gap:2px 18px;margin:0">${facts(c).map(([k, v]) => html`<div key=${k} style="min-width:64px"><dt class="muted tiny">${k}</dt><dd class="num" style="margin:0">${v}</dd></div>`)}</dl></div>`)}</div>
    <div class="row wrap" style="margin-top:12px"><${AsyncBtn} sm kind="ghost" icon="download" onClick=${calendar}>${t('Onderhoud in je agenda')}<//><${ImportCars} /></div>
    ${d.skipped > 0 && html`<p class="small muted" style="margin:6px 0 0">${tn('{n} herinnering telt alleen kilometers en staat dus niet in de agenda.', '{n} herinneringen tellen alleen kilometers en staan dus niet in de agenda.', d.skipped)}</p>`}
  <//>`;
}

/** Cars from a spreadsheet (csv): first shown, then added. */
export function ImportCars({ onDone = () => window.dispatchEvent(new Event('autocan:garage')) }) {
  const file = useRef(null);
  const [plan, setPlan] = useState(null);
  const [res, setRes] = useState(null);
  const read = async (e) => {
    const f = e.currentTarget.files[0];
    e.currentTarget.value = '';
    if (!f) return;
    const text = await f.text();
    const r = await attempt(() => post(`${G}/cars/import`, { text }));
    if (r) { setRes(null); setPlan({ ...r, text }); }
  };
  const save = async () => { const r = await attempt(() => post(`${G}/cars/import`, { text: plan.text, save: true })); if (r) { setPlan(null); setRes(r); onDone(); } };
  const good = plan ? plan.rows.filter((r) => !r.error) : [];
  const bad = plan ? plan.rows.filter((r) => r.error) : res ? res.refused : [];
  return html`<${Btn} sm kind="ghost" icon="upload" title=${t('Kolommen zoals naam, merk, model, nummerplaat, chassisnummer, km en keuring')} onClick=${() => file.current.click()}>${t('Auto\'s uit een lijst (csv)')}<//>
    <input ref=${file} type="file" accept=".csv,text/csv,text/plain" style="display:none" aria-label=${t('Lijst met auto\'s')} onChange=${read} />
    ${(plan || res) && html`<div class="col" style="gap:6px;flex-basis:100%">
      ${plan && html`<p class="small" style="margin:0">${tn('{n} auto gevonden: {names}', '{n} auto\'s gevonden: {names}', good.length, { names: `${good.slice(0, 6).map((r) => r.car.name).join(', ')}${good.length > 6 ? '…' : ''}` })}</p>`}
      ${res && html`<p class="small" style="margin:0">${tn('{n} auto toegevoegd.', '{n} auto\'s toegevoegd.', res.added)}</p>`}
      ${bad.length > 0 && html`<ul class="small c-warn" style="margin:0;padding-left:18px">${bad.slice(0, 10).map((r) => html`<li key=${r.line}>${t('Regel {n}: {why}', { n: r.line, why: r.error })}</li>`)}</ul>`}
      ${plan && plan.ignored.length > 0 && html`<p class="small muted" style="margin:0">${t('Deze kolommen worden niet gebruikt: {cols}', { cols: plan.ignored.join(', ') })}</p>`}
      ${plan && html`<div class="row"><${AsyncBtn} sm kind="primary" disabled=${!good.length} onClick=${save}>${t('Toevoegen')}<//><${Btn} sm kind="ghost" onClick=${() => setPlan(null)}>${t('Annuleren')}<//></div>`}</div>`}`;
}

/** Start screen: one line when something is late or near. "Begrepen" hides the same list until something in it changes. */
export function DueBanner() {
  const [d, setD] = useState(null);
  const [seen, setSeen] = useState(() => loadPref('dueSeen', ''));
  useEffect(() => { get(`${G}/due`).then(setD).catch((e) => console.debug('onderhoud', e.message)); }, []);
  if (!d || (!d.count && !d.jobs)) return null;
  const sign = d.items.map((i) => `${i.car}|${i.title}|${i.status}`).join(';') + d.jobs;
  if (seen === sign) return null;
  const late = d.items.some((i) => i.status === 'te_laat');
  return html`<${Note} level=${late ? 'warn' : 'info'} icon="clock" title=${d.count ? tn('{n} ding is aan de beurt of bijna', '{n} dingen zijn aan de beurt of bijna', d.count) : tn('{n} werkkaart voor vandaag', '{n} werkkaarten voor vandaag', d.jobs)}>
    <div class="col" style="gap:8px"><span>${d.items.slice(0, 3).map((i) => `${i.car}: ${i.title}`).join(' · ')}${d.items.length > 3 ? '…' : ''}</span>
      <div class="row wrap"><a class="btn sm" href="#garage">${t('Naar Garage')}</a><${Btn} sm kind="ghost" onClick=${() => { savePref('dueSeen', sign); setSeen(sign); }}>${t('Begrepen')}<//></div></div><//>`;
}
