// Help mee: stuur wat je leert naar de maker van AutoCAN, zodat het voor elke auto beter wordt. Backend: autocan/service/contribute.py.
// Uit tot je ja zegt. Alles wat vertrekt staat eerst hier, letterlijk, en kan weg. "Wis alles" haalt ook weg wat al verstuurd is.
import { html, useState } from '../../lib.js';
import { hashParam } from '../../nav.js';
import { t, tn } from '../../i18n.js';
import { api, useGet, Sec, Err, useAction, when } from './common.js';

const P = '/api/v7/community/contribute';
const KIND = () => ({ result: t('Uitslag van een functie'), recipe: t('Recept'), car: t('Modules van je auto'), part: t('Bouwsteen'), lock: t('Zit nog op slot'), idea: t('Idee of probleem'), error: t('Fout in AutoCAN') });
const WHAT = () => ({ setting: t('Geleerde instelling'), script: t('Script'), carpack: t('Autopakket'), dbc: t('CAN-databank (DBC)'), checksum: t('Controlesom'), method: t('Flashmethode (code)') });
const NEVER = () => t('Nooit: chassisnummer, serienummers, nummerplaat, naam, plaats, sleutels, pincodes of volledige kopieën van een module.');

/** The one-time question on Thuis. Two equal answers; either one makes it go away for good. */
export function HelpAsk() {
  const st = useGet(P);
  const act = useAction();
  const [done, setDone] = useState(false);
  const s = st.data;
  if (done || !s || !s.available || s.asked || s.closed) return null;
  const say = (v) => act.run(async () => { await api.put(P, { enabled: v }); setDone(true); });
  return html`<section class="card v7-ask" data-help-ask aria-label=${t('Help mee AutoCAN beter maken')}>
    <h2>${t('Help mee AutoCAN beter maken')}</h2>
    <p>${t('Mag AutoCAN aan de maker doorgeven wat er op jouw auto werkt en wat niet? Zo werkt het straks voor meer auto\'s. Andere gebruikers zien enkel een samenvatting per auto, nooit van wie ze komt.')}</p>
    <p class="small muted">${NEVER()} ${t('Je ziet alles voor het vertrekt en kan altijd stoppen en wissen.')}</p>
    <${Err} e=${act.err} />
    <div class="row v7-row"><button class="b-btn" disabled=${act.busy} onClick=${() => say(true)}>${t('Ja, ik help mee')}</button>
      <button class="b-btn" disabled=${act.busy} onClick=${() => say(false)}>${t('Nee')}</button>
      <a href="#bijdragen">${t('Lees eerst wat er verstuurd wordt')}</a></div>
  </section>`;
}

const LOCK = { module: '', address: '', service: '', id: '', level: '', nrc: '', want: '' };
const EMPTY = { kind: 'lock', lock: LOCK, idea: '', part: { what: 'setting', name: '', about: '', text: '', own_work: false }, recipes: {} };

export function HelpMee({ recipes, onSent }) {
  const st = useGet(P);
  const act = useAction();
  const [f, setF] = useState(() => ({ ...EMPTY, lock: { ...LOCK, want: (hashParam('wil') || '').slice(0, 1000) } }));   // #bijdragen?wil=...: from "AutoCAN kan dit nog niet"
  const [parts, setParts] = useState(null);
  const [pre, setPre] = useState(null);
  const [note, setNote] = useState(null);
  const [sure, setSure] = useState(false);
  const s = st.data;
  const change = (patch) => { setF({ ...f, ...patch }); setPre(null); setNote(null); };
  const lock = (k) => (e) => change({ lock: { ...f.lock, [k]: e.currentTarget.value.trim() === '' ? '' : e.currentTarget.value } });
  const part = (k) => (e) => change({ part: { ...f.part, [k]: e.currentTarget.value } });
  if (!s) return html`<${Err} e=${st.err} />`;
  if (!s.available || s.closed) {
    return html`<${Sec} title=${t('Rechtstreeks insturen')} />
      <p class="d">${s.closed ? t('De ontvanger is gestopt. AutoCAN stuurt niets meer.') : t('Rechtstreeks insturen kan in deze versie nog niet. Delen via GitHub kan wel, hieronder.')}</p>`;
  }

  const data = async () => {
    if (f.kind === 'lock') return f.lock;
    if (f.kind === 'idea') return { text: f.idea };
    if (f.kind === 'part') return f.part;
    const ids = recipes.filter((r) => f.recipes[r.id]).map((r) => r.id);
    return { pack: (await api.post('/api/v7/community/recipes/submit', { ids })).pack };
  };
  const look = () => act.run(async () => { setNote(null); const d = await data(); setPre({ ...(await api.post(`${P}/preview`, { kind: f.kind, data: d })), sent: d }); });
  const send = () => act.run(async () => {
    await api.post(`${P}/add`, { kind: f.kind, data: pre.sent, confirm: true });
    const r = await api.post(`${P}/send`, {});
    setNote(r.last_error ? t('Klaargezet, maar nog niet verstuurd: {reden}', { reden: r.last_error }) : t('Verstuurd. Bedankt!'));
    setF(EMPTY); setPre(null); st.reload(); if (onSent) onSent();
  });
  const toggle = (v) => act.run(async () => { await api.put(P, { enabled: v }); st.reload(); });
  const drop = (id) => act.run(async () => { await api.del(`${P}/${id}`); st.reload(); });
  const now = () => act.run(async () => { const r = await api.post(`${P}/send`, {}); setNote(r.last_error || t('Verstuurd. Bedankt!')); st.reload(); });
  const erase = () => act.run(async () => { const r = await api.post(`${P}/erase`, { confirm: true }); setSure(false); st.reload(); setNote(tn('Gewist: {n} inzending. Automatisch insturen staat uit.', 'Gewist: {n} inzendingen. Automatisch insturen staat uit.', r.deleted)); });
  const loadParts = () => act.run(async () => setParts((await api.get(`${P}/parts`)).parts));
  const fromFile = async (e) => { const file = e.currentTarget.files[0]; if (file) change({ part: { ...f.part, name: file.name.slice(0, 80), text: await file.text() } }); };
  const count = pre ? Object.values(pre.redactions || {}).reduce((a, b) => a + b, 0) : 0;
  const kinds = KIND();
  const what = WHAT();

  return html`<div data-helpmee>
    <${Err} e=${act.err || st.err} />
    ${note ? html`<div class="b-note info" role="status"><p>${note}</p></div>` : null}

    <${Sec} title=${t('Automatisch meehelpen')} />
    <label class="b-field v6-check"><input type="checkbox" data-help-toggle checked=${s.enabled} disabled=${act.busy} onChange=${(e) => toggle(e.currentTarget.checked)} /><span>${t('Geef door wat er op mijn auto werkt en wat niet')}</span></label>
    <ul class="v7-list"><li>${t('Wel: merk, model en bouwjaar, welke functie lukte of geweigerd werd, onderdeelnummers van modules, en fouten in AutoCAN zelf.')}</li>
      <li>${NEVER()}</li><li>${t('Alles blijft eerst een half uur hieronder staan. Haal weg wat je niet wil versturen.')}</li></ul>

    <${Sec} title=${t('Zelf iets insturen')} />
    <div class="b-ff v6t-form"><label class="b-field">${t('Wat wil je insturen?')} <select data-help-kind value=${f.kind} onChange=${(e) => change({ kind: e.currentTarget.value })}>
      <option value="lock">${t('Iets lukt niet of zit op slot')}</option><option value="part">${t('Een bouwsteen die ik maakte')}</option>
      <option value="recipe" disabled=${recipes.length === 0}>${t('Een eigen recept')}</option><option value="idea">${t('Een idee of probleem')}</option></select></label></div>

    ${f.kind === 'lock' ? html`
      <label class="b-field">${t('Wat wil je kunnen?')} <textarea rows="2" maxlength="1000" value=${f.lock.want} onInput=${lock('want')}></textarea></label>
      <div class="b-ff v6t-form"><label class="b-field">${t('Module')} <input value=${f.lock.module} maxlength="60" onInput=${lock('module')} /></label></div>
      <details class="b-det"><summary>${t('Meer details, als je ze kent')}</summary><div class="b-ff v6t-form">
        <label class="b-field">${t('Adres')} <input class="mono" value=${f.lock.address} maxlength="12" placeholder="0x18DA40F1" onInput=${lock('address')} /></label>
        <label class="b-field">${t('Dienst')} <input class="mono" value=${f.lock.service} maxlength="4" placeholder="0x27" onInput=${lock('service')} /></label>
        <label class="b-field">${t('Nummer (DID of routine)')} <input class="mono" value=${f.lock.id} maxlength="6" placeholder="0x2F10" onInput=${lock('id')} /></label>
        <label class="b-field">${t('Toegangsniveau')} <input class="mono" value=${f.lock.level} maxlength="4" placeholder="0x01" onInput=${lock('level')} /></label>
        <label class="b-field">${t('Weigercode (NRC)')} <input class="mono" value=${f.lock.nrc} maxlength="2" placeholder="33" onInput=${lock('nrc')} /></label></div></details>
      <p class="d">${t('Stuur nooit een sleutel, pincode of wachtwoord mee. Het gaat er enkel om te weten wat er dicht zit en waar.')}</p>` : null}

    ${f.kind === 'idea' ? html`<label class="b-field">${t('Vertel het in je eigen woorden')} <textarea rows="4" maxlength="2000" value=${f.idea} onInput=${(e) => change({ idea: e.currentTarget.value })}></textarea></label>` : null}

    ${f.kind === 'recipe' ? recipes.map((r) => html`<label key=${r.id} class="b-field v6-check"><input type="checkbox" checked=${!!f.recipes[r.id]} onChange=${(e) => change({ recipes: { ...f.recipes, [r.id]: e.currentTarget.checked } })} /><span>${r.name_nl}</span></label>`) : null}

    ${f.kind === 'part' ? html`
      <div class="row v7-row"><button class="b-btn" disabled=${act.busy} onClick=${loadParts}>${t('Kies iets uit AutoCAN')}</button>
        <label class="b-field">${t('of kies een bestand')} <input type="file" accept=".json,.dbc,.script,.txt,.py" onChange=${fromFile} /></label></div>
      ${parts ? (parts.length === 0 ? html`<p class="d">${t('Je maakte nog niets in AutoCAN dat je kan delen.')}</p>` : html`<div class="v7-tablewrap"><table class="b-t"><tbody>${parts.map((p, i) => html`<tr key=${i}><td class="v7-wrap">${p.name} <span class="d">${what[p.what]}</span></td>
        <td><button class="b-btn" aria-label=${t('Kies {naam}', { naam: p.name })} onClick=${() => change({ part: { ...f.part, ...p } })}>${t('Kies')}</button></td></tr>`)}</tbody></table></div>`) : null}
      <div class="b-ff v6t-form"><label class="b-field">${t('Soort')} <select value=${f.part.what} onChange=${part('what')}>${Object.entries(what).map(([k, v]) => html`<option key=${k} value=${k}>${v}</option>`)}</select></label>
        <label class="b-field">${t('Naam')} <input value=${f.part.name} maxlength="80" onInput=${part('name')} /></label></div>
      <label class="b-field">${t('Wat doet het, en op welke auto heb je het geprobeerd?')} <textarea rows="2" maxlength="1000" value=${f.part.about} onInput=${part('about')}></textarea></label>
      <label class="b-field v6-check"><input type="checkbox" checked=${f.part.own_work} onChange=${(e) => change({ part: { ...f.part, own_work: e.currentTarget.checked } })} /><span>${t('Ik maakte dit zelf of mag het delen, en het mag in AutoCAN komen (GPL-3.0). Er zit geen sleutel in.')}</span></label>` : null}

    <div class="row v7-row"><button class="b-btn pri" data-help-look disabled=${act.busy} onClick=${look}>${t('Bekijk wat er verstuurd wordt')}</button></div>
    ${pre ? html`<div data-help-preview><p class="d">${count ? tn('Er is {n} gevoelig stukje verwijderd.', 'Er zijn {n} gevoelige stukjes verwijderd.', count) : t('Er is niets gevonden dat verwijderd moest worden. Lees de tekst toch zelf na.')}</p>
      <textarea readonly rows="12" class="mono" aria-label=${t('Dit is alles wat verstuurd wordt')} value=${JSON.stringify(pre.item, null, 2)}></textarea>
      <div class="row v7-row"><button class="b-btn pri" data-help-send disabled=${act.busy} onClick=${send}>${t('Versturen')}</button></div></div>` : null}

    <${Sec} title=${t('Staat klaar om te vertrekken')} />
    ${s.waiting.length === 0 ? html`<p class="d">${t('Er staat niets klaar.')}</p>` : html`<div data-help-waiting>${s.waiting.map((w) => html`<details key=${w.id} class="b-det"><summary>${kinds[w.kind]}${w.sends_at ? html` <span class="d">${t('vertrekt rond {tijd}', { tijd: when(w.sends_at) })}</span>` : null}</summary>
        <pre class="mono v7-pre">${JSON.stringify({ ...w, auto: undefined, sends_at: undefined }, null, 2)}</pre>
        <button class="b-btn" disabled=${act.busy} onClick=${() => drop(w.id)}>${t('Niet versturen')}</button></details>`)}
      <div class="row v7-row"><button class="b-btn" disabled=${act.busy} onClick=${now}>${t('Nu versturen')}</button></div></div>`}
    ${s.last_error ? html`<p class="d">${s.last_error}</p>` : null}
    <p class="d">${tn('Tot nu toe {n} inzending verstuurd.', 'Tot nu toe {n} inzendingen verstuurd.', s.sent)}${s.refused ? ` ${tn('{n} inzending werd geweigerd.', '{n} inzendingen werden geweigerd.', s.refused)}` : ''}</p>
    ${s.known ? (sure ? html`<div class="b-note warn"><p>${t('Alles wat je ooit vanaf deze computer instuurde wordt gewist bij de ontvanger. Automatisch meehelpen gaat uit.')}</p>
        <div class="row v7-row"><button class="b-btn" onClick=${() => setSure(false)}>${t('Annuleren')}</button><button class="b-btn danger" data-help-erase disabled=${act.busy} onClick=${erase}>${t('Ja, wis alles')}</button></div></div>`
      : html`<button class="b-btn" onClick=${() => setSure(true)}>${t('Wis alles wat ik instuurde')}</button>`) : null}
  </div>`;
}
