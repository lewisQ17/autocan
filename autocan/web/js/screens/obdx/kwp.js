// Modules: an older module that speaks KWP2000 (CAN or K-line). Values are shown raw unless the standard names them.
import { html, useState } from '../../lib.js';
import { post, toast, errText } from '../../api.js';
import { Card, AsyncBtn, Field, Disclosure, useConfirm } from '../../ui.js';
import { t } from '../../i18n.js';

const hex = (s) => (/^[0-9a-f]+$/i.test(s.trim()) ? parseInt(s, 16) : null);

export function KwpCard() {
  const [f, setF] = useState({ link: 'can', tx: '', rx: '', block: '01' });
  const [out, setOut] = useState({});
  const [ask, dlg] = useConfirm();
  const set = (k) => (e) => setF({ ...f, [k]: e.currentTarget.value });
  const run = async (what, extra) => {
    const body = { link: f.link, what, tx: hex(f.tx), rx: f.link === 'can' && f.rx ? hex(f.rx) : null, local_id: hex(f.block) ?? 1, ...extra };
    try { const r = await post('/api/v8/obdx/kwp', body, { timeout: 60000 }); setOut((o) => ({ ...o, ...r })); }
    catch (e) { toast('error', errText(e)); }
  };
  const clear = async () => {
    if (await ask({ title: t('Foutcodes van deze module wissen?'), level: 'warn', danger: true, confirmText: t('Wissen'), body: t('AutoCAN bewaart eerst de lijst. Een storing die er nog is, komt terug.') })) await run('clear', { confirm: true });
  };
  const input = (k, label) => html`<${Field} label=${label}><input class="inp mono" value=${f[k]} onInput=${set(k)} autocomplete="off" spellcheck="false" /><//>`;
  return html`<${Card} title=${t('Oudere module (KWP2000)')} icon="terminal">
    <${Disclosure} summary=${t('Voor auto\'s van voor ongeveer 2008')}>
      <div class="col" style="gap:8px">
        <${Field} label=${t('Verbinding')}><select class="inp" value=${f.link} onChange=${set('link')}><option value="can">CAN</option><option value="kline">${t('K-lijn')}</option></select><//>
        ${input('tx', f.link === 'can' ? t('Zendadres (hex)') : t('Moduleadres op de K-lijn (hex)'))}
        ${f.link === 'can' && input('rx', t('Antwoordadres (hex)'))}
        ${input('block', t('Blok met meetwaarden (hex)'))}
        <div class="row wrap" style="gap:8px">
          <${AsyncBtn} sm onClick=${() => run('ident')}>${t('Identificatie')}<//>
          <${AsyncBtn} sm onClick=${() => run('dtcs')}>${t('Foutcodes')}<//>
          <${AsyncBtn} sm onClick=${() => run('block')}>${t('Meetwaarden')}<//>
          <${AsyncBtn} sm kind="ghost danger" onClick=${clear}>${t('Wissen…')}<//>
        </div>
        ${out.ident && html`<ul class="small" style="margin:0">${out.ident.map((i) => html`<li key=${i.id}><b>${i.name_nl || i.id}</b>: <span class="mono">${i.text || i.hex}</span></li>`)}</ul>`}
        ${out.dtcs && (out.dtcs.length ? html`<ul class="small" style="margin:0">${out.dtcs.map((d, i) => html`<li key=${i} class="mono">${d.code} · ${t('status')} ${d.status}</li>`)}</ul>` : html`<p class="small" style="margin:0">${t('Geen foutcodes')}</p>`)}
        ${out.block && html`<p class="small mono" style="margin:0;overflow-wrap:anywhere">${out.block.id}: ${out.block.hex}</p>`}
        <p class="tiny faint" style="margin:0">${t('Wat de codes en blokken betekenen verschilt per merk; AutoCAN toont ze zoals de module ze geeft.')}</p>
      </div>
    <//>
    ${dlg}
  <//>`;
}
