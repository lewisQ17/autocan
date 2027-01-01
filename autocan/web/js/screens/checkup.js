// Details van de scan (on Thuis): keuring-check, accutest, scan history per VIN, garage report.
import { html, useState, useEffect } from '../lib.js';
import { useStore } from '../store.js';
import { appState, get, post, attempt, jobs } from '../api.js';
import { Card, Btn, AsyncBtn, ErrorNote, useJob, JobCard, Status, Disclosure } from '../ui.js';
import { dateTime, num } from '../format.js';
import { t } from '../i18n.js';
import { BatteryMore } from './v9/garage-battery.js';
import { CountryRules, MonitorHelp, INSPECTION } from './v9/knowledge_keuring.js';

const KEURING = () => ({ klaar: ['ok', t('Geen bezwaren op de OBD-gegevens')], 'niet klaar': ['warn', t('Mogelijk bezwaar bij een OBD-controle')], onbekend: ['off', t('Nog onbekend')] });
const CHECK_LOOK = (ok) => (ok === true ? ['ok', t('In orde')] : ok === false ? ['warn', t('Aandacht')] : ['off', t('Onbekend')]);

export function KeuringCard() {
  const [r, setR] = useState(null);
  const [err, setErr] = useState(null);
  const load = async () => { try { setR(await get(INSPECTION, { timeout: 15000 })); setErr(null); } catch (e) { setErr(e); } };
  useEffect(() => { load(); }, []);
  const [lvl, txt] = (r && KEURING()[r.verdict]) || ['off', t('Nog onbekend')];
  return html`<${Card} title=${t('Keuring')} icon="checkCircle" sub=${t('Zou de auto een OBD-controle doorstaan?')} actions=${html`<${Btn} sm kind="ghost" icon="refresh" label=${t('Vernieuwen')} title=${t('Vernieuwen')} onClick=${load} />`}>
    ${err ? html`<${ErrorNote} error=${err} onRetry=${load} />`
      : !r ? html`<div class="prog ind"><i></i></div>`
      : html`<div class="col" style="gap:8px"><${Status} level=${lvl}>${txt}<//>
        ${(r.checks || []).length > 0 && html`<div class="list" style="margin:0">${r.checks.map((c) => { const [cl, ct] = CHECK_LOOK(c.ok); return html`<div class="li" key=${c.naam} style="padding:6px 0"><span class="grow t">${c.naam}</span><${Status} level=${cl}>${ct}<//></div>`; })}</div>`}
        ${(r.lines || []).length > 0 && html`<${Disclosure} summary=${html`<span class="small">${t('Waarom dit oordeel')}</span>`}><ul class="small muted" style="margin:0;padding-left:18px">${r.lines.map((l, i) => html`<li key=${i}>${l}</li>`)}</ul><//>`}
        <${CountryRules} r=${r} onChange=${setR} />
        <${MonitorHelp} connected=${r.connected} /></div>`}
  <//>`;
}

/** The accutest control (part of the Accu card in the scan details: one battery card, one value, one test). */
export function AccutestBlock() {
  const st = useStore(appState);
  const connected = st && st.conn && st.conn.state === 'connected';
  const [jobId, setJobId] = useState(null);
  const job = useJob(jobId);
  const start = async () => {
    const r = await attempt(() => post('/api/battery/test', {}, { timeout: 15000 }));
    if (r && r.id) { jobs.set((j) => ({ ...j, [r.id]: r })); setJobId(r.id); }
  };
  const res = job && job.result;
  return html`<div class="col" style="gap:10px">
      <p class="small muted" style="margin:0"><b>${t('Accutest.')}</b> ${t('Start de test en start daarna de motor. AutoCAN meet de spanningsval tijdens het starten en of de dynamo laadt.')}</p>
      <div><${AsyncBtn} icon="play" disabled=${!connected || (job && job.state === 'running')} onClick=${start}>${t('Start accutest')}<//></div>
      ${job && html`<${JobCard} job=${job} title=${t('Accutest')} />`}
      ${res && (res.lines || res.verdict) && html`<div class="small">${res.verdict && html`<b>${res.verdict}</b>`}${(res.lines || []).map((l, i) => html`<div key=${i} class="muted">${l}</div>`)}</div>`}
      <${BatteryMore} tested=${res && res.t} />
    </div>`;
}

export function HistoryCard() {
  const [r, setR] = useState(null);
  const [err, setErr] = useState(null);
  const load = async () => { try { setR(await get('/api/history')); setErr(null); } catch (e) { setErr(e); } };
  useEffect(() => { load(); }, []);
  const vins = (r && r.vins) || [];
  return html`<${Card} title=${t('Geschiedenis')} icon="clock" sub=${t('Wat veranderde sinds vorige scans')}>
    ${err ? html`<${ErrorNote} error=${err} onRetry=${load} />`
      : !r ? html`<div class="prog ind"><i></i></div>`
      : !vins.length ? html`<p class="small muted" style="margin:0">${t('Nog geen eerdere scans.')}</p>`
      : html`<div class="col" style="gap:10px">${vins.slice(0, 3).map((v) => html`<div class="col" style="gap:6px" key=${v.vin || 'onbekend'}>
        <b class="small">${v.label || v.vin || t('Onbekende auto')}${v.aantal ? html` <span class="faint" style="font-weight:400">· ${v.aantal} ${t('scans')}</span>` : ''}</b>
        ${v.battery_trend && v.battery_trend.tekst_nl && html`<div class="small muted">${v.battery_trend.tekst_nl}</div>`}
        ${(v.scans || []).slice(0, 4).map((sc, i) => html`<div class="small" key=${i} style="border-top:1px solid var(--line);padding-top:6px">
          <div class="row"><span class="grow">${dateTime(sc.t)}</span>${sc.battery_v != null && html`<span class="faint num">${num(sc.battery_v, 1)} V</span>`}</div>
          ${sc.diff && sc.diff.tekst_nl && html`<div class="muted">${sc.diff.tekst_nl}</div>`}
        </div>`)}
      </div>`)}</div>`}
  <//>`;
}

/** Keuring + Geschiedenis (the Accu card and the garage report are placed by the scan details, so each exists once). */
export function CheckupCards() {
  return html`<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(min(280px,100%),1fr))">
    <${KeuringCard} />
    <${HistoryCard} />
  </div>`;
}
