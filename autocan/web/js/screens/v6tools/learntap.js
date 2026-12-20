// Leren via de meekijkkabel: AutoCAN LUISTERT alleen. Stappen: kabel + tool kiezen -> opnemen met markeringen -> transacties
// -> stuk kiezen -> concept met weigeringen -> bevestigen. Backend: service/taplearn.py.
import { html, useState, useEffect } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { t } from '../../i18n.js';
import { StatusMark } from '../../shell/marks.js';
import { api, useGet, Sec, PageHead, Err, useAction, when, refreshTree } from './common.js';
import { txLabel, pickRange, learnStage } from './model.js';

const TOOLS = ['AlfaOBD', 'Multiecuscan', 'wiTECH', 'ABRITES', 'Ander programma'];   // 'Ander programma' is shown via t()

function Recipes({ reload }) {
  const { data, err, reload: again } = useGet('/api/v6/learn/recipes', [reload]);
  const act = useAction();
  const items = (data && data.items) || [];
  return html`<div>
    <${Sec} title=${t('Mijn eigen recepten')} />
    <${Err} e=${err || act.err} />
    ${!items.length && html`<p class="b-empty">${t('Nog geen eigen recepten. Neem hierboven iets op.')}</p>`}
    <table class="b-t"><tbody>${items.map((r) => html`<tr key=${r.id}>
      <td>${r.name_nl}</td><td class="d">${r.tested_by_owner ? t('uitgeprobeerd') : t('nog niet uitgeprobeerd')}</td>
      <td class="r"><a class="b-btn" href=${`#service?recipe=${r.id}`}>${t('Openen')}</a>
        <button class="b-btn danger" disabled=${act.busy} onClick=${() => act.run(async () => { await api.del(`/api/v6/learn/recipes/${r.id}`); again(); refreshTree(); })}>${t('Verwijderen')}</button></td></tr>`)}</tbody></table>
  </div>`;
}

export function LearnTapScreen() {
  const status = useGet('/api/v6/learn/tap/status');
  const traces = useGet('/api/v6/learn/traces');
  const act = useAction();
  const [bus, setBus] = useState(0);
  const [tool, setTool] = useState(TOOLS[0]);
  const [label, setLabel] = useState('');
  const [mark, setMark] = useState('');
  const [trace, setTrace] = useState(null);
  const [a, setA] = useState(null);
  const [b, setB] = useState(null);
  const [name, setName] = useState('');
  const [kind, setKind] = useState('actuator');
  const [draft, setDraft] = useState(null);
  const [bump, setBump] = useState(0);
  const st = status.data;
  const range = pickRange(a, b);
  const stage = learnStage({ status: st, traceId: trace && trace.id, picked: range });

  useEffect(() => {
    if (!(st && st.active)) return undefined;
    const iv = setInterval(status.reload, 1500);
    return () => clearInterval(iv);
  }, [st && st.active]);

  useProps({
    title: t('Leren via de meekijkkabel'),
    explain_nl: t('AutoCAN luistert alleen mee terwijl een ander programma (zoals AlfaOBD) iets doet op jouw eigen auto. Het verstuurt zelf niets. Uit wat het hoort maakt AutoCAN een concept-recept. Jij kijkt het na en bevestigt. De eerste keer vraagt AutoCAN nog een extra bevestiging. Geheime sleutelgegevens worden nooit bewaard.'),
    groups: [{ h: t('Opname'), rows: [[t('Stap'), { opnemen: t('opnemen'), kiezen: t('kiezen'), concept: t('concept'), selecteren: t('selecteren') }[stage] || stage], [t('Transacties'), st ? String(st.transactions) : '0'], [t('Markeringen'), st ? String(st.marks) : '0']] }],
  }, [stage, st && st.transactions]);

  const start = () => act.run(async () => { await api.post('/api/v6/learn/tap/start', { bus: Number(bus), tool_nl: tool, label_nl: label }); status.reload(); });
  const stop = () => act.run(async () => {
    const r = await api.post('/api/v6/learn/tap/stop', {});
    status.reload(); traces.reload();
    const tr = await api.get(`/api/v6/learn/traces/${r.trace_id}`);
    setTrace(tr); setA(null); setB(null); setDraft(null);
  });
  const open = (id) => act.run(async () => { setTrace(await api.get(`/api/v6/learn/traces/${id}`)); setA(null); setB(null); setDraft(null); });
  const click = (seq) => { if (a == null || (a != null && b != null)) { setA(seq); setB(null); } else setB(seq); setDraft(null); };
  const makeDraft = () => act.run(async () => setDraft(await api.post(`/api/v6/learn/traces/${trace.id}/draft`,
    { from_seq: range.from, to_seq: range.to, name_nl: name, kind })));
  const confirm = () => act.run(async () => { await api.post(`/api/v6/learn/drafts/${draft.draft_id}/confirm`, {}); setDraft(null); setBump((n) => n + 1); refreshTree(); });

  return html`<div class="b-scroll v6t">
    <${PageHead} title=${t('Meekijken en leren')} sub=${t('Neem op wat een ander diagnoseprogramma met je auto doet en bewaar dat als eigen recept.')} />
    <p class="b-note info">${t('AutoCAN luistert alleen. Sluit de meekijkkabel aan, start het andere programma pas als de opname loopt.')}</p>
    <${Err} e=${act.err || status.err} />
    ${!(st && st.active) && html`<div class="b-ff v6t-form">
      <label class="b-field">${t('Bus')} <input type="number" min="0" max="15" value=${bus} onInput=${(e) => setBus(e.target.value)} /></label>
      <label class="b-field">${t('Programma')} <select value=${tool} onChange=${(e) => setTool(e.target.value)}>${TOOLS.map((tl) => html`<option value=${tl}>${tl === 'Ander programma' ? t('Ander programma') : tl}</option>`)}</select></label>
      <label class="b-field">${t('Naam van de opname')} <input value=${label} placeholder=${t('bijv. Servicemodus rem')} onInput=${(e) => setLabel(e.target.value)} /></label>
      <button class="b-btn pri" disabled=${act.busy || !label.trim()} onClick=${start}>${t('Opname starten')}</button></div>`}
    ${st && st.active && html`<div class="b-ff">
      <span><${StatusMark} kind="run" label=${t('Opname loopt')} /> ${t('{label} met {tool}: {n} transacties', { label: st.label_nl, tool: st.tool_nl, n: st.transactions })}</span>
      <input value=${mark} placeholder=${t('Markering, bijv. nu druk ik op Start')} onInput=${(e) => setMark(e.target.value)} />
      <button class="b-btn" disabled=${!mark.trim()} onClick=${() => act.run(async () => { await api.post('/api/v6/learn/tap/mark', { label_nl: mark }); setMark(''); status.reload(); })}>${t('Markering zetten')}</button>
      <button class="b-btn danger" onClick=${stop}>${t('Opname stoppen')}</button></div>`}
    ${!(st && st.active) && html`<div><${Sec} title=${t('Eerdere opnames')} />
      <table class="b-t"><tbody>${((traces.data && traces.data.items) || []).map((x) => html`<tr key=${x.id}
        class=${trace && trace.id === x.id ? 'on' : ''} onClick=${() => open(x.id)}><td>${x.label_nl}</td><td class="d">${x.tool_nl}</td><td class="d">${when(x.started)}</td><td class="num">${x.transactions}</td></tr>`)}</tbody></table></div>`}
    ${trace && html`<div><${Sec} title=${t('Transacties: {label}', { label: trace.label_nl })} />
      <p class="b-note info">${t('Klik op het eerste en daarna op het laatste stuk dat je wilt bewaren. Gekozen: {keuze}.', { keuze: range.from == null ? t('niets') : t('{van} t/m {tot}', { van: range.from, tot: range.to }) })}</p>
      <div class="b-scroll tx-list"><table class="b-t"><tbody>${trace.transactions.map((x) => html`<tr key=${x.seq}
        class=${range.from != null && x.seq >= range.from && x.seq <= range.to ? 'on' : ''} onClick=${() => click(x.seq)}>
        <td class="num">${x.seq}</td><td class="m">${txLabel(x)}</td><td class="m d">${x.resp_hex || t('geen antwoord')}</td></tr>`)}</tbody></table></div>
      ${trace.marks.length > 0 && html`<p class="d">${t('Markeringen: {lijst}', { lijst: trace.marks.map((m) => m.label_nl).join(' / ') })}</p>`}
      ${range.from != null && html`<div class="b-ff">
        <label class="b-field">${t('Naam')} <input value=${name} onInput=${(e) => setName(e.target.value)} placeholder=${t('bijv. Gaspedaal kalibreren')} /></label>
        <label class="b-field">${t('Soort')} <select value=${kind} onChange=${(e) => setKind(e.target.value)}><option value="actuator">${t('Actuatortest')}</option><option value="service">${t('Servicefunctie')}</option></select></label>
        <button class="b-btn pri" disabled=${act.busy || name.trim().length < 3} onClick=${makeDraft}>${t('Concept maken')}</button></div>`}</div>`}
    ${draft && html`<div><${Sec} title=${t('Concept-recept')} />
      ${draft.problems_nl.length > 0 ? html`<div class="b-note err" role="alert"><b>${t('Dit concept kan niet worden bewaard:')}</b><ul>${draft.problems_nl.map((p) => html`<li>${p}</li>`)}</ul></div>`
    : html`<div class="b-note ok">${t('Geen bezwaren. Controleer de stappen en bevestig.')}</div>`}
      <ol class="b-steps">${draft.recipe.steps.map((s) => html`<li key=${s.id}>${s.type}${s.did ? ` ${s.did}` : ''}${s.rid ? ` ${s.rid}` : ''}${s.text_nl ? `: ${s.text_nl}` : ''}</li>`)}</ol>
      <p class="d">${t('Module: {module} - maximaal {s} s - {sleutel}. Het eerste gebruik vraagt een extra bevestiging.', { module: draft.recipe.module.names[0], s: draft.recipe.max_seconds, sleutel: draft.recipe.security.needs_key_file ? t('vraagt jouw eigen sleutelbestand') : t('geen sleutelbestand nodig') })}</p>
      <button class="b-btn pri" disabled=${act.busy || draft.problems_nl.length > 0} onClick=${confirm}>${t('Bevestigen en bewaren')}</button></div>`}
    <${Recipes} reload=${bump} />
  </div>`;
}
