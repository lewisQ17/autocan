// J1939 (trucks) on Foutcodes: only appears when the bus carries J1939 messages; listening only until a button is pressed.
import { html, useState, useEffect } from '../../lib.js';
import { get, post, toast, errText } from '../../api.js';
import { Card, AsyncBtn, useConfirm } from '../../ui.js';
import { autoNum } from '../../format.js';
import { t } from '../../i18n.js';

const V = '/api/v8/obdx/j1939';

export function TruckCard() {
  const [d, setD] = useState(null);
  const [ask, dlg] = useConfirm();
  useEffect(() => {
    const load = () => get(V).then(setD, (e) => console.debug('j1939', e.message));
    load();
    const id = setInterval(load, 2000);
    return () => clearInterval(id);
  }, []);
  if (!d || !d.seen) return null;
  const send = async (path, body, done) => {
    try { await post(V + path, body || {}); toast('ok', done); } catch (e) { toast('error', errText(e)); }
  };
  const clear = async (which) => {
    const yes = await ask({ title: which === 'dm11' ? t('Actieve storingen wissen?') : t('Oude storingen wissen?'), level: 'warn', danger: true, confirmText: t('Wissen'),
      body: t('AutoCAN bewaart eerst de lijst. Een storing die er nog is, komt terug.') });
    if (yes) await send('/clear', { which, confirm: true }, t('Verzoek verstuurd.'));
  };
  return html`<${Card} title=${t('Vrachtwagen (J1939)')} icon="layers" sub=${d.vin || null}>
    <div class="col" style="gap:10px">
      ${d.faults.map((f) => html`<div key=${f.sa + f.kind}>
        <b class="small">${f.kind === 'DM1' ? t('Actieve storingen') : t('Oude storingen')} · ${t('adres {a}', { a: f.sa })}</b>
        ${f.lamps.map((l) => html`<div class="small c-warn" key=${l.key}>${l.label_nl}</div>`)}
        ${f.dtcs.length ? html`<ul class="small" style="margin:0">${f.dtcs.map((x, i) => html`<li key=${i}>${x.spn == null ? x.raw : `SPN ${x.spn} FMI ${x.fmi}`}${x.label_nl ? ` – ${x.label_nl}` : ''}${x.count != null ? t(' ({n}× gezien)', { n: x.count }) : ''}</li>`)}</ul>`
          : html`<div class="small muted">${t('Geen storingen.')}</div>`}
      </div>`)}
      ${d.values.length > 0 && html`<table class="tbl small"><tbody>${d.values.map((v) => html`<tr key=${v.sa + '-' + v.spn}><th scope="row">${v.label_nl}</th><td class="num">${autoNum(v.value)} ${v.unit}</td></tr>`)}</tbody></table>`}
      <div class="row wrap" style="gap:8px">
        <${AsyncBtn} sm onClick=${() => send('/dm2', {}, t('Oude storingen gevraagd.'))}>${t('Oude storingen lezen')}<//>
        <${AsyncBtn} sm kind="ghost danger" onClick=${() => clear('dm11')}>${t('Actieve wissen…')}<//>
        <${AsyncBtn} sm kind="ghost danger" onClick=${() => clear('dm3')}>${t('Oude wissen…')}<//>
      </div>
      <p class="tiny faint" style="margin:0">${t('AutoCAN luistert alleen mee tot je zelf op een knop drukt.')}</p>
    </div>
    ${dlg}
  <//>`;
}
