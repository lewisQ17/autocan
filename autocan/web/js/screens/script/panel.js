// What belongs to one saved script: approval to send, test sequences, live values, own files and the step-by-step check.
import { html, useState, useEffect } from '../../lib.js';
import { useStore } from '../../store.js';
import { appState, get, post, del, attempt } from '../../api.js';
import { Card, Btn, AsyncBtn, Note, Status, Kv, Field, Disclosure } from '../../ui.js';
import { FileBtn } from '../export.js';
import { dateTime } from '../../format.js';
import { reportText, parseLines } from './logic.js';
import { t } from '../../i18n.js';

const base = (id) => `/api/v8/scripttools/scripts/${encodeURIComponent(id)}`;

function Approval({ info, dirty, onChange }) {
  const approve = async () => { await attempt(() => post(`${base(info.id)}/approve`, { hash: info.hash }), t('Versturen is goedgekeurd voor deze tekst.')); onChange(); };
  const revoke = async () => { await attempt(() => del(`${base(info.id)}/approve`), t('Goedkeuring ingetrokken.')); onChange(); };
  return html`<${Note} level=${info.approved ? 'ok' : 'warn'} title=${info.approved ? t('Dit script mag berichten versturen') : t('Dit script wil zelf berichten versturen')}>
    <div class="col" style="gap:8px">
      <span class="small">${t('De goedkeuring geldt voor precies deze tekst; elke wijziging trekt ze in. Elk bericht gaat daarna nog langs de beveiliging: zenden aan, noodstop, rijkritische berichten, comfortbus, snelheid en tempo.')}</span>
      ${(info.uses || []).map((u) => html`<${Disclosure} key=${u.id} summary=${html`<span class="small">${t('Dit hoort erbij: de functies uit {name}', { name: u.id })}</span>`}><pre class="prop-pre mono" style="white-space:pre-wrap;overflow-wrap:anywhere;max-height:260px;overflow:auto">${u.text}</pre><//>`)}
      <div>${info.approved ? html`<${AsyncBtn} sm onClick=${revoke}>${t('Trek in')}<//>`
        : html`<${AsyncBtn} sm icon="check" onClick=${approve} disabled=${dirty} why=${t('Bewaar de tekst eerst.')}>${t('Ik heb de tekst gelezen: keur goed')}<//>`}</div>
    </div>
  <//>`;
}

function Tests({ info, dirty }) {
  const [report, setReport] = useState(null);
  useEffect(() => { setReport(null); }, [info.id]);
  useEffect(() => {
    if (!report || !report.running) return undefined;
    const timer = setInterval(async () => {
      try { setReport(await get(`${base(info.id)}/test`)); } catch (e) { console.debug('testverslag niet geladen', e.message); }
    }, 700);
    return () => clearInterval(timer);
  }, [report && report.running]);
  const run = async (name) => { const r = await attempt(() => post(`${base(info.id)}/test`, { name })); if (r) setReport(r); };
  const save = () => {
    const words = { pass: t('GOED'), fail: t('FOUT'), passed: t('Geslaagd'), failed: t('Niet geslaagd'), line: t('regel'), note: t('Opmerking') };
    const url = URL.createObjectURL(new Blob([reportText(report, words, dateTime(report.started))], { type: 'text/plain' }));
    const a = Object.assign(document.createElement('a'), { href: url, download: `test-${info.id}.txt` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return html`<div class="col" style="gap:8px">
    <h3>${t('Tests')}</h3>
    <div class="row wrap">${info.tests.map((name) => html`<${AsyncBtn} sm icon="flask" key=${name} disabled=${dirty || (report && report.running)} why=${dirty ? t('Bewaar de tekst eerst.') : undefined} onClick=${() => run(name)}>${t('Voer "{naam}" uit', { naam: name })}<//>`)}</div>
    ${report && html`<div class="col" style="gap:4px" role="status">
      ${report.running ? html`<span class="small muted">${t('Test loopt…')}</span>`
        : html`<${Status} level=${report.passed ? 'ok' : 'crit'}>${report.passed ? t('Geslaagd') : t('Niet geslaagd')}<//>`}
      <ul class="small" style="margin:0;padding-left:18px">${(report.results || []).map((r, i) => html`<li key=${i}><b class=${r.ok ? 'c-ok' : 'c-crit'}>${r.ok ? t('GOED') : t('FOUT')}</b> ${r.what} <span class="faint num">${r.after_s} s</span></li>`)}
        ${(report.problems || []).map((p, i) => html`<li key=${`p${i}`} class="muted">${p}</li>`)}</ul>
      ${!report.running && html`<div><${Btn} sm kind="ghost" icon="download" onClick=${save}>${t('Verslag bewaren')}<//></div>`}
    </div>`}
  </div>`;
}

function Values({ info }) {
  const s = useStore(appState);
  const [data, setData] = useState(null);
  const running = !!(s && s.scripts && (s.scripts.enabled || []).includes(info.id));
  const load = async () => {
    try { setData(await get(`${base(info.id)}/values`)); } catch (e) { setData(null); console.debug('waarden niet geladen', e.message); }
  };
  useEffect(() => {
    load();
    if (!running) return undefined;
    const timer = setInterval(load, 1000);
    return () => clearInterval(timer);
  }, [info.id, info.hash, running]);
  if (!data) return null;
  const kept = Object.entries(data.kept || {});
  const live = Object.entries(data.variables || {}).filter(([k]) => !(k in (data.kept || {})));
  if (!kept.length && !live.length && !running) return null;
  const reset = async () => { const r = await attempt(() => post(`${base(info.id)}/values/reset`, {}), t('Bewaarde waarden staan terug op het begin.')); if (r) setData(r); };
  const pause = async () => { const r = await attempt(() => post(`${base(info.id)}/pause`, { on: !data.paused })); if (r) setData(r); };
  return html`<div class="col" style="gap:8px" id="script-values">
    <h3>${t('Waarden')}</h3>
    ${kept.length > 0 && html`<span class="tiny faint">${t('Blijft bewaard na een herstart')}</span><${Kv} items=${kept} />`}
    ${live.length > 0 && html`<span class="tiny faint">${t('Variabelen nu')}</span><${Kv} items=${live} />`}
    <div class="row wrap">
      ${kept.length > 0 && html`<${AsyncBtn} sm onClick=${reset}>${t('Zet terug op het begin')}<//>`}
      ${running && html`<${AsyncBtn} sm onClick=${pause}>${data.paused ? t('Hervat') : t('Pauzeer')}<//>`}
    </div>
  </div>`;
}

function Files({ info }) {
  const [items, setItems] = useState([]);
  const load = async () => { try { setItems((await get(`${base(info.id)}/files`)).items || []); } catch (e) { console.debug('bestanden niet geladen', e.message); } };
  useEffect(() => { load(); const timer = setInterval(load, 5000); return () => clearInterval(timer); }, [info.id]);
  if (!items.length) return null;
  const wipe = async () => { await attempt(() => del(`${base(info.id)}/files`), t('Bestanden gewist.')); load(); };
  return html`<div class="col" style="gap:8px">
    <h3>${t('Eigen bestanden')}</h3>
    <div class="row wrap">${items.map((f) => html`<${FileBtn} key=${f.name} path=${`${base(info.id)}/files/${f.name}`} name=${`${info.id}-${f.name}`} kind="ghost">${f.name} (${Math.ceil(f.bytes / 1024)} kB)<//>`)}
      <${AsyncBtn} sm kind="ghost" icon="trash" onClick=${wipe}>${t('Wis')}<//></div>
  </div>`;
}

function Debugger({ info, dirty, recording, breakpoints, onBreakpoints, onPaused }) {
  const [state, setState] = useState(null);
  const end = () => { setState(null); onPaused(null); };
  useEffect(() => { end(); }, [info.id, info.hash]);
  const show = (r) => { if (!r) return; setState(r); onPaused(r.done ? null : r.line); };
  const start = async () => show(await attempt(() => post('/api/v8/scripttools/debug', { id: info.id, breakpoints, ...(recording ? { recording } : {}) }, { timeout: 30000 })));
  const step = async (action) => {
    if (action === 'stop') { await attempt(() => post('/api/v8/scripttools/debug/step', { action })); end(); return; }
    show(await attempt(() => post('/api/v8/scripttools/debug/step', { action, breakpoints }, { timeout: 30000 })));
  };
  const open = state && !state.done;
  return html`<div class="col" style="gap:8px" id="script-debug">
    <h3>${t('Stap voor stap nakijken')}</h3>
    <span class="tiny faint">${t('Een droogtest die stopt. Tik op een regelnummer voor een onderbreekpunt, of typ de nummers hieronder. Er wordt niets verzonden.')}</span>
    <${Field} label=${t('Onderbreekpunten (regelnummers)')}><input class="inp" inputmode="numeric" value=${breakpoints.join(', ')} onChange=${(e) => onBreakpoints(parseLines(e.currentTarget.value))} /><//>
    <div class="row wrap">
      ${!open ? html`<${AsyncBtn} sm icon="flask" onClick=${start} disabled=${dirty} why=${t('Bewaar de tekst eerst.')}>${t('Start')}<//>`
        : html`<${AsyncBtn} sm onClick=${() => step('step')}>${t('Volgende regel')}<//>
          <${AsyncBtn} sm onClick=${() => step('continue')}>${t('Ga verder')}<//>
          <${AsyncBtn} sm kind="ghost" onClick=${() => step('stop')}>${t('Stop')}<//>`}
    </div>
    ${state && html`<div class="col" style="gap:6px" role="status">
      <span class="small">${state.done ? t('Klaar.') : t('Gepauzeerd voor regel {n}, na {s} s.', { n: state.line, s: state.offset_s })}</span>
      ${state.fault && html`<span class="c-crit small">${state.fault}</span>`}
      <${Kv} items=${Object.entries(state.variables || {})} />
      <ol class="dry">${(state.entries || []).slice(-12).map((it, i) => html`<li key=${i}><b>${it.kind}</b>: ${it.text}</li>`)}</ol>
    </div>`}
  </div>`;
}

export function ScriptPanel({ info, dirty, recording, breakpoints, onBreakpoints, onPaused, onChange }) {
  if (!info || info.valid === false) return null;
  return html`<${Card} title=${t('Bij dit script')} icon="code" id="script-panel">
    <div class="col" style="gap:16px">
      ${info.sends && html`<${Approval} info=${info} dirty=${dirty} onChange=${onChange} />`}
      ${(info.tests || []).length > 0 && html`<${Tests} info=${info} dirty=${dirty} />`}
      <${Values} info=${info} />
      <${Files} info=${info} />
      <${Debugger} info=${info} dirty=${dirty} recording=${recording} breakpoints=${breakpoints} onBreakpoints=${onBreakpoints} onPaused=${onPaused} />
    </div>
  <//>`;
}
