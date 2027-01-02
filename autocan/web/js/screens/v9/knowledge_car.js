// Garage, in the card of one car: the maintenance scheme of the maker, own values (oil, tyres, bulbs) and recalls on request.
// RecallLookup is also used by the purchase check. Going online happens only after the button that says what is sent.
import { html, useState, useEffect } from '../../lib.js';
import { api, get, post, put, del, attempt, errText, toast } from '../../api.js';
import { Btn, AsyncBtn, ErrorNote, Field } from '../../ui.js';
import { num, dateTime } from '../../format.js';
import { t, tn } from '../../i18n.js';

const V = '/api/v9/knowledge';
const Fold = ({ title, n, children }) => html`<details class="disc-native"><summary class="small">${title}${n ? html` <span class="faint">(${n})</span>` : ''}</summary><div class="col" style="gap:12px;margin-top:10px">${children}</div></details>`;
export const Sources = ({ list }) => html`<span class="tiny faint">${t('Bron')}: ${(list || []).map((s, i) => html`${i ? ', ' : ''}${s.url ? html`<a key=${s.url} href=${s.url} target="_blank" rel="noreferrer">${s.name}</a>` : s.name}`)}</span>`;
/** A button that picks a file: the browser's own file field cannot be translated. */
const Pick = ({ label, accept, onChange }) => html`<label class="btn sm ghost" style="align-self:flex-start;cursor:pointer;position:relative;max-width:100%;height:auto;white-space:normal;text-align:left">${label}<input class="sr" type="file" accept=${accept} onChange=${onChange} /></label>`;
const SOURCE = () => ({ rdw: t('Nederlands register (RDW)'), nhtsa: t('Amerikaans register (NHTSA)'), eu: t('Europees weekrapport (Safety Gate)') });

export function RecallLookup({ make, model, year }) {
  const [f, setF] = useState({ make: make || '', model: model || '', year: year || '' });
  const [r, setR] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => { setF({ make: make || '', model: model || '', year: year || '' }); }, [make, model, year]);
  const ready = f.make.trim().length > 1 && f.model.trim();
  const body = { make: f.make.trim(), model: f.model.trim(), year: Number(f.year) || null };
  useEffect(() => {          // what was looked up before stays readable without internet
    if (!make || !model) return;
    get(`${V}/recalls?${new URLSearchParams({ make, model, year: year || '' })}`).then((x) => { if (x.total || x.asked_at) setR(x); }, (e) => console.debug('terugroepacties', e.message));
  }, [make, model, year]);
  const look = async () => { setErr(null); try { setR(await post(`${V}/recalls`, body, { timeout: 60000 })); } catch (e) { setErr(e); } };
  const load = async (e) => {
    const file = e.currentTarget.files[0];
    e.currentTarget.value = '';
    if (!file) return;
    try {
      const x = await api(`${V}/recalls/file`, { method: 'POST', form: file, timeout: 60000 });
      toast('ok', tn('{n} melding geladen.', '{n} meldingen geladen.', x.loaded));
      if (ready) setR(await get(`${V}/recalls?${new URLSearchParams({ ...body, year: body.year || '' })}`));
    } catch (x) { toast('error', errText(x)); }
  };
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  return html`<div class="col" style="gap:10px">
    <div class="form-grid">
      <${Field} label=${t('Merk')}><input class="inp" value=${f.make} maxlength="40" onInput=${set('make')} /><//>
      <${Field} label=${t('Model')}><input class="inp" value=${f.model} maxlength="40" onInput=${set('model')} /><//>
      <${Field} label=${t('Bouwjaar')}><input class="inp" inputmode="numeric" value=${f.year} maxlength="4" onInput=${set('year')} /><//>
    </div>
    <div class="col" style="gap:4px"><div><${AsyncBtn} sm icon="search" disabled=${!ready} onClick=${look}>${t('Zoek online')}<//></div>
      <p class="small muted" style="margin:0">${t('Dit stuurt het merk naar het Nederlandse register en merk, model en bouwjaar naar het Amerikaanse. Je chassisnummer en nummerplaat worden nooit verstuurd.')}</p></div>
    ${err && html`<${ErrorNote} error=${err} />`}
    ${r && html`<div class="col" style="gap:10px" aria-live="polite">
      <b class="small">${r.total ? tn('{n} terugroepactie voor dit model', '{n} terugroepacties voor dit model', r.total) : t('Geen terugroepactie gevonden voor {make} {model}', r)}</b>
      <p class="small muted" style="margin:0">${t('Of jouw auto erbij hoort, kan alleen de dealer opzoeken, met je chassisnummer. De herstelling is gratis.')} ${r.items.some((i) => i.source === 'rdw') && t('Het Nederlandse register noemt geen bouwjaren: een melding kan over een andere uitvoering gaan.')}</p>
      ${r.errors.length > 0 && html`<p class="small c-warn" style="margin:0">${t('Niet bereikbaar: {list}. De lijst is dus niet volledig.', { list: r.errors.join(', ') })}</p>`}
      ${r.items.map((i) => html`<div class="col" style="gap:2px;border-top:1px solid var(--line);padding-top:8px" key=${i.source + i.id}>
        <span class="small" lang=${i.lang}>${i.text}</span>${i.risk && html`<span class="small muted" lang=${i.lang}>${i.risk}</span>`}
        <span class="tiny faint">${[i.date, i.id, i.built && t('gebouwd {when}', { when: i.built })].filter(Boolean).join(' · ')} · <a href=${i.url} target="_blank" rel="noreferrer">${SOURCE()[i.source]}</a></span></div>`)}
      ${r.total > r.items.length && html`<p class="small muted" style="margin:0">${t('Dit zijn de nieuwste {n}.', { n: r.items.length })}</p>`}
      ${r.asked_at && html`<span class="tiny faint">${t('Opgezocht op {when}', { when: dateTime(r.asked_at) })}</span>`}
    </div>`}
    <${Pick} label=${t('Een gedownload weekrapport of register laden')} accept=".xml,.json,.csv" onChange=${load} />
  </div>`;
}

function Scheme({ car, items, onChanged }) {
  const [last, setLast] = useState({ date: '', km: '' });
  const [done, setDone] = useState({});
  const take = async (i, k) => {
    const body = { car_id: car.id, title: i.title_nl, preset: i.preset, interval_km: i.km, interval_months: i.months, last_date: last.date || null,
      last_km: last.km === '' ? null : Number(String(last.km).replace(/[^\d]/g, '')), notes: [i.engine_nl, i.sources[0] && i.sources[0].name].filter(Boolean).join(', ') };
    if (await attempt(() => post('/api/maintenance', body), t('Onderhoud bewaard.')) !== undefined) { setDone({ ...done, [k]: true }); if (onChanged) onChanged(); }
  };
  return html`<p class="small muted" style="margin:0">${t('Dit vraagt de fabrikant in het boekje dat eronder staat. Kies alleen wat bij jouw motor past. Wijkt je eigen boekje af, volg dan dat.')}</p>
    <div class="form-grid"><${Field} label=${t('Laatst gedaan op')}><input class="inp" type="date" value=${last.date} onInput=${(e) => setLast({ ...last, date: e.currentTarget.value })} /><//>
      <${Field} label=${t('Laatst gedaan bij km')}><input class="inp" inputmode="numeric" value=${last.km} onInput=${(e) => setLast({ ...last, km: e.currentTarget.value })} /><//></div>
    ${items.map((i, k) => html`<div class="row" style="gap:10px;align-items:flex-start" key=${k}><div class="grow col" style="gap:2px">
      <span class="small"><b>${i.title_nl}</b>${i.engine_nl ? html` <span class="faint">${i.engine_nl}</span>` : ''}</span>
      <span class="small">${[i.km && t('om de {km} km', { km: num(i.km) }), i.months && t('om de {n} maanden', { n: i.months })].filter(Boolean).join(t(' of '))}</span>
      ${i.note_nl && html`<span class="small muted">${i.note_nl}</span>`}<${Sources} list=${i.sources} /></div>
      <${AsyncBtn} sm disabled=${done[k]} onClick=${() => take(i, k)}>${done[k] ? t('Overgenomen') : t('Neem over')}<//></div>`)}`;
}

function OwnValues({ car, d, onSaved }) {
  const [f, setF] = useState(d.notes);
  const [edit, setEdit] = useState(false);
  const filled = d.fields.filter((x) => d.notes[x.id]);
  const save = async () => { const r = await attempt(() => put(`${V}/car/${encodeURIComponent(car.id)}/notes`, f), t('Opgeslagen.')); if (r !== undefined) { setEdit(false); onSaved(r.notes); } };
  if (!edit) {
    return html`${filled.length ? html`<table class="tbl small"><tbody>${filled.map((x) => html`<tr key=${x.id}><th scope="row" class="muted" style="text-align:left;font-weight:400">${x.label_nl}</th><td>${d.notes[x.id]}</td></tr>`)}</tbody></table>`
      : html`<p class="small muted" style="margin:0">${t('Noteer wat in jouw boekje staat. Dan heb je het bij de volgende beurt meteen bij de hand, ook op het werkplaatsrapport.')}</p>`}
      <div><${Btn} sm onClick=${() => { setF(d.notes); setEdit(true); }}>${filled.length ? t('Wijzigen') : t('Invullen')}<//></div>`;
  }
  return html`<div class="form-grid">${d.fields.map((x) => html`<${Field} key=${x.id} label=${x.label_nl}><input class="inp" maxlength="200" value=${f[x.id] || ''} placeholder=${x.example} onInput=${(e) => setF({ ...f, [x.id]: e.currentTarget.value })} /><//>`)}</div>
    <div class="row wrap" style="gap:8px"><${AsyncBtn} sm kind="primary" onClick=${save}>${t('Bewaar')}<//><${Btn} sm kind="ghost" onClick=${() => setEdit(false)}>${t('Annuleren')}<//></div>`;
}

const FACT = () => ({ specs: t('Een gegeven: maat, hoeveelheid, soort'), issues: t('Een gekend probleem'), do: t('Een klus zonder gereedschap'), intervals: t('Onderhoud op vaste tijden') });
const NONE = { kind: 'specs', label_nl: '', value_nl: '', title_nl: '', what_nl: '', check_nl: '', steps: '', km: '', months: '', source: '', url: '', from_year: '', to_year: '' };

/** Type one thing you know about this model. It stays on this computer until you share it yourself. */
function AddFact({ car, onSaved }) {
  const [f, setF] = useState(null);
  if (!f) return html`<div><${Btn} sm icon="plus" onClick=${() => setF(NONE)}>${t('Iets toevoegen dat je weet')}<//></div>`;
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  const inp = (k, label, more = {}) => html`<${Field} label=${label}><input class="inp" maxlength="200" value=${f[k]} onInput=${set(k)} ...${more} /><//>`;
  const area = (k, label) => html`<${Field} label=${label}><textarea class="inp" rows="3" maxlength=${k === 'steps' ? 3000 : 300} value=${f[k]} onInput=${set(k)}></textarea><//>`;
  const ready = f.kind === 'specs' ? f.label_nl.trim() && f.value_nl.trim() : f.title_nl.trim() && (f.kind === 'issues' ? f.what_nl.trim() : f.kind === 'do' ? f.steps.trim() : Number(f.km) || Number(f.months));
  const save = async () => {
    const body = { ...f };
    for (const k of ['km', 'months', 'from_year', 'to_year']) body[k] = Number(String(f[k]).replace(/[^\d]/g, '')) || null;
    if (await attempt(() => post(`${V}/car/${encodeURIComponent(car.id)}/facts`, body), t('Opgeslagen.')) !== undefined) { setF(null); onSaved(); }
  };
  return html`<div class="col" style="gap:10px" data-add-fact>
    <${Field} label=${t('Wat wil je toevoegen?')}><select class="inp" value=${f.kind} onChange=${set('kind')}>${Object.entries(FACT()).map(([k, v]) => html`<option key=${k} value=${k}>${v}</option>`)}</select><//>
    ${f.kind === 'specs' && html`<div class="form-grid">${inp('label_nl', t('Wat is het?'), { placeholder: t('Bv. Motorolie, hoeveelheid') })}${inp('value_nl', t('Waarde'), { placeholder: t('Bv. 4,5 liter met filter') })}</div>`}
    ${f.kind !== 'specs' && inp('title_nl', t('Titel'))}
    ${f.kind === 'issues' && html`${area('what_nl', t('Wat gebeurt er?'))}${area('check_nl', t('Hoe kijk je het na, of wat hielp?'))}`}
    ${f.kind === 'do' && area('steps', t('De stappen, één per regel'))}
    ${f.kind === 'intervals' && html`<div class="form-grid">${inp('km', t('Om de hoeveel km?'), { inputmode: 'numeric' })}${inp('months', t('Om de hoeveel maanden?'), { inputmode: 'numeric' })}</div>`}
    <div class="form-grid">${inp('from_year', t('Vanaf bouwjaar (mag leeg)'), { inputmode: 'numeric' })}${inp('to_year', t('Tot bouwjaar (mag leeg)'), { inputmode: 'numeric' })}
      ${inp('source', t('Waar weet je het van?'), { placeholder: t('Bv. mijn boekje, bladzijde 212') })}${inp('url', t('Adres op internet (mag leeg)'), { placeholder: 'https://' })}</div>
    <p class="small muted" style="margin:0">${t('Zet er geen naam, nummerplaat of chassisnummer in. Het blijft op deze computer tot je het zelf deelt.')}</p>
    <div class="row wrap" style="gap:8px"><${AsyncBtn} sm kind="primary" disabled=${!ready} onClick=${save}>${t('Bewaar')}<//><${Btn} sm kind="ghost" onClick=${() => setF(null)}>${t('Annuleren')}<//></div>
  </div>`;
}

/** Everything of this area about one car. `onChanged`: the maintenance list changed. */
export function CarBook({ car, onChanged }) {
  const [d, setD] = useState(null);
  const load = () => get(`${V}/car/${encodeURIComponent(car.id)}`).then(setD, (e) => console.debug('autogegevens', e.message));
  useEffect(() => { load(); }, [car.id, car.vin, car.make, car.model, car.year]);
  const model = async (e) => {
    const file = e.currentTarget.files[0];
    e.currentTarget.value = '';
    if (!file) return;
    let body;
    try { body = JSON.parse(await file.text()); } catch { toast('error', t('Dit is geen leesbaar modelbestand.')); return; }
    if (await attempt(() => post(`${V}/models`, body), t('Modelbestand geladen.')) !== undefined) load();
  };
  if (!d) return null;
  const known = [...d.specs, ...d.issues, ...d.do];
  const typed = [...known, ...d.intervals.filter((x) => x.typed)].some((x) => x.typed);
  const drop = async (x) => { if (await attempt(() => del(`${V}/car/${encodeURIComponent(car.id)}/facts/${encodeURIComponent(x.id || '')}`), t('Verwijderd.')) !== undefined) load(); };
  const gone = (x) => x.typed && x.id && html` <${Btn} sm kind="ghost" icon="trash" title=${t('Verwijderen')} onClick=${() => drop(x)} />`;
  return html`<div class="col" style="gap:8px">
    ${d.intervals.length > 0 && html`<${Fold} title=${t('Onderhoudsschema van de fabrikant')} n=${d.intervals.length}><${Scheme} car=${car} items=${d.intervals} onChanged=${onChanged} /><//>`}
    <${Fold} title=${t('Wat jij en andere eigenaars weten')} n=${known.length}>
      ${d.specs.map((s, i) => html`<div class="small" key=${i}><span class="muted">${s.label_nl}:</span> ${s.value_nl} <${Sources} list=${s.sources} />${gone(s)}</div>`)}
      ${d.issues.map((x, i) => html`<div class="small" key=${i}><b>${x.title_nl}</b>${gone(x)}<div class="muted">${x.what_nl}</div>${x.check_nl && html`<div>${x.check_nl}</div>`}<${Sources} list=${x.sources} /></div>`)}
      ${d.do.map((x, i) => html`<div class="small" key=${i}><b>${x.title_nl}</b>${gone(x)}<ol style="margin:0;padding-left:20px">${x.steps_nl.map((s, k) => html`<li key=${k}>${s}</li>`)}</ol><${Sources} list=${x.sources} /></div>`)}
      <${AddFact} car=${car} onSaved=${load} />
      <div class="row wrap" style="gap:12px">${typed && html`<a class="small" href=${`#bijdragen?soort=part&naam=${encodeURIComponent(`${d.car.make} ${d.car.model}`)}`}>${t('Deel wat jij toevoegde')}</a>`}<${Pick} label=${t('Een gedeeld modelbestand laden')} accept=".json" onChange=${model} /></div><//>
    <${Fold} title=${t('Eigen gegevens: olie, banden, lampen')} n=${Object.keys(d.notes).length}><${OwnValues} car=${car} d=${d} onSaved=${(notes) => setD({ ...d, notes })} /><//>
    <${Fold} title=${t('Terugroepacties opzoeken')}><${RecallLookup} make=${d.car.make} model=${d.car.model} year=${d.car.year} /><//>
  </div>`;
}
