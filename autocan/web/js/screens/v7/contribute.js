// Deel wat werkt: een testrapport maken (lokaal, zonder chassisnummer en serienummers), eigen recepten insturen via een pull request,
// en (alleen als jij het aanzet) recepten van de gemeenschap ophalen. Backend: autocan/service/community.py (/api/v7/community/*).
// Rechtstreeks insturen (alleen na jouw ja) staat in helpmee.js. Via GitHub: jij leest de tekst, jij kopieert ze of opent zelf het formulier.
import { html, useState } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { saveBlob } from '../../widgets.js';
import { t, tn } from '../../i18n.js';
import { api, useGet, Sec, PageHead, Err, useAction, notTested } from './common.js';
import { HelpMee } from './helpmee.js';
import { Learned } from './knowledge.js';

const ADAPTERS = ['ELM327 Bluetooth', 'ELM327 WiFi', 'ELM327 USB', 'J2534', 'CAN-adapter', 'Simulator'];

/** "Naam (adres): F187=waarde, F18A=waarde" per regel -> modules. Regels zonder naam worden overgeslagen. */
export function parseModules(text) {
  return String(text || '').split('\n').map((l) => l.trim()).filter(Boolean).map((l) => {
    const i = l.indexOf(':');
    const head = (i < 0 ? l : l.slice(0, i)).trim();
    const m = head.match(/^(.*?)\s*\(([^)]*)\)\s*$/);
    const ident = (i < 0 ? '' : l.slice(i + 1)).split(',').map((p) => p.trim()).filter(Boolean).map((p) => {
      const k = p.indexOf('=');
      return k < 0 ? null : { did: p.slice(0, k).trim(), value: p.slice(k + 1).trim() };
    }).filter(Boolean);
    return { name: m ? m[1] : head, address: m ? m[2] : '', ident };
  }).filter((m) => m.name);
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* val terug op een tijdelijk tekstvak */ }
  const ta = document.createElement('textarea');
  ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
  document.body.appendChild(ta); ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch { ok = false; }
  ta.remove();
  return ok;
}

export function ContributeScreen() {
  const info = useGet('/api/v7/community/info');
  const own = useGet('/api/v6/learn/recipes');
  const know = useGet('/api/v7/community/knowledge');
  const act = useAction();
  const [f, setF] = useState({ make: '', model: '', year: '', engine: '', adapter_type: ADAPTERS[0], adapter: '', recipe: '', result: 'works', nrc: '', modules: '', notes: '' });
  const [inc, setInc] = useState({ car: true, adapter: true, modules: true, result: true, app: true });
  const [rep, setRep] = useState(null);
  const [note, setNote] = useState(null);
  const [picked, setPicked] = useState({});
  const [sub, setSub] = useState({ make: '', author: '' });
  const [subRes, setSubRes] = useState(null);
  const [plan, setPlan] = useState(null);
  const items = (own.data && own.data.items) || [];
  const ids = items.filter((r) => picked[r.id]).map((r) => r.id);
  const enabled = !!(info.data && info.data.community_updates);
  useProps({
    title: t('Deel wat werkt'),
    explain_nl: t('Help andere eigenaars: vertel wat op jouw auto werkt en wat niet. AutoCAN maakt de tekst op jouw computer, haalt chassisnummer, serienummers, MAC- en IP-adressen en persoonlijke paden weg, en toont alles voor er iets je computer verlaat. Er is geen account. Er vertrekt pas iets nadat jij ja zegt, en je kan het altijd laten wissen. Sleutelbestanden horen er nooit bij.'),
    groups: [{ h: t('Delen'), rows: [[t('Eigen recepten'), String(items.length)], [t('Recepten van de gemeenschap'), enabled ? t('Aan') : t('Uit')]] }],
  }, [items.length, enabled]);
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  const tick = (k, label) => html`<label class="b-field v6-check"><input type="checkbox" checked=${inc[k]} onChange=${(e) => { setInc({ ...inc, [k]: e.currentTarget.checked }); setRep(null); }} /><span>${label}</span></label>`;

  const build = () => act.run(async () => {
    setNote(null);
    const r = await api.post('/api/v7/community/report', { ...f, modules: parseModules(f.modules), include: inc, app_version: undefined, os: undefined });
    setRep(r);
  });
  const stripped = () => {
    const c = (rep && rep.redactions) || {};
    const n = Object.values(c).reduce((a, b) => a + b, 0);
    return n ? tn('Er is {n} gevoelig stukje verwijderd.', 'Er zijn {n} gevoelige stukjes verwijderd.', n) : t('Er is niets gevonden dat verwijderd moest worden. Lees de tekst toch zelf na.');
  };
  const doCopy = async () => setNote((await copyText(rep.markdown)) ? t('Gekopieerd. Plak het in het GitHub-formulier.') : t('Kopiëren lukte niet. Selecteer de tekst hierboven en kopieer ze zelf.'));
  const openIssue = () => { window.open(rep.issue.url, '_blank', 'noopener,noreferrer'); };

  const submit = () => act.run(async () => {
    const r = await api.post('/api/v7/community/recipes/submit', { ids, make: sub.make.trim() || undefined, author: sub.author.trim() || undefined });
    saveBlob(new Blob([JSON.stringify(r.pack, null, 2)], { type: 'application/json' }), r.filename);
    setSubRes(r);
  });
  const toggle = (v) => act.run(async () => { await api.put('/api/v7/community/settings', { community_updates: v }); info.reload(); setPlan(null); });
  const check = () => act.run(async () => { setNote(null); const [r] = await Promise.all([api.post('/api/v7/community/recipes/check', {}), api.post('/api/v7/community/knowledge/fetch', {})]); setPlan(r); know.reload(); });
  const apply = () => act.run(async () => { const expect = {}; ((plan && plan.packs) || []).forEach((p) => p.recipes.forEach((x) => { expect[x.id] = x.sha256; })); const r = await api.post('/api/v7/community/recipes/apply', { expect }); setPlan({ packs: r.packs }); setNote(r.note_nl); });
  const changed = ((plan && plan.packs) || []).reduce((a, p) => a + p.recipes.filter((x) => x.change !== 'unchanged').length, 0);
  const CH = { new: t('nieuw'), changed: t('gewijzigd'), unchanged: t('ongewijzigd') };

  return html`<div class="b-scroll v6t v7" data-v7-contribute>
    <${PageHead} title=${t('Deel wat werkt')} sub=${t('Vertel wat op jouw auto werkt, zonder iets over jezelf of je auto prijs te geven.')} />
    <${Err} e=${act.err || info.err || own.err} />
    ${note ? html`<div class="b-note ok" role="status"><p>${note}</p></div>` : null}
    <div class="b-note info"><p>${notTested()} ${t('Zonder jouw ja vertrekt er niets. Alles wat vertrekt zie je hier eerst.')}</p></div>

    <${HelpMee} recipes=${items} />

    <${Sec} title=${t('Een testrapport maken (via GitHub, openbaar)')} />
    <p class="d">${t('Kies wat je wil delen. Chassisnummer, serienummers, MAC- en IP-adressen, paden op je computer en namen worden altijd verwijderd.')}</p>
    <div class="v7-row">${tick('car', t('Auto'))}${tick('adapter', t('Adapter'))}${tick('modules', t('Modules en ident-nummers'))}${tick('result', t('Uitslag van een recept'))}${tick('app', t('Versie en besturingssysteem'))}</div>
    <div class="b-ff v6t-form">
      ${inc.car ? html`<label class="b-field">${t('Merk')} <input value=${f.make} maxlength="40" onInput=${set('make')} /></label>
        <label class="b-field">${t('Model')} <input value=${f.model} maxlength="60" onInput=${set('model')} /></label>
        <label class="b-field">${t('Bouwjaar')} <input value=${f.year} maxlength="4" inputmode="numeric" onInput=${set('year')} /></label>
        <label class="b-field">${t('Motor')} <input value=${f.engine} maxlength="60" onInput=${set('engine')} /></label>` : null}
      ${inc.adapter ? html`<label class="b-field">${t('Soort adapter')} <select value=${f.adapter_type} onChange=${set('adapter_type')}>${ADAPTERS.map((a) => html`<option key=${a} value=${a}>${a}</option>`)}</select></label>
        <label class="b-field">${t('Naam van de adapter')} <input value=${f.adapter} maxlength="80" onInput=${set('adapter')} /></label>` : null}
      ${inc.result ? html`<label class="b-field">${t('Recept of functie')} <input value=${f.recipe} maxlength="80" onInput=${set('recipe')} /></label>
        <label class="b-field">${t('Uitslag')} <select value=${f.result} onChange=${set('result')}><option value="works">${t('Werkt')}</option><option value="partly">${t('Werkt deels')}</option><option value="fails">${t('Werkt niet')}</option></select></label>
        <label class="b-field">${t('Foutcode van de module (NRC), indien er één was')} <input value=${f.nrc} maxlength="40" placeholder="0x22" onInput=${set('nrc')} /></label>` : null}
    </div>
    ${inc.modules ? html`<label class="b-field">${t('Modules, één per regel: Naam (adres): nummer=waarde, nummer=waarde')} <textarea rows="4" class="mono" placeholder="Motor (0x7E0): F187=51234567, F18A=ACME" value=${f.modules} onInput=${set('modules')}></textarea></label>
      <p class="d">${t('F190 (chassisnummer) en F18C (serienummer) worden weggelaten.')}</p>` : null}
    <label class="b-field">${t('Opmerkingen (mag leeg)')} <textarea rows="3" value=${f.notes} maxlength="1500" onInput=${set('notes')}></textarea></label>
    <p class="d">${t('Let op: namen, telefoonnummers en andere persoonlijke details in vrije tekst worden niet altijd herkend. Lees het rapport na vóór je het deelt.')}</p>
    <div class="row v7-row"><button class="b-btn pri" disabled=${act.busy} onClick=${build}>${t('Rapport maken en tonen')}</button></div>

    ${rep ? html`<${Sec} title=${t('Dit is alles wat gedeeld wordt')} />
      <p class="d">${stripped()}</p>
      <textarea readonly rows="14" class="mono" aria-label=${t('Het volledige rapport')} data-report value=${rep.markdown}></textarea>
      <div class="row v7-row">
        <button class="b-btn pri" onClick=${doCopy}>${t('Kopieer')}</button>
        <button class="b-btn" onClick=${() => saveBlob(new Blob([rep.markdown], { type: 'text/markdown' }), 'autocan-testrapport.md')}>${t('Bewaar als .md')}</button>
        <button class="b-btn" onClick=${() => saveBlob(new Blob([rep.json], { type: 'application/json' }), 'autocan-testrapport.json')}>${t('Bewaar als .json')}</button>
        <button class="b-btn" onClick=${openIssue}>${t('Open als GitHub-melding')}</button></div>
      ${rep.issue && !rep.issue.complete ? html`<div class="b-note warn"><p>${t('Het rapport is te lang voor een webadres. Het formulier opent met de korte velden; klik eerst op Kopieer en plak de tekst in het veld "Full report".')}</p></div>` : null}
      <p class="d">${t('GitHub opent in je browser. Je hebt daar een eigen account nodig om te plaatsen; AutoCAN heeft er geen nodig.')}</p>` : null}

    <${Sec} title=${t('Een recept insturen (via GitHub, openbaar)')} />
    ${items.length === 0 ? html`<p class="d">${t('Je hebt nog geen eigen recepten. Maak er een bij Meekijken en leren.')}</p>` : html`
      <div class="v7-tablewrap"><table class="b-t"><tbody>${items.map((r) => html`<tr key=${r.id}><td><input type="checkbox" aria-label=${t('Kies {naam}', { naam: r.name_nl })} checked=${!!picked[r.id]} onChange=${(e) => setPicked({ ...picked, [r.id]: e.currentTarget.checked })} /></td><td class="v7-wrap">${r.name_nl}</td></tr>`)}</tbody></table></div>
      <div class="b-ff v6t-form"><label class="b-field">${t('Merk (de map in de gemeenschap)')} <input value=${sub.make} maxlength="30" placeholder="alfa-romeo" onInput=${(e) => setSub({ ...sub, make: e.currentTarget.value })} /></label>
        <label class="b-field">${t('Je naam in het pakket (mag leeg, wordt openbaar)')} <input value=${sub.author} maxlength="60" onInput=${(e) => setSub({ ...sub, author: e.currentTarget.value })} /></label>
        <button class="b-btn pri" disabled=${act.busy || ids.length === 0} onClick=${submit}>${t('Maak het pakket')}</button></div>`}
    ${subRes ? html`<div class="b-note info" data-submit-howto><p><b>${t('Zo stuur je het in als pull request')}</b></p>
      <ol><li>${t('Het pakket is bewaard als {naam}.', { naam: subRes.filename })}</li>
        <li>${t('Maak een fork van de repository op GitHub en zet het bestand in {pad}.', { pad: subRes.repo_path })}</li>
        <li>${t('Voeg het toe aan community/recipes/index.json.')}</li>
        <li>${t('Open een pull request en vul de checklist in. De beheerder bekijkt het recept en voegt het samen.')}</li></ol>
      <p class="d">${t('Een pull request is openbaar. Controleer dat er geen chassisnummer of serienummer in staat.')} ${subRes.readme_url}</p></div>` : null}

    <${Sec} title=${t('Wat anderen leerden')} />
    <p class="d">${t('Staat standaard uit. Zet je het aan, dan haalt AutoCAN op jouw vraag nieuwe recepten, bouwstenen en de kennis per auto op van github.com/lewisQ17/autocan (alleen https). Recepten komen binnen als "onbevestigd" en niets draait vanzelf.')}</p>
    <label class="b-field v6-check"><input type="checkbox" data-optin checked=${enabled} disabled=${act.busy} onChange=${(e) => toggle(e.currentTarget.checked)} /><span>${t('Ophalen wat anderen leerden toestaan')}</span></label>
    ${enabled ? html`<div class="row v7-row"><button class="b-btn" disabled=${act.busy} onClick=${check}>${t('Kijk wat er nieuw is')}</button>
      <button class="b-btn pri" disabled=${act.busy || !plan || changed === 0} onClick=${apply}>${t('Ophalen')}</button></div>` : null}
    ${plan ? html`<div class="v7-tablewrap"><table class="b-t"><tbody>${plan.packs.length === 0 ? html`<tr><td class="d">${t('De gemeenschap heeft nog geen recepten.')}</td></tr>` : plan.packs.map((p) => html`<tr key=${p.path}><td class="v7-wrap"><b>${p.path}</b>
      ${p.error ? html`<div class="d">${t('Geweigerd: {reden}', { reden: p.error })}</div>` : p.recipes.map((r) => html`<div key=${r.id}>${r.name_nl || r.id} <span class="d">(${CH[r.change] || r.change})</span></div>`)}</td></tr>`)}</tbody></table></div>` : null}
    ${enabled ? html`<${Learned} know=${know} busy=${act.busy} />` : null}
  </div>`;
}
