// Garage + onderhoud: your cars with name, chassis number, km and fuel price; maintenance with reminders on km or date.
import { html, useState, useEffect } from '../lib.js';
import { get, post, put, del, attempt } from '../api.js';
import { Card, Btn, AsyncBtn, Status, Empty, ErrorNote, Field, Dialog, useConfirm } from '../ui.js';
import { num, DASH } from '../format.js';
import { listOf } from './export.js';
import { t } from '../i18n.js';
import { ModelFacts } from './v9/modelfacts.js';
import { CarBook } from './v9/knowledge_car.js';
import { CostCard } from './v9/garage-costs.js';
import { FleetCard, ImportCars } from './v9/garage-fleet.js';
import { WorkPart, WorkSwitch } from './v9/garage-work.js';
import { localeTag } from '../i18n-data.js';

const dateOnly = (v) => {
  if (!v) return null;
  const d = typeof v === 'number' ? new Date(v * 1000) : new Date(v);
  return Number.isNaN(d.getTime()) ? null : d;
};
const dateNl = (v) => { const d = dateOnly(v); return d ? d.toLocaleDateString(localeTag(), { day: 'numeric', month: 'short', year: 'numeric' }) : DASH; };
const numOrNull = (s) => { const n = Number(String(s).replace(',', '.')); return s === '' || s == null || !Number.isFinite(n) ? null : n; };

/** Reminder state from what is actually known: no km or no date means that half simply does not count. */
export function dueState(m, carKm) {
  if (m.status) return m.status;
  const now = Date.now();
  const due = dateOnly(m.due_date);
  const overdueDate = due && due.getTime() < now;
  const soonDate = due && due.getTime() - now < 30 * 864e5;
  const hasKm = m.due_km != null && carKm != null;
  const overdueKm = hasKm && carKm >= m.due_km;
  const soonKm = hasKm && m.due_km - carKm < 1000;
  if (overdueDate || overdueKm) return 'te_laat';
  if (soonDate || soonKm) return 'binnenkort';
  if (due || hasKm) return 'ok';
  return 'onbekend';
}
const DUE = () => ({
  te_laat: ['crit', t('Te laat'), 'octagon'],
  binnenkort: ['warn', t('Binnenkort'), 'clock'],
  ok: ['ok', t('Op tijd'), 'checkCircle'],
  onbekend: ['off', t('Geen herinnering'), 'minusCircle'],
});

const FUEL = () => [['', t('Niet ingevuld')], ['benzine', t('Benzine')], ['diesel', t('Diesel')], ['hybride', t('Hybride')], ['elektrisch', t('Stroom (elektrisch)')], ['lpg', 'LPG'], ['cng', 'CNG'], ['andere', t('Andere')]];

function CarDialog({ car, onClose, onSaved }) {
  const isNew = !car.id;
  const [f, setF] = useState({ name: car.name || '', vin: car.vin || '', plate: car.plate || '', fuel_type: car.fuel_type || '', km: car.km ?? '', fuel_price_eur_l: car.fuel_price_eur_l ?? '' });
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  const save = async () => {
    setBusy(true);
    const body = { name: f.name.trim(), vin: f.vin.trim().toUpperCase() || null, plate: f.plate.trim() || null, fuel_type: f.fuel_type || null, km: numOrNull(f.km), fuel_price_eur_l: numOrNull(f.fuel_price_eur_l) };
    const r = await attempt(() => (isNew ? post('/api/garage', body) : put(`/api/garage/${encodeURIComponent(car.id)}`, body)), t('Opgeslagen.'));
    setBusy(false);
    if (r !== undefined) { onSaved(); onClose(); }
  };
  return html`<${Dialog} open title=${isNew ? t('Auto toevoegen') : t('Auto bewerken')} level="info" icon="car" confirmText=${t('Bewaar')} busy=${busy} confirmDisabled=${!f.name.trim()} onConfirm=${save} onCancel=${onClose}>
    <div class="col" style="gap:10px">
      <${Field} label=${t('Naam')}><input class="inp" value=${f.name} maxlength="50" placeholder=${t('Bv. De auto van mama')} onInput=${set('name')} /><//>
      <${Field} label=${t('Chassisnummer (mag leeg)')} help=${t('Staat op je inschrijvingsbewijs. Zo herkent AutoCAN de auto vanzelf.')}><input class="inp mono" value=${f.vin} maxlength="17" autocomplete="off" spellcheck="false" onInput=${set('vin')} /><//>
      <div class="form-grid">
        <${Field} label=${t('Kilometerstand')}><input class="inp" inputmode="numeric" value=${f.km} onInput=${set('km')} /><//>
        <${Field} label=${t('Nummerplaat (mag leeg)')}><input class="inp" value=${f.plate} maxlength="16" onInput=${set('plate')} /><//>
        <${Field} label=${t('Rijdt op')}><select class="inp" value=${f.fuel_type} onChange=${set('fuel_type')}>${FUEL().map(([v, l]) => html`<option key=${v} value=${v}>${l}</option>`)}</select><//>
        <${Field} label=${t('Prijs per liter (€)')}><input class="inp" inputmode="decimal" value=${f.fuel_price_eur_l} onInput=${set('fuel_price_eur_l')} /><//>
      </div>
    </div>
  <//>`;
}

function MaintDialog({ carId, presets, onClose, onSaved }) {
  const [f, setF] = useState({ title: '', last_date: '', last_km: '', interval_km: '', interval_months: '', due_date: '', due_km: '', notes: '' });
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  // The server needs something to count towards: an interval or a due date / km.
  const remindable = [f.interval_km, f.interval_months, f.due_date, f.due_km].some((v) => String(v).trim() !== '');
  const save = async () => {
    setBusy(true);
    const body = { car_id: carId, title: f.title.trim(), last_date: f.last_date || null, last_km: numOrNull(f.last_km), interval_km: numOrNull(f.interval_km), interval_months: numOrNull(f.interval_months), due_date: f.due_date || null, due_km: numOrNull(f.due_km), notes: f.notes.trim() || null };
    const r = await attempt(() => post('/api/maintenance', body), t('Onderhoud bewaard.'));
    setBusy(false);
    if (r !== undefined) { onSaved(); onClose(); }
  };
  return html`<${Dialog} open title=${t('Onderhoud toevoegen')} level="info" icon="wrench" confirmText=${t('Bewaar')} busy=${busy} confirmDisabled=${!f.title.trim() || !remindable} onConfirm=${save} onCancel=${onClose}>
    <div class="col" style="gap:10px">
      <${Field} label=${t('Wat?')}><input class="inp" value=${f.title} maxlength="80" list="maint-presets" placeholder=${t('Bv. olie vervangen, keuring, banden')} onInput=${set('title')} /><//>
      <datalist id="maint-presets">${presets.map((p) => html`<option key=${p.id} value=${p.title}></option>`)}</datalist>
      <div class="form-grid">
        <${Field} label=${t('Laatst gedaan op')}><input class="inp" type="date" value=${f.last_date} onInput=${set('last_date')} /><//>
        <${Field} label=${t('Laatst gedaan bij km')}><input class="inp" inputmode="numeric" value=${f.last_km} onInput=${set('last_km')} /><//>
        <${Field} label=${t('Elke ... km')}><input class="inp" inputmode="numeric" value=${f.interval_km} onInput=${set('interval_km')} /><//>
        <${Field} label=${t('Of elke ... maanden')}><input class="inp" inputmode="numeric" value=${f.interval_months} onInput=${set('interval_months')} /><//>
        <${Field} label=${t('Of: herinner me op')}><input class="inp" type="date" value=${f.due_date} onInput=${set('due_date')} /><//>
        <${Field} label=${t('Of: herinner me bij km')}><input class="inp" inputmode="numeric" value=${f.due_km} onInput=${set('due_km')} /><//>
      </div>
      ${!remindable && html`<p class="small muted" style="margin:0">${t('Vul een interval (km of maanden) of een datum of kilometerstand in, anders kan AutoCAN niets uitrekenen. Zie het onderhoudsboekje van je auto.')}</p>`}
      <${Field} label=${t('Notitie (mag leeg)')}><input class="inp" value=${f.notes} maxlength="200" onInput=${set('notes')} /><//>
    </div>
  <//>`;
}

function CarCard({ car, items, presets, active, onUse, onEdit, onDelete, onChanged, cars }) {
  const [adding, setAdding] = useState(false);
  const [ask, dlg] = useConfirm();
  const mine = items.filter((m) => m.car_id === car.id || (m.car_id == null && cars.length === 1));
  const remove = async (m) => {
    const ok = await ask({ title: t('Onderhoud verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p style="margin:0">“${m.title}” ${t('wordt verwijderd')}.</p>` });
    if (!ok) return;
    const r = await attempt(() => del(`/api/maintenance/${encodeURIComponent(m.id)}`), t('Verwijderd.'));
    if (r !== undefined) onChanged();
  };
  const rank = { te_laat: 0, binnenkort: 1, ok: 2, onbekend: 3 };
  const sorted = [...mine].sort((a, b) => rank[dueState(a, car.km)] - rank[dueState(b, car.km)]);
  return html`<${Card} title=${car.name || t('Naamloze auto')} icon="car" sub=${car.vin ? t('Chassisnummer {vin}', { vin: car.vin }) : t('Geen chassisnummer')}
    actions=${html`${cars.length > 1 && (active ? html`<${Status} level="ok">${t('In gebruik')}<//>` : html`<${AsyncBtn} sm onClick=${() => onUse(car)}>${t('Gebruik deze auto')}<//>`)}<${Btn} sm kind="ghost" onClick=${() => onEdit(car)}>${t('Bewerk')}<//>`}>
    <div class="col" style="gap:12px">
      <div class="tiles">
        <div class="tile"><div class="lbl">${t('Kilometerstand')}</div><div class="big">${car.km == null ? DASH : num(car.km)}<small>km</small></div></div>
        <div class="tile"><div class="lbl">${t('Prijs per liter')}</div><div class="big">${car.fuel_price_eur_l == null ? DASH : num(car.fuel_price_eur_l, 2)}<small>€</small></div></div>
      </div>
      <div class="row"><b class="grow small">${t('Onderhoud')}</b><${Btn} sm icon="wrench" onClick=${() => setAdding(true)}>${t('Toevoegen')}<//></div>
      ${!sorted.length ? html`<p class="small muted" style="margin:0">${t('Nog niets genoteerd.')}</p>`
        : html`<div class="list">${sorted.map((m) => {
          const [lvl, txt, icon] = DUE()[dueState(m, car.km)] || DUE().onbekend;
          const nextDate = m.next_date || m.due_date, nextKm = m.next_km ?? m.due_km;
          const when = [nextDate ? t('op {d}', { d: dateNl(nextDate) }) : null, nextKm != null ? t('bij {num} km', { num: num(nextKm) }) : null].filter(Boolean).join(` ${t('of')} `);
          return html`<div class="li" key=${m.id} style="padding-left:0;padding-right:0;align-items:flex-start">
            <span class="grow col" style="gap:1px"><span class="t">${m.title}</span>
              <span class="s">${when ? t('Volgende keer {when}', { when }) : t('Geen herinnering')}${m.last_date ? t(' · laatst {dateNl}', { dateNl: dateNl(m.last_date) }) : ''}${m.last_km != null ? (m.last_date ? t(' bij {num} km', { num: num(m.last_km) }) : t(' · laatst bij {num} km', { num: num(m.last_km) })) : ''}</span>
              ${m.notes && html`<span class="s">${m.notes}</span>`}</span>
            <span class="nowrap"><${Status} level=${lvl} icon=${icon}>${txt}<//></span>
            <${AsyncBtn} sm kind="ghost" icon="trash" label=${t('Verwijder')} title=${t('Verwijder')} onClick=${() => remove(m)} />
          </div>`;
        })}</div>`}
      <${ModelFacts} car=${car} />
      <${CarBook} car=${car} onChanged=${onChanged} />
      <div class="row"><span class="spacer"></span><${AsyncBtn} sm kind="danger" icon="trash" onClick=${() => onDelete(car)}>${t('Auto verwijderen')}<//></div>
    </div>
    ${adding && html`<${MaintDialog} carId=${car.id} presets=${presets} onClose=${() => setAdding(false)} onSaved=${onChanged} />`}
    ${dlg}
  <//>`;
}

const FEW = 3;

export function GarageScreen() {
  const [cars, setCars] = useState(null);
  const [maint, setMaint] = useState([]);
  const [err, setErr] = useState(null);
  const [editing, setEditing] = useState(null);
  const [suggestion, setSuggestion] = useState(null);
  const [active, setActive] = useState(null);
  const [sel, setSel] = useState(null);              // with many cars only one card is open; the table picks which
  const [presets, setPresets] = useState([]);
  const [work, setWork] = useState(null);            // null = not known (or a server without this part): nothing is shown
  const [version, setVersion] = useState(0);
  const [ask, dlg] = useConfirm();
  const loadWork = () => get('/api/v9/garage/work').then(setWork).catch((e) => console.debug('werk', e.message));
  const load = async (open = sel) => {
    setErr(null);
    try {
      const g = await get('/api/garage');
      const list = listOf(g, 'cars');
      // maintenance is listed per car: without ?car= the server only answers for the active one
      const shown = list.length > FEW ? list.filter((c) => c.id === (open || g.active || list[0].id)) : list;
      const per = await Promise.all(shown.map((c) => get(`/api/maintenance?car=${encodeURIComponent(c.id)}`).then((m) => { if (m && m.presets) setPresets(m.presets); return listOf(m, 'maintenance'); }).catch(() => [])));
      const seen = new Set();
      setMaint(per.flat().filter((m) => (seen.has(m.id) ? false : (seen.add(m.id), true))));
      setSuggestion(g && g.suggestion ? g.suggestion : null);
      setActive(g.active || null);
      setSel(shown[0] ? shown[0].id : null);
      setCars(list);
      setVersion((n) => n + 1);
    } catch (e) { setErr(e); }
  };
  useEffect(() => {
    load(); loadWork();
    const again = () => load();
    window.addEventListener('autocan:garage', again);
    return () => window.removeEventListener('autocan:garage', again);
  }, []);
  const use = async (car) => { if (await attempt(() => put(`/api/garage/${encodeURIComponent(car.id)}`, { activate: true })) !== undefined) load(car.id); };
  const many = !!cars && cars.length > FEW;
  const mine = cars && (many ? cars.filter((c) => c.id === sel) : cars);
  const now = cars && (cars.find((c) => c.id === active) || null);
  const customers = work && work.enabled ? work.connected : null;   // the connected car is a customer's: do not offer to add it to the own cars
  const remove = async (car) => {
    const ok = await ask({ title: t('Auto verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p style="margin:0">“${car.name}” ${t('en het onderhoud ervan worden verwijderd')}.</p>` });
    if (!ok) return;
    const r = await attempt(() => del(`/api/garage/${encodeURIComponent(car.id)}`), t('Auto verwijderd.'));
    if (r !== undefined) load();
  };
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Garage')}</h1><p>${t('Je auto\'s en hun onderhoud op één plek, met een seintje als er iets aankomt.')}</p></div>
      <div class="actions"><${Btn} kind=${suggestion || (cars && !cars.length) ? 'ghost' : 'primary'} icon="car" onClick=${() => setEditing({})}>${t('Auto toevoegen')}<//></div></div>
    ${err && html`<${ErrorNote} title=${t('Garage laden lukte niet')} error=${err} onRetry=${() => load()} />`}
    ${!err && !cars && html`<${Card}><div class="prog ind"><i></i></div><//>`}
    ${work && work.enabled && html`<${WorkPart} w=${work} reload=${loadWork} />`}
    ${cars && cars.length > 1 && html`<${FleetCard} cars=${cars} version=${version} selected=${many ? sel : null} onSelect=${many ? ((id) => load(id)) : null} />`}
    ${cars && suggestion && !customers && html`<${Card} title=${t('Nieuwe auto herkend')} icon="car">
      <div class="row wrap garage-suggest"><span class="grow small">${suggestion.text_nl || t('Deze auto staat nog niet in je garage. Wil je hem toevoegen?')}${suggestion.make ? ` (${suggestion.make}${suggestion.year ? `, ${suggestion.year}` : ''})` : ''}</span>
        <${AsyncBtn} sm kind="primary" icon="car" onClick=${() => setEditing({ name: suggestion.make || '', vin: suggestion.vin || '' })}>${t('Bewaar deze auto')}<//></div><//>`}
    ${cars && !cars.length && !suggestion && html`<${Card}><${Empty} icon="car" title=${t('Nog geen auto\'s')}
      action=${html`<${Btn} kind="primary" icon="car" onClick=${() => setEditing({})}>${t('Je eerste auto toevoegen')}<//><div class="row wrap" style="justify-content:center;margin-top:8px"><${ImportCars} /></div>`}>
      ${t('Bewaar je auto met de kilometerstand. Dan houdt AutoCAN bij wanneer olie, banden of keuring weer aan de beurt zijn.')}<//><//>`}
    ${mine && mine.map((c) => html`<${CarCard} key=${c.id} car=${c} items=${maint} presets=${presets} active=${c.id === active} onUse=${use} cars=${cars} onEdit=${setEditing} onDelete=${remove} onChanged=${() => load()} />`)}
    ${cars && html`<${CostCard} car=${now} />`}
    ${cars && cars.length === 1 && html`<div class="row wrap"><${ImportCars} /></div>`}
    ${work && !work.enabled && html`<${WorkSwitch} onChange=${loadWork} />`}
    ${editing && html`<${CarDialog} car=${editing} onClose=${() => setEditing(null)} onSaved=${() => load()} />`}
    ${dlg}
  </div>`;
}
