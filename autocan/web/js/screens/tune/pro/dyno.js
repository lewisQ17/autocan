// Tunen > Dyno: virtual dyno from a log (with correction, grade, coast-down fit) and an overlay with an imported dyno sheet.
// ESTIMATE only. Backend: autocan/tune/pro/dyno.py. Names live in names.js.
import { html, useState, useEffect } from '../../../lib.js';
import { Card, Btn, AsyncBtn, Note, Field, Empty, Disclosure, useConfirm } from '../../../ui.js';
import { get, post, del, api, toast, errText } from '../../../api.js';
import { PickFile } from '../../export.js';

import { PRO_DYNO } from '../../../names.js';
import { t } from '../../../i18n.js';
const { N } = PRO_DYNO;
const P = '/api/tune/pro/dyno';
const num = (v, d = 0) => (typeof v === 'number' ? v.toFixed(d).replace('.', ',') : '–');
const val = (e) => e.currentTarget.value;

function Curve({ rows, a, b, label }) {
  if (!rows.length) return null;
  const xs = rows.map((r) => r.rpm), all = rows.flatMap((r) => [r[a], r[b]]).filter((v) => typeof v === 'number');
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y1 = Math.max(...all, 1);
  const path = (k) => rows.filter((r) => typeof r[k] === 'number').map((r, i) => `${i ? 'L' : 'M'}${(((r.rpm - x0) / (x1 - x0 || 1)) * 100).toFixed(1)} ${(40 - (r[k] / y1) * 38).toFixed(1)}`).join('');
  return html`<svg viewBox="0 0 100 40" preserveAspectRatio="none" role="img" aria-label=${label} style="width:100%;height:120px">
    <path d=${path(a)} fill="none" stroke="var(--accent)" stroke-width="1.6" vector-effect="non-scaling-stroke" />
    <path d=${path(b)} fill="none" stroke="var(--muted, #888)" stroke-width="1.4" stroke-dasharray="3 2" vector-effect="non-scaling-stroke" /></svg>`;
}

export function DynoPanel() {
  const [logs, setLogs] = useState([]);
  const [f, setF] = useState({ log: '', weight_kg: '', grade_pct: '', std: 'none', t_c: '20', p_kpa: '101.3', rh_pct: '50' });
  const [run, setRun] = useState(null);
  const [sheets, setSheets] = useState([]);
  const [sheet, setSheet] = useState({ id: '', basis: 'wiel' });
  const [ov, setOv] = useState(null);
  const [runs, setRuns] = useState([]);
  const [runName, setRunName] = useState('');
  const [pair, setPair] = useState({ a: '', b: '' });
  const [avg, setAvg] = useState(null);
  const [road, setRoad] = useState(null);
  const [map, setMap] = useState({ rpm: '', power: '', torque: '', power_unit: '', torque_unit: '' });
  const [ask, dialog] = useConfirm();
  const loadRuns = () => get(`${P}/runs`).then((r) => setRuns(r.items || [])).catch(() => {});
  const loadSheets = () => get(`${P}/sheets`).then((r) => setSheets(r.items || [])).catch(() => {});
  useEffect(() => { get('/api/tune/logs').then((r) => setLogs(r.items || [])).catch(() => {}); loadSheets(); loadRuns(); }, []);
  const dec = (x) => Number(String(x).replace(',', '.'));
  const body = () => ({ log: f.log, weight_kg: dec(f.weight_kg), ...(f.grade_pct ? { grade_pct: dec(f.grade_pct) } : {}),
    ...(f.cda_m2 ? { cda_m2: dec(f.cda_m2) } : {}), ...(f.crr ? { crr: dec(f.crr) } : {}),
    std: f.std, ...(f.std !== 'none' ? { env: { t_c: dec(f.t_c), p_kpa: dec(f.p_kpa), rh_pct: dec(f.rh_pct) } } : {}) });
  const analyze = () => post(`${P}/analyze`, body()).then((r) => { setRun(r); setOv(null); }).catch((e) => toast('error', errText(e)));
  const save = () => post(`${P}/analyze`, { ...body(), save: true, name: runName.trim() }).then(() => { toast('ok', t('Run bewaard.')); setRunName(''); loadRuns(); }).catch((e) => toast('error', errText(e)));
  const roadload = () => post(`${P}/roadload`, { log: f.log, weight_kg: dec(f.weight_kg) }).then(setRoad).catch((e) => toast('error', errText(e)));
  const average = () => post(`${P}/average`, pair).then(setAvg).catch((e) => toast('error', errText(e)));
  const dropRun = async (r) => {
    if (await ask({ title: t('Run "{naam}" wissen?', { naam: r.name || r.id }), danger: true, confirmText: t('Wissen'), body: html`<p>${t('De bewaarde run verdwijnt. De log zelf blijft.')}</p>` }))
      await del(`${P}/runs/${r.id}`).then(() => { toast('ok', t('Run gewist.')); loadRuns(); setAvg(null); }).catch((e) => toast('error', errText(e)));
  };
  const dropSheet = async () => {
    const s = sheets.find((x) => x.id === sheet.id);
    if (s && await ask({ title: t('Blad "{naam}" wissen?', { naam: s.name }), danger: true, confirmText: t('Wissen'), body: html`<p>${t('Het ingelezen rollenbankblad verdwijnt uit AutoCAN. Je CSV-bestand blijft waar het stond.')}</p>` }))
      await del(`${P}/sheets/${s.id}`).then(() => { toast('ok', t('Blad gewist.')); setSheet({ ...sheet, id: '' }); setOv(null); loadSheets(); }).catch((e) => toast('error', errText(e)));
  };
  const upload = (file) => {
    const fd = new FormData(); fd.append('file', file); fd.append('name', file.name.replace(/\.[a-z0-9]+$/i, '')); fd.append('basis', sheet.basis);
    const mapping = Object.fromEntries(['rpm', 'power', 'torque'].filter((k) => map[k].trim()).map((k) => [k, map[k].trim()]));
    const units = Object.fromEntries([['power', map.power_unit], ['torque', map.torque_unit]].filter(([, u]) => u));
    if (Object.keys(mapping).length) fd.append('mapping', JSON.stringify(mapping));
    if (Object.keys(units).length) fd.append('units', JSON.stringify(units));
    return api(`${P}/sheets`, { method: 'POST', form: fd }).then((s) => { setSheets((o) => [...o, s]); setSheet((o) => ({ ...o, id: s.id })); toast('ok', t('Blad ingelezen.')); }).catch((e) => toast('error', `${errText(e)} ${t('Kies eventueel zelf de kolommen.')}`));
  };
  const overlay = () => post(`${P}/overlay`, { sheet: sheet.id, basis: sheet.basis, corrected: f.std !== 'none', ...body() }).then(setOv).catch((e) => toast('error', errText(e)));
  return html`<${Card} title=${t(N.title)} icon="gauge" sub=${t(N.sub)} id="tn-dyno-pro">
    <div class="stack" data-tune-dyno-pro>
      ${dialog}
      <${Note} level="warn" title=${t('Dit is een schatting')}>${t(N.est)}<//>
      <${Field} label=${t('Log met een optrekrun')}><select class="inp" value=${f.log} onChange=${(e) => setF({ ...f, log: val(e) })} aria-label=${t('Log')}>
        <option value="">${t('Kies een log')}</option>${logs.map((l) => html`<option key=${l.id} value=${l.id}>${l.name || l.id}</option>`)}</select><//>
      <div class="row wrap" style="gap:8px">
        <${Field} label=${t('Gewicht (kg)')}><input class="inp" inputmode="decimal" value=${f.weight_kg} onInput=${(e) => setF({ ...f, weight_kg: val(e) })} aria-label=${t('Gewicht')} /><//>
        <${Field} label=${t('Helling (%)')} help=${t('Leeg = vlak')}><input class="inp" inputmode="decimal" value=${f.grade_pct} onInput=${(e) => setF({ ...f, grade_pct: val(e) })} aria-label=${t('Helling')} /><//>
        <${Field} label=${t('Correctie')}><select class="inp" value=${f.std} onChange=${(e) => setF({ ...f, std: val(e) })} aria-label=${t('Correctienorm')}>
          <option value="none">${t('Geen')}</option><option value="j1349">SAE J1349</option><option value="din70020">DIN 70020</option></select><//>
      </div>
      ${f.std !== 'none' && html`<div class="row wrap" style="gap:8px">
        <${Field} label=${t('Lucht (°C)')}><input class="inp" value=${f.t_c} onInput=${(e) => setF({ ...f, t_c: val(e) })} aria-label=${t('Temperatuur')} /><//>
        <${Field} label=${t('Druk (kPa)')}><input class="inp" value=${f.p_kpa} onInput=${(e) => setF({ ...f, p_kpa: val(e) })} aria-label=${t('Luchtdruk')} /><//>
        <${Field} label=${t('Vocht (%)')}><input class="inp" value=${f.rh_pct} onInput=${(e) => setF({ ...f, rh_pct: val(e) })} aria-label=${t('Vochtigheid')} /><//></div>`}
      <${Disclosure} summary=${t('Rol- en luchtweerstand (uitrollen)')}>
        <div class="stack" style="gap:8px" data-dyno-roadload>
          <p class="small muted" style="margin:0">${t('Kies een log waarin je in vrijloop (koppeling in, vlak, windstil) uitrolt. AutoCAN schat daaruit de rolweerstand en de luchtweerstand. Leeg = vaste standaardwaarden.')}</p>
          <div class="row wrap" style="gap:8px;align-items:end">
            <${Field} label=${t('Luchtweerstand CdA (m²)')}><input class="inp num" inputmode="decimal" value=${f.cda_m2 || ''} onInput=${(e) => setF({ ...f, cda_m2: val(e) })} aria-label=${t('CdA')} /><//>
            <${Field} label=${t('Rolweerstand Crr')}><input class="inp num" inputmode="decimal" value=${f.crr || ''} onInput=${(e) => setF({ ...f, crr: val(e) })} aria-label=${t('Crr')} /><//>
            <${AsyncBtn} onClick=${roadload} disabled=${!f.log || !f.weight_kg}>${t('Schat uit uitrollen')}<//>
          </div>
          ${road && html`<p class="small" style="margin:0">${t('CdA {cda} m², Crr {crr} uit {n} punten ({label}).', { cda: num(road.cda_m2, 2), crr: num(road.crr, 4), n: road.points, label: road.label_nl })}
            <${Btn} sm kind="ghost" onClick=${() => setF({ ...f, cda_m2: String(road.cda_m2), crr: String(road.crr) })}>${t('Gebruik deze waarden')}<//></p>
            ${(road.warnings_nl || []).map((w, i) => html`<div class="small muted" key=${i}>${w}</div>`)}`}
        </div>
      <//>
      <${AsyncBtn} onClick=${analyze} disabled=${!f.log || !f.weight_kg}>${t('Schat vermogen')}<//>
      ${run && html`<div data-dyno-result><p style="margin:0"><b>${num(run.peak.kw_engine_corr)} kW</b> ${t('({pk} pk) bij {rpm} tpm · correctie {cf} · kwaliteit {q}', { pk: num(run.peak.pk_corr), rpm: num(run.peak.rpm), cf: num(run.correction.cf, 3), q: run.quality })}</p>
        <${Curve} rows=${run.curve} a="kw_engine_corr" b="kw_wheel_corr" label=${t('Vermogen per toerental')} />
        ${(run.warnings_nl || []).map((w, i) => html`<div class="small muted" key=${i}>${w}</div>`)}
        <div class="row wrap" style="gap:8px;align-items:end;margin-top:6px">
          <${Field} label=${t('Naam voor deze run')}><input class="inp" value=${runName} onInput=${(e) => setRunName(val(e))} placeholder=${t('bijv. heen, 3e versnelling')} /><//>
          <${AsyncBtn} sm onClick=${save}>${t('Run bewaren')}<//>
        </div></div>`}
      <div class="sec-h" style="margin:8px 0 0">${t('Bewaarde runs')}</div>
      ${runs.length ? html`<ul class="small" style="margin:0;padding-left:18px" data-dyno-runs>${runs.map((r) => html`<li key=${r.id}>${r.name || r.id}: ${t('{kw} kW bij {rpm} tpm', { kw: num(r.peak && r.peak.kw_engine_corr), rpm: num(r.peak && r.peak.rpm) })} · ${r.quality}
          <${Btn} sm kind="ghost" onClick=${() => dropRun(r)} label=${t('Run {naam} wissen', { naam: r.name || r.id })}>${t('Wissen')}<//></li>`)}</ul>
        <div class="row wrap" style="gap:8px;align-items:end">
          ${['a', 'b'].map((k) => html`<${Field} key=${k} label=${k === 'a' ? t('Run heen') : t('Run terug')}><select class="inp" value=${pair[k]} onChange=${(e) => setPair({ ...pair, [k]: val(e) })}>
            <option value="">${t('Kies')}</option>${runs.map((r) => html`<option key=${r.id} value=${r.id}>${r.name || r.id}</option>`)}</select><//>`)}
          <${AsyncBtn} onClick=${average} disabled=${!pair.a || !pair.b || pair.a === pair.b}>${t('Gemiddelde van twee runs')}<//>
        </div>
        <p class="small muted" style="margin:0">${t('Twee runs in tegengestelde richting op dezelfde weg: wind en helling vallen grotendeels weg.')}</p>
        ${avg && html`<div data-dyno-average><p style="margin:0"><b>${num(avg.peak.kw_engine_corr)} kW</b> ${t('({pk} pk) bij {rpm} tpm', { pk: num(avg.peak.pk_corr), rpm: num(avg.peak.rpm) })} · ${avg.source}</p>
          ${(avg.warnings_nl || []).map((w, i) => html`<div class="small muted" key=${i}>${w}</div>`)}</div>`}`
        : html`<p class="small muted" style="margin:0">${t('Nog geen bewaarde runs. Schat eerst een run en bewaar hem.')}</p>`}
      <div class="sec-h" style="margin:8px 0 0">${t('Rollenbankblad erover leggen')}</div>
      <p class="small muted" style="margin:0">${t(N.vendor)}</p>
      <div class="row wrap" style="gap:8px;align-items:end">
        <${Field} label=${t('Het blad toont')}><select class="inp" value=${sheet.basis} onChange=${(e) => setSheet({ ...sheet, basis: val(e) })} aria-label=${t('Basis van het blad')}>
          <option value="wiel">${t('Wielvermogen')}</option><option value="motor">${t('Motorvermogen')}</option></select><//>
        <${PickFile} accept=".csv,.txt" onFile=${upload}>${t('CSV kiezen')}<//>
        <${Field} label=${t('Ingelezen blad')}><select class="inp" value=${sheet.id} onChange=${(e) => setSheet({ ...sheet, id: val(e) })} aria-label=${t('Blad')}>
          <option value="">${t('Kies')}</option>${sheets.map((s) => html`<option key=${s.id} value=${s.id}>${s.name} (${num(s.peak_kw)} kW)</option>`)}</select><//>
        <${AsyncBtn} onClick=${overlay} disabled=${!sheet.id || !f.log || !f.weight_kg}>${t('Vergelijk')}<//>
        <${Btn} kind="ghost" onClick=${dropSheet} disabled=${!sheet.id}>${t('Blad wissen')}<//>
      </div>
      <${Disclosure} summary=${t('Kolommen zelf kiezen (als het blad niet herkend wordt)')}>
        <div class="row wrap" style="gap:8px" data-dyno-mapping>
          ${[['rpm', t('Kolom toerental')], ['power', t('Kolom vermogen')], ['torque', t('Kolom koppel')]].map(([k, l]) => html`<${Field} key=${k} label=${l}><input class="inp" value=${map[k]} onInput=${(e) => setMap({ ...map, [k]: val(e) })} placeholder=${t('kopregel zoals in het bestand')} /><//>`)}
          <${Field} label=${t('Eenheid vermogen')}><select class="inp" value=${map.power_unit} onChange=${(e) => setMap({ ...map, power_unit: val(e) })}><option value="">${t('Uit de kop')}</option><option value="kW">kW</option><option value="PS">PS/pk</option><option value="hp">hp</option></select><//>
          <${Field} label=${t('Eenheid koppel')}><select class="inp" value=${map.torque_unit} onChange=${(e) => setMap({ ...map, torque_unit: val(e) })}><option value="">${t('Uit de kop')}</option><option value="Nm">Nm</option><option value="lbft">lb-ft</option></select><//>
        </div>
        <p class="small muted" style="margin:4px 0 0">${t('Daarna opnieuw een CSV kiezen. Een vermogenskolom zonder eenheid raadt AutoCAN nooit.')}</p>
      <//>
      ${sheets.length === 0 && html`<${Empty} icon="info" title=${t('Nog geen blad ingelezen')} />`}
      ${ov && html`<div data-dyno-overlay><p style="margin:0">${ov.text_nl}</p>
        <${Curve} rows=${ov.rows} a="virtual_kw" b="sheet_kw" label=${t('Virtueel en blad')} />
        ${(ov.warnings_nl || []).map((w, i) => html`<div class="small muted" key=${i}>${w}</div>`)}</div>`}
    </div><//>`;
}
export default DynoPanel;
