// Below the normal battery test: which battery is in the car, how cold it is, charging with everything switched on, alternator ripple from a scope
// file, and how the battery did before. Backend: autocan/v9/garage/battery.py.
import { html, useState, useEffect, useRef } from '../../lib.js';
import { useStore } from '../../store.js';
import { appState, get, post, attempt, jobs } from '../../api.js';
import { AsyncBtn, Btn, Disclosure, Field, JobCard, Status, useJob } from '../../ui.js';
import { num } from '../../format.js';
import { t } from '../../i18n.js';
import { G, numOrNull, stamp } from './garage-lib.js';

const KIND = () => [['', t('Kies…')], ['nat', t('Gewone loodaccu')], ['efb', t('EFB (start-stop)')], ['agm', t('AGM')], ['gel', t('Gel')], ['lithium', t('Lithium')]];
const LOOK = () => ({ goed: ['ok', t('Goed')], 'let op': ['warn', t('Let op')], slecht: ['crit', t('Slecht')], onbekend: ['off', t('Geen oordeel')] });

export function BatteryMore({ tested }) {
  const connected = useStore(appState, (s) => !!(s && s.conn && s.conn.state === 'connected'));
  const [v, setV] = useState(null);
  const [f, setF] = useState({ kind: '', temp: '' });
  const [res, setRes] = useState(null);
  const [jobId, setJobId] = useState(null);
  const job = useJob(jobId);
  const file = useRef(null);
  const load = () => get(`${G}/battery`).then((r) => { setV(r); setF((x) => ({ ...x, kind: x.kind || r.kind || '' })); }).catch((e) => console.debug('accu', e.message));
  useEffect(() => { load(); }, [job && job.state, tested]);
  if (!v) return null;
  const judge = async () => { const r = await attempt(() => post(`${G}/battery/judge`, { kind: f.kind, temp: numOrNull(f.temp) })); if (r) { setRes(r); setV(r.view); } };
  const start = async () => { const r = await attempt(() => post(`${G}/battery/load`, {})); if (r && r.id) { jobs.set((j) => ({ ...j, [r.id]: r })); setJobId(r.id); } };
  const scope = async (e) => { const x = e.currentTarget.files[0]; e.currentTarget.value = ''; if (x && await attempt(async () => post(`${G}/battery/ripple`, { text: await x.text() }, { timeout: 60000 }))) load(); };
  const [lvl, word] = res ? LOOK()[res.verdict] : [];
  return html`<${Disclosure} summary=${t('Beoordeel voor jouw soort accu')}><div class="col" style="gap:12px">
    <p class="small muted" style="margin:0">${t('Een AGM-accu hoort een hogere spanning te hebben dan een gewone, en een koude accu zakt dieper weg. Kies je accu, dan klopt het oordeel beter.')}</p>
    <div class="form-grid" style="grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr))"><${Field} label=${t('Soort accu (staat op de sticker)')}><select class="inp" value=${f.kind} onChange=${(e) => setF({ ...f, kind: e.currentTarget.value })}>${KIND().map(([k, l]) => html`<option key=${k} value=${k}>${l}</option>`)}</select><//>
      <${Field} label=${t('Temperatuur van de accu (°C, mag leeg)')}><input class="inp" inputmode="text" value=${f.temp} onInput=${(e) => setF({ ...f, temp: e.currentTarget.value })} /><//></div>
    <${Disclosure} summary=${t('Extra metingen: dynamo onder last en rimpel')}><div class="col" style="gap:10px">
      <p class="small muted" style="margin:0">${t('Laat de motor draaien en start de meting. Na acht seconden vraagt AutoCAN je om lichten, achterruitverwarming en blazer aan te zetten.')}</p>
      <div><${AsyncBtn} sm icon="play" disabled=${!connected || (job && job.state === 'running')} why=${connected ? null : t('Verbind eerst met de auto.')} onClick=${start}>${t('Meet dynamo')}<//></div>
      ${job && job.state !== 'done' && html`<${JobCard} job=${job} title=${t('Dynamo onder last')} />`}
      ${v.load && html`<p class="small" style="margin:0">${t('Alles uit {a} V, alles aan {b} V.', { a: num(v.load.off, 2), b: num(v.load.on, 2) })}</p>`}
      <p class="small muted" style="margin:0">${t('Met een oscilloscoop op de accupolen zie je of een diode van de dynamo stuk is. Bewaar de meting als csv (tijd en spanning) en open ze hier.')}</p>
      <div><${Btn} sm icon="upload" onClick=${() => file.current.click()}>${t('Open bestand')}<//><input ref=${file} type="file" accept=".csv,.txt,text/csv,text/plain" style="display:none" aria-label=${t('Scoopmeting')} onChange=${scope} /></div>
      ${v.ripple && html`<p class="small" style="margin:0">${t('Rimpel {v} V effectief, {p} V van top tot dal, over {n} golfjes.', { v: num(v.ripple.rms, 3), p: num(v.ripple.pp, 2), n: v.ripple.waves })}</p>`}</div><//>
    <div><${AsyncBtn} sm kind="primary" disabled=${!f.kind} why=${t('Kies eerst je soort accu.')} onClick=${judge}>${t('Beoordeel')}<//></div>
    ${res && html`<div class="col small" role="status" style="gap:6px"><${Status} level=${lvl}>${word}<//>${res.parts.map((p) => html`<div key=${p.id} class=${p.verdict === 'slecht' ? 'c-crit' : p.verdict === 'let op' ? 'c-warn' : ''}>${p.text}</div>`)}</div>`}
    ${v.trend && html`<p class="small" style="margin:0">${v.trend}</p>`}
    ${v.tests.length > 0 && html`<${Disclosure} summary=${t('Eerdere tests van deze auto ({n})', { n: v.tests.length })}><div style="overflow-x:auto"><table class="tbl small"><thead><tr><th scope="col">${t('Wanneer')}</th><th scope="col">${t('Rust')}</th><th scope="col">${t('Starten')}</th><th scope="col">${t('Laden')}</th><th scope="col">°C</th><th scope="col">${t('Oordeel')}</th></tr></thead>
      <tbody>${v.tests.slice(0, 20).map((x) => html`<tr key=${x.t}><td>${stamp(x.t)}${x.simulated ? html` <span class="muted">${t('simulator')}</span>` : ''}</td>${[x.rest, x.start, x.charge].map((n, i) => html`<td class="num" key=${i}>${n == null ? '–' : num(n, 2)}</td>`)}<td class="num">${x.temp == null ? '–' : num(x.temp)}</td><td>${LOOK()[x.verdict][1]}</td></tr>`)}</tbody></table></div><//>`}
  </div><//>`;
}
