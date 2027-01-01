// Garage, part "Ik werk voor klanten": job cards, customers, invoices, own details. Backend: autocan/v9/garage/books.py. Only shown after the
// person turns it on; the amounts come from the server, this screen only shows and types them.
import { html, useState, useEffect } from '../../lib.js';
import { get, post, put, del, attempt, toast } from '../../api.js';
import { Card, Btn, AsyncBtn, Status, Empty, ErrorNote, Field, Dialog, Seg, Note, Toggle, Disclosure, SearchInput, useConfirm } from '../../ui.js';
import { t, tn } from '../../i18n.js';
import { G, toUnits, fromUnits, euro, day, stamp, enc, grab, lineNet } from './garage-lib.js';

const W = `${G}/work`;
const JOB = () => ({ open: ['info', t('Open')], bezig: ['warn', t('Bezig')], klaar: ['ok', t('Klaar')], geannuleerd: ['off', t('Geannuleerd')] });
const KIND = () => ({ offerte: t('Offerte'), factuur: t('Factuur'), credit: t('Creditnota') });
const LINE = () => [{ value: 'uren', label: t('Uren') }, { value: 'onderdeel', label: t('Onderdeel') }, { value: 'overig', label: t('Overig') }];
const NO_VAT = () => [['Z', t('Nultarief')], ['E', t('Vrij van btw')], ['AE', t('Btw verlegd naar de klant')], ['K', t('Levering binnen de EU')]];
const AGREED = () => [['handtekening', t('handtekening')], ['mail', t('mail')], ['telefoon', t('telefoon')], ['mondeling', t('mondeling')]];
const PAID = () => [['overschrijving', t('Overschrijving')], ['kaart', t('Kaart')], ['contant', t('Contant')], ['andere', t('Andere')]];

const onKey = (fn) => (e) => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); fn(); } };
const Row = ({ onClick, title, sub, right }) => html`<div class="li" role="button" tabindex="0" style="cursor:pointer;padding-left:0;padding-right:0" onClick=${onClick} onKeyDown=${onKey(onClick)}>
  <span class="grow col" style="gap:1px;min-width:0"><span class="t" style="overflow-wrap:anywhere">${title}</span>${sub && html`<span class="s">${sub}</span>`}</span>${right}</div>`;
const Back = ({ onClick, children }) => html`<div><${Btn} sm kind="ghost" cls="back" icon="chevRight" onClick=${onClick}>${children}<//></div>`;

/** A form in a dialog: fields = [{k, label, type, help, wide, options}]; `save` gets the texts. */
function Form({ title, start, fields, save, onClose, confirmText = t('Bewaar'), children }) {
  const [f, setF] = useState(start);
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  const go = async () => { setBusy(true); const ok = await attempt(() => save(f)); setBusy(false); if (ok !== undefined) onClose(ok); };
  const input = ({ k, label, type = 'text', help, wide, options, mode, list }) => html`<div key=${k} style=${wide ? 'grid-column:1/-1' : ''}><${Field} label=${label} help=${help}>
    ${options ? html`<select class="inp" value=${f[k]} onChange=${set(k)}>${options.map(([v, l]) => html`<option key=${v} value=${v}>${l}</option>`)}</select>`
      : type === 'area' ? html`<textarea class="inp" rows="4" value=${f[k]} onInput=${set(k)}></textarea>`
        : html`<input class="inp" type=${type} inputmode=${mode} list=${list} value=${f[k]} onInput=${set(k)} />`}<//></div>`;
  return html`<${Dialog} open title=${title} level="info" icon="doc" confirmText=${confirmText} busy=${busy} onConfirm=${go} onCancel=${() => onClose()}>
    <div class="form-grid">${fields.filter((x) => !x.when || x.when(f)).map(input)}</div>${children && children(f)}<//>`;
}

const addressFields = () => [{ k: 'street', label: t('Straat en nummer'), wide: true }, { k: 'zip', label: t('Postcode') }, { k: 'city', label: t('Gemeente') },
  { k: 'country', label: t('Land (twee letters)') }, { k: 'vat', label: t('Btw-nummer') }, { k: 'email', label: t('E-mail'), type: 'email' }, { k: 'phone', label: t('Telefoon'), type: 'tel' }];
const pick = (o, keys) => Object.fromEntries(keys.map((k) => [k, (o && o[k]) ?? '']));
const ADDRESS = ['name', 'street', 'zip', 'city', 'country', 'vat', 'email', 'phone'];

function CustomerForm({ customer, onClose }) {
  return html`<${Form} title=${customer.id ? t('Klant bewerken') : t('Nieuwe klant')} onClose=${onClose}
    start=${{ ...pick(customer, [...ADDRESS, 'ref', 'peppol', 'note']), country: customer.country || 'BE' }}
    fields=${[{ k: 'name', label: t('Naam'), wide: true }, ...addressFields(), { k: 'ref', label: t('Referentie van de klant (mag leeg)') },
    { k: 'peppol', label: t('Peppol-adres (mag leeg)'), help: t('Alleen nodig als het btw-nummer niet volstaat.') }, { k: 'note', label: t('Notitie'), type: 'area', wide: true }]}
    save=${(f) => (customer.id ? put(`${W}/customers/${customer.id}`, f) : post(`${W}/customers`, f))} />`;
}

function CarForm({ car, onClose }) {
  return html`<${Form} title=${car.id ? t('Auto bewerken') : t('Auto van deze klant')} onClose=${onClose}
    start=${{ ...pick(car, ['name', 'plate', 'vin', 'note']), year: car.year ?? '', km: car.km ?? '', inspection: car.inspection || '' }}
    fields=${[{ k: 'name', label: t('Merk en model'), wide: true }, { k: 'plate', label: t('Nummerplaat') }, { k: 'year', label: t('Bouwjaar'), mode: 'numeric' },
    { k: 'vin', label: t('Chassisnummer'), help: t('Zo vindt AutoCAN de scans van deze auto.') }, { k: 'km', label: t('Kilometerstand'), mode: 'numeric' },
    { k: 'inspection', label: t('Volgende keuring'), type: 'date' }, { k: 'note', label: t('Notitie'), wide: true }]}
    save=${(f) => { const b = { ...f, customer: car.customer, year: toUnits(f.year, 0), km: toUnits(f.km, 0), inspection: f.inspection || null }; return car.id ? put(`${W}/cars/${car.id}`, b) : post(`${W}/cars`, b); }} />`;
}

/** New job: pick or type a customer, pick or add his car, say what has to be done. The connected car is offered when it belongs to someone. */
function NewJob({ connected, onClose }) {
  const [q, setQ] = useState(connected ? connected.customer : '');
  const [hits, setHits] = useState([]);
  const [cust, setCust] = useState(null);
  const [car, setCar] = useState(connected ? connected.car.id : '');
  const [seen, setSeen] = useState(null);
  const [f, setF] = useState({ title: '', name: '', plate: '', vin: '' });
  const [busy, setBusy] = useState(false);
  useEffect(() => { get(`${W}/connected`).then(setSeen).catch(() => {}); if (connected) get(`${W}/customers/${connected.car.customer}`).then(setCust).catch(() => {}); }, []);
  useEffect(() => { let on = true; const id = setTimeout(() => get(`${W}/customers?q=${enc(q)}`).then((r) => on && setHits(r.customers)).catch(() => {}), 150); return () => { on = false; clearTimeout(id); }; }, [q]);
  const choose = async (c) => { const full = await attempt(() => get(`${W}/customers/${c.id}`)); if (full) { setCust(full); setQ(full.name); setCar(full.cars.length === 1 ? full.cars[0].id : ''); } };
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  const create = async () => {
    setBusy(true);
    const job = await attempt(async () => {
      const c = cust || await post(`${W}/customers`, { name: q.trim() });
      if (!cust) setCust({ ...c, cars: [] });                         // a failed next step must not make the same customer twice
      const known = (seen && seen.vin === f.vin && seen) || {};
      const a = car || (f.name.trim() ? (await post(`${W}/cars`, { customer: c.id, name: f.name, plate: f.plate, vin: f.vin, year: known.year ?? null, km: known.km ?? null })).id : null);
      if (a) setCar(a);
      return post(`${W}/jobs`, { customer: c.id, car: a, title: f.title });
    });
    setBusy(false);
    if (job) onClose(job);
  };
  return html`<${Dialog} open title=${t('Nieuwe werkkaart')} level="info" icon="wrench" confirmText=${t('Maak werkkaart')} busy=${busy} confirmDisabled=${!q.trim() || !f.title.trim()} onConfirm=${create} onCancel=${() => onClose()}>
    <div class="col" style="gap:10px">
      <${Field} label=${t('Klant')}><input class="inp" value=${q} autocomplete="off" onInput=${(e) => { setQ(e.currentTarget.value); setCust(null); setCar(''); }} placeholder=${t('Naam, telefoon of nummerplaat')} /><//>
      ${!cust && q.trim() && html`<div class="list" style="margin:0">${hits.slice(0, 5).map((c) => html`<${Row} key=${c.id} title=${c.name} sub=${[c.city, ...c.cars.map((x) => x.plate || x.name)].filter(Boolean).join(' · ')} onClick=${() => choose(c)} />`)}
        <p class="small muted" style="margin:0">${t('Kies een klant, of ga verder om "{name}" als nieuwe klant te bewaren.', { name: q.trim() })}</p></div>`}
      ${cust && cust.cars.length > 0 && html`<${Field} label=${t('Auto')}><select class="inp" value=${car} onChange=${(e) => setCar(e.currentTarget.value)}><option value="">${t('Andere auto')}</option>${cust.cars.map((c) => html`<option key=${c.id} value=${c.id}>${c.name} ${c.plate}</option>`)}</select><//>`}
      ${!car && html`<div class="form-grid"><${Field} label=${t('Merk en model')}><input class="inp" value=${f.name} onInput=${set('name')} /><//><${Field} label=${t('Nummerplaat')}><input class="inp" value=${f.plate} onInput=${set('plate')} /><//></div>
        ${seen && seen.vin && !connected && html`<div><${Btn} sm icon="car" onClick=${() => setF({ ...f, name: f.name || seen.name || t('Auto'), vin: seen.vin })}>${f.vin ? t('Chassisnummer overgenomen') : t('Neem de verbonden auto over')}<//></div>`}`}
      <${Field} label=${t('Wat moet er gebeuren?')}><input class="inp" value=${f.title} maxlength="160" onInput=${set('title')} /><//>
    </div><//>`;
}

function LineForm({ line, known, company, onClose, onRemove }) {
  const rate = company.rate;
  const blank = { kind: 'uren', text: '', art: '', qty: 1000, price: rate ?? null, vat: company.vat_rate, cat: 'S', disc: 0 };
  const l = line || blank;
  const [f, setF] = useState({ ...l, qty: fromUnits(l.qty, 3), price: fromUnits(l.price, 2), vat: fromUnits(l.vat, 2) || '0', disc: l.disc ? fromUnits(l.disc, 2) : '' });
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  const text = (e) => {
    const v = e.currentTarget.value;
    const k = known.find((x) => x.text === v);
    setF(k && !f.text.includes(v) ? { ...f, text: v, art: k.art, kind: k.kind, price: fromUnits(k.price, 2), vat: fromUnits(k.vat, 2) || '0' } : { ...f, text: v });
  };
  const out = { kind: f.kind, text: f.text, art: f.art, qty: toUnits(f.qty, 3), price: toUnits(f.price, 2), vat: toUnits(f.vat, 2), cat: toUnits(f.vat, 2) ? 'S' : (f.cat === 'S' ? 'Z' : f.cat), disc: f.disc.trim() ? toUnits(f.disc, 2) : 0 };
  const good = out.text.trim() && out.qty && out.price != null && out.vat != null && out.disc != null;
  return html`<${Dialog} open title=${line ? t('Regel bewerken') : t('Regel toevoegen')} level="info" icon="list" confirmText=${t('Bewaar')} confirmDisabled=${!good} onConfirm=${() => onClose(out)} onCancel=${() => onClose()}>
    <div class="col" style="gap:10px">
      <${Seg} label=${t('Soort regel')} value=${f.kind} options=${LINE()} onChange=${(v) => setF({ ...f, kind: v, price: v === 'uren' && !f.price ? fromUnits(rate, 2) : f.price })} />
      <${Field} label=${t('Omschrijving')}><input class="inp" list="v9-known" value=${f.text} maxlength="200" onInput=${text} /><//>
      <datalist id="v9-known">${known.map((k) => html`<option key=${k.text} value=${k.text}></option>`)}</datalist>
      <div class="form-grid">
        <${Field} label=${f.kind === 'uren' ? t('Aantal uur') : t('Aantal')}><input class="inp" inputmode="decimal" value=${f.qty} onInput=${set('qty')} /><//>
        <${Field} label=${f.kind === 'uren' ? t('Prijs per uur zonder btw (€)') : t('Prijs per stuk zonder btw (€)')}><input class="inp" inputmode="decimal" value=${f.price} onInput=${set('price')} /><//>
        <${Field} label=${t('Btw (%)')}><input class="inp" inputmode="decimal" list="v9-vat" value=${f.vat} onInput=${set('vat')} /><//>
        <datalist id="v9-vat">${['21', '12', '9', '6', '0'].map((v) => html`<option key=${v} value=${v}></option>`)}</datalist>
        <${Field} label=${t('Korting (%, mag leeg)')}><input class="inp" inputmode="decimal" value=${f.disc} onInput=${set('disc')} /><//>
        ${out.vat === 0 && html`<${Field} label=${t('Waarom geen btw?')}><select class="inp" value=${out.cat} onChange=${set('cat')}>${NO_VAT().map(([v, n]) => html`<option key=${v} value=${v}>${n}</option>`)}</select><//>`}
        ${f.kind === 'onderdeel' && html`<${Field} label=${t('Artikelnummer (mag leeg)')}><input class="inp" value=${f.art} maxlength="40" onInput=${set('art')} /><//>`}
      </div>
      <div class="row small"><span class="grow muted">${good ? t('Samen {total} zonder btw.', { total: euro(lineNet(out)) }) : ''}</span>${line && html`<${Btn} sm kind="ghost danger" icon="trash" onClick=${onRemove}>${t('Regel weghalen')}<//>`}</div>
    </div><//>`;
}

const Totals = ({ totals }) => html`<dl class="small" style="display:grid;grid-template-columns:1fr auto;gap:2px 16px;margin:0 0 0 auto;width:min(100%,260px)">
  <dt class="muted">${t('Zonder btw')}</dt><dd class="num" style="margin:0;text-align:right">${euro(totals.net)}</dd>
  ${totals.vat.map((g) => html`<dt class="muted" key=${g.vat + g.cat}>${g.cat === 'S' ? t('Btw {rate} %', { rate: fromUnits(g.vat, 2) }) : (NO_VAT().find(([c]) => c === g.cat) || [])[1]}</dt><dd class="num" style="margin:0;text-align:right">${euro(g.tax)}</dd>`)}
  <dt><b>${t('Met btw')}</b></dt><dd class="num" style="margin:0;text-align:right"><b>${euro(totals.total)}</b></dd></dl>`;

const lineText = (l) => [l.kind === 'uren' ? t('{n} uur', { n: fromUnits(l.qty, 3) }) : `${fromUnits(l.qty, 3)} ×`, euro(l.price), l.disc ? t('{d} % korting', { d: fromUnits(l.disc, 2) }) : null, t('btw {r} %', { r: fromUnits(l.vat, 2) || '0' })].filter(Boolean).join(' · ');

function Links({ job, save }) {
  const { scans, reports, can_scans: canS, can_reports: canR } = job.linked;
  const ids = { scans: scans.map(({ vin, t: at }) => ({ vin, t: at })), reports: reports.map((r) => r.id) };
  const free = [...canS.filter((s) => !scans.some((x) => Math.abs(x.t - s.t) < 0.01)).map((s) => ({ key: `s${s.t}`, label: t('Scan van {d}', { d: stamp(s.t) }), add: { ...ids, scans: [...ids.scans, { vin: s.vin, t: s.t }] } })),
    ...canR.filter((r) => !ids.reports.includes(r.id)).map((r) => ({ key: r.id, label: t('Rapport: {label}', { label: r.label }), add: { ...ids, reports: [...ids.reports, r.id] } }))];
  const drop = (label, links) => html`<${AsyncBtn} sm kind="ghost" icon="x" label=${t('{label} loskoppelen', { label })} onClick=${() => save({ links })} />`;
  return html`<div class="col" style="gap:6px">
    ${scans.map((s) => html`<div class="row small" key=${s.t}><span class="grow">${t('Scan van {d}', { d: stamp(s.t) })}: <span class="muted">${s.gone ? t('niet meer bewaard') : (s.codes || []).join(', ') || t('geen foutcodes')}</span></span>
      ${drop(t('Scan'), { ...ids, scans: ids.scans.filter((x) => x.t !== s.t) })}</div>`)}
    ${reports.map((r) => html`<div class="row small" key=${r.id}><span class="grow">${r.gone ? t('Rapport: niet meer bewaard') : html`<a href=${`#rapport?id=${r.id}`}>${t('Rapport: {label}', { label: r.label })}</a>`}</span>
      ${drop(t('Rapport'), { ...ids, reports: ids.reports.filter((x) => x !== r.id) })}</div>`)}
    ${free.length > 0 && html`<${Field} label=${t('Scan of rapport koppelen')}><select class="inp" value="" onChange=${(e) => { const x = free.find((y) => y.key === e.currentTarget.value); if (x) save({ links: x.add }); }}><option value="">${t('Kies…')}</option>${free.map((x) => html`<option key=${x.key} value=${x.key}>${x.label}</option>`)}</select><//>`}
    ${!free.length && !scans.length && !reports.length && html`<p class="small muted" style="margin:0">${t('Nog niets om te koppelen. Scan deze auto, of maak een rapport voor en na het werk.')} <a href="#rapport">${t('Naar Rapport')}</a></p>`}
  </div>`;
}

function Job({ id, company, onBack, openDoc, openCustomer }) {
  const [j, setJ] = useState(null);
  const [err, setErr] = useState(null);
  const [line, setLine] = useState(null);      // {i: number | null}
  const [agree, setAgree] = useState(false);
  const [ask, dlg] = useConfirm();
  const load = () => get(`${W}/jobs/${id}`).then(setJ, setErr);
  useEffect(() => { load(); }, [id]);
  if (err) return html`<${ErrorNote} error=${err} onRetry=${load} />`;
  if (!j) return html`<div class="prog ind"><i></i></div>`;
  const save = async (b, msg) => { const r = await attempt(() => put(`${W}/jobs/${id}`, b), msg); if (r) setJ(r); else load(); };
  const issue = async (kind) => {
    const yes = kind === 'offerte' || await ask({ title: t('Factuur maken?'), level: 'info', confirmText: t('Maak factuur'),
      body: html`<p style="margin:0">${t('{who} krijgt een factuur van {total}. Een factuur krijgt een vast nummer en kan daarna niet meer veranderen. Een fout zet je recht met een creditnota.', { who: j.customer_name, total: euro(j.totals.total) })}</p>` });
    if (!yes) return;
    const d = await attempt(() => post(`${W}/issue`, { kind, job: id }));
    if (d) openDoc(d.no);
  };
  const remove = async () => {
    if (!await ask({ title: t('Werkkaart verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p style="margin:0">${t('De kaart verdwijnt. Facturen die ervan gemaakt zijn, blijven bewaard.')}</p>` })) return;
    if (await attempt(() => del(`${W}/jobs/${id}`))) onBack();
  };
  return html`<div class="col" style="gap:16px">
    <${Back} onClick=${onBack}>${t('Alle werkkaarten')}<//>
    <div class="row wrap"><div class="grow"><h3 style="margin:0;overflow-wrap:anywhere">${j.title}</h3><p class="small muted" style="margin:2px 0 0">${[j.no, j.customer_name, j.car_info && j.car_info.name, j.car_info && j.car_info.plate].filter(Boolean).join(' · ')}</p></div><${Btn} sm kind="ghost" icon="user" onClick=${() => openCustomer(j.customer)}>${t('Klant')}<//></div>
    <${Seg} label=${t('Stand van het werk')} value=${j.status} options=${Object.entries(JOB()).map(([value, [, label]]) => ({ value, label }))} onChange=${(status) => save({ status })} />
    <div class="form-grid">
      <${Field} label=${t('Gepland op')}><input class="inp" type="date" value=${j.planned || ''} onChange=${(e) => save({ planned: e.currentTarget.value || null })} /><//>
      <${Field} label=${t('Kilometerstand')}><input class="inp" inputmode="numeric" value=${j.km ?? ''} onChange=${(e) => save({ km: toUnits(e.currentTarget.value, 0) })} /><//>
    </div>
    <${Field} label=${t('Wat is er gedaan of gevonden?')}><textarea class="inp" rows="3" value=${j.work} onChange=${(e) => save({ work: e.currentTarget.value })}></textarea><//>
    <div class="col" style="gap:0"><div class="row"><b class="grow small">${t('Werk en onderdelen')}</b><${Btn} sm icon="plus" onClick=${() => setLine({ i: null })}>${t('Regel')}<//></div>
      ${j.lines.length > 0 && html`<div class="list" style="margin:0 0 8px">${j.lines.map((l, i) => html`<${Row} key=${i} title=${l.text} sub=${lineText(l)} right=${html`<span class="num nowrap">${euro(lineNet(l))}</span>`} onClick=${() => setLine({ i })} />`)}</div><${Totals} totals=${j.totals} />`}</div>
    <${Disclosure} summary=${j.agreed ? t('Akkoord van {by} op {d}', { by: j.agreed.by, d: day(j.agreed.date) }) : t('Akkoord van de klant')}>
      <div class="row wrap"><${Btn} sm onClick=${() => setAgree(true)}>${j.agreed ? t('Wijzigen') : t('Akkoord noteren')}<//>${j.agreed && html`<${AsyncBtn} sm kind="ghost" onClick=${() => save({ agreed: null })}>${t('Wissen')}<//>`}
        <span class="small muted">${j.agreed && j.agreed.total != null ? t('Tot {total} met btw.', { total: euro(j.agreed.total) }) : t('Wie zei ja, wanneer en hoe. Dat is jouw eigen notitie.')}</span></div><//>
    <${Disclosure} summary=${t('Scans en rapporten')}><${Links} job=${j} save=${save} /><//>
    ${j.documents.length > 0 && html`<div class="list" style="margin:0">${j.documents.map((d) => html`<${Row} key=${d.no} title=${`${KIND()[d.kind]} ${d.no}`} sub=${day(d.date)} right=${html`<span class="num">${euro(d.total)}</span>`} onClick=${() => openDoc(d.no)} />`)}</div>`}
    <div class="row wrap">
      <${AsyncBtn} kind=${j.invoiced ? 'ghost' : 'primary'} icon="doc" disabled=${!!j.why_no_invoice} why=${j.why_no_invoice} onClick=${() => issue('factuur')}>${t('Factuur maken')}<//>
      <${AsyncBtn} icon="doc" disabled=${!j.lines.length} onClick=${() => issue('offerte')}>${t('Offerte maken')}<//>
      <${AsyncBtn} kind="ghost" icon="download" onClick=${() => grab(`work/jobs/${id}/pdf`, `${j.no}.pdf`)}>${t('Werkkaart als pdf')}<//>
      <span class="spacer"></span><${AsyncBtn} sm kind="danger" icon="trash" onClick=${remove}>${t('Verwijderen')}<//>
    </div>
    ${line && html`<${LineForm} line=${line.i == null ? null : j.lines[line.i]} known=${j.known} company=${company} onRemove=${() => { const i = line.i; setLine(null); save({ lines: j.lines.filter((_, n) => n !== i) }); }} onClose=${(out) => { const i = line.i; setLine(null); if (out) save({ lines: i == null ? [...j.lines, out] : j.lines.map((l, n) => (n === i ? out : l)) }); }} />`}
    ${agree && html`<${Form} title=${t('Akkoord noteren')} start=${{ by: j.customer_name, how: 'telefoon', date: '', total: fromUnits(j.totals.total, 2) }} onClose=${(r) => { setAgree(false); if (r) setJ(r); }}
      fields=${[{ k: 'by', label: t('Wie gaf akkoord?'), wide: true }, { k: 'how', label: t('Hoe?'), options: AGREED() }, { k: 'date', label: t('Wanneer? (leeg = vandaag)'), type: 'date' }, { k: 'total', label: t('Tot welk bedrag met btw? (€, mag leeg)'), mode: 'decimal' }]}
      save=${(f) => put(`${W}/jobs/${id}`, { agreed: { ...f, date: f.date || null, total: toUnits(f.total, 2) } })} />`}
    ${dlg}
  </div>`;
}

function Customer({ id, onBack, openJob, openDoc }) {
  const [c, setC] = useState(null);
  const [err, setErr] = useState(null);
  const [edit, setEdit] = useState(null);
  const [ask, dlg] = useConfirm();
  const load = () => get(`${W}/customers/${id}`).then(setC, setErr);
  useEffect(() => { load(); }, [id]);
  if (err) return html`<${ErrorNote} error=${err} onRetry=${load} />`;
  if (!c) return html`<div class="prog ind"><i></i></div>`;
  const erase = async () => {
    if (!await ask({ title: t('Klant wissen?'), danger: true, confirmText: t('Wis alles van deze klant'),
      body: html`<p style="margin:0">${t('Naam, adres, auto\'s met hun scans, werkkaarten en offertes van {name} verdwijnen. Facturen en creditnota\'s blijven staan: die mogen niet veranderen en horen bij je boekhouding.', { name: c.name })}</p>` })) return;
    const r = await attempt(() => del(`${W}/customers/${id}`), t('Klant gewist.'));
    if (r && r.also_at_tuning) toast('warn', t('Bij Tunen staat nog een klant met dezelfde naam. Wis die daar ook.'));
    if (r && r.backups) toast('warn', t('Oudere reservekopieën op deze computer bevatten deze klant misschien nog. Je wist ze bij Instellingen, Reservekopie.'));
    if (r) onBack();
  };
  return html`<div class="col" style="gap:16px">
    <${Back} onClick=${onBack}>${t('Alle klanten')}<//>
    <div class="row wrap"><div class="grow"><h3 style="margin:0;overflow-wrap:anywhere">${c.name}</h3><p class="small muted" style="margin:2px 0 0">${[c.street, [c.zip, c.city].filter(Boolean).join(' '), c.phone, c.email, c.vat].filter(Boolean).join(' · ') || t('Nog geen adres')}</p></div>
      <${Btn} sm onClick=${() => setEdit({ kind: 'customer' })}>${t('Bewerk')}<//></div>
    ${c.note && html`<p class="small" style="margin:0;white-space:pre-wrap">${c.note}</p>`}
    <div><div class="row"><b class="grow small">${t('Auto\'s')}</b><${Btn} sm icon="plus" onClick=${() => setEdit({ kind: 'car', car: { customer: id } })}>${t('Auto')}<//></div>
      <div class="list" style="margin:0">${c.cars.map((x) => html`<${Row} key=${x.id} title=${x.name} sub=${[x.plate, x.km != null ? `${x.km} km` : null, x.inspection ? t('keuring {d}', { d: day(x.inspection) }) : null].filter(Boolean).join(' · ')} onClick=${() => setEdit({ kind: 'car', car: x })} />`)}</div></div>
    ${c.jobs.length > 0 && html`<div><b class="small">${t('Werkkaarten')}</b><div class="list" style="margin:0">${c.jobs.map((x) => html`<${JobRow} key=${x.id} j=${x} open=${openJob} />`)}</div></div>`}
    ${c.documents.length > 0 && html`<div><b class="small">${t('Offertes en facturen')}</b><div class="list" style="margin:0">${c.documents.map((d) => html`<${Row} key=${d.no} title=${`${KIND()[d.kind]} ${d.no}`} sub=${day(d.date)} right=${html`<span class="num">${euro(d.total)}</span>`} onClick=${() => openDoc(d.no)} />`)}</div></div>`}
    <div class="row wrap"><${AsyncBtn} sm kind="ghost" icon="download" onClick=${() => grab(`work/customers/${id}/export`, 'klantgegevens.json')}>${t('Alles van deze klant opslaan')}<//><span class="spacer"></span><${AsyncBtn} sm kind="danger" icon="trash" onClick=${erase}>${t('Klant wissen')}<//></div>
    ${edit && edit.kind === 'customer' && html`<${CustomerForm} customer=${c} onClose=${() => { setEdit(null); load(); }} />`}
    ${edit && edit.kind === 'car' && html`<${CarForm} car=${edit.car} onClose=${() => { setEdit(null); load(); }} />`}
    ${dlg}</div>`;
}

const docStatus = (d) => (d.kind !== 'factuur' ? null : d.left <= 0 ? ['ok', d.credited >= d.total ? t('Teruggenomen') : t('Betaald')] : d.late ? ['crit', t('Te laat')] : ['info', t('Open')]);

function CreditForm({ doc, onClose }) {
  const [qty, setQty] = useState(doc.can_credit.map((q) => fromUnits(q, 3)));
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const lines = qty.map((q, i) => ({ i, qty: toUnits(q || '0', 3) }));
  const good = note.trim() && lines.every((l) => l.qty != null && l.qty <= doc.can_credit[l.i]) && lines.some((l) => l.qty);
  const go = async () => { setBusy(true); const r = await attempt(() => post(`${W}/issue`, { kind: 'credit', of: doc.no, note, lines: lines.filter((l) => l.qty) })); setBusy(false); if (r) onClose(r); };
  return html`<${Dialog} open title=${t('Creditnota bij {no}', { no: doc.no })} level="info" icon="doc" confirmText=${t('Maak creditnota')} busy=${busy} confirmDisabled=${!good} onConfirm=${go} onCancel=${() => onClose()}>
    <div class="col" style="gap:10px"><p class="small muted" style="margin:0">${t('Zet per regel hoeveel je terugneemt. Nul laat de regel staan.')}</p>
      ${doc.lines.map((l, i) => doc.can_credit[i] > 0 && html`<${Field} key=${i} label=${t('{text} (nog {n})', { text: l.text, n: fromUnits(doc.can_credit[i], 3) })}><input class="inp" inputmode="decimal" value=${qty[i]} onInput=${(e) => setQty(qty.map((q, n) => (n === i ? e.currentTarget.value : q)))} /><//>`)}
      <${Field} label=${t('Reden')}><input class="inp" value=${note} maxlength="500" onInput=${(e) => setNote(e.currentTarget.value)} /><//></div><//>`;
}

function Doc({ no, onBack, openDoc }) {
  const [d, setD] = useState(null);
  const [err, setErr] = useState(null);
  const [form, setForm] = useState(null);
  const load = () => get(`${W}/documents/${enc(no)}`).then(setD, setErr);
  useEffect(() => { setD(null); load(); }, [no]);
  if (err) return html`<${ErrorNote} error=${err} onRetry=${load} />`;
  if (!d) return html`<div class="prog ind"><i></i></div>`;
  const st = docStatus(d);
  return html`<div class="col" style="gap:16px">
    <${Back} onClick=${onBack}>${t('Alle documenten')}<//>
    <div class="row wrap"><div class="grow"><h3 style="margin:0">${KIND()[d.kind]} ${d.no}</h3><p class="small muted" style="margin:2px 0 0">${[d.customer.name, day(d.date), d.kind === 'factuur' ? t('te betalen voor {d}', { d: day(d.due) }) : d.kind === 'offerte' ? t('geldig tot {d}', { d: day(d.due) }) : t('bij factuur {no}', { no: d.of })].join(' · ')}</p></div>${st && html`<${Status} level=${st[0]}>${st[1]}<//>`}</div>
    <div class="list" style="margin:0">${d.lines.map((l, i) => html`<div class="li" key=${i} style="padding-left:0;padding-right:0"><span class="grow col" style="gap:1px;min-width:0"><span class="t" style="overflow-wrap:anywhere">${l.text}</span><span class="s">${lineText(l)}</span></span><span class="num nowrap">${euro(lineNet(l))}</span></div>`)}</div>
    <${Totals} totals=${d.totals} />
    ${d.kind === 'factuur' && (d.payments.length > 0 || d.credits.length > 0) && html`<div class="col small" style="gap:4px">
      ${d.payments.map((p) => html`<div class="row" key=${p.id}><span class="grow">${t('Betaald op {d}', { d: day(p.date) })} <span class="muted">${(PAID().find(([k]) => k === p.how) || [])[1]}</span></span><span class="num">${euro(p.cents)}</span>
        <${AsyncBtn} sm kind="ghost" icon="x" label=${t('Betaling van {d} verwijderen', { d: day(p.date) })} onClick=${async () => { const r = await attempt(() => del(`${W}/documents/${enc(no)}/pay/${p.id}`)); if (r) setD(r); }} /></div>`)}
      ${d.credits.map((c) => html`<div key=${c}><button type="button" class="btn sm ghost" onClick=${() => openDoc(c)}>${t('Creditnota {no}', { no: c })}</button></div>`)}
      ${d.left > 0 && html`<div class="row"><b class="grow">${t('Nog te betalen')}</b><b class="num">${euro(d.left)}</b></div>`}</div>`}
    <div class="row wrap">
      <${AsyncBtn} kind="primary" icon="download" onClick=${() => grab(`work/documents/${enc(no)}/pdf`, `${d.no}.pdf`)}>Pdf<//>
      ${d.kind !== 'offerte' && html`<${AsyncBtn} icon="download" title=${t('Europese e-factuur (UBL, Peppol BIS 3)')} onClick=${() => grab(`work/documents/${enc(no)}/xml`, `${d.no}.xml`)}>${t('E-factuur')}<//>`}
      ${d.kind === 'factuur' && d.left > 0 && html`<${Btn} icon="check" onClick=${() => setForm('pay')}>${t('Betaling noteren')}<//>`}
      ${d.kind === 'factuur' && d.can_credit.some((q) => q > 0) && html`<${Btn} kind="ghost" onClick=${() => setForm('credit')}>${t('Creditnota')}<//>`}
    </div>
    ${d.kind !== 'offerte' && html`<p class="tiny faint" style="margin:0">${t('AutoCAN maakt het bestand voor de e-factuur, maar verstuurt niets. Versturen gaat via een Peppol-toegangspunt, vaak je boekhouder.')}</p>`}
    ${form === 'pay' && html`<${Form} title=${t('Betaling noteren')} start=${{ cents: fromUnits(d.left, 2), how: 'overschrijving', date: '' }} onClose=${(r) => { setForm(null); if (r) setD(r); }}
      fields=${[{ k: 'cents', label: t('Bedrag (€)'), mode: 'decimal' }, { k: 'how', label: t('Hoe?'), options: PAID() }, { k: 'date', label: t('Wanneer? (leeg = vandaag)'), type: 'date' }]}
      save=${(f) => post(`${W}/documents/${enc(no)}/pay`, { cents: toUnits(f.cents, 2), how: f.how, date: f.date || null })} />`}
    ${form === 'credit' && html`<${CreditForm} doc=${d} onClose=${(r) => { setForm(null); if (r) openDoc(r.no); }} />`}
  </div>`;
}

const JobRow = ({ j, open }) => { const [lvl, word] = JOB()[j.status]; return html`<${Row} title=${j.title} sub=${[j.no, j.customer, j.car, j.planned ? day(j.planned) : null].filter(Boolean).join(' · ')}
  right=${html`<span class="nowrap"><${Status} level=${j.invoiced ? 'ok' : lvl}>${j.invoiced ? t('Gefactureerd') : word}<//></span>`} onClick=${() => open(j.id)} />`; };

function Jobs({ w, open, add }) {
  const [all, setAll] = useState(false);
  const busy = w.jobs.filter((j) => j.status === 'open' || j.status === 'bezig' || (j.status === 'klaar' && !j.invoiced));
  const shown = all ? w.jobs : busy;
  return html`<div class="col" style="gap:12px">
    ${w.connected && html`<div class="row wrap"><span class="grow small">${t('De verbonden auto is de {car} van {who}.', { car: w.connected.car.name, who: w.connected.customer })}</span><${Btn} sm icon="plus" onClick=${add}>${t('Werkkaart voor deze auto')}<//></div>`}
    ${!shown.length ? html`<${Empty} icon="wrench" title=${t('Geen open werk')} action=${html`<${Btn} kind="primary" icon="plus" onClick=${add}>${t('Nieuwe werkkaart')}<//>`}>${t('Een werkkaart houdt bij wat er moet gebeuren, wat het kost en welke scans erbij horen. Met één klik wordt het een factuur.')}<//>`
      : html`<div class="list" style="margin:0">${shown.slice(0, 200).map((j) => html`<${JobRow} key=${j.id} j=${j} open=${open} />`)}</div>`}
    <div class="row wrap">${shown.length > 0 && html`<${Btn} sm kind="primary" icon="plus" onClick=${add}>${t('Nieuwe werkkaart')}<//>`}
      ${w.jobs.length > busy.length && html`<${Btn} sm kind="ghost" onClick=${() => setAll(!all)}>${all ? t('Alleen lopend werk') : t('Alle werkkaarten ({n})', { n: w.jobs.length })}<//>`}
      ${w.jobs.some((j) => j.planned) && html`<${AsyncBtn} sm kind="ghost" icon="download" onClick=${() => grab('work/calendar.ics', 'autocan-werk.ics')}>${t('Agendabestand')}<//>`}</div></div>`;
}

function Customers({ w, open, reload }) {
  const [q, setQ] = useState('');
  const [list, setList] = useState(null);
  const [add, setAdd] = useState(false);
  const load = () => get(`${W}/customers?q=${enc(q)}`).then((r) => setList(r.customers)).catch(() => setList([]));
  useEffect(() => { const id = setTimeout(load, 150); return () => clearTimeout(id); }, [q]);
  return html`<div class="col" style="gap:12px"><div class="row wrap"><${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Naam, telefoon of nummerplaat')} /><${Btn} sm kind="primary" icon="plus" onClick=${() => setAdd(true)}>${t('Nieuwe klant')}<//></div>
    ${w.at_tuning > 0 && html`<div class="row wrap"><span class="grow small">${tn('Bij Tunen staat al {n} klant.', 'Bij Tunen staan al {n} klanten.', w.at_tuning)}</span><${AsyncBtn} sm onClick=${async () => { if (await attempt(() => post(`${W}/customers/take-over`, {}), t('Overgenomen.'))) { load(); reload(); } }}>${t('Overnemen')}<//></div>`}
    ${list && (list.length ? html`<div class="list" style="margin:0">${list.slice(0, 100).map((c) => html`<${Row} key=${c.id} title=${c.name} sub=${[c.city, c.phone, ...c.cars.map((x) => x.plate || x.name)].filter(Boolean).join(' · ')} onClick=${() => open(c.id)} />`)}</div>`
      : html`<p class="small muted" style="margin:0">${q ? t('Niemand gevonden.') : t('Nog geen klanten.')}</p>`)}
    ${list && list.length > 100 && html`<p class="small muted" style="margin:0">${t('Er zijn er meer. Zoek op naam of nummerplaat.')}</p>`}
    ${add && html`<${CustomerForm} customer=${{}} onClose=${(c) => { setAdd(false); if (c) open(c.id); }} />`}</div>`;
}

function Docs({ w, open }) {
  const now = new Date().getFullYear();
  const [kind, setKind] = useState('factuur');
  const [year, setYear] = useState(String(now));
  const [r, setR] = useState(null);
  const [err, setErr] = useState(null);
  const load = () => get(`${W}/documents?kind=${kind}&year=${year}`).then((x) => { setR(x); setErr(null); }, setErr);
  useEffect(() => { load(); }, [kind, year]);
  return html`<div class="col" style="gap:12px">
    <div class="row wrap"><${Seg} label=${t('Soort document')} value=${kind} onChange=${setKind} options=${[{ value: 'factuur', label: t('Facturen') }, { value: 'credit', label: t('Creditnota\'s') }, { value: 'offerte', label: t('Offertes') }]} />
      <select class="inp" style="width:auto" aria-label=${t('Jaar')} value=${year} onChange=${(e) => setYear(e.currentTarget.value)}>${[0, 1, 2, 3, 4, 5, 6, 7].map((n) => html`<option key=${n} value=${now - n}>${now - n}</option>`)}</select></div>
    ${w.open > 0 && kind === 'factuur' && html`<p class="small" style="margin:0">${t('Nog te ontvangen: {sum}', { sum: euro(w.open) })}${w.late > 0 ? html` · <span class="c-crit">${tn('{n} factuur is te laat', '{n} facturen zijn te laat', w.late)}</span>` : ''}</p>`}
    ${err && html`<${ErrorNote} error=${err} onRetry=${load} />`}
    ${r && (r.documents.length ? html`<div class="list" style="margin:0">${r.documents.slice(0, 300).map((d) => { const st = docStatus(d); return html`<${Row} key=${d.no} title=${`${d.no} · ${d.customer}`} sub=${[day(d.date), d.title].join(' · ')}
      right=${html`<span class="col" style="gap:1px;align-items:flex-end"><span class="num nowrap">${euro(d.total)}</span>${st && html`<${Status} level=${st[0]}>${st[1]}<//>`}</span>`} onClick=${() => open(d.no)} />`; })}</div>`
      : html`<p class="small muted" style="margin:0">${t('Nog niets in dit jaar.')}</p>`)}
    <div><${AsyncBtn} sm kind="ghost" icon="download" onClick=${() => grab(`work/ledger.csv?year=${year}`, `facturen-${year}.csv`)}>${t('Lijst voor de boekhouding (csv)')}<//></div>
    <p class="tiny faint" style="margin:0">${t('AutoCAN is geen erkend boekhoudprogramma. Kijk na met je boekhouder wat er in jouw land op een factuur moet staan.')}</p></div>`;
}

function Company({ w, reload, off }) {
  const c = w.company;
  const [f, setF] = useState({ ...pick(c, [...ADDRESS, 'iban', 'peppol', 'reg', 'terms', 'no_vat_text']), rate: fromUnits(c.rate, 2), vat_rate: fromUnits(c.vat_rate, 2), due_days: String(c.due_days), first_invoice: '' });
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  const inp = (k, label, help, extra = {}) => html`<${Field} label=${label} help=${help}><input class="inp" value=${f[k]} onInput=${set(k)} ...${extra} /><//>`;
  const save = async () => { const b = { ...f, rate: f.rate.trim() ? toUnits(f.rate, 2) : null, vat_rate: toUnits(f.vat_rate, 2), due_days: toUnits(f.due_days, 0), first_invoice: f.first_invoice.trim() ? toUnits(f.first_invoice, 0) : null }; if (await attempt(() => put(`${W}/company`, b), t('Opgeslagen.'))) reload(); };
  return html`<div class="col" style="gap:14px">
    <div class="form-grid">${inp('name', t('Naam van je zaak'))}${addressFields().map((x) => html`<div key=${x.k}>${inp(x.k, x.label, null, { type: x.type || 'text' })}</div>`)}${inp('iban', t('Rekeningnummer (IBAN)'))}
      ${inp('rate', t('Uurtarief zonder btw (€)'), null, { inputmode: 'decimal' })}${inp('vat_rate', t('Gewoon btw-tarief (%)'), null, { inputmode: 'decimal' })}${inp('due_days', t('Betalen binnen (dagen)'), null, { inputmode: 'numeric' })}</div>
    <${Field} label=${t('Jouw voorwaarden, onderaan elke factuur')} help=${t('Dit is jouw eigen tekst. AutoCAN zet er niets bij en kijkt niet na of ze klopt.')}><textarea class="inp" rows="4" value=${f.terms} onInput=${set('terms')}></textarea><//>
    <${Disclosure} summary=${t('Nummering, e-factuur en geen btw')}><div class="form-grid">
      ${inp('first_invoice', t('Eerste factuurnummer van dit jaar'), t('Alleen nodig als je dit jaar al facturen maakte met iets anders. Daarna telt AutoCAN door zonder gaten.'), { inputmode: 'numeric' })}
      ${inp('peppol', t('Peppol-adres (mag leeg)'), t('Bij een Belgisch btw-nummer gebruikt AutoCAN je ondernemingsnummer.'))}${inp('reg', t('Inschrijvingsnummer buiten België (mag leeg)'))}
      ${inp('no_vat_text', t('Tekst als een regel vrij is van btw'))}</div><//>
    <div class="row wrap"><${AsyncBtn} kind="primary" onClick=${save}>${t('Bewaar')}<//><span class="spacer"></span><${AsyncBtn} sm kind="ghost" onClick=${off}>${t('Ik werk niet meer voor klanten')}<//></div>
    <p class="tiny faint" style="margin:0">${t('Uitzetten wist niets: klanten en facturen zijn er weer als je het opnieuw aanzet.')}</p></div>`;
}

/** The small switch at the bottom of Garage; the rest of this file only loads into view after it. */
export function WorkSwitch({ onChange }) {
  return html`<${Card}><${Toggle} checked=${false} title=${t('Ik werk voor klanten')} sub=${t('Toont klanten, werkkaarten, offertes en facturen. Alles blijft op deze computer.')} onChange=${() => attempt(() => put(W, { enabled: true })).then((r) => r && onChange(r))} /><//>`;
}

export function WorkPart({ w, reload }) {
  const [tab, setTab] = useState(w.ready ? 'werk' : 'zaak');
  const [open, setOpen] = useState(null);               // {kind: job|customer|doc, id}
  const [adding, setAdding] = useState(false);
  const go = (kind) => (id) => setOpen({ kind, id });
  const back = () => { setOpen(null); reload(); };
  const openDoc = (no) => { setTab('facturen'); setOpen({ kind: 'doc', id: no }); };
  const openJob = (id) => { setTab('werk'); setOpen({ kind: 'job', id }); };
  const off = async () => { await attempt(() => put(W, { enabled: false })); reload(); };
  return html`<${Card} title=${t('Werk voor klanten')} icon="wrench" id="garage-werk">
    <div class="col" style="gap:16px">
      ${w.problems.length > 0 && html`<${Note} level="crit" title=${t('Er klopt iets niet met je facturen')}><ul style="margin:0;padding-left:18px">${w.problems.map((p) => html`<li key=${p}>${p}</li>`)}</ul>${t('Zet een reservekopie terug en overleg met je boekhouder.')}<//>`}
      <${Seg} label=${t('Onderdeel')} value=${tab} onChange=${(v) => { setTab(v); setOpen(null); reload(); }} options=${[{ value: 'werk', label: t('Werk') }, { value: 'klanten', label: t('Klanten') }, { value: 'facturen', label: t('Facturen') }, { value: 'zaak', label: t('Mijn zaak') }]} />
      ${open && open.kind === 'job' ? html`<${Job} key=${open.id} id=${open.id} company=${w.company} onBack=${back} openDoc=${openDoc} openCustomer=${(x) => { setTab('klanten'); setOpen({ kind: 'customer', id: x }); }} />`
        : open && open.kind === 'customer' ? html`<${Customer} key=${open.id} id=${open.id} onBack=${back} openJob=${openJob} openDoc=${openDoc} />`
          : open && open.kind === 'doc' ? html`<${Doc} no=${open.id} onBack=${back} openDoc=${openDoc} />`
            : tab === 'werk' ? html`<${Jobs} w=${w} open=${openJob} add=${() => setAdding(true)} />`
              : tab === 'klanten' ? html`<${Customers} w=${w} open=${go('customer')} reload=${reload} />`
                : tab === 'facturen' ? html`<${Docs} w=${w} open=${openDoc} />` : html`<${Company} w=${w} reload=${reload} off=${off} />`}
    </div>
    ${adding && html`<${NewJob} connected=${w.connected} onClose=${(j) => { setAdding(false); if (j) { openJob(j.id); reload(); } }} />`}
  <//>`;
}
