// Modules: an older module that speaks KWP2000 (CAN, K-line, VW TP2.0) or KW1281. Values are shown raw unless a source names them.
import { html, useState } from '../../lib.js';
import { post, toast, errText } from '../../api.js';
import { Card, AsyncBtn, Btn, Field, Disclosure, useConfirm } from '../../ui.js';
import { autoNum } from '../../format.js';
import { t, tn } from '../../i18n.js';

const hex = (s) => (/^[0-9a-f]+$/i.test(s.trim()) ? parseInt(s, 16) : null);
const hex2 = (n) => n.toString(16).toUpperCase().padStart(2, '0');
// The addresses a public description names; every other module keeps its number.
const NAMES = () => ({ kw1281: { 1: t('Motor'), 3: t('ABS'), 21: t('Airbag'), 23: t('Instrumenten') }, tp20: { 1: t('Motor') } });
const LINKS = () => [['can', 'CAN'], ['tp20', t('CAN, Volkswagen-groep (TP2.0)')], ['kline', t('K-lijn')],
  ['kw1281', t('K-lijn, Volkswagen-groep (KW1281)')]];

export function KwpCard() {
  const [f, setF] = useState({ link: 'can', tx: '', rx: '', block: '01' });
  const [out, setOut] = useState({});
  const [found, setFound] = useState(null);
  const [busy, setBusy] = useState(false);          // one conversation at a time
  const [ask, dlg] = useConfirm();
  const vag = f.link === 'tp20' || f.link === 'kw1281';
  const names = NAMES()[f.link] || {};
  const set = (k) => (e) => { if (k !== 'block') setOut({}); setF({ ...f, [k]: e.currentTarget.value }); };
  const alone = async (fn) => { setBusy(true); try { await fn(); } catch (e) { toast('error', errText(e)); } finally { setBusy(false); } };
  const run = (what, extra) => alone(async () => {
    const body = { link: f.link, what, tx: hex(f.tx), rx: f.link === 'can' && f.rx ? hex(f.rx) : null, local_id: hex(f.block) ?? 1, ...extra };
    const r = await post('/api/v8/obdx/kwp', body, { timeout: 60000 });
    setOut((o) => ({ ...o, ...r }));
  });
  const find = () => alone(async () => setFound((await post('/api/v9/networks/tp20/find', {}, { timeout: 60000 })).modules));
  const clear = async () => {
    if (await ask({ title: t('Foutcodes van deze module wissen?'), level: 'warn', danger: true, confirmText: t('Wissen'), body: t('AutoCAN bewaart eerst de lijst. Een storing die er nog is, komt terug.') })) await run('clear', { confirm: true });
  };
  const input = (k, label, help) => html`<${Field} label=${label} help=${help}><input class="inp mono" value=${f[k]} onInput=${set(k)} autocomplete="off" spellcheck="false" /><//>`;
  const pick = (a) => html`<${Btn} key=${a} sm pressed=${hex(f.tx) === Number(a)} onClick=${() => { setOut({}); setF({ ...f, tx: hex2(Number(a)) }); }}>${names[a] ? `${names[a]} (${hex2(Number(a))})` : hex2(Number(a))}<//>`;
  const values = out.block && out.block.values;
  return html`<${Card} title=${t('Oudere module (KWP2000)')} icon="terminal">
    <${Disclosure} summary=${t('Voor auto\'s van voor ongeveer 2008')}>
      <div class="col" style="gap:8px">
        <${Field} label=${t('Verbinding')}><select class="inp" value=${f.link} onChange=${(e) => { setOut({}); setF({ ...f, link: e.currentTarget.value, tx: '' }); }}>
          ${LINKS().map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select><//>
        ${vag && html`<div class="row wrap" style="gap:8px" role="group" aria-label=${t('Modules')}>
          ${(f.link === 'tp20' && found ? found : Object.keys(names)).map(pick)}
          ${f.link === 'tp20' && html`<${AsyncBtn} sm icon="search" disabled=${busy} onClick=${find}>${t('Zoek modules')}<//>`}</div>`}
        ${f.link === 'tp20' && found && html`<p class="tiny faint" style="margin:0" role="status">${found.length ? tn('{n} module antwoordt.', '{n} modules antwoorden.', found.length) : t('Geen enkele module antwoordt. Misschien spreekt deze auto geen TP2.0.')}</p>`}
        ${input('tx', f.link === 'can' ? t('Zendadres (hex)') : vag ? t('Moduleadres (hex)') : t('Moduleadres op de K-lijn (hex)'))}
        ${f.link === 'can' && input('rx', t('Antwoordadres (hex)'))}
        ${input('block', t('Blok met meetwaarden (hex)'))}
        <div class="row wrap" style="gap:8px">
          <${AsyncBtn} sm disabled=${busy || hex(f.tx) == null} onClick=${() => run('ident')}>${t('Identificatie')}<//>
          <${AsyncBtn} sm disabled=${busy || hex(f.tx) == null} onClick=${() => run('dtcs')}>${t('Foutcodes')}<//>
          <${AsyncBtn} sm disabled=${busy || hex(f.tx) == null} onClick=${() => run('block')}>${t('Meetwaarden')}<//>
          <${AsyncBtn} sm kind="ghost danger" disabled=${busy || hex(f.tx) == null} onClick=${clear}>${t('Wissen…')}<//>
        </div>
        ${f.link === 'kw1281' && html`<p class="tiny faint" style="margin:0">${t('Elke vraag duurt 5 tot 15 seconden: de module wordt telkens eerst wakker gemaakt.')}</p>`}
        ${out.ident && html`<ul class="small" style="margin:0">${out.ident.map((i) => html`<li key=${i.id}><b>${i.name_nl || i.id}</b>: <span class="mono">${i.text || i.hex}</span></li>`)}</ul>`}
        ${out.dtcs && (out.dtcs.length ? html`<ul class="small" style="margin:0">${out.dtcs.map((d, i) => html`<li key=${i} class="mono">${d.code} · ${t('status')} ${d.status}</li>`)}</ul>` : html`<p class="small" style="margin:0">${t('Geen foutcodes')}</p>`)}
        ${values ? html`<ul class="small" style="margin:0">${values.map((v, i) => html`<li key=${i}>${v.value == null ? html`${t('Onbekende soort waarde')}: <span class="mono">${v.raw}</span>` : html`${v.name_nl}: <b>${autoNum(v.value)}${v.unit ? ` ${v.unit}` : ''}</b>`}</li>`)}</ul>`
          : out.block && html`<p class="small mono" style="margin:0;overflow-wrap:anywhere">${out.block.id}: ${out.block.hex}</p>`}
        <p class="tiny faint" style="margin:0">${t('Wat de codes en blokken betekenen verschilt per merk; AutoCAN toont ze zoals de module ze geeft.')}</p>
      </div>
    <//>
    ${dlg}
  <//>`;
}
