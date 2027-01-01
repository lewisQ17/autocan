// J1939 (trucks) on Foutcodes: only appears when the bus carries J1939 messages; listening only until a button is pressed.
import { html, useState, useEffect } from '../../lib.js';
import { get, post, toast, errText } from '../../api.js';
import { Card, AsyncBtn, useConfirm } from '../../ui.js';
import { autoNum } from '../../format.js';
import { t, tn } from '../../i18n.js';

const V = '/api/v8/obdx/j1939';
const ASK = '/api/v9/buses/j1939/ask';
const fault = (x) => `${x.spn == null ? x.raw : `SPN ${x.spn} FMI ${x.fmi}`}${x.label_nl ? `: ${x.label_nl}` : ''}${x.fmi_nl ? `, ${x.fmi_nl}` : ''}`;
const pairs = (rows) => html`<table class="tbl small"><tbody>${rows.map(([k, label, text]) => html`<tr key=${k}><td role="rowheader">${label}</td><td class="num" style="overflow-wrap:anywhere">${text}</td></tr>`)}</tbody></table>`;

/** What a module said about itself, what it stored with a fault, and how far its tests are. */
function Asked({ d }) {
  return html`${(d.ident || []).filter((x) => x.rows.length).map((x) => html`<div key=${`i${x.sa}`}><b class="small">${t('Module op adres {a}', { a: x.sa })}</b>
      ${pairs(x.rows.map((r, i) => [i, r.label_nl, r.value]))}</div>`)}
    ${(d.frozen || []).map((x) => html`<div key=${`f${x.sa}`}><b class="small">${t('Momentopnames')} · ${t('adres {a}', { a: x.sa })}</b>
      ${!x.records.length && html`<div class="small muted">${t('Geen momentopname bewaard.')}</div>`}
      ${x.records.map((rec, i) => html`<div key=${i}><div class="small">${fault(rec.dtc)}</div>
        ${pairs(rec.values.map((v) => [v.spn, v.label_nl, `${autoNum(v.value)} ${v.unit}`]))}</div>`)}</div>`)}
    ${(d.tests || []).filter((x) => x.obd && x.tests.length).map((x) => {
      const open = x.tests.filter((y) => !y.done);
      return html`<div key=${`t${x.sa}`} class="small"><b>${t('Uitstoottests')} · ${t('adres {a}', { a: x.sa })}</b>
        <div>${open.length ? tn('{n} test nog niet klaar', '{n} tests nog niet klaar', open.length) : t('Alle tests zijn klaar.')}</div>
        ${open.length > 0 && html`<ul style="margin:0">${open.map((y) => html`<li key=${y.label_nl}>${y.label_nl}</li>`)}</ul>`}</div>`;
    })}`;
}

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
    try { await post(path, body, { timeout: 30000 }); toast('ok', done); } catch (e) { toast('error', errText(e)); }
  };
  const clear = async (which) => {
    const yes = await ask({ title: which === 'dm11' ? t('Actieve storingen wissen?') : t('Oude storingen wissen?'), level: 'warn', danger: true, confirmText: t('Wissen'),
      body: t('AutoCAN bewaart eerst de lijst. Een storing die er nog is, komt terug.') });
    if (yes) await send(`${V}/clear`, { which, confirm: true }, t('Verzoek verstuurd.'));
  };
  return html`<${Card} title=${t('Vrachtwagen (J1939)')} icon="layers" sub=${d.vin || null}>
    <div class="col" style="gap:10px">
      ${d.faults.map((f) => html`<div key=${f.sa + f.kind}>
        <b class="small">${f.kind === 'DM1' ? t('Actieve storingen') : t('Oude storingen')} · ${t('adres {a}', { a: f.sa })}</b>
        ${f.lamps.map((l) => html`<div class="small c-warn" key=${l.key}>${l.label_nl}</div>`)}
        ${f.dtcs.length ? html`<ul class="small" style="margin:0">${f.dtcs.map((x, i) => html`<li key=${i}>${fault(x)}${x.count != null ? t(' ({n}× gezien)', { n: x.count }) : ''}</li>`)}</ul>`
          : html`<div class="small muted">${t('Geen storingen.')}</div>`}
      </div>`)}
      ${d.values.length > 0 && pairs(d.values.map((v) => [`${v.sa}-${v.spn}`, v.label_nl, `${autoNum(v.value)} ${v.unit}`]))}
      <${Asked} d=${d} />
      <div class="row wrap" style="gap:8px">
        <${AsyncBtn} sm onClick=${() => send(ASK, { what: 'old' }, t('Oude storingen gevraagd.'))}>${t('Oude storingen lezen')}<//>
        <${AsyncBtn} sm onClick=${() => send(ASK, { what: 'frozen' }, t('Gevraagd. Het antwoord verschijnt hier.'))}>${t('Momentopnames en tests lezen')}<//>
        <${AsyncBtn} sm onClick=${() => send(ASK, { what: 'ident' }, t('Gevraagd. Het antwoord verschijnt hier.'))}>${t('Modules en software lezen')}<//>
        <${AsyncBtn} sm kind="ghost danger" onClick=${() => clear('dm11')}>${t('Actieve wissen…')}<//>
        <${AsyncBtn} sm kind="ghost danger" onClick=${() => clear('dm3')}>${t('Oude wissen…')}<//>
      </div>
      <p class="tiny faint" style="margin:0">${t('AutoCAN luistert alleen mee tot je zelf op een knop drukt.')}</p>
    </div>
    ${dlg}
  <//>`;
}
