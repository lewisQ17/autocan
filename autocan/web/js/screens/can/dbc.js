// CAN screen, tab DBC: which DBC files are loaded, and the editor (dbcedit.js).
import { html, useState, useEffect, useRef } from '../../lib.js';
import { Icon } from '../../icons.js';
import { get, post, del, api, attempt, toast, errText } from '../../api.js';
import { Card, Btn, AsyncBtn, ErrorNote, Disclosure } from '../../ui.js';
import { num } from '../../format.js';
import { t } from '../../i18n.js';
import { FileChoice, kindText } from '../v9/buses.js';
import { Measure } from '../v9/buses-measure.js';
import { SaveDbcAs } from '../v9/files-dbc.js';

const ACCEPT = '.dbc,.arxml,.kcd,.sym,.ldf,.xml,.fibex,.eds,.dcf';

export function DbcManager() {
  const [st, setSt] = useState({ data: null, error: null });
  const fileRef = useRef(null);
  const load = async () => {
    try { setSt({ data: await get('/api/dbc'), error: null }); } catch (e) { setSt({ data: null, error: errText(e) }); }
  };
  useEffect(() => { load(); }, []);
  const loadBundled = async (name) => { const r = await attempt(() => post('/api/dbc/load', { name }), t('{name} geladen.', { name })); if (r) load(); };
  const remove = async (name) => { const r = await attempt(() => del(`/api/dbc/${encodeURIComponent(name)}`), t('{name} verwijderd.', { name })); if (r) load(); };
  const upload = async (e) => {
    const f = e.currentTarget.files && e.currentTarget.files[0];
    e.currentTarget.value = '';
    if (!f) return;
    if (!ACCEPT.split(',').some((x) => f.name.toLowerCase().endsWith(x))) { toast('error', t('Kies een bestand met signalen: .dbc, .arxml, .kcd, .sym, .ldf, .xml, .eds of .dcf.')); return; }
    if (f.size > 20 * 1024 * 1024) { toast('error', t('Dit bestand is groter dan 20 MB.')); return; }
    const fd = new FormData();
    fd.append('file', f, f.name);
    const r = await attempt(() => api('/api/dbc/load', { method: 'POST', form: fd, timeout: 60000 }), t('{name} geladen.', { name: f.name }));
    if (r && r.left_out && r.left_out.length) toast('warn', t('Deze berichten konden niet mee: {names}.', { names: r.left_out.slice(0, 8).join(', ') + (r.left_out.length > 8 ? ', …' : '') }), 12000);
    if (r) load();
  };
  const d = st.data;
  const loadedNames = new Set(((d && d.loaded) || []).map((x) => x.name));
  return html`<div class="stack">
    <p class="small muted" style="margin:0">${t('Een DBC-bestand beschrijft welke signalen (snelheid, stuurhoek, deuren…) in welke CAN-berichten zitten. Daarmee worden ruwe bytes leesbare waarden.')}
      ${' '}${t('Ook LDF (LIN), FIBEX (FlexRay) en EDS of DCF (CANopen) kunnen.')}</p>
    ${st.error && html`<${ErrorNote} error=${st.error} onRetry=${load} />`}
    ${!d && !st.error && html`<div class="prog ind"><i></i></div>`}
    ${d && html`<${Card} title=${t('Geladen')} icon="checkCircle" flush>
      ${d.loaded && d.loaded.length ? html`<div class="list" style="margin-top:6px">${d.loaded.map((x) => html`<div class="li" key=${x.name}>
          <div class="grow col" style="gap:0"><span class="t ellipsis">${x.name}</span><span class="s">${kindText(x) ? `${kindText(x)} · ` : ''}${num(x.messages)} ${t('berichten')} · ${x.source === 'upload' ? t('zelf geladen') : x.source || 'meegeleverd'}</span>
            <${FileChoice} x=${x} onDone=${load} /></div>
          <${SaveDbcAs} name=${x.name} />
          <${Btn} sm kind="ghost" icon="trash" label=${t('{name} verwijderen', { name: x.name })} title=${t('Verwijderen')} onClick=${() => remove(x.name)} /></div>`)}</div>`
        : html`<div class="small muted" style="padding:0 16px 16px">${t('Nog geen DBC geladen.')}</div>`}
    <//>
    <${Card} title=${t('Meegeleverd')} icon="doc" flush>
      ${d.available && d.available.length ? html`<div class="list" style="margin-top:6px">${d.available.map((x) => html`<div class="li" key=${x.name}>
          <div class="grow col" style="gap:0"><span class="t ellipsis">${x.name}</span><span class="s">${x.description || ''}</span></div>
          ${loadedNames.has(x.name) ? html`<span class="st ok small"><${Icon} name="check" size=${15} />${t('Geladen')}</span>` : html`<${AsyncBtn} sm onClick=${() => loadBundled(x.name)}>${t('Laad')}<//>`}</div>`)}</div>`
        : html`<div class="small muted" style="padding:0 16px 16px">${t('Geen meegeleverde DBC-bestanden.')}</div>`}
    <//>`}
    <div class="row"><input type="file" accept=${ACCEPT} class="sr" ref=${fileRef} onChange=${upload} aria-label=${t('DBC-bestand kiezen')} />
      <${Btn} icon="upload" onClick=${() => fileRef.current && fileRef.current.click()}>${t('Eigen bestand laden')}<//></div>
    <div class="card"><${Disclosure} summary=${t('Meten in een module (XCP of CCP)')}><${Measure} /><//></div>
  </div>`;
}
