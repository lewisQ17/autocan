// Recepten delen: je eigen geleerde recepten exporteren naar een bestand, en een bestand van iemand anders importeren.
// Backend: autocan/service/recipe_share.py (/api/v6/share/*). Een geïmporteerd recept is "onbevestigd" en kan niet draaien tot jij het bevestigt.
import { html, useState, useRef } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { saveBlob, useExpert } from '../../widgets.js';
import { t, tn } from '../../i18n.js';
import { api, useGet, Sec, PageHead, Err, useAction, refreshTree, notTested, enc } from './common.js';

const MAX_BYTES = 256 * 1024;

export function ShareScreen() {
  const expert = useExpert();
  const own = useGet('/api/v6/learn/recipes');
  const pend = useGet('/api/v6/share/pending');
  const act = useAction();
  const [picked, setPicked] = useState({});
  const [author, setAuthor] = useState('');
  const [text, setText] = useState('');
  const [note, setNote] = useState(null);
  const fileRef = useRef(null);
  const items = (own.data && own.data.items) || [];
  const ids = items.filter((r) => picked[r.id]).map((r) => r.id);
  const pending = (pend.data && pend.data.items) || [];
  useProps({
    title: t('Recepten delen'),
    explain_nl: t('Een recept is een rijtje stappen voor een servicefunctie. Wat jij zelf geleerd hebt, kan je als bestand bewaren of aan een vriend geven. Een bestand dat je binnenkrijgt, controleert AutoCAN streng: ook de kleinste fout weigert het hele bestand. Daarna staat het recept "onbevestigd" en kan het nog niets doen tot jij het bevestigt. Elke keer dat een recept draait, vraagt AutoCAN nog steeds jouw akkoord.'),
    groups: [{ h: t('Delen'), rows: [[t('Eigen recepten'), String(items.length)], [t('Wachten op jou'), String(pending.length)]] }],
  }, [items.length, pending.length]);

  const doExport = () => act.run(async () => {
    const r = await api.post('/api/v6/share/export', { ids, author: author.trim() || undefined });
    saveBlob(new Blob([JSON.stringify(r.pack, null, 2)], { type: 'application/json' }), r.filename || 'recepten.autocan-recipes.json');
    setNote(tn('{n} recept bewaard als bestand.', '{n} recepten bewaard als bestand.', ids.length));
  });
  const doImport = (raw) => act.run(async () => {
    if (!raw.trim()) throw new Error(t('Kies eerst een bestand of plak de tekst.'));
    if (raw.length > MAX_BYTES) throw new Error(t('Dit bestand is te groot (meer dan 256 kB).'));
    let pack;
    try { pack = JSON.parse(raw); } catch { throw new Error(t('Dit is geen geldig receptenbestand (geen JSON).')); }
    const r = await api.post('/api/v6/share/import', { pack });
    setText(''); setNote(r.note_nl || t('Geïmporteerd.')); pend.reload();
  });
  const onFile = (e) => {
    const f = e.currentTarget.files && e.currentTarget.files[0];
    if (!f) return;
    if (f.size > MAX_BYTES) { act.run(async () => { throw new Error(t('Dit bestand is te groot (meer dan 256 kB).')); }); return; }
    f.text().then((txt) => doImport(txt));
    e.currentTarget.value = '';
  };
  const confirm = (id) => act.run(async () => { await api.post(`/api/v6/share/pending/${enc(id)}/confirm`, {}); setNote(t('Bevestigd: het recept is nu van jou. Het draait nog altijd alleen met jouw akkoord per keer.')); pend.reload(); own.reload(); refreshTree(); });
  const discard = (id) => act.run(async () => { await api.del(`/api/v6/share/pending/${enc(id)}`); pend.reload(); });

  return html`<div class="b-scroll v6t v7" data-v7-share>
    <${PageHead} title=${t('Recepten delen')} sub=${t('Je eigen recepten bewaren als bestand, of een bestand van iemand anders ophalen.')} />
    <${Err} e=${act.err || own.err || pend.err} />
    ${note ? html`<div class="b-note ok" role="status"><p>${note}</p></div>` : null}
    <div class="b-note info"><p>${notTested()} ${t('Een recept van iemand anders is voor jouw auto niet getest. Alleen jij beslist of het draait.')}</p></div>

    <${Sec} title=${t('Mijn recepten bewaren')} />
    ${items.length === 0 ? html`<p class="d">${t('Je hebt nog geen eigen recepten. Maak er een bij Meekijken en leren.')}</p>` : html`
      <div class="v7-tablewrap"><table class="b-t"><thead><tr><th></th><th>${t('Recept')}</th>${expert ? html`<th>${t('Status')}</th>` : null}</tr></thead><tbody>
        ${items.map((r) => html`<tr key=${r.id}><td><input type="checkbox" aria-label=${t('Kies {naam}', { naam: r.name_nl })} checked=${!!picked[r.id]} onChange=${(e) => setPicked({ ...picked, [r.id]: e.currentTarget.checked })} /></td>
          <td class="v7-wrap">${r.name_nl}</td>${expert ? html`<td class="d">${r.status || '\u2013'}</td>` : null}</tr>`)}</tbody></table></div>
      <div class="b-ff v6t-form"><label class="b-field">${t('Je naam (mag leeg)')} <input value=${author} maxlength="60" placeholder=${t('bijv. Jan')} onInput=${(e) => setAuthor(e.currentTarget.value)} /></label>
        <button class="b-btn pri" disabled=${act.busy || ids.length === 0} onClick=${doExport}>${t('Bewaar als bestand')}</button></div>`}

    <${Sec} title=${t('Een bestand ophalen')} />
    <p class="d">${t('Alleen een bestand dat eindigt op .autocan-recipes.json. Er wordt niets uitgevoerd: AutoCAN leest het alleen en controleert het.')}</p>
    <div class="b-ff v6t-form"><label class="b-field">${t('Bestand kiezen')} <input ref=${fileRef} type="file" accept=".json,application/json" onChange=${onFile} /></label></div>
    ${expert ? html`<label class="b-field">${t('Of plak de tekst')} <textarea rows="4" class="mono" value=${text} onInput=${(e) => setText(e.currentTarget.value)}></textarea></label>
      <div class="row v7-row"><button class="b-btn" disabled=${act.busy || !text.trim()} onClick=${() => doImport(text)}>${t('Controleren en ophalen')}</button></div>` : null}

    <${Sec} title=${t('Wachten op jouw bevestiging')} />
    ${pending.length === 0 ? html`<p class="d">${t('Er wacht niets.')}</p>` : html`<div class="v7-tablewrap"><table class="b-t"><tbody>${pending.map((p) => html`<tr key=${p.id}>
      <td class="v7-wrap"><b>${p.name_nl}</b><div class="d">${p.what_nl || ''}</div><div class="d">${t('Onbevestigd')}${p.author ? t(', van {auteur}', { auteur: p.author }) : ''}${p.needs_ids ? `. ${t('Heeft nog nummers nodig (leren nodig).')}` : ''}</div></td>
      <td class="v7-act"><button class="b-btn pri" disabled=${act.busy} onClick=${() => confirm(p.id)}>${t('Bevestigen')}</button>
        <button class="b-btn" disabled=${act.busy} onClick=${() => discard(p.id)}>${t('Weggooien')}</button></td></tr>`)}</tbody></table></div>
      <p class="d">${t('Bevestigen controleert het recept opnieuw. Het kan daarna nog steeds niets zonder jouw akkoord per keer.')}</p>`}
  </div>`;
}
