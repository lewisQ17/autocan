// Help mee: deel wat je leert in de openbare GitHub-repository, zodat het voor elke auto beter wordt. Backend: autocan/service/contribute.py.
// AutoCAN verstuurt zelf niets: het houdt een lijst bij op deze computer en maakt er de tekst van een GitHub-bericht van. Jij plaatst het.
import { html, useState, useEffect } from '../../lib.js';
import { hashParam } from '../../nav.js';
import { t, tn } from '../../i18n.js';
import { api, useGet, Sec, Err, useAction, copyText } from './common.js';

const P = '/api/v7/community/contribute';
const KIND = () => ({ result: t('Uitslag van een functie'), recipe: t('Recept'), car: t('Modules van je auto'), part: t('Bouwsteen'), lock: t('Zit nog op slot'), idea: t('Idee of probleem'), error: t('Fout in AutoCAN') });
const WHAT = () => ({ setting: t('Geleerde instelling'), script: t('Script'), carpack: t('Autopakket'), dbc: t('CAN-databank (DBC)'), carfacts: t('Kennis over een auto'), checksum: t('Controlesom'), method: t('Flashmethode (code)') });
const NEVER = () => t('Nooit: chassisnummer, serienummers, nummerplaat, naam, plaats, sleutels, pincodes of volledige kopieën van een module.');

/** The one-time question on Thuis. Two equal answers; either one makes it go away for good. */
export function HelpAsk() {
  const st = useGet(P);
  const act = useAction();
  const [done, setDone] = useState(false);
  const s = st.data;
  if (done || !s || s.asked) return null;
  const say = (v) => act.run(async () => { await api.put(P, { enabled: v }); setDone(true); });
  return html`<section class="card v7-ask" data-help-ask aria-label=${t('Help mee AutoCAN beter maken')}>
    <h2>${t('Help mee AutoCAN beter maken')}</h2>
    <p>${t('Mag AutoCAN op deze computer bijhouden wat er op jouw auto werkt en wat niet? Jij kiest daarna of je het op GitHub deelt, zodat het voor meer auto\'s werkt.')}</p>
    <p class="small muted">${NEVER()} ${t('AutoCAN verstuurt zelf niets.')}</p>
    <${Err} e=${act.err} />
    <div class="row v7-row"><button class="b-btn" disabled=${act.busy} onClick=${() => say(true)}>${t('Ja, ik help mee')}</button>
      <button class="b-btn" disabled=${act.busy} onClick=${() => say(false)}>${t('Nee')}</button>
      <a href="#bijdragen">${t('Lees eerst wat er gedeeld wordt')}</a></div>
  </section>`;
}

const LOCK = { module: '', address: '', service: '', id: '', level: '', nrc: '', want: '' };
const EMPTY = { kind: 'lock', lock: LOCK, idea: '', part: { what: 'setting', name: '', about: '', text: '', own_work: false }, recipes: {} };

export function HelpMee({ recipes }) {
  const st = useGet(P);
  const act = useAction();
  const [f, setF] = useState(() => ({ ...EMPTY, lock: { ...LOCK, want: (hashParam('wil') || '').slice(0, 1000) }, ...(['idea', 'part'].includes(hashParam('soort')) ? { kind: hashParam('soort') } : {}) }));   // #bijdragen?wil=...: from "AutoCAN kan dit nog niet"
  const [parts, setParts] = useState(null);
  const [pre, setPre] = useState(null);
  const [note, setNote] = useState(null);
  const [post, setPost] = useState(null);
  const s = st.data;
  const wanted = hashParam('naam');              // #bijdragen?soort=part&naam=...: from "Deel dit"
  useEffect(() => {
    if (hashParam('soort') !== 'part') return;
    api.get(`${P}/parts`).then((r) => { setParts(r.parts); const p = wanted && r.parts.find((x) => x.name === wanted); if (p) setF((o) => ({ ...o, part: { ...o.part, ...p } })); }, () => {});
  }, []);
  const change = (patch) => { setF({ ...f, ...patch }); setPre(null); setNote(null); };
  const lock = (k) => (e) => change({ lock: { ...f.lock, [k]: e.currentTarget.value.trim() === '' ? '' : e.currentTarget.value } });
  const part = (k) => (e) => change({ part: { ...f.part, [k]: e.currentTarget.value } });
  if (!s) return html`<${Err} e=${st.err} />`;
  const data = async () => {
    if (f.kind === 'lock') return f.lock;
    if (f.kind === 'idea') return { text: f.idea };
    if (f.kind === 'part') return f.part;
    const ids = recipes.filter((r) => f.recipes[r.id]).map((r) => r.id);
    return { pack: (await api.post('/api/v7/community/recipes/submit', { ids })).pack };
  };
  const look = () => act.run(async () => { setNote(null); const d = await data(); setPre({ ...(await api.post(`${P}/preview`, { kind: f.kind, data: d })), sent: d }); });
  const add = () => act.run(async () => {
    await api.post(`${P}/add`, { kind: f.kind, data: pre.sent, confirm: true });
    setNote(t('Het staat in je lijst hieronder.'));
    setF(EMPTY); setPre(null); setPost(null); st.reload();
  });
  const toggle = (v) => act.run(async () => { await api.put(P, { enabled: v }); setPost(null); st.reload(); });
  const drop = (id) => act.run(async () => { await api.del(`${P}/${id}`); setPost(null); st.reload(); });
  const make = () => act.run(async () => { setNote(null); const r = await api.post(`${P}/post`, {}); setPost({ ...r, copied: r.complete ? null : await copyText(r.text) }); });
  const posted = () => act.run(async () => { await api.post(`${P}/posted`, { ids: post.ids }); setPost(null); setNote(t('Bedankt! Na goedkeuring krijgt iedereen het.')); st.reload(); });
  const loadParts = () => act.run(async () => setParts((await api.get(`${P}/parts`)).parts));
  const fromFile = async (e) => { const file = e.currentTarget.files[0]; if (file) change({ part: { ...f.part, name: file.name.slice(0, 80), text: await file.text() } }); };
  const count = pre ? Object.values(pre.redactions || {}).reduce((a, b) => a + b, 0) : 0;
  const kinds = KIND();
  const need = f.kind === 'lock' ? [f.lock.want, t('Wat wil je kunnen?')] : f.kind === 'idea' ? [f.idea, t('Vertel het in je eigen woorden')] : null;
  const missing = need && !need[0].trim() ? need[1] : null;
  const what = WHAT();

  return html`<div data-helpmee>
    <${Err} e=${act.err || st.err} />
    ${note ? html`<div class="b-note info" role="status"><p>${note}</p></div>` : null}

    <${Sec} title=${t('Zelf laten bijhouden')} />
    <label class="b-field v6-check"><input type="checkbox" data-help-toggle checked=${s.enabled} disabled=${act.busy} onChange=${(e) => toggle(e.currentTarget.checked)} /><span>${t('Hou bij wat er op mijn auto werkt en wat niet')}</span></label>
    <ul class="v7-list"><li>${t('Wel: merk, model en bouwjaar, welke functie lukte of geweigerd werd, onderdeelnummers van modules, en fouten in AutoCAN zelf.')}</li>
      <li>${NEVER()}</li><li>${t('Alles blijft op deze computer tot je het zelf op GitHub plaatst.')}</li></ul>

    <${Sec} title=${t('Zelf iets toevoegen')} />
    <div class="b-ff v6t-form"><label class="b-field">${t('Wat wil je delen?')} <select data-help-kind value=${f.kind} onChange=${(e) => change({ kind: e.currentTarget.value })}>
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
      <p class="d">${t('Zet er nooit een sleutel, pincode of wachtwoord bij. Het gaat er enkel om te weten wat er dicht zit en waar.')}</p>` : null}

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

    <div class="row v7-row"><button class="b-btn pri" data-help-look disabled=${act.busy || !!missing} onClick=${look}>${t('Bekijk wat er gedeeld wordt')}</button>${missing ? html`<span class="d">${t('Vul eerst in: {vak}', { vak: missing })}</span>` : null}</div>
    ${pre ? html`<div data-help-preview><p class="d">${count ? tn('Er is {n} gevoelig stukje verwijderd.', 'Er zijn {n} gevoelige stukjes verwijderd.', count) : t('Er is niets gevonden dat verwijderd moest worden. Lees de tekst toch zelf na.')}</p>
      <textarea readonly rows="12" class="mono" aria-label=${t('Dit is alles wat gedeeld wordt')} value=${JSON.stringify(pre.item, null, 2)}></textarea>
      <div class="row v7-row"><button class="b-btn pri" data-help-add disabled=${act.busy} onClick=${add}>${t('Zet in mijn lijst')}</button></div></div>` : null}

    <${Sec} title=${t('Mijn lijst')} />
    ${s.waiting.length === 0 ? html`<p class="d">${t('Er staat nog niets in.')}</p>` : html`<div data-help-waiting>${s.waiting.map((w) => html`<details key=${w.id} class="b-det"><summary>${kinds[w.kind]}</summary>
        <pre class="mono v7-pre">${JSON.stringify({ ...w, auto: undefined, id: undefined }, null, 2)}</pre>
        <button class="b-btn" disabled=${act.busy} onClick=${() => drop(w.id)}>${t('Haal weg')}</button></details>`)}
      <div class="row v7-row"><button class="b-btn pri" data-help-post disabled=${act.busy} onClick=${make}>${t('Maak mijn GitHub-bericht')}</button></div></div>`}
    ${post ? html`<div class="b-note info" data-help-issue><div><p><b>${t('Je bericht is klaar. Het wordt openbaar, onder je GitHub-naam.')}</b></p>
      <ol><li>${post.complete ? t('Open GitHub. Alles is al ingevuld.') : post.copied ? t('Open GitHub en plak de tekst in het eerste vak. Ze is al gekopieerd.') : t('Kopieer de tekst hieronder, open GitHub en plak ze in het eerste vak.')}</li>
        <li>${t('Lees het na en plaats het. Daarvoor heb je een gratis GitHub-account nodig.')}</li></ol>
      ${post.complete ? null : html`<textarea readonly rows="8" class="mono" aria-label=${t('De tekst voor GitHub')} value=${post.text}></textarea>`}
      ${post.left ? html`<p class="d">${tn('Er past niet meer in één bericht. {n} ding blijft in je lijst voor een volgend bericht.', 'Er past niet meer in één bericht. {n} dingen blijven in je lijst voor een volgend bericht.', post.left)}</p>` : null}
      <div class="row v7-row"><a class="b-btn pri" data-help-open href=${post.url} target="_blank" rel="noopener noreferrer">${t('Open GitHub')}</a>
        <button class="b-btn" data-help-posted disabled=${act.busy} onClick=${posted}>${t('Ik heb het geplaatst')}</button></div></div></div>` : null}
    ${s.shared ? html`<p class="d">${tn('Tot nu toe {n} ding gedeeld. Foutje? Sluit je bericht op GitHub en plaats een nieuw.', 'Tot nu toe {n} dingen gedeeld. Foutje? Sluit je bericht op GitHub en plaats een nieuw.', s.shared)}</p>` : null}
  </div>`;
}
