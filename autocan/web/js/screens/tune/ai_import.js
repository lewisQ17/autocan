// Tunen > AI > logs of other programs: import a CSV (the backend recognises the headers and only converts units it can convert exactly),
// check what each column became, and compare two logs per rpm band. The backend decides; this only shows and passes the person's choice.
import { html, useState, useEffect } from '../../lib.js';
import { Card, Btn, AsyncBtn, Status, Note, Field, Empty } from '../../ui.js';
import { useExpert } from '../../widgets.js';
import { PickFile } from '../export.js';
import { durText } from '../../format.js';
import { T, list, LoadError, toast, errText, when } from './common.js';
import { signalName, mappingOverride } from './pure.js';
import { t } from '../../i18n.js';
import { decSep } from '../../i18n-data.js';

const colName = (c) => (c ? (signalName(c) !== c ? signalName(c) : c) : 'weggelaten');

function MappingTable({ report, avail, edited, setEdited, expert }) {
  return html`<div style="overflow-x:auto"><table class="tbl small" data-tune-mapping>
    <thead><tr><th>${t('Kolom in je bestand')}</th><th>${t('Wordt in AutoCAN')}</th><th>${t('Eenheid')}</th><th>${t('Opmerking')}</th></tr></thead>
    <tbody>${report.map((r) => html`<tr key=${r.header}>
      <td>${r.header}</td>
      <td>${expert ? html`<select class="inp" value=${r.header in edited ? edited[r.header] : (r.column || '')} onChange=${(e) => setEdited({ ...edited, [r.header]: e.currentTarget.value })} aria-label=${t('Koppeling van {header}', { header: r.header })}>
        <option value="">${t('Weglaten')}</option>
        ${r.column && !avail.includes(r.column) && html`<option value=${r.column}>${r.column} ${t('(extra kolom)')}</option>`}
        ${avail.map((c) => html`<option key=${c} value=${c}>${colName(c)}</option>`)}</select>` : colName(r.column)}</td>
      <td>${r.unit || '—'}${r.unit_from && r.unit_from !== r.unit ? ` (${t('was {unit}', { unit: r.unit_from })})` : ''}</td>
      <td class="small muted">${r.note || ''}</td></tr>`)}</tbody></table></div>`;
}

function ImportCard({ onImported }) {
  const expert = useExpert();
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState(null);
  const [err, setErr] = useState(null);
  const [edited, setEdited] = useState({});
  const [avail, setAvail] = useState([]);
  const [extra, setExtra] = useState({ time_column: '', hz: '', units: '' });
  useEffect(() => { T.logConfig().then((c) => setAvail(list(c, 'available').map((a) => a.column))).catch(() => {}); }, []);
  const unitsOf = (txt) => Object.fromEntries(String(txt || '').split(',').map((p) => p.split('=').map((x) => x.trim())).filter((p) => p[0] && p[1]));
  const send = async (f, mapping, again) => {
    setBusy(true); setErr(null);
    try { const r = await T.logImportFile(f, { name: f.name.replace(/\.[a-z0-9]+$/i, ''), ...(mapping && Object.keys(mapping).length ? { mapping } : {}),
      ...(extra.time_column.trim() ? { time_column: extra.time_column.trim() } : {}), ...(extra.hz.trim() ? { hz: extra.hz.trim().replace(',', '.') } : {}),
      ...(extra.units.trim() ? { units: unitsOf(extra.units) } : {}), ...(again && res && res.id ? { replace: res.id } : {}) }); setRes(r); setEdited({}); onImported(r); toast('ok', t('Log ingelezen.')); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const pick = (f) => { setFile(f); setRes(null); send(f); };
  const report = list(res, 'mapping');
  const override = mappingOverride(report, edited);
  return html`<${Card} title=${t('Een log van een ander programma inlezen')} icon="upload" sub=${t('CSV van bijvoorbeeld een datalogger of een andere app')} id="tn-ai-import">
    <div class="stack" data-tune-import>
      <p class="small muted" style="margin:0">${t('AutoCAN herkent de kolomnamen en rekent alleen om als dat exact kan. Een eenheid die ontbreekt blijft een eigen kolom: AutoCAN raadt hem niet. Een mengselmeting als AFR wordt nooit zomaar lambda.')}</p>
      <div class="row wrap" style="gap:10px"><${PickFile} accept=".csv,.txt,.tsv" busy=${busy} onFile=${pick}>${t('CSV kiezen')}<//>${file && html`<span class="small muted">${file.name}</span>`}</div>
      ${err && html`<${LoadError} error=${err} />`}
      ${res && html`<div class="stack" style="gap:10px">
        <${Note} level="ok" title=${t('{n} metingen ingelezen', { n: res.rows })}>${res.duration_s != null ? `${t('{duur} lang.', { duur: durText(res.duration_s) })} ` : ''}${t('Het staat nu bij je logs en telt als een gewoon log.')}<//>
        ${(res.warnings || []).map((w, i) => html`<${Note} key=${i} level="warn">${w}<//>`)}
        ${report.length > 0 && html`<${MappingTable} report=${report} avail=${avail} edited=${edited} setEdited=${setEdited} expert=${expert} />`}
        ${expert && Object.keys(override).length > 0 && file && html`<div><${AsyncBtn} sm icon="refresh" busy=${busy} onClick=${() => send(file, override, true)}>${t('Opnieuw inlezen met deze koppeling')}<//></div>`}
        ${expert && file && html`<div class="row wrap" style="gap:10px;align-items:flex-end" data-tune-import-extra>
          <${Field} label=${t('Tijdkolom')} help=${t('Kopregel van de tijdkolom, als AutoCAN die niet vindt.')}><input class="inp" value=${extra.time_column} onInput=${(e) => setExtra({ ...extra, time_column: e.currentTarget.value })} /><//>
          <${Field} label=${t('Frequentie (Hz)')} help=${t('Alleen als er geen tijdkolom is.')}><input class="inp" inputmode="decimal" value=${extra.hz} onInput=${(e) => setExtra({ ...extra, hz: e.currentTarget.value })} /><//>
          <${Field} label=${t('Eenheden')} help=${t('Bijvoorbeeld: Boost=kPa, Temp=C')}><input class="inp" value=${extra.units} onInput=${(e) => setExtra({ ...extra, units: e.currentTarget.value })} /><//>
          <${AsyncBtn} sm icon="refresh" busy=${busy} onClick=${() => send(file, override, true)}>${t('Opnieuw inlezen')}<//></div>`}
        ${!expert && html`<p class="small muted" style="margin:0">${t('Klopt een koppeling niet? In Expert kan je ze zelf aanpassen.')}</p>`}
      </div>`}
    </div>
  <//>`;
}

function CompareCard({ refreshKey }) {
  const [logs, setLogs] = useState([]);
  const [a, setA] = useState('');
  const [b, setB] = useState('');
  const [res, setRes] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [col, setCol] = useState('');
  useEffect(() => { T.logs().then((r) => setLogs(list(r))).catch(() => {}); }, [refreshKey]);
  const run = async () => {
    setBusy(true); setErr(null);
    try { const r = await T.logCompare(a, b); setRes(r); const cs = [...new Set(list(r, 'bins').map((x) => x.column))]; setCol(cs.includes('boost') ? 'boost' : cs[0] || ''); } catch (e) { setErr(e); setRes(null); } finally { setBusy(false); }
  };
  const bins = list(res, 'bins');
  const cols = [...new Set(bins.map((x) => x.column))];
  const rows = bins.filter((x) => x.column === col).sort((x, y) => x.rpm - y.rpm);
  const f = (v) => (v == null ? '—' : String(Math.round(v * 100) / 100).replace('.', decSep()));
  const sign = (v) => (v == null ? '—' : `${v > 0 ? '+' : ''}${f(v)}`);
  return html`<${Card} title=${t('Twee logs naast elkaar')} icon="layers" sub=${t('Per toerentalvak van 500 tpm, alleen tijdens volgas')} id="tn-ai-compare">
    <div class="stack" data-tune-compare>
      ${logs.length < 2 ? html`<${Empty} icon="activity" title=${t('Je hebt twee logs nodig')}>${t('Neem een log voor en een log na een wijziging op, of lees er een in.')}<//>` : html`
        <div class="row wrap" style="gap:10px;align-items:flex-end">
          <${Field} label=${t('Eerst (bijvoorbeeld stock)')} cls="grow"><select class="inp" value=${a} onChange=${(e) => setA(e.currentTarget.value)} aria-label=${t('Eerste log')}><option value="">${t('Kies een log')}</option>${logs.map((l) => html`<option key=${l.id} value=${l.id}>${l.name}</option>`)}</select><//>
          <${Field} label=${t('Daarna')} cls="grow"><select class="inp" value=${b} onChange=${(e) => setB(e.currentTarget.value)} aria-label=${t('Tweede log')}><option value="">${t('Kies een log')}</option>${logs.filter((l) => l.id !== a).map((l) => html`<option key=${l.id} value=${l.id}>${l.name}</option>`)}</select><//>
          <${AsyncBtn} sm kind="primary" icon="layers" busy=${busy} disabled=${!a || !b} onClick=${run}>${t('Vergelijken')}<//>
        </div>`}
      ${err && html`<${LoadError} error=${err} />`}
      ${res && html`<div class="stack" style="gap:10px">
        ${res.notes_nl && html`<p class="small muted" style="margin:0">${[].concat(res.notes_nl).join(' ')}</p>`}
        ${!bins.length ? html`<p class="small muted" style="margin:0">${t('Geen toerentalvak waar beide logs genoeg volgas-metingen hebben. Er is niets om te vergelijken.')}</p>` : html`
          <div class="chips" role="group" aria-label=${t('Waarde om te vergelijken')}>${cols.map((c) => html`<button key=${c} type="button" class="chip" aria-pressed=${String(c === col)} onClick=${() => setCol(c)}>${colName(c)}</button>`)}</div>
          <div style="overflow-x:auto"><table class="tbl small"><thead><tr><th>${t('Toerental')}</th><th>${t('Eerst')}</th><th>${t('Daarna')}</th><th>${t('Verschil')}</th></tr></thead>
            <tbody>${rows.map((x) => html`<tr key=${x.rpm}><td class="num">${x.rpm} tpm</td><td class="num">${f(x.a_mean)}</td><td class="num">${f(x.b_mean)}</td><td class="num"><b>${sign(x.delta)}</b></td></tr>`)}</tbody></table></div>`}
        ${(res.only_in_a || []).length > 0 && html`<p class="small muted" style="margin:0">${t('Alleen in het eerste log gemeten: {cols}.', { cols: res.only_in_a.map(colName).join(', ') })}</p>`}
        ${(res.only_in_b || []).length > 0 && html`<p class="small muted" style="margin:0">${t('Alleen in het tweede log gemeten: {cols}.', { cols: res.only_in_b.map(colName).join(', ') })}</p>`}
      </div>`}
    </div>
  <//>`;
}

export function LogsInOut() {
  const [n, setN] = useState(0);
  return html`<div class="stack"><${ImportCard} onImported=${() => setN((x) => x + 1)} /><${CompareCard} refreshKey=${n} /></div>`;
}
