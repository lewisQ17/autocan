// Eigen methode en sleutelbestand: beheer van jouw EIGEN plug-ins (flash-methode, checksum) en jouw EIGEN sleutelbestand voor beveiligde toegang (0x27).
// Server: autocan/tune/pro/owner_routes.py (+ tune/owner.py), human only. An older server without them answers 404: the screen says so.
// AutoCAN levert zelf geen sleutels, geen algoritmes en geen handtekeningen mee. Alles hier is van jou, vastgepind op een sha256 en alleen door een mens aan te zetten.
import { html, useState } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { t } from '../../i18n.js';
import { useExpert } from '../../widgets.js';
import { api, useGet, Sec, PageHead, Err, useAction, notTested, enc } from './common.js';

const SHA = /^[0-9a-f]{64}$/i;
const kinds = () => [
  { id: 'methods', title: t('Jouw methode-plug-ins'), empty: t('Nog geen plug-in aangezet.'),
    intro: t('Een methode-plug-in is een bestand dat jij zelf schreef of kreeg, voor het schrijven van een bestand in een motorcomputer of het uitrekenen van een handtekening. AutoCAN levert alleen de simulator mee.'),
    warn: t('Een plug-in is programmacode. Ze draait op jouw computer met alle rechten van AutoCAN en van jouw gebruiker: ze kan bestanden lezen en wijzigen en met de auto praten. Zet er alleen een aan die je zelf geschreven hebt of volledig vertrouwt. AutoCAN laadt ze pas na jouw goedkeuring en alleen zolang de sha256 exact klopt.') },
  { id: 'key_files', title: t('Jouw sleutelbestand'), empty: t('Nog geen sleutelbestand aangezet.'),
    intro: t('Voor beveiligde toegang (0x27) heeft een module een sleutel nodig. AutoCAN kent en levert geen sleutels. Heb je zelf een bestand met jouw eigen methode, dan zet je het hier vast.'),
    warn: t('Ook een sleutelbestand is programmacode die met alle rechten van AutoCAN draait. AutoCAN zoekt of kraakt geen sleutels en neemt ze niet over uit lekken. Alleen een bestand dat jij zelf maakte of legaal kreeg.') },
];

function Block({ kind, rows, reload, expert }) {
  const act = useAction();
  const [f, setF] = useState({ name: '', path: '', sha256: '', ok: false });
  const sha = f.sha256.trim().toLowerCase();
  const bad = f.sha256 && !SHA.test(sha);
  const add = () => act.run(async () => {
    await api.post(`/api/v7/owner/${kind.id}`, { name: f.name.trim(), path: f.path.trim(), sha256: sha, confirm: true });
    setF({ name: '', path: '', sha256: '', ok: false }); reload();
  });
  const del = (id) => act.run(async () => { await api.del(`/api/v7/owner/${kind.id}/${enc(id)}`); reload(); });
  return html`<div data-owner-block=${kind.id}>
    <${Sec} title=${kind.title} />
    <p>${kind.intro}</p>
    <div class="b-note warn"><p><b>${t('Let op.')}</b> ${kind.warn}</p></div>
    <${Err} e=${act.err} />
    ${rows.length === 0 ? html`<p class="d">${kind.empty}</p>` : html`<div class="v7-tablewrap"><table class="b-t"><thead><tr><th>${t('Naam')}</th><th>${t('Toestand')}</th>${expert ? html`<th>sha256</th>` : null}<th></th></tr></thead>
      <tbody>${rows.map((r) => html`<tr key=${r.id}><td class="v7-wrap">${r.name}</td>
        <td>${r.approved ? t('Aan') : t('Uit: het bestand is veranderd')}</td>${expert ? html`<td class="m d v7-hash">${r.sha256}</td>` : null}
        <td class="v7-act"><button class="b-btn" disabled=${act.busy} onClick=${() => del(r.id)}>${t('Verwijderen')}</button></td></tr>`)}</tbody></table></div>`}
    <div class="b-ff v6t-form">
      <label class="b-field">${t('Naam')} <input value=${f.name} maxlength="60" onInput=${(e) => setF({ ...f, name: e.currentTarget.value })} /></label>
      <label class="b-field">${t('Pad op deze computer')} <input class="mono" value=${f.path} spellcheck="false" placeholder="/Users/jij/methode.py" onInput=${(e) => setF({ ...f, path: e.currentTarget.value })} /></label>
      <label class="b-field">${t('sha256 van het bestand')} <input class="mono" value=${f.sha256} spellcheck="false" aria-invalid=${bad ? 'true' : 'false'} onInput=${(e) => setF({ ...f, sha256: e.currentTarget.value })} /></label>
    </div>
    ${bad ? html`<p class="v6-err">${t('Een sha256 bestaat uit precies 64 tekens (0 tot 9 en a tot f).')}</p>` : null}
    <label class="b-field v6-check"><input type="checkbox" checked=${f.ok} onChange=${(e) => setF({ ...f, ok: e.currentTarget.checked })} />
      <span>${t('Dit bestand is van mij of ik vertrouw het volledig. Ik zet het op eigen risico aan.')}</span></label>
    <div class="row v7-row"><button class="b-btn pri" disabled=${act.busy || !f.ok || !f.name.trim() || !f.path.trim() || !SHA.test(sha)} onClick=${add}>${t('Vastpinnen en aanzetten')}</button></div>
  </div>`;
}

export function OwnerScreen() {
  const expert = useExpert();
  const d = useGet('/api/v7/owner');
  useProps({
    title: t('Eigen methode en sleutel'),
    explain_nl: t('Hier beheer je wat van jou is: een eigen methode-plug-in en een eigen sleutelbestand. AutoCAN pint ze vast op hun vingerafdruk (sha256). Verandert het bestand, dan gaat het vanzelf uit. Alleen jij, in de app, kan dit aanzetten. Een agent of script kan het niet.'),
    groups: [{ h: t('Eigen spullen'), rows: [[t('Methodes'), String(d.data ? d.data.methods.length : 0)], [t('Sleutelbestanden'), String(d.data ? d.data.key_files.length : 0)]] }],
  }, [d.data && d.data.methods.length, d.data && d.data.key_files.length]);
  const data = d.data || { methods: [], key_files: [], checksum_defs: [] };
  return html`<div class="b-scroll v6t v7" data-v7-owner>
    <${PageHead} title=${t('Eigen methode en sleutel')} sub=${t('Jouw eigen plug-ins en sleutelbestand, vastgepind en alleen door jou aan te zetten.')} />
    ${d.err && d.err.status === 404 ? html`<div class="b-note warn" data-v7-not-yet><p><b>${t('Nog niet beschikbaar.')}</b> ${t('Dit scherm werkt nu alleen in de demo. Deze AutoCAN-server is te oud om eigen plug-ins en sleutelbestanden te bewaren.')}</p></div>` : html`<${Err} e=${d.err} />`}
    <div class="b-note info"><p>${notTested()} ${t('Dit is jouw auto en jouw risico, maar alleen als mens in de app. AutoCAN maakt geen sleutels, programmeert geen sleutels van de auto en past nooit de kilometerstand, het chassisnummer of de uitstootregeling aan.')}</p></div>
    ${kinds().map((k) => html`<${Block} key=${k.id} kind=${k} rows=${data[k.id] || []} reload=${d.reload} expert=${expert} />`)}
    <${Sec} title=${t('Eigen checksum-definities')} />
    ${(data.checksum_defs || []).length === 0 ? html`<p class="d">${t('Nog geen. Je maakt er een via Tunen, Checksum zoeken.')}</p>`
      : html`<div class="v7-tablewrap"><table class="b-t"><tbody>${data.checksum_defs.map((c) => html`<tr key=${c.id}><td class="v7-wrap">${c.name}</td><td>${c.approved ? t('Aan') : t('Uit')}</td></tr>`)}</tbody></table></div>`}
    <${Sec} title=${t('Rijkritische modules')} />
    <p>${t('Motor, versnellingsbak, remmen, stuur, airbag, radar en camera mag je zelf coderen, op eigen risico. Daarvoor vraagt AutoCAN altijd een tweede bevestiging waarbij je de naam van de module typt, met een back-up vooraf, teruglezen achteraf en een weg terug. De startonderbreker, de sleutelmodule en keyless, de gateway, het chassisnummer en het serienummer blijven altijd dicht.')}</p>
  </div>`;
}
