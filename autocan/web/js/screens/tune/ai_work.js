// Tunen > AI > proposals and werkboek. A proposal is data that an outside agent prepared (backend: signed proposals.json); only this page can apply it,
// through the same human route as a manual edit (POST /api/tune/apply). The werkboek is the append-only notebook of one tuning goal.
import { html, useState, useEffect } from '../../lib.js';
import { Card, Btn, AsyncBtn, Status, Note, Empty, Field, Seg, Disclosure, useConfirm } from '../../ui.js';
import { useExpert, setMode } from '../../widgets.js';
import { openTab } from '../../nav.js';
import { setTuneRequestsOpen } from '../../tunereq.js';
import { usePoll, copyText } from '../export.js';
import { NAMES } from '../../names.js';
import { T, list, LoadError, IssueList, when, toast, errText, refreshTune, setSel, sessionMarkdown, pendingFlash, exportImage } from './common.js';
import { groupEdits, changeText, proposalBlocked, stepKindName, verdictName, VERDICT_LVL, categoryName } from './pure.js';
import { t, tn } from '../../i18n.js';
import { decSep } from '../../i18n-data.js';

const num = (v) => (v == null ? '?' : String(Math.round(v * 1000) / 1000).replace('.', decSep()));
const authorText = (a) => (!a || a === 'mens' ? 'jij' : String(a).startsWith('agent:') ? `je AI (${String(a).slice(6)})` : String(a));

// ---------------------------------------------------------------- proposals
function EditTable({ edits, expert }) {
  return html`<div style="overflow-x:auto"><table class="tbl small"><thead><tr><th>${t('Waar')}</th><th>${t('Van naar')}</th><th>${t('Waarom')}</th></tr></thead>
    <tbody>${edits.map((e, i) => html`<tr key=${i}>
      <td>${e.at || t('rij {r}, kolom {c}', { r: e.row + 1, c: e.col + 1 })}${expert ? html` <span class="faint mono">(${e.row},${e.col})</span>` : ''}</td>
      <td class="num nowrap">${changeText(e, num)}${e.stock_old != null && e.stock_old !== e.old ? html`<div class="small muted">${t('stock: {v}', { v: num(e.stock_old) })}</div>` : ''}</td>
      <td class="small">${e.reason || html`<span class="muted">${t('Geen reden opgegeven')}</span>`}</td></tr>`)}</tbody></table></div>`;
}

function ProposalCard({ p, applied, onApplied }) {
  const expert = useExpert();
  const [ask, dlg] = useConfirm();
  const [busy, setBusy] = useState(false);
  const edits = (p.editset && p.editset.edits) || [];
  const groups = groupEdits(edits);
  const blocked = proposalBlocked(p);
  const apply = async () => {
    const ok = await ask({ title: t('Dit voorstel toepassen?'), level: 'warn', confirmText: t('Ja, nieuw beeld maken'), body: html`<div class="stack" style="gap:8px">
      <p style="margin:0">${t('AutoCAN maakt van {bron} een nieuw, bewerkt beeld met {wijzigingen}. Het beeld waarop het rust blijft ongewijzigd. Er wordt niets naar de auto geschreven.', { bron: p.stock && p.stock !== p.image ? t('het beeld waar het voorstel op rust (al bewerkt, niet je stock-beeld)') : t('je stock-beeld'), wijzigingen: tn('{n} wijziging', '{n} wijzigingen', edits.length) })}</p>
      <p class="small muted" style="margin:0">${t('Daarna kan je het beeld bij Schrijven nog controleren, of exporteren.')}</p></div>` });
    if (!ok) return;
    setBusy(true);
    try {
      const body = edits.map((e) => ({ table: e.table, row: e.row, col: e.col, value: e.value, reason: e.reason || '' }));
      const r = await T.apply(p.image, p.def, body, p.profile || undefined, { session: p.session || undefined, proposal: p.id });
      const img = r && (r.image || r);
      toast('ok', t('Nieuw beeld opgeslagen. Je stock-beeld is niet veranderd.'));
      if (img && img.id) setSel({ image: img.id });
      await refreshTune();
      onApplied(p.id, img);
    } catch (e) { toast('error', errText(e)); } finally { setBusy(false); }
  };
  return html`<div class="stack tn-prop" data-tune-ai-proposal=${p.id} style="gap:10px">
    <div class="row wrap" style="gap:10px;align-items:center">
      <b>${NAMES.voorstelAi}</b><span class="small muted">${t('{wijzigingen} in {kaarten}', { wijzigingen: tn('{n} wijziging', '{n} wijzigingen', edits.length), kaarten: tn('{n} kaart', '{n} kaarten', groups.length) })} · ${when(p.at)} · ${authorText(p.author)}</span>
      <span class="grow"></span>
      ${applied ? html`<${Status} level="ok" icon="checkCircle">${t('Toegepast door jou')}<//>` : blocked ? html`<${Status} level="crit" icon="octagon">${t('Geblokkeerd door een grens')}<//>` : null}
    </div>
    ${p.note && html`<p style="margin:0">${p.note}</p>`}
    ${(p.issues || []).length > 0 ? html`<${IssueList} issues=${p.issues} expert=${expert} />` : html`<p class="small muted" style="margin:0">${t('AutoCAN vond geen probleem met de grenzen. Dat zegt niets over wat de motor ervan doet: meet daarna met een log.')}</p>`}
    ${groups.map((g) => html`<div key=${g.table}><div class="tn-h">${g.table} · ${g.edits.length} ${g.edits.length === 1 ? 'cel' : 'cellen'}</div><${EditTable} edits=${g.edits} expert=${expert} /></div>`)}
    ${!applied && html`<div class="row wrap" style="gap:10px"><${AsyncBtn} kind="primary" icon="check" busy=${busy} disabled=${blocked || !edits.length} onClick=${apply}>${t('Toepassen als nieuw beeld')}<//>
      ${blocked && html`<span class="small muted">${t('Een grens blokkeert dit voorstel. Vraag je AI om een kleiner voorstel.')}</span>`}</div>`}
    ${applied && html`<a class="btn sm" href="#tune?tab=kaarten">${t('Bekijk in Kaarten')}</a>`}
    ${dlg}
  </div>`;
}

export function ProposalsCard() {
  const [items, setItems] = useState(null);
  const [err, setErr] = useState(null);
  const [applied, setApplied] = useState({});
  const refresh = async () => { try { const r = await T.proposals(); setItems(list(r)); setErr(null); } catch (e) { setErr(e); } };
  usePoll(refresh, 8000);
  const n = (items || []).filter((p) => !applied[p.id] && !p.applied_image).length;
  return html`<${Card} title=${t('Voorstellen van je AI')} icon="sparkle" sub=${items == null ? '' : n ? tn('{n} wacht op jou', '{n} wachten op jou', n) : t('Niets dat wacht')} id="tn-ai-proposals">
    <div class="stack" data-tune-ai-proposals>
      ${err && html`<${LoadError} error=${err} onRetry=${refresh} />`}
      ${items == null && !err && html`<div class="prog ind"><i></i></div>`}
      ${items && !items.length && html`<${Empty} icon="sparkle" title=${t('Nog geen voorstellen')}>${t('Als je AI een wijziging voorstelt, zie je hier precies welke cellen, waarom en wat AutoCAN ervan vindt. Je AI past nooit zelf iets toe.')}<//>`}
      ${(items || []).map((p) => html`<${ProposalCard} key=${p.id} p=${p} applied=${!!applied[p.id] || !!p.applied_image} onApplied=${(id) => { setApplied((a) => ({ ...a, [id]: true })); refresh(); }} />`)}
      <p class="small muted" style="margin:0">${t('Elk voorstel is gecontroleerd tegen je stock-beeld, je profiel, de koppelgrens en de regel tegen ongecontroleerde ontsteking bij laag toerental. Kaarten voor uitlaat, emissie, kilometerstand en sleutels worden nooit voorgesteld.')}</p>
    </div>
  <//>`;
}

// ---------------------------------------------------------------- werkboek
const STEP_ICON = { note: 'doc', log: 'activity', health: 'gauge', proposal: 'sparkle', applied: 'checkCircle', verdict: 'flag' };

function Timeline({ s }) {
  const steps = s.steps || [];
  if (!steps.length) return html`<p class="small muted" style="margin:0">${t('Nog geen stappen. Je AI schrijft hier elke stap op, of je voegt zelf een notitie toe.')}</p>`;
  return html`<ol class="tn-steps tn-line" data-tune-timeline>${steps.map((st) => html`<li key=${st.n} class=${st.kind === 'verdict' ? 'done' : ''}>
    <span class="tn-n" aria-hidden="true">${st.n}</span>
    <div class="col grow" style="gap:2px">
      <div class="row wrap" style="gap:8px;align-items:center"><b>${stepKindName(st.kind)}</b>
        ${st.verdict && html`<${Status} level=${VERDICT_LVL[st.verdict] || 'off'} icon=${st.verdict === 'stop' ? 'octagon' : st.verdict === 'goed' ? 'checkCircle' : 'alert'}>${verdictName(st.verdict)}<//>`}
        <span class="small muted">${when(st.at)} · ${authorText(st.author)}</span></div>
      ${st.text && html`<span>${st.text}</span>`}
      ${st.ref && html`<span class="small muted mono">${st.ref}</span>`}
    </div></li>`)}</ol>`;
}

function SessionView({ id, onChanged }) {
  const expert = useExpert();
  const [s, setS] = useState(null);
  const [err, setErr] = useState(null);
  const [text, setText] = useState('');
  const [verdict, setVerdict] = useState('');
  const load = async () => { try { setS(await T.session(id)); setErr(null); } catch (e) { setErr(e); } };
  useEffect(() => { setS(null); load(); }, [id]);
  usePoll(load, 6000, [id]);
  const add = async () => {
    const body = verdict ? { kind: 'verdict', verdict, text: text.trim() } : { kind: 'note', text: text.trim() };
    if (!body.text) { toast('warn', verdict ? t('Schrijf erbij waarop je oordeel steunt.') : t('Schrijf eerst een notitie.')); return; }
    try { await T.sessionStep(id, body); setText(''); setVerdict(''); await load(); onChanged(); } catch (e) { toast('error', errText(e)); }
  };
  const copy = async () => { try { await copyText(await sessionMarkdown(id), t('Werkboek gekopieerd als tekst.')); } catch (e) { toast('error', errText(e)); } };
  if (err) return html`<${LoadError} error=${err} onRetry=${load} />`;
  if (!s) return html`<div class="prog ind"><i></i></div>`;
  const trusted = s.trusted !== false;
  return html`<div class="stack" data-tune-session=${id}>
    <div class="row wrap" style="gap:10px;align-items:center"><b>${s.title || s.goal}</b><span class="grow"></span><${Btn} sm icon="doc" onClick=${copy}>${t('Kopieer als tekst')}<//></div>
    <p style="margin:0">${t('Doel: {goal}', { goal: s.goal })}</p>
    ${expert && s.ecu_key && html`<p class="small muted mono" style="margin:0">${s.ecu_key}</p>`}
    ${!trusted && html`<${Note} level="crit" title=${t('Niet vertrouwd')}>${s.warning || t('Dit werkboek is buiten AutoCAN gewijzigd. Vertrouw de inhoud niet en begin een nieuw werkboek.')}<//>`}
    <${Timeline} s=${s} />
    ${trusted && s.status !== 'gesloten' && html`<div class="stack" style="gap:8px">
      <${Field} label=${t('Zelf iets toevoegen')}><textarea class="inp" rows="2" value=${text} onInput=${(e) => setText(e.currentTarget.value)} placeholder=${t('Een notitie, of waarop je oordeel steunt')} aria-label=${t('Tekst voor het werkboek')}></textarea><//>
      <div class="row wrap" style="gap:10px;align-items:center">
        <${Seg} label=${t('Soort')} value=${verdict} onChange=${setVerdict} options=${[{ value: '', label: t('Notitie') }, { value: 'goed', label: t('Goed') }, { value: 'let_op', label: t('Let op') }, { value: 'stop', label: t('Stop') }]} />
        <${Btn} sm kind="primary" icon="check" disabled=${!text.trim()} onClick=${add}>${t('Toevoegen')}<//></div></div>`}
  </div>`;
}

export function SessionsCard() {
  const [items, setItems] = useState(null);
  const [err, setErr] = useState(null);
  const [pick, setPick] = useState(null);
  const [goal, setGoal] = useState('');
  const refresh = async () => { try { const r = await T.sessions(); const l = list(r); setItems(l); setErr(null); setPick((cur) => cur || (l[0] && l[0].id) || null); } catch (e) { setErr(e); } };
  usePoll(refresh, 8000);
  const create = async () => {
    if (!goal.trim()) { toast('warn', t('Schrijf eerst wat je wilt bereiken.')); return; }
    try { const r = await T.sessionCreate(goal.trim()); setGoal(''); await refresh(); if (r && r.id) setPick(r.id); } catch (e) { toast('error', errText(e)); }
  };
  return html`<${Card} title=${NAMES.werkboek} icon="list" sub=${t('Elke stap van een tuning-doel, in volgorde, met wie het schreef')} id="tn-ai-sessions">
    <div class="stack" data-tune-sessions>
      ${err && html`<${LoadError} error=${err} onRetry=${refresh} />`}
      ${items == null && !err && html`<div class="prog ind"><i></i></div>`}
      ${items && !items.length && html`<${Empty} icon="list" title=${t('Nog geen werkboek')}>${t('Je AI maakt er een voor elk doel. Je kan er hieronder zelf ook een beginnen.')}<//>`}
      ${items && items.length > 0 && html`<div class="chips" role="group" aria-label=${t('Kies een werkboek')}>${items.map((s) => html`<button key=${s.id} type="button" class="chip" aria-pressed=${String(pick === s.id)} onClick=${() => setPick(s.id)}>${s.title || s.goal} · ${s.steps} ${s.steps === 1 ? 'stap' : 'stappen'}</button>`)}</div>`}
      ${pick && html`<${SessionView} key=${pick} id=${pick} onChanged=${refresh} />`}
      <${Disclosure} summary=${html`<span class="small">${t('Zelf een werkboek beginnen')}</span>`}>
        <div class="row wrap" style="gap:10px;align-items:flex-end">
          <${Field} label=${t('Doel')} cls="grow"><input class="inp" value=${goal} onInput=${(e) => setGoal(e.currentTarget.value)} placeholder=${t('Wat wil je bereiken?')} aria-label=${t('Doel van het werkboek')} /><//>
          <${AsyncBtn} sm icon="check" onClick=${create}>${t('Beginnen')}<//></div>
      <//>
    </div>
  <//>`;
}

// ---------------------------------------------------------------- requests (v4.2 "AI vraagt, jij keurt goed", docs/V4.md "v4.2")
// An outside agent asks for something only a person may do. The backend stored the exact parameters and checked them; this page shows
// what, why, the diff and the checks, and only here can it be approved (UI token). On approval the backend checks everything again.
const REQ_LVL = { wacht: 'warn', bezig: 'warn', uitgevoerd: 'ok', mislukt: 'crit', geweigerd: 'off', verlopen: 'off' };
const REQ_ICON = { wacht: 'clock', bezig: 'clock', uitgevoerd: 'checkCircle', mislukt: 'octagon', geweigerd: 'xCircle', verlopen: 'minusCircle' };
const hoursLeft = (r) => Math.max(0, Math.round(((r.expires || 0) - Date.now() / 1000) / 3600));

function RequestDetail({ r, expert }) {
  const c = r.check || {};
  if (r.kind === 'apply') {
    const groups = groupEdits(c.diff || []);
    const axes = c.axis_edits || [];
    return html`${groups.map((g) => html`<div key=${g.table}><div class="tn-h">${g.table} · ${g.edits.length} ${g.edits.length === 1 ? 'cel' : 'cellen'}</div><${EditTable} edits=${g.edits} expert=${expert} /></div>`)}
      ${axes.length > 0 && html`<div data-tune-req-axes><div class="tn-h">${t('Aspunten · {n}', { n: axes.length })}</div><ul class="small" style="margin:0;padding-left:18px">${axes.map((a, i) => html`<li key=${i}><b>${a.table}</b>, ${t('{as} punt {n} wordt {waarde}', { as: a.axis === 'x' ? t('X-as') : t('Y-as'), n: a.index + 1, waarde: a.value })}${a.reason ? html` <span class="muted">(${a.reason})</span>` : ''}</li>`)}</ul></div>`}`;
  }
  if (r.kind === 'set_roles') {
    return html`<ul class="small" style="margin:0;padding-left:18px" data-tune-req-roles>${(c.diff || []).map((d) => html`<li key=${d.table}><b>${d.table}</b>: ${d.from || t('geen rol')} → ${d.to || t('geen rol')}</li>`)}</ul>`;
  }
  if (r.kind === 'mapfind_save') {
    // v5 (docs/V5.md): exactly which found maps become a definition, under which name; never with a role.
    const maps = (r.params && r.params.maps) || [];
    return html`<div data-tune-req-mapfind><ul class="small" style="margin:0;padding-left:18px">${maps.map((m) => html`<li key=${m.id}><b>${m.name}</b> <span class="mono muted">${m.id}</span>${m.unit ? ` · ${m.unit}` : ''}${m.scale ? ` · ${m.scale}` : ''}</li>`)}</ul>
      ${(c.warnings || []).map((w, i) => html`<p key=${i} class="small muted" style="margin:4px 0 0">${w}</p>`)}</div>`;
  }
  if (r.kind === 'checksum_fix') {
    return html`<p class="small" style="margin:0" data-tune-req-checksum>${t('Plug-in:')} <span class="mono">${(r.params && r.params.plugin) || c.plugin || '—'}</span>${t('. Het resultaat is een nieuw beeld; het origineel blijft.')}</p>`;
  }
  if ((r.kind === 'export' || r.kind === 'flash') && (c.diff || []).length) {
    return html`<ul class="small" style="margin:0;padding-left:18px">${c.diff.filter((d) => d.kind === 'tabel' || d.kind === 'as').map((d, i) => html`<li key=${`${d.kind}${d.table}${i}`}>${d.table}: ${d.kind === 'as' ? t('as aangepast') : tn('{n} cel anders dan stock', '{n} cellen anders dan stock', d.count)}</li>`)}</ul>`;
  }
  return null;
}

function RequestCard({ r, onDone }) {
  const expert = useExpert();
  const [ask, dlg] = useConfirm();
  const [busy, setBusy] = useState(false);
  const [typed, setTyped] = useState('');
  const [axisOk, setAxisOk] = useState(false);
  const c = r.check || {};
  const needsAxis = (r.needs || []).includes('confirm_axis');
  const open = r.state === 'wacht' && r.trusted !== false;
  const needsNm = (r.needs || []).includes('drivetrain_limit_nm');
  const nm = r.params && r.params.drivetrain_limit_nm;
  const typedOk = (!needsNm || Number(String(typed).replace(',', '.')) === nm) && (!needsAxis || axisOk);
  const approve = async () => {
    if (r.kind === 'flash') {
      setSel({ image: r.params.image, ...(r.params.def ? { def: r.params.def } : {}) });
      pendingFlash.set(r);
      setMode('expert');
      openTab('tune', 'schrijven');
      return;
    }
    const ok = await ask({ title: `${r.kind_nl}?`, level: 'warn', confirmText: t('Ja, goedkeuren en uitvoeren'), body: html`<div class="stack" style="gap:8px">
      <p style="margin:0">${c.summary}</p>
      <p class="small muted" style="margin:0">${t('AutoCAN controleert alles nu opnieuw (stock-beeld, grenzen, verboden kaarten) en voert precies dit verzoek uit, één keer.')}</p></div>` });
    if (!ok) return;
    setBusy(true);
    try {
      const done = await T.requestApprove(r.id, { ...(needsNm ? { drivetrain_limit_nm: Number(String(typed).replace(',', '.')) } : {}), ...(needsAxis && axisOk ? { confirm_axis: true } : {}) });
      toast('ok', t('Goedgekeurd en uitgevoerd.'));
      if (r.kind === 'apply' && done && done.result && done.result.image) setSel({ image: done.result.image.id });
      if (r.kind === 'export') { try { await exportImage({ id: r.params.image, label: '' }, r.params.def); } catch (e) { toast('warn', errText(e)); } }
      await refreshTune();
    } catch (e) { toast('error', errText(e)); } finally { setBusy(false); onDone(); }
  };
  const reject = async () => {
    const ok = await ask({ title: t('Dit verzoek weigeren?'), level: 'info', confirmText: t('Weigeren'), body: html`<p style="margin:0">${t('Er gebeurt niets. Je AI ziet dat je het weigerde.')}</p>` });
    if (!ok) return;
    try { await T.requestReject(r.id); toast('ok', t('Verzoek geweigerd.')); } catch (e) { toast('error', errText(e)); } finally { onDone(); }
  };
  return html`<div class="stack tn-prop" data-tune-request=${r.id} data-kind=${r.kind} data-state=${r.state} style="gap:10px">
    <div class="row wrap" style="gap:10px;align-items:center">
      <b>${r.kind_nl}</b><span class="small muted">${when(r.created)} · ${authorText(r.agent)}</span>
      <span class="grow"></span>
      <${Status} level=${REQ_LVL[r.state] || 'off'} icon=${REQ_ICON[r.state] || 'alert'}>${r.state === 'wacht' ? t('Wacht op jou, nog {n} u', { n: hoursLeft(r) }) : r.state_nl}<//>
    </div>
    <p style="margin:0"><span class="muted">${t('Waarom:')} </span>${r.reason}</p>
    ${c.summary && html`<p class="small" style="margin:0">${c.summary}</p>`}
    ${(c.notes || []).map((n, i) => html`<p key=${i} class="small muted" style="margin:0">${n}</p>`)}
    ${r.trusted === false && html`<${Note} level="crit" title=${t('Niet vertrouwd')}>${r.warning}<//>`}
    ${(c.issues || []).length > 0 && html`<${IssueList} issues=${c.issues} expert=${expert} />`}
    <${RequestDetail} r=${r} expert=${expert} />
    ${r.error && html`<${Note} level=${r.state === 'geweigerd' ? 'info' : 'crit'} title=${r.state === 'geweigerd' ? t('Jouw reden') : t('Niet uitgevoerd')}>${r.error}<//>`}
    ${expert && r.params && html`<${Disclosure} summary=${html`<span class="small">${t('Precies wat er gevraagd is')}</span>`}><pre class="small mono" style="white-space:pre-wrap;margin:0">${JSON.stringify(r.params, null, 1).slice(0, 4000)}</pre><//>`}
    ${open && needsNm && html`<${Field} label=${t('Typ de koppelgrens zelf over ({nm} Nm)', { nm })} help=${t('Uit de gegevens van je versnellingsbak. Zo bevestig je dat het getal klopt.')}>
      <input class="inp" inputmode="decimal" value=${typed} onInput=${(e) => setTyped(e.currentTarget.value)} aria-label=${t('Koppelgrens overtypen')} /><//>`}
    ${open && needsAxis && html`<label class="check" data-tune-req-axis-confirm><input type="checkbox" checked=${axisOk} onChange=${(e) => setAxisOk(e.currentTarget.checked)} />
      ${t('Ik heb de aswijziging nagekeken: een aspunt verschuift meer dan 10 % van stock. Dat verandert waar elke waarde van de tabel geldt.')}</label>`}
    ${open && html`<div class="row wrap" style="gap:10px">
      <${AsyncBtn} kind="primary" icon=${r.kind === 'flash' ? 'upload' : 'check'} busy=${busy} disabled=${!typedOk} onClick=${approve} why=${typedOk ? undefined : needsAxis && !axisOk ? t('Bevestig eerst de aswijziging.') : t('Typ eerst de koppelgrens over.')}>${r.kind === 'flash' ? t('Goedkeuren bij Schrijven') : t('Goedkeuren')}<//>
      <${Btn} kind="ghost" icon="x" onClick=${reject}>${t('Weigeren')}<//>
      ${r.kind === 'flash' && html`<span class="small muted">${t('Je controleert alles in de checklist van Schrijven, bevestigt de acculader en typt het serienummer.')}</span>`}</div>`}
    ${dlg}
  </div>`;
}

export function RequestsCard() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const refresh = async () => { try { const r = await T.requests(); setData(r); setTuneRequestsOpen(r && r.open); setErr(null); } catch (e) { setErr(e); } };
  usePoll(refresh, 6000);
  const items = list(data);
  const open = items.filter((r) => r.state === 'wacht');
  const rest = items.filter((r) => r.state !== 'wacht').slice(0, 8);
  return html`<${Card} title=${NAMES.verzoeken} icon="chat" sub=${data == null ? '' : open.length ? tn('{n} wacht op jou', '{n} wachten op jou', open.length) : t('Niets dat wacht')} id="tn-ai-requests">
    <div class="stack" data-tune-requests>
      ${err && html`<${LoadError} error=${err} onRetry=${refresh} />`}
      ${data == null && !err && html`<div class="prog ind"><i></i></div>`}
      ${data && data.trusted === false && html`<${Note} level="crit" title=${t('Niet vertrouwd')}>${data.warning}<//>`}
      ${data && !items.length && html`<${Empty} icon="chat" title=${t('Geen verzoeken')}>${t('Als je AI iets wil laten toepassen, exporteren, schrijven of een grens wil laten zetten, vraagt hij het hier. Pas als jij goedkeurt gebeurt het.')}<//>`}
      ${open.map((r) => html`<${RequestCard} key=${r.id} r=${r} onDone=${refresh} />`)}
      ${rest.length > 0 && html`<${Disclosure} summary=${html`<span class="small">${t('Afgehandeld ({n})', { n: rest.length })}</span>`}>${rest.map((r) => html`<${RequestCard} key=${r.id} r=${r} onDone=${refresh} />`)}<//>`}
      <p class="small muted" style="margin:0">${t('Een verzoek vervalt na 24 uur en wordt hoogstens één keer uitgevoerd. Eigen plug-ins aanzetten kan je AI niet vragen.')}</p>
    </div>
  <//>`;
}
