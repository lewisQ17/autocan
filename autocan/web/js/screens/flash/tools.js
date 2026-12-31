// Schrijven > reading only: look at a piece of memory, keep the configuration of all modules in one file, and the transfer logs.
import { html, useState, useEffect } from '../../lib.js';
import { Card, AsyncBtn, Btn, Note, Field, Empty, JobCard, useJob } from '../../ui.js';
import { bytesText, dateTime } from '../../format.js';
import { toast, errText } from '../../api.js';
import { saveBlob } from '../../widgets.js';
import { PickFile } from '../export.js';
import { t, tn } from '../../i18n.js';
import { F } from './api.js';
import { hexRows, hexToBytes, parseCount } from './pure.js';

const act = async (fn) => { try { return await fn(); } catch (e) { toast('error', errText(e)); return null; } };
const SHOWN = 256;               // rows on screen; the download always holds everything that was read

export function MemoryCard({ charger, needCharger, busy }) {
  const [start, setStart] = useState('');
  const [length, setLength] = useState('256');
  const [res, setRes] = useState(null);
  const [err, setErr] = useState(null);
  const bad = parseCount(start) == null ? t('Vul een beginadres in, bijvoorbeeld 0x80000000.') : !parseCount(length) ? t('Vul het aantal bytes in.') : parseCount(length) > 65536 ? t('Lees hoogstens 65536 bytes per keer.')
    : needCharger && !charger ? t('Bevestig eerst de acculader.') : null;
  const read = async () => { setErr(null); setRes(null); try { setRes(await F.memory(start.trim(), length.trim(), charger)); } catch (e) { setErr(errText(e)); } };
  const rows = res ? hexRows(res.hex, res.start) : [];
  return html`<${Card} title=${t('Geheugen bekijken')} icon="chip" sub=${t('Een stuk van het geheugen van deze computer lezen; er wordt niets veranderd')} id="tn-memory">
    <div class="stack">
      <div class="row wrap" style="gap:12px;align-items:flex-end">
        <${Field} label=${t('Beginadres')}><input class="inp mono" value=${start} placeholder="0x80000000" onInput=${(e) => setStart(e.currentTarget.value)} spellcheck="false" autocomplete="off" /><//>
        <${Field} label=${t('Aantal bytes')}><input class="inp mono" value=${length} onInput=${(e) => setLength(e.currentTarget.value)} spellcheck="false" autocomplete="off" /><//>
        <${AsyncBtn} icon="search" disabled=${busy || !!bad} why=${bad || undefined} onClick=${read}>${t('Lezen')}<//>
      </div>
      ${err && html`<${Note} level="warn" title=${t('Niet gelezen')}>${err}<//>`}
      ${res && html`<div class="stack" style="gap:8px" data-tune-memory=${res.length}>
        ${res.stopped && html`<${Note} level="warn" title=${t('{n} van {total} bytes gelezen', { n: res.length, total: res.requested })}>${res.stopped}<//>`}
        <div class="can-scroll" tabindex="0" role="region" aria-label=${t('Inhoud van het geheugen')} style="max-height:360px;overflow:auto"><pre class="mono small" style="margin:0">${rows.slice(0, SHOWN).map((r) => `${r.addr}  ${r.hex.padEnd(47)}  ${r.ascii}`).join('\n')}</pre></div>
        ${rows.length > SHOWN && html`<p class="small muted" style="margin:0">${t('Het scherm toont het begin. Het bestand bevat alles.')}</p>`}
        <div><${Btn} sm icon="download" onClick=${() => saveBlob(new Blob([hexToBytes(res.hex)], { type: 'application/octet-stream' }), `geheugen-${res.start.toString(16).toUpperCase()}-${res.length}.bin`)}>${t('Downloaden')}<//></div>
      </div>`}
    </div>
  <//>`;
}

const readFile = async (f) => { if (f.size > 8 * 1024 * 1024) throw new Error(t('Het bestand is te groot.')); try { return JSON.parse(await f.text()); } catch { throw new Error(t('Dit is geen configuratieback-up van AutoCAN, of het bestand is beschadigd.')); } };
const kindText = (k) => ({ only_a: t('niet gelezen in B'), only_b: t('niet gelezen in A') }[k] || '');

export function ConfigCard({ busy }) {
  const [items, setItems] = useState(null);
  const [jobId, setJobId] = useState(null);
  const [a, setA] = useState(null);
  const [b, setB] = useState(null);
  const [diff, setDiff] = useState(null);
  const job = useJob(jobId);
  const running = !!job && job.state === 'running';
  useEffect(() => { if (!running) act(async () => { const l = (await F.configs()).items.filter((i) => i.ok); setItems(l); setA((x) => x || (l[1] && { ref: l[1].id, name: dateTime(l[1].created) })); setB((x) => x || (l[0] && { ref: l[0].id, name: dateTime(l[0].created) })); }); }, [running]);
  const read = () => act(async () => { setJobId((await F.readConfig()).id); setDiff(null); });
  const compare = () => act(async () => setDiff(await F.compare(a.ref, b.ref)));
  const pick = (set) => (f) => act(async () => { set({ ref: await readFile(f), name: f.name }); setDiff(null); });
  const choose = (which, val, set) => html`<div class="row wrap" style="gap:8px;align-items:flex-end">
    <${Field} label=${which}><select class="inp" value=${val && typeof val.ref === 'string' ? val.ref : ''} onChange=${(e) => { const i = items.find((x) => x.id === e.currentTarget.value); if (i) set({ ref: i.id, name: dateTime(i.created) }); setDiff(null); }}>
      ${(!val || typeof val.ref !== 'string') && html`<option value="">${val ? val.name : t('Kies')}</option>`}
      ${(items || []).map((i) => html`<option key=${i.id} value=${i.id}>${dateTime(i.created)}</option>`)}</select><//>
    <${PickFile} accept=".json" onFile=${pick(set)}>${t('Uit bestand')}<//></div>`;
  return html`<${Card} title=${t('Configuratie van alle modules')} icon="layers" sub=${t('Kenmerken en instellingen van elke gevonden module in één bestand; alleen lezen')} id="tn-configs">
    <div class="stack">
      <div><${AsyncBtn} icon="download" disabled=${busy || running} onClick=${read}>${t('Alles uitlezen')}<//></div>
      ${job && job.state !== 'done' && html`<${JobCard} job=${job} title=${t('Configuratie uitlezen')} />`}
      ${items && items.length > 0 && html`<ul class="tn-checks">${items.map((i) => html`<li key=${i.id} style="align-items:center"><span class="grow">${dateTime(i.created)}<span class="small muted"> · ${tn('{n} module', '{n} modules', i.modules)}, ${tn('{n} waarde', '{n} waarden', i.values)}</span></span>
        <${AsyncBtn} sm icon="download" title=${t('Downloaden; het bestand bevat je chassisnummer')} onClick=${() => act(() => F.saveConfig(i.id))} /></li>`)}</ul>`}
      ${items && html`<div class="row wrap" style="gap:16px;align-items:flex-end">${choose(t('Vergelijk (A)'), a, setA)}${choose(t('met (B)'), b, setB)}
        <${AsyncBtn} disabled=${!a || !b} onClick=${compare}>${t('Vergelijken')}<//></div>`}
      ${diff && html`<div class="stack" style="gap:8px" data-tune-config-diff=${diff.rows.length}>
        ${diff.other_car && html`<${Note} level="warn" title=${t('Deze bestanden komen van twee verschillende wagens')} />`}
        ${diff.rows.length === 0 ? html`<p style="margin:0">${tn('Geen verschil: {n} waarde is gelijk.', 'Geen verschil: {n} waarden zijn gelijk.', diff.same)}</p>` : html`<div class="can-scroll"><table class="tbl"><thead><tr><th scope="col">${t('Module')}</th><th scope="col">${t('Gegeven')}</th><th scope="col">A</th><th scope="col">B</th></tr></thead>
          <tbody>${diff.rows.map((r) => html`<tr key=${`${r.module}-${r.did}`}><td>${r.module}</td>${r.did ? html`<td>${r.name}<div class="small muted mono">${r.did}</div></td><td class="mono" style="overflow-wrap:anywhere">${r.a ?? kindText(r.kind)}</td><td class="mono" style="overflow-wrap:anywhere">${r.b ?? kindText(r.kind)}</td>`
    : html`<td colspan="3">${r.kind === 'module_only_a' ? t('Deze module staat alleen in A.') : t('Deze module staat alleen in B.')}</td>`}</tr>`)}</tbody></table></div>`}
      </div>`}
    </div>
  <//>`;
}

export function LogsCard({ refresh }) {
  const [items, setItems] = useState(null);
  useEffect(() => { act(async () => setItems((await F.logs()).items)); }, [refresh]);
  const NAME = { backup: t('Back-up lezen'), schrijven: t('Schrijven'), lezen: t('Geheugen bekijken') };
  return html`<${Card} title=${t('Logboeken')} icon="doc" sub=${t('Alles wat bij elke opdracht heen en weer ging; sleutels zijn verborgen')} id="tn-flashlogs">
    ${!items ? null : items.length === 0 ? html`<${Empty} icon="doc" title=${t('Nog geen logboeken')}>${t('Elke back-up en elke schrijfactie maakt er vanzelf een.')}<//>`
    : html`<ul class="tn-checks">${items.slice(0, 12).map((l) => html`<li key=${l.id} style="align-items:center"><span class="grow">${NAME[l.kind] || l.kind}<span class="small muted"> · ${dateTime(l.created)}, ${bytesText(l.size)}</span></span>
      <${AsyncBtn} sm icon="download" title=${t('Logboek downloaden')} onClick=${() => act(() => F.saveLog(l.id))} /></li>`)}</ul>`}
  <//>`;
}
