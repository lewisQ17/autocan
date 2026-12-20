// Tunen > Eerste test: guided, read-only first test on a real car + a shareable (redacted) report. Names are inline constants; the integrator
// moves them into names.js. Nothing here writes to the car; the backend refuses every non-read service (autocan/tune/pro/firsttest.py).
import { html, useState, useEffect } from '../../../lib.js';
import { Card, Btn, AsyncBtn, Note, Empty, Field } from '../../../ui.js';
import { get, post, UI_HEADER, ApiError, toast, errText } from '../../../api.js';
import { saveBlob } from '../../../widgets.js';

import { PRO_FIRSTTEST } from '../../../names.js';
import { t } from '../../../i18n.js';
const { STATUS_TEXT, VERDICT_TEXT, HONEST } = PRO_FIRSTTEST;
const P = '/api/tune/pro/firsttest';
const STATUS_LEVEL = { geslaagd: 'ok', mislukt: 'error', onbekend: 'warn', niet_gedaan: 'info' };
const token = () => { try { return document.querySelector('meta[name="autocan-ui-token"]')?.content || '1'; } catch { return '1'; } };
const val = (e) => e.currentTarget.value;
const num = (s) => { const n = Number(String(s).replace(',', '.')); return Number.isFinite(n) ? n : undefined; };

async function fetchText(path) {
  const res = await fetch(path, { cache: 'no-store', headers: { [UI_HEADER]: token() } });
  if (!res.ok) { let m = t('Ophalen lukte niet (fout {status}).', { status: res.status }); try { m = JSON.parse(await res.text()).error || m; } catch { /* generic */ } throw new ApiError(m, 'internal', res.status); }
  return res.text();
}
const act = async (fn, ok) => { try { const r = await fn(); if (ok) toast('ok', ok); return r; } catch (e) { toast('error', errText(e)); return null; } };

function StepCard({ step, result, current, busy, onRun, opts, setOpts }) {
  const st = result ? result.status : 'niet_gedaan';
  const running = current && current.step === step.id;
  const pct = running && current.total_s ? Math.min(100, Math.round((100 * (current.elapsed_s || 0)) / current.total_s)) : null;
  const o = opts[step.id] || {};
  const set = (k, v) => setOpts({ ...opts, [step.id]: { ...o, [k]: v } });
  return html`<${Card} title=${step.title} sub=${`${t(STATUS_TEXT[st])}${result && result.attention ? ` - ${t('let op')}` : ''}`}>
    <div class="small muted">${step.what}</div>
    <div class="small muted">${t('Nodig: {nodig}. Duur: ongeveer {s} s.', { nodig: step.needs, s: step.seconds })}</div>
    ${step.id === 'mfr_dids' && html`<${Field} label=${t('DID\'s (hex, gescheiden door komma)')}><input class="inp" placeholder=${t('bv. F190, 1A2B')} value=${o.dids || ''} onInput=${(e) => set('dids', val(e))} /><//>`}
    ${(step.id === 'idle_log' || step.id === 'drive_log') && html`<${Field} label=${t('Duur (seconden)')}><input class="inp" inputmode="numeric" placeholder=${String(step.seconds)} value=${o.seconds || ''} onInput=${(e) => set('seconds', val(e))} /><//>`}
    ${step.id === 'buses' && html`<label class="row" style="gap:6px"><input type="checkbox" checked=${o.autobaud !== false} onChange=${(e) => set('autobaud', e.currentTarget.checked)} /> ${t('Bij een stil kanaal andere bitrates proberen (alleen luisteren, daarna terugzetten)')}</label>`}
    ${running && html`<div class="small" role="status">${t('Bezig')}${pct !== null ? ` (${pct}%)` : ''}...</div>`}
    <div class="row wrap" style="gap:8px">
      <${AsyncBtn} sm onClick=${() => onRun(step.id)} disabled=${busy}>${result ? t('Opnieuw') : t('Start')}<//>
    </div>
    ${result && html`<${Note} level=${STATUS_LEVEL[st]} title=${result.summary}>
      <ul>${(result.evidence || []).map((e, i) => html`<li key=${i} class="small">${e}</li>`)}</ul>
    <//>`}
  <//>`;
}

export default function FirstTest() {
  const [status, setStatus] = useState(null);
  const [runId, setRunId] = useState(null);
  const [run, setRun] = useState(null);
  const [opts, setOpts] = useState({});
  const [label, setLabel] = useState('');
  const [gps, setGps] = useState(false);
  const [report, setReport] = useState(null);
  const [error, setError] = useState(null);

  const load = () => get(`${P}/status`).then(setStatus).catch((e) => setError(errText(e)));
  useEffect(() => { load(); }, []);
  useEffect(() => {
    if (!runId) return undefined;
    let on = true;
    const tick = () => get(`${P}/runs/${runId}`).then((r) => on && setRun(r)).catch((e) => on && setError(errText(e)));
    tick();
    const timer = setInterval(tick, 1500);
    return () => { on = false; clearInterval(timer); };
  }, [runId]);

  const create = () => act(async () => { const r = await post(`${P}/runs`, { label, include_gps: gps }); setRunId(r.id); setRun(r); setReport(null); });
  const bodyFor = (id) => {
    const o = opts[id] || {};
    if (id === 'mfr_dids') return { dids: String(o.dids || '').split(/[\s,;]+/).filter(Boolean) };
    if (id === 'idle_log' || id === 'drive_log') return o.seconds ? { seconds: num(o.seconds) } : {};
    if (id === 'buses') return { autobaud: o.autobaud !== false };
    return {};
  };
  const runStep = (id) => act(() => post(`${P}/runs/${runId}/steps/${id}`, bodyFor(id)));
  const cancel = () => act(() => post(`${P}/runs/${runId}/cancel`, {}));
  const makeReport = () => act(async () => { setReport(await get(`${P}/runs/${runId}/report${gps ? '?gps=1' : ''}`)); });
  const save = () => act(() => post(`${P}/runs/${runId}/save`, { gps }), t('Rapport opgeslagen op deze computer.'));
  const download = async (kind) => {
    try {
      const q = `?format=${kind === 'json' ? 'json' : 'markdown'}${gps ? '&gps=1' : ''}`;
      const text = await fetchText(`${P}/runs/${runId}/report${q}`);
      saveBlob(new Blob([text], { type: kind === 'json' ? 'application/json' : 'text/markdown' }), `autocan-eerste-test-${runId}.${kind === 'json' ? 'json' : 'md'}`);
    } catch (e) { toast('error', errText(e)); }
  };
  const copy = async () => { try { await navigator.clipboard.writeText(report.markdown); toast('ok', t('Rapport gekopieerd.')); } catch { toast('error', t('Kopieren lukte niet; gebruik Downloaden.')); } };

  if (error && !status) return html`<${Note} level="warn" title=${t('Laden mislukt')}>${error}<//>`;
  if (!status) return html`<${Empty} title=${t('Laden...')} />`;
  const busy = !!(run && run.current) || status.busy;
  const results = (run && run.results) || {};
  return html`<div class="stack" style="gap:12px">
    <${Note} level="info" title=${t('Eerste test op je auto')}>${t(HONEST)}<//>
    ${!status.connected && html`<${Note} level="warn" title=${t('Geen adapter verbonden')}>${t('Verbind eerst met je adapter (Verbinden-scherm). Zonder verbinding kunnen de meeste stappen niets meten.')}<//>`}
    ${!runId ? html`<${Card} title=${t('Nieuwe test')} icon="check">
      <${Field} label=${t('Naam of notitie (optioneel)')}><input class="inp" maxlength="80" value=${label} onInput=${(e) => setLabel(val(e))} /><//>
      <label class="row" style="gap:6px"><input type="checkbox" checked=${gps} onChange=${(e) => setGps(e.currentTarget.checked)} /> ${t('Locatie in het rapport opnemen (alleen als AutoCAN een locatiebron heeft; standaard uit)')}</label>
      <${AsyncBtn} onClick=${create}>${t('Start de eerste test')}<//>
      ${status.saved.length > 0 && html`<div class="small muted">${t('Eerder opgeslagen rapporten: {lijst}', { lijst: status.saved.map((s) => `${s.id} (${s.verdict})`).join(', ') })}</div>`}
    <//>` : html`<div class="stack" style="gap:12px">
      ${run && html`<${Note} level=${STATUS_LEVEL[run.overall.verdict] || 'info'} title=${VERDICT_TEXT[run.overall.verdict] ? t(VERDICT_TEXT[run.overall.verdict]) : run.overall.verdict}>
        Geslaagd ${run.overall.counts.geslaagd}, mislukt ${run.overall.counts.mislukt}, onbekend ${run.overall.counts.onbekend}. ${run.simulator ? 'Dit is de SIMULATOR: de uitkomst zegt niets over een echte auto.' : ''}
        ${busy && html` <${Btn} sm onClick=${cancel}>${t('Stop de lopende stap')}<//>`}
      <//>`}
      ${status.steps.map((s) => html`<${StepCard} key=${s.id} step=${s} result=${results[s.id]} current=${run && run.current} busy=${busy} onRun=${runStep} opts=${opts} setOpts=${setOpts} />`)}
      <${Card} title=${t('Rapport om te delen')} icon="doc">
        <div class="small muted">${t('Het chassisnummer is deels afgeschermd, serienummers en adapteradres zijn verborgen en er staat geen locatie in tenzij je die zelf aanzette.')}</div>
        <div class="row wrap" style="gap:8px">
          <${AsyncBtn} sm onClick=${makeReport}>${t('Rapport tonen')}<//>
          <${Btn} sm onClick=${() => download('markdown')}>${t('Downloaden (.md)')}<//>
          <${Btn} sm onClick=${() => download('json')}>${t('Downloaden (.json)')}<//>
          <${AsyncBtn} sm onClick=${save}>${t('Opslaan op deze computer')}<//>
          ${report && html`<${Btn} sm onClick=${copy}>${t('Kopieren')}<//>`}
        </div>
        ${report && html`<pre class="small" style="white-space:pre-wrap;max-height:420px;overflow:auto">${report.markdown}</pre>`}
      <//>
      <${Btn} sm onClick=${() => { setRunId(null); setRun(null); setReport(null); load(); }}>${t('Nieuwe test beginnen')}<//>
    </div>`}
  </div>`;
}
export { FirstTest };
