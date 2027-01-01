// Tyre pressure screen, below the sensor table: pressures through the signal list of the make, size calculator, tyre sets with tread depth.
// Arithmetic: garage-tyrecalc.js. Backend: autocan/v9/garage/tyres.py.
import { html, useState, useEffect } from '../../lib.js';
import { useStore } from '../../store.js';
import { appState, get, post, put, del, attempt } from '../../api.js';
import { AsyncBtn, Btn, Card, Dialog, Disclosure, Field, Seg, Status, useConfirm } from '../../ui.js';
import { num, DASH } from '../../format.js';
import { t } from '../../i18n.js';
import { G, day, numOrNull } from './garage-lib.js';
import { parseTyre, compareTyres, tyreAge, loadKg, speedKmh } from './garage-tyrecalc.js';

const WHEEL = () => [['vl', t('Links voor')], ['vr', t('Rechts voor')], ['al', t('Links achter')], ['ar', t('Rechts achter')]];
const SEASON = () => [{ value: 'zomer', label: t('Zomer') }, { value: 'winter', label: t('Winter') }, { value: 'vierseizoenen', label: t('Vier seizoenen') }];
const WHAT = () => ({ gemonteerd: t('Op de auto gezet'), afgehaald: t('Van de auto gehaald'), gewisseld: t('Voor en achter gewisseld'), gemeten: t('Profiel gemeten') });

/** Real cars: many makes have known numbers for the tyre values. Shown when the normal table has none of its own. */
export function MakePressures({ count }) {
  const connected = useStore(appState, (s) => !!(s && s.conn && s.conn.state === 'connected'));
  const [r, setR] = useState(null);
  if (!count) return null;
  const read = async () => { const x = await attempt(() => post(`${G}/tyres/read`, {}, { timeout: 40000 })); if (x) setR(x); };
  const some = r && Object.keys(r.wheels).length > 0;
  return html`<${Card} title=${t('Druk volgens je merk')} icon="activity" sub=${t('Voor dit merk zijn er openbare nummers voor de banden. AutoCAN vraagt ze en leest alleen.')}>
    <div class="col" style="gap:10px"><div><${AsyncBtn} sm kind="primary" icon="search" disabled=${!connected} why=${t('Verbind eerst met de auto.')} onClick=${read}>${t('Vraag de auto')}<//></div>
      ${some && html`<table class="tbl small"><thead><tr><th scope="col">${t('Wiel')}</th><th scope="col">${t('Druk')}</th><th scope="col">${t('Temperatuur')}</th></tr></thead><tbody>${WHEEL().map(([k, l]) => { const w = r.wheels[k] || {}; return html`<tr key=${k}><th scope="row">${l}</th><td class="num">${w.kpa == null ? DASH : `${num(w.kpa / 100, 2)} bar`}</td><td class="num">${w.temp == null ? DASH : `${num(w.temp)} °C`}</td></tr>`; })}</tbody></table>`}
      ${r && !some && html`<p class="small" style="margin:0">${t('De auto gaf geen bandenwaarden. Rijd een stukje zodat de sensoren wakker zijn, en probeer opnieuw.')}</p>`}</div><//>`;
}

function Calculator() {
  const [a, setA] = useState('');
  const [b, setB] = useState('');
  const [dot, setDot] = useState('');
  const pa = parseTyre(a), pb = parseTyre(b), age = tyreAge(dot);
  const c = pa && pb ? compareTyres(pa, pb) : null;
  const one = (p) => p && html`<span>${t('omtrek {c} mm', { c: num(p.circumference) })}${p.load && loadKg(p.load) ? ` · ${t('tot {kg} kg per band', { kg: num(loadKg(p.load)) })}` : ''}${p.speed ? ` · ${t('tot {v} km/u', { v: speedKmh(p.speed) })}` : ''}</span>`;
  const bad = (s, p) => (s.trim().length > 7 && !p ? t('Schrijf de maat zoals op de band, bijvoorbeeld 205/55 R16 91V.') : one(p));
  return html`<div class="col" style="gap:10px"><div class="form-grid">
    <${Field} label=${t('Maat nu')} help=${bad(a, pa)}><input class="inp" value=${a} placeholder="205/55 R16 91V" autocapitalize="characters" onInput=${(e) => setA(e.currentTarget.value)} /><//>
    <${Field} label=${t('Andere maat')} help=${bad(b, pb)}><input class="inp" value=${b} placeholder="225/45 R17 94W" autocapitalize="characters" onInput=${(e) => setB(e.currentTarget.value)} /><//></div>
    ${c && html`<div class="col small" role="status" style="gap:4px"><b>${Math.abs(c.percent) < 0.05 ? t('Evenveel omtrek') : c.percent > 0 ? t('{p} % meer omtrek', { p: num(c.percent, 1) }) : t('{p} % minder omtrek', { p: num(-c.percent, 1) })}</b>
      <span>${t('Staat de teller op 100, dan rijd je {v} km/u als hij met de oude maat precies klopte.', { v: num(c.at100, 1) })}</span>
      <span>${t('Na 1000 km op de teller reed je in het echt {km} km.', { km: num(c.per1000) })}</span>
      ${c.lowerLoad && html`<span class="c-warn">${t('De andere band mag minder dragen dan de band die er nu op zit.')}</span>`}${c.lowerSpeed && html`<span class="c-warn">${t('De andere band is voor een lagere snelheid gemaakt.')}</span>`}
      <span class="muted">${t('Dit is de omtrek op papier. Of een maat op jouw auto mag, staat in het boekje of bij de keuring.')}</span></div>`}
    <${Field} label=${t('Productieweek op de band (DOT)')} help=${!dot.trim() ? t('De laatste cijfers van de DOT-code, bijvoorbeeld 2319: week 23 van 2019.') : age ? (age.old ? t('Drie cijfers: gemaakt voor het jaar 2000.') : t('Gemaakt in week {w} van {y}, {a} jaar oud.', { w: age.week, y: age.year, a: num(age.age, 1) })) : t('Dit lijkt geen productieweek.')}><input class="inp" value=${dot} placeholder="2319" onInput=${(e) => setDot(e.currentTarget.value)} /><//></div>`;
}

function SetDialog({ set, car, onClose }) {
  const [f, setF] = useState({ season: set.season || 'winter', name: set.name || '', size: set.size || '', dot: set.dot || '', place: set.place || '' });
  const inp = (k, label, ph) => html`<${Field} label=${label}><input class="inp" value=${f[k]} placeholder=${ph} onInput=${(e) => setF({ ...f, [k]: e.currentTarget.value })} /><//>`;
  const save = async () => { const r = await attempt(() => (set.id ? put(`${G}/tyres/${set.id}`, f) : post(`${G}/tyres`, { ...f, car }))); if (r) onClose(true); };
  return html`<${Dialog} open title=${set.id ? t('Bandenset bewerken') : t('Bandenset toevoegen')} level="info" icon="list" confirmText=${t('Bewaar')} onConfirm=${save} onCancel=${() => onClose()}><div class="col" style="gap:10px">
    <${Seg} label=${t('Seizoen')} value=${f.season} options=${SEASON()} onChange=${(season) => setF({ ...f, season })} />
    <div class="form-grid">${inp('name', t('Naam (mag leeg)'), t('Bv. merk en type'))}${inp('size', t('Maat'), '205/55 R16')}${inp('dot', t('Productieweek (DOT)'), '2319')}${inp('place', t('Waar liggen ze?'), t('Bv. garage, rek 3'))}</div></div><//>`;
}

function EventDialog({ set, onClose }) {
  const [what, setWhat] = useState(set.mounted ? 'gemeten' : 'gemonteerd');
  const [f, setF] = useState({ km: '', date: '', vl: '', vr: '', al: '', ar: '' });
  const inp = (k, label, extra = {}) => html`<${Field} label=${label} key=${k}><input class="inp" inputmode="decimal" value=${f[k]} onInput=${(e) => setF({ ...f, [k]: e.currentTarget.value })} ...${extra} /><//>`;
  const save = async () => {
    const mm = Object.fromEntries(WHEEL().map(([k]) => [k, numOrNull(f[k])]));
    const r = await attempt(() => post(`${G}/tyres/${set.id}/event`, { what, km: numOrNull(f.km), date: f.date || null, mm: Object.values(mm).some((v) => v != null) ? mm : null }));
    if (r) onClose(true);
  };
  return html`<${Dialog} open title=${t('Wat is er gebeurd?')} level="info" icon="wrench" confirmText=${t('Bewaar')} onConfirm=${save} onCancel=${() => onClose()}><div class="col" style="gap:10px">
    <${Field} label=${t('Gebeurtenis')}><select class="inp" value=${what} onChange=${(e) => setWhat(e.currentTarget.value)}>${Object.entries(WHAT()).map(([v, l]) => html`<option key=${v} value=${v}>${l}</option>`)}</select><//>
    <div class="form-grid">${inp('km', t('Kilometerstand (leeg = die van de auto)'))}${inp('date', t('Datum (leeg = vandaag)'), { type: 'date' })}</div>
    <b class="small">${t('Profieldiepte in mm (mag leeg)')}</b><div class="form-grid">${WHEEL().map(([k, l]) => inp(k, l))}</div></div><//>`;
}

function Sets({ d, reload }) {
  const [edit, setEdit] = useState(null);
  const [ev, setEv] = useState(null);
  const [ask, dlg] = useConfirm();
  const remove = async (s) => { if (await ask({ title: t('Bandenset verwijderen?'), danger: true, confirmText: t('Verwijder'), body: '' }) && await attempt(() => del(`${G}/tyres/${s.id}`))) reload(); };
  const close = (ok) => { setEdit(null); setEv(null); if (ok) reload(); };
  const label = (s) => SEASON().find((x) => x.value === s.season).label;
  return html`<div class="col" style="gap:10px">
    ${d.sets.map((s) => { const age = tyreAge(s.dot); return html`<div class="col" key=${s.id} style="gap:4px;border-top:1px solid var(--line);padding-top:10px">
      <div class="row wrap"><b class="grow">${[label(s), s.name].filter(Boolean).join(' · ')}</b>${s.mounted && html`<${Status} level="ok">${t('Op de auto')}<//>`}${s.worn && html`<${Status} level="crit">${t('Onder 1,6 mm')}<//>`}</div>
      <span class="small muted">${[s.size, age && !age.old ? t('{a} jaar oud', { a: num(age.age, 1) }) : null, s.driven != null ? t('{km} km gereden', { km: num(s.driven) }) : null, !s.mounted && s.place ? s.place : null].filter(Boolean).join(' · ')}</span>
      ${s.measured && html`<span class="small">${WHEEL().filter(([k]) => s.measured[k] != null).map(([k, l]) => `${l} ${num(s.measured[k], 1)} mm`).join(' · ')}</span>`}
      <div class="row wrap"><${Btn} sm onClick=${() => setEv(s)}>${t('Wissel of meting noteren')}<//><${Btn} sm kind="ghost" onClick=${() => setEdit(s)}>${t('Bewerk')}<//><${AsyncBtn} sm kind="ghost" icon="trash" label=${t('Verwijder {what}', { what: label(s) })} onClick=${() => remove(s)} /></div>
      ${s.events.length > 1 && html`<${Disclosure} summary=${html`<span class="small">${t('Wat er gebeurde')}</span>`}><ul class="small" style="margin:0;padding-left:18px">${s.events.map((e, i) => html`<li key=${i}>${day(e.date)}: ${WHAT()[e.what]}${e.km != null ? `, ${num(e.km)} km` : ''}</li>`)}</ul><//>`}</div>`; })}
    <div><${Btn} sm icon="plus" kind=${d.sets.length ? 'ghost' : 'primary'} onClick=${() => setEdit({})}>${t('Bandenset toevoegen')}<//></div>
    ${d.sets.length > 0 && html`<p class="tiny faint" style="margin:0">${t('1,6 mm is het wettelijke minimum in de Europese Unie. Winterbanden remmen al eerder slechter.')}</p>`}
    ${edit && html`<${SetDialog} set=${edit} car=${d.car} onClose=${close} />`}${ev && html`<${EventDialog} set=${ev} onClose=${close} />`}${dlg}</div>`;
}

export function TyreTools({ own }) {
  const [d, setD] = useState(null);
  const load = () => get(`${G}/tyres`).then(setD).catch((e) => console.debug('banden', e.message));
  useEffect(() => { load(); }, []);
  return html`<div class="stack">${d && !own && html`<${MakePressures} count=${d.can_read} />`}
    ${d && html`<${Card} title=${t('Bandensets')} icon="list" sub=${t('{car}: profiel, wissels en kilometers per set', { car: d.car_name })}><${Sets} d=${d} reload=${load} /><//>`}
    <${Card} title=${t('Bandenmaat en leeftijd')} icon="gauge" sub=${t('Wat verandert er aan de teller met een andere maat, en hoe oud is je band?')}><${Calculator} /><//></div>`;
}
