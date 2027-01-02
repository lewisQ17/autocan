// Wat anderen leerden, per auto: modules, wat werkte, wat nog op slot zit, en bouwstenen van andere eigenaars.
// Backend: autocan/service/knowledge.py. Alleen informatie: hier verandert niets aan je auto of aan de status van een recept.
import { html, useState } from '../../lib.js';
import { api as call } from '../../api.js';
import { saveBlob } from '../../widgets.js';
import { t, tn } from '../../i18n.js';
import { api, useGet, Err, useAction } from './common.js';

const P = '/api/v7/community/knowledge';
const WHAT = () => ({ setting: t('Geleerde instelling'), script: t('Script'), carpack: t('Autopakket'), dbc: t('CAN-databank (DBC)'), carfacts: t('Kennis over een auto'), checksum: t('Controlesom') });
// The same import as for a file from disk, so the same checks. A checksum definition needs your own images first: only as a file.
const IMPORT = { setting: '/api/functions/learned/import', script: '/api/scripts/upload', carpack: '/api/packs/upload', dbc: '/api/dbc/load', carfacts: '/api/v9/knowledge/models' };
const people = (n) => tn('{n} mens', '{n} mensen', n);

function outcome(f) {
  const bits = [];
  if (f.ok) bits.push(tn('bij {n} mens gelukt', 'bij {n} mensen gelukt', f.ok));
  if (f.refused) bits.push(tn('bij {n} mens geweigerd door de auto', 'bij {n} mensen geweigerd door de auto', f.refused));
  if (f.failed) bits.push(tn('bij {n} mens niet gelukt', 'bij {n} mensen niet gelukt', f.failed));
  if (f.undone) bits.push(tn('door {n} mens teruggezet', 'door {n} mensen teruggezet', f.undone));
  return bits.join(', ');
}

/** One line under a recipe: how it went for others with this car. Nothing when nobody reported it. */
export function WorkedFor({ what }) {
  const k = useGet(P);
  const car = k.data && k.data.mine != null ? k.data.cars[k.data.mine] : null;
  const f = car && car.functions.find((x) => x.what === what);
  const text = f && outcome(f);
  return text ? html`<p class="d" data-worked-for>${t('Zelfde auto, volgens andere eigenaars: {uitslag}. Dat is geen garantie voor jouw auto.', { uitslag: text })}</p>` : null;
}

const title = (what, names) => (names && names[what]) || (/^coding\./.test(what) ? t('Instelling wijzigen op {did}', { did: `0x${what.slice(7).toUpperCase()}` }) : html`<span class="mono">${what}</span>`);

export function Learned({ know, busy }) {
  const act = useAction();
  const [pick, setPick] = useState(null);
  const [note, setNote] = useState(null);
  const d = know.data;
  if (!d) return html`<${Err} e=${know.err} />`;
  const at = pick == null ? d.mine : pick;
  const car = at == null ? null : d.cars[at];
  const what = WHAT();
  const add = (p, save) => act.run(async () => {
    setNote(null);
    const r = await api.post(`${P}/part`, { path: p.path });
    const file = new File([r.text], r.filename, { type: 'text/plain' });
    if (save) { saveBlob(file, r.filename); return; }
    if (p.what === 'carfacts') { await api.post(IMPORT.carfacts, JSON.parse(r.text)); setNote(t('{naam} is toegevoegd. Je vindt het in de garage, bij een auto van dit model.', { naam: p.name })); return; }
    const form = new FormData(); form.append('file', file);
    const done = await call(IMPORT[p.what], { method: 'POST', form, timeout: 60000 });
    setNote((done && done.summary_nl) || t('{naam} is toegevoegd.', { naam: p.name }));
  });
  const table = (head, rows) => html`<div class="v7-tablewrap"><table class="b-t"><thead><tr>${head.map((h) => html`<th key=${h}>${h}</th>`)}</tr></thead>
    <tbody>${rows.map((r, i) => html`<tr key=${i}>${r.map((c, j) => html`<td key=${j} class="v7-wrap">${c}</td>`)}</tr>`)}</tbody></table></div>`;

  return html`<div data-learned>
    <${Err} e=${act.err || know.err} />
    ${note ? html`<div class="b-note ok" role="status"><p>${note}</p></div>` : null}
    ${d.cars.length === 0 ? html`<p class="d">${t('Er is nog geen kennis per auto. Ze groeit met wat eigenaars delen.')}</p>` : html`
      <label class="b-field">${t('Auto')} <select data-learned-car value=${at == null ? '' : String(at)} onChange=${(e) => setPick(e.currentTarget.value === '' ? null : Number(e.currentTarget.value))}>
        ${d.mine == null ? html`<option value="">${t('Kies een auto')}</option>` : null}
        ${d.cars.map((c, i) => html`<option key=${i} value=${String(i)}>${c.make} ${c.model}${i === d.mine ? ` (${t('jouw auto')})` : ''}</option>`)}</select></label>
      ${pick == null && d.mine == null ? html`<p class="d">${t('Over jouw auto is nog niets gedeeld, of AutoCAN weet nog niet welke auto het is.')}</p>` : null}`}
    ${car ? html`
      <p class="d">${t('Van {mensen}.', { mensen: people(car.people) })}${car.years.length ? ` ${t('Bouwjaren: {jaren}.', { jaren: car.years.join(', ') })}` : ''}${car.settings_did ? ` ${t('Het instellingenblok zit hier op {did}.', { did: car.settings_did })}` : ''}</p>
      ${car.functions.length ? html`<h4>${t('Wat werkte')}</h4>${table([t('Functie'), t('Uitslag')], car.functions.map((f) => [title(f.what, d.names), outcome(f)]))}` : null}
      ${car.modules.length ? html`<h4>${t('Modules')}</h4>${table([t('Module'), t('Adres'), t('Gezien door')], car.modules.map((m) => [m.name || '?', html`<span class="mono">${m.address}</span>${at === d.mine && d.found.length && !d.found.includes(m.address) ? html` <span class="d">${t('niet gevonden bij jou')}</span>` : null}`, people(m.people)]))}` : null}
      ${car.locks.length ? html`<h4>${t('Zit nog op slot')}</h4>${table([t('Module'), t('Waar'), t('Gemeld door')], car.locks.map((l) => [l.module || '?', html`<span class="mono">${[l.address, l.service, l.id, l.level, l.nrc && `NRC ${l.nrc}`].filter(Boolean).join(' ')}</span>`, people(l.people)]))}` : null}` : null}
    ${d.parts.length ? html`<h4>${t('Bouwstenen van andere eigenaars')}</h4>
      <p class="d">${t('Nagelezen voor het in de lijst kwam, niet getest op jouw auto. Toevoegen verandert niets aan je auto.')}</p>
      ${d.parts.map((p) => html`<div key=${p.path} class="b-det" data-part><p><b>${p.name || what[p.what]}</b> <span class="d">${what[p.what]}${p.make ? ` · ${p.make} ${p.model}` : ''}</span></p>
        ${p.about ? html`<p class="d v7-wrap">${p.about}</p>` : null}
        <div class="row v7-row">${IMPORT[p.what] ? html`<button class="b-btn" disabled=${busy || act.busy} onClick=${() => add(p, false)}>${t('Toevoegen aan AutoCAN')}</button>` : null}
          <button class="b-btn" disabled=${busy || act.busy} onClick=${() => add(p, true)}>${t('Bewaar als bestand')}</button></div></div>`)}` : null}
  </div>`;
}
