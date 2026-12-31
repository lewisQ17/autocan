// Foutcodes: clear all modules, freeze frames side by side, mode 05 / 08 / 09.
import { html, useState } from '../../lib.js';
import { useStore } from '../../store.js';
import { appState, post, toast, errText, refreshDtcs } from '../../api.js';
import { Card, Btn, AsyncBtn, Note, Disclosure, useConfirm } from '../../ui.js';
import { autoNum, DASH } from '../../format.js';
import { t } from '../../i18n.js';

const V = '/api/v8/obdx';
const call = async (path, body) => {
  try { return await post(V + path, body || {}, { timeout: 120000 }); }
  catch (e) { toast('error', errText(e)); return null; }
};

function ClearAll({ connected }) {
  const [plan, setPlan] = useState(null);
  const [res, setRes] = useState(null);
  const [ask, dlg] = useConfirm();
  const read = async () => { setRes(null); setPlan(await call('/clear/plan')); };
  const clear = async () => {
    const yes = await ask({ title: t('Alle foutcodes wissen?'), level: 'warn', danger: true, confirmText: t('Wissen'),
      body: t('De lijst is bewaard. Wissen zet ook de keuringstests terug op niet klaar.') });
    if (!yes) return;
    const r = await call('/clear/apply', { confirm: true, plan_id: plan.plan_id });
    if (r) { setRes(r); setPlan(null); refreshDtcs(); }
  };
  return html`<div class="col" style="gap:8px">
    <p class="small muted" style="margin:0">${t('Leest eerst alle modules, bewaart de lijst en toont wat er gewist wordt. Alleen bij stilstand.')}</p>
    <div><${AsyncBtn} sm icon="search" disabled=${!connected} onClick=${read}>${t('Toon wat er gewist wordt')}<//></div>
    ${plan && (plan.modules.length ? html`<ul class="small" style="margin:0">${plan.modules.map((m) => html`<li key=${m.key}><b>${m.name}</b>: ${m.codes.join(', ')}</li>`)}</ul>
      <div><${AsyncBtn} sm kind="ghost danger" icon="trash" onClick=${clear}>${t('Alles wissen…')}<//></div>` : html`<p class="small" style="margin:0">${t('Er is niets om te wissen.')}</p>`)}
    ${res && html`<ul class="small" style="margin:0">${res.results.map((r, i) => html`<li key=${i}><b>${r.name}</b>: <span class=${r.ok ? '' : 'c-warn'}>${r.ok ? t('gewist') : t('niet gewist')}</span>${r.text ? ` – ${r.text}` : ''}</li>`)}</ul>`}
    ${dlg}
  </div>`;
}

function Freeze({ connected }) {
  const [d, setD] = useState(null);
  const pids = d ? Object.keys(d.labels).map(Number) : [];
  const cell = (values, pid) => { const v = values.find((x) => x.pid === pid); return v && v.value != null ? `${typeof v.value === 'number' ? autoNum(v.value) : v.value} ${v.unit || ''}` : DASH; };
  return html`<div class="col" style="gap:8px">
    <div><${AsyncBtn} sm icon="search" disabled=${!connected} onClick=${async () => setD(await call('/freeze'))}>${t('Momentopnames naast elkaar')}<//></div>
    ${d && !d.frames.length && html`<p class="small" style="margin:0">${t('De auto bewaart geen momentopname.')}</p>`}
    ${d && d.frames.length > 0 && html`<div style="overflow-x:auto"><table class="tbl small"><thead><tr><th scope="col">${t('Waarde')}</th>
      ${d.frames.map((f, i) => html`<th scope="col" key=${i}>${f.dtc || t('Momentopname {n}', { n: f.frame })}</th>`)}<th scope="col">${t('Nu')}</th></tr></thead>
      <tbody>${pids.map((p) => html`<tr key=${p}><th scope="row">${d.labels[p]}</th>${d.frames.map((f, i) => html`<td class="num" key=${i}>${cell(f.values, p)}</td>`)}<td class="num">${cell(d.current, p)}</td></tr>`)}</tbody></table></div>`}
  </div>`;
}

function CarInfo({ connected }) {
  const [info, setInfo] = useState(null);
  const [o2, setO2] = useState(null);
  const [ask, dlg] = useConfirm();
  const evap = async () => {
    const yes = await ask({ title: t('Dampsysteemtest starten?'), level: 'warn', confirmText: t('Starten'),
      body: t('Voorwaarden: auto staat stil, motor uit, contact aan, tankdop dicht. De motorcomputer sluit het dampsysteem om een lek te kunnen zoeken.') });
    if (!yes) return;
    const r = await call('/evap', { confirm: true });
    if (r) toast(r.started ? 'ok' : 'warn', r.started ? t('De motorcomputer is met de test begonnen.') : t('De motorcomputer start de test niet.'));
  };
  return html`<div class="col" style="gap:8px">
    <div class="row wrap" style="gap:8px">
      <${AsyncBtn} sm disabled=${!connected} onClick=${async () => setInfo(await call('/mode09'))}>${t('Voertuiggegevens lezen')}<//>
      <${AsyncBtn} sm disabled=${!connected} onClick=${async () => setO2(await call('/mode05'))}>${t('Zuurstofsensoren (oudere auto)')}<//>
      <${Btn} sm disabled=${!connected} onClick=${evap}>${t('Dampsysteemtest…')}<//>
    </div>
    ${info && info.items.map((it, i) => html`<div class="small" key=${i}><b>${it.name_nl || `09 ${it.infotype}`}</b>
      ${it.counters ? html`<div class="row wrap" style="gap:4px 14px">${it.counters.map((c) => html`<span class="mono">${c.name} ${c.value}</span>`)}</div>` : html`<div class="mono" style="overflow-wrap:anywhere">${it.text || it.hex}</div>`}</div>`)}
    ${o2 && !o2.available && html`<p class="small muted" style="margin:0">${o2.reason}</p>`}
    ${o2 && o2.available && (o2.rows.length ? html`<ul class="small" style="margin:0">${o2.rows.map((r, i) => html`<li key=${i}>${t('Sensor {s}, test {n}', { s: r.sensor, n: r.tid })}: <span class="num">${autoNum(r.value)} ${r.unit || t('(ruw getal)')}</span></li>`)}</ul>`
      : html`<p class="small" style="margin:0">${t('De auto geeft geen testresultaten.')}</p>`)}
    ${dlg}
  </div>`;
}

export function WorkshopCard() {
  const connected = useStore(appState, (s) => !!(s && s.conn && s.conn.state === 'connected'));
  return html`<${Card} title=${t('Werkplaats')} icon="wrench">
    <${Disclosure} summary=${t('Foutcodes in alle modules wissen')}><${ClearAll} connected=${connected} /><//>
    <${Disclosure} summary=${t('Momentopnames vergelijken')}><${Freeze} connected=${connected} /><//>
    <${Disclosure} summary=${t('Voertuiggegevens en testen')}><${CarInfo} connected=${connected} /><//>
  <//>`;
}
