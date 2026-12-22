// Service / actuator wizard: uitleg -> gegevens -> controle -> uitvoeren -> resultaat. Start only with every check ok, the human's
// approval per run and (for onbevestigd recipes) the explicit confirmation. Stop is always visible while a run is open.
import { html, useState, useEffect } from '../../lib.js';
import { useStore, createStore } from '../../store.js';
import * as NAV from '../../nav.js';
import { useProps } from '../../shell/props.js';
import { t } from '../../i18n.js';
import {
  wizardStage, runView, paramProblems, normalParams, recipeBadge, STAGES, onbevestigdSentence, CATEGORY_NL, KIND_NL, RISK_NL,
  STEP_STATE_NL, RUN_STATE_NL, tm,
} from './model.js';
import { api, useGet, Sec, Badge, StatusMark, ErrorLine, enc, go } from './common.js';
import { CriticalDialog } from '../v7/common.js';
import { decSep } from '../../i18n-data.js';
import { WorkedFor } from '../v7/knowledge.js';

const NOOP_STORE = createStore(null, 'v6-noop');
const CHECK_MARK = { ok: 'ok', fout: 'err', onbekend: 'unknown' };
const CHECK_NL = { ok: 'in orde', fout: 'niet in orde', onbekend: 'onbekend' };   // Dutch source, shown via tm(CHECK_NL, ..)
const VERIFY_MARK = { ok: 'ok', fout: 'err', onbekend: 'unknown' };
const STEP_MARK = { wacht: 'unknown', loopt: 'run', ok: 'ok', fout: 'err', overgeslagen: 'unknown' };
const ENGINE_NL = { uit: 'Motor uit', draait: 'Motor draait', contact_aan: 'Contact aan, motor uit', maakt_niet_uit: 'Motor maakt niet uit' };
const FINAL = new Set(['gelukt', 'niet_gelukt', 'niet_te_controleren', 'gestopt', 'fout']);
const nowS = () => Date.now() / 1000;

function preconditionsList(p) {
  if (!p) return [];
  const out = [];
  if (p.speed_zero) out.push(t('Auto staat stil'));
  if (p.engine && ENGINE_NL[p.engine]) out.push(t(ENGINE_NL[p.engine]));
  if (Number.isFinite(p.battery_min_v)) out.push(t('Accu minstens {v} V', { v: String(p.battery_min_v).replace('.', decSep()) }));
  if (p.wired) out.push(t('Adapter met kabel (niet draadloos)'));
  if (p.estop_off) out.push(t('Noodstop uit'));
  return out.concat(p.extra_nl || []);
}

export function Wizard({ recipeId, ecuKey, runId }) {
  const rec = useGet(`/api/v6/recipes/${enc(recipeId)}`);
  const recipe = rec.data;
  const [step, setStep] = useState('uitleg');
  const [params, setParams] = useState({});
  const [pre, setPre] = useState(null);
  const [preBusy, setPreBusy] = useState(false);
  const [approve, setApprove] = useState(false);
  const [onbOk, setOnbOk] = useState(false);
  const [err, setErr] = useState(null);
  const [run, setRun] = useState(null);
  const [now, setNow] = useState(nowS());
  const [busy, setBusy] = useState(false);
  const [critOpen, setCritOpen] = useState(false);
  const live = useStore(api.serviceRun || NOOP_STORE);

  // the run in the address: load it, follow the WS store, and poll slowly as a fallback
  useEffect(() => {
    if (!runId) { setRun(null); return undefined; }
    let alive = true, timer = null;
    const load = async () => {
      try { const r = await api.get(`/api/v6/runs/${enc(runId)}`); if (alive) { setRun(r); setErr(null); } if (r && FINAL.has(r.state)) return; } catch (e) { if (alive) setErr(e); }
      if (alive) timer = setTimeout(load, 2000);
    };
    load();
    return () => { alive = false; if (timer) clearTimeout(timer); };
  }, [runId]);
  useEffect(() => { if (live && runId && live.id === runId) setRun(live); }, [live, runId]);
  useEffect(() => {
    if (!run || FINAL.has(run.state)) return undefined;
    const iv = setInterval(() => setNow(nowS()), 1000);
    return () => clearInterval(iv);
  }, [run && run.state]);
  useEffect(() => { if (!pre) return undefined; const iv = setInterval(() => setNow(nowS()), 5000); return () => clearInterval(iv); }, [pre]);

  const ws = wizardStage(recipe, pre, run, { step, approve, onbevestigd_ok: onbOk, params, now });
  const rv = runView(run, now);
  const badge = recipeBadge(recipe);

  useProps(recipe ? {
    title: recipe.name_nl, subtitle: `${tm(KIND_NL, recipe.kind, '')} · ${tm(CATEGORY_NL, recipe.category, '')}`,
    explain_nl: ws.stage === 'controle'
      ? t('Voor AutoCAN iets naar de module stuurt, kijkt het of alles veilig is: auto stil, accu sterk genoeg, adapter met kabel, gateway open. Pas als alles groen is én jij goedkeurt, kan je starten. Deze goedkeuring geldt voor één keer.')
      : ws.stage === 'loopt' ? t('De module voert de stappen nu uit. Je kan altijd op Stop drukken: AutoCAN geeft dan de controle terug aan de module en sluit de sessie. Na de tijdslimiet stopt het vanzelf.')
      : ws.stage === 'klaar' ? t('Na afloop leest AutoCAN terug of het gelukt is. "Gelukt" staat er alleen als de module dat zelf bevestigde. "Niet te controleren" betekent: uitgevoerd, maar de module kon het resultaat niet teruggeven.')
      : (recipe.explain_nl || recipe.what_nl),
    groups: [
      { h: t('Recept'), rows: [[t('Status'), badge.text_nl], [t('Zekerheid'), recipe.confidence_nl || recipe.confidence], [t('Risico'), tm(RISK_NL, recipe.risk, recipe.risk || t('onbekend'))], [t('Max. duur'), `${recipe.max_seconds} s`],
        [t('Rijkritisch'), recipe.critical ? t('ja') : t('nee')], [t('Bron'), recipe.source === 'eigen' ? t('door jou geleerd') : t('AutoCAN-catalogus')]] },
      ...(run ? [{ h: t('Run'), rows: [[t('Toestand'), rv.state_nl], [t('Stap'), t('{done} van {total}', { done: rv.progress.done, total: rv.progress.total })], [t('Resterend'), rv.countdown_nl || '—', { mono: true }], [t('Module'), run.module_name || ecuKey]] }] : []),
    ],
  } : { title: t('Servicefunctie'), explain_nl: t('Een recept laden…') }, [recipe && recipe.id, ws.stage, run && run.state, run && run.step_index, Math.floor(now / 5)]);

  if (rec.err && !recipe) return html`<section class="v6"><${Sec} title=${t('Servicefunctie')} /><${ErrorLine} err=${rec.err} /></section>`;
  if (!recipe) return html`<section class="v6"><${Sec} title=${t('Servicefunctie')} /><div class="b-empty">${t('Recept laden…')}</div></section>`;

  const preflight = async () => {
    setPreBusy(true); setErr(null); setPre(null);
    try { const r = await api.post('/api/v6/runs/preflight', { recipe_id: recipe.id, ecu_key: ecuKey, params: normalParams(recipe, params) }); setPre(r ? { ...r, _at: nowS() } : null); } catch (e) { setErr(e); }
    setPreBusy(false);
  };
  // v7: a write to a drive-critical module needs a second confirmation (typing the module's name) on top of the approval.
  // The server sends critical_confirm = {needed, module_nl, text_nl}. needed: the server checks the typed name. A bundled
  // recipe on a drive-critical module (recipe.critical) gets the same extra step in the app, as caution.
  const cc = pre && pre.critical_confirm && typeof pre.critical_confirm === 'object' ? pre.critical_confirm : null;
  const critName = (cc && cc.needed) || recipe.critical
    ? ((cc && cc.module_nl) || (recipe.module && recipe.module.names && recipe.module.names[0]) || ecuKey || t('module')) : null;
  const askStart = () => { if (ws.startEnabled) { if (critName) setCritOpen(true); else start(); } };
  const start = async (critical) => {
    if (!ws.startEnabled) return;
    setCritOpen(false);
    setBusy(true); setErr(null);
    try {
      const r = await api.post('/api/v6/runs', { recipe_id: recipe.id, ecu_key: ecuKey, params: normalParams(recipe, params), run_token: pre.run_token,
        confirm: { approve: true, onbevestigd_ok: !!onbOk, ...(typeof critical === 'string' ? { critical_module: critical } : {}) } });
      setRun(r); setPre(null); setApprove(false);
      if (r && r.id) NAV.setHashParam('run', r.id);
    } catch (e) { setErr(e); setPre(null); }
    setBusy(false);
  };
  const stop = async () => {
    if (!run) return;
    try { setRun(await api.post(`/api/v6/runs/${enc(run.id)}/stop`, { reason_nl: t('Gestopt door jou.') })); } catch (e) { setErr(e); }
  };
  const answer = async (a) => {
    if (!run || !run.ask) return;
    setBusy(true);
    try { setRun(await api.post(`/api/v6/runs/${enc(run.id)}/answer`, { step_id: run.ask.step_id, answer: a })); } catch (e) { setErr(e); }
    setBusy(false);
  };
  const setP = (name, v) => { setParams((p) => ({ ...p, [name]: v })); setPre(null); };
  const choose = (id) => { if (!run) setStep(id); };
  const hasParams = (recipe.params || []).length > 0;

  return html`<section class="v6 v6-wizard">
    <${Sec} title=${recipe.name_nl} right=${html`<${Badge} recipe=${recipe} />`}><span>${KIND_NL[recipe.kind] || ''}</span><span class="mono">${ecuKey || ''}</span></${Sec}>
    <div class="v6-wiz">
      <ol class="v6-rail" aria-label=${t('Stappen van de wizard')}>
        ${STAGES.filter((s) => s.id !== 'parameters' || hasParams).map((s, i) => html`<li key=${s.id} class=${s.id === ws.stage ? 'on' : ''} aria-current=${s.id === ws.stage ? 'step' : undefined}>
          ${['uitleg', 'parameters', 'controle'].includes(s.id) && !run ? html`<button onClick=${() => choose(s.id)}><span class="num">${i + 1}</span>${t(s.label)}</button>`
            : html`<span><span class="num">${i + 1}</span>${t(s.label)}</span>`}</li>`)}
      </ol>
      <div class="v6-wiz-main">
        <${ErrorLine} err=${err} />
        ${ws.stage === 'uitleg' ? html`<${Uitleg} recipe=${recipe} onNext=${() => setStep(hasParams ? 'parameters' : 'controle')} />` : null}
        ${ws.stage === 'parameters' ? html`<${Params} recipe=${recipe} values=${params} onSet=${setP} onNext=${() => setStep('controle')} />` : null}
        ${ws.stage === 'controle' ? html`<${Controle} recipe=${recipe} pre=${pre} busy=${preBusy || busy} ws=${ws} approve=${approve} onbOk=${onbOk}
          onPreflight=${preflight} onApprove=${setApprove} onOnb=${setOnbOk} onStart=${askStart} critName=${critName} />` : null}
        ${ws.stage === 'loopt' || ws.stage === 'klaar' ? html`<${RunPanel} run=${run} rv=${rv} busy=${busy} onAnswer=${answer} onStop=${stop} recipe=${recipe} ecuKey=${ecuKey} />` : null}
      </div>
    </div>
    <${CriticalDialog} open=${critOpen} module=${critName || ''} busy=${busy} what_nl=${t('Je start "{naam}".', { naam: recipe.name_nl })} onCancel=${() => setCritOpen(false)} onConfirm=${(name) => start(name)} />
  </section>`;
}

function Uitleg({ recipe, onNext }) {
  const pre = preconditionsList(recipe.preconditions);
  return html`<div class="v6-stage">
    <h3>${t('Wat doet dit?')}</h3>
    <p class="v6-lead">${recipe.what_nl}</p>
    ${recipe.explain_nl ? html`<p>${recipe.explain_nl}</p>` : null}
    ${recipe.status === 'leren_nodig' ? html`<div class="b-note warn"><p><b>${t('Leren nodig.')}</b> ${recipe.learn_hint_nl || t('De nummers van dit recept zijn nog niet gekend.')}</p>
      <p><a href="#leren">${t('Naar Leren')}</a> · <a href=${`#bijdragen?wil=${encodeURIComponent(recipe.name_nl)}`}>${t('Laat de maker weten dat je dit wil kunnen')}</a></p></div>` : null}
    <${WorkedFor} what=${recipe.id} />
    ${recipe.confidence === 'onbevestigd' ? html`<div class="b-note warn"><b>${t('Onbevestigd.')}</b> ${onbevestigdSentence()}. ${t('Je moet dat straks apart bevestigen.')}</div>` : null}
    ${recipe.security && recipe.security.needs_key_file ? html`<div class="b-note info">${t('Hiervoor is jouw eigen sleutelbestand nodig, of een extern toestel.')}</div>` : null}
    ${(recipe.why_not_nl || []).length ? html`<div class="b-note err"><b>${t('Kan nu niet:')}</b><ul>${recipe.why_not_nl.map((w, i) => html`<li key=${i}>${w}</li>`)}</ul></div>` : null}
    <div class="v6-cols">
      <div><div class="v6-sub">${t('Voorwaarden')}</div><ul class="v6-list">${pre.map((p, i) => html`<li key=${i}>${p}</li>`)}</ul></div>
      <div><div class="v6-sub">${t('Stappen')}</div><ol class="v6-list">${(recipe.steps || []).map((s) => html`<li key=${s.id}>${s.text_nl || s.type}</li>`)}</ol></div>
    </div>
    ${(recipe.target_board_nl || []).length ? html`<div><div class="v6-sub">${t('Doelbord en opstelling')}</div><ul class="v6-list">${recipe.target_board_nl.map((tb, i) => html`<li key=${i}>${tb}</li>`)}</ul></div>` : null}
    <div class="v6-kvline"><span>${t('Risico')}</span><b>${tm(RISK_NL, recipe.risk, recipe.risk || t('onbekend'))}</b><span>${t('Max. duur')}</span><b class="num">${recipe.max_seconds} s</b></div>
    ${(recipe.warnings_nl || []).map((w, i) => html`<div key=${i} class="b-note warn">${w}</div>`)}
    <div class="row"><button class="b-btn pri" onClick=${onNext}>${t('Verder')}</button></div>
  </div>`;
}

function Params({ recipe, values, onSet, onNext }) {
  const problems = paramProblems(recipe, values);
  return html`<div class="v6-stage"><h3>${t('Gegevens')}</h3>
    <p class="d">${t('Vul in wat de module nodig heeft. AutoCAN maakt eerst een back-up en leest achteraf terug.')}</p>
    ${(recipe.params || []).map((p) => { const one = paramProblems({ params: [p] }, values); const v = values[p.name] || ''; return html`<div key=${p.name} class="b-field">
      <label for=${`v6p-${p.name}`}>${p.label_nl || p.name}</label>
      <input id=${`v6p-${p.name}`} class=${p.type === 'hex' ? 'mono' : ''} value=${v} aria-invalid=${v && one.length ? 'true' : 'false'} onInput=${(e) => onSet(p.name, e.currentTarget.value)} />
      ${v && one.length ? html`<span class="v6-err">${one[0]}</span>` : null}</div>`; })}
    <div class="row"><button class="b-btn pri" disabled=${problems.length > 0} onClick=${onNext}>${t('Verder')}</button></div>
  </div>`;
}

function Controle({ recipe, pre, busy, ws, approve, onbOk, onPreflight, onApprove, onOnb, onStart, critName }) {
  return html`<div class="v6-stage"><h3>${t('Controle')}</h3>
    <div class="row"><button class="b-btn" disabled=${busy} onClick=${onPreflight}>${pre ? t('Opnieuw controleren') : t('Controles uitvoeren')}</button>
      ${pre && pre.summary_nl ? html`<span class="d">${pre.summary_nl}</span>` : null}</div>
    ${pre ? html`<ul class="v6-checks">${(pre.checks || []).map((c) => html`<li key=${c.id} class=${`c-${c.state}`}>
      <${StatusMark} kind=${CHECK_MARK[c.state] || 'unknown'} label=${tm(CHECK_NL, c.state, t('onbekend'))} size=${13} />
      <span class="l">${c.label_nl}</span><span class="d">${c.detail_nl || ''}</span></li>`)}</ul>` : null}
    ${critName ? html`<div class="b-note warn" data-critical-note><p><b>${t('Rijkritisch.')}</b> ${t('{naam} is een rijkritische module. Bij het starten vraag ik nog een tweede bevestiging.', { naam: critName })}</p></div>` : null}
    ${pre && pre.needs_key_file ? html`<div class="b-note info">${t('Hiervoor is jouw eigen sleutelbestand nodig, of een extern toestel. AutoCAN levert geen sleutels mee.')}</div>` : null}
    ${pre && pre.onbevestigd ? html`<label class="b-field v6-check"><input type="checkbox" checked=${onbOk} onChange=${(e) => onOnb(e.currentTarget.checked)} />
      <span>${t('{zin}. Ik weet dat en wil het toch proberen.', { zin: onbevestigdSentence() })}</span></label>` : null}
    <label class="b-field v6-check"><input type="checkbox" checked=${approve} onChange=${(e) => onApprove(e.currentTarget.checked)} />
      <span>${t('Ik keur deze ene run goed. Ik blijf bij de auto en druk op Stop als er iets vreemds gebeurt.')}</span></label>
    ${!ws.startEnabled && ws.reasons_nl.length ? html`<div class="b-note info"><b>${t('Starten kan nog niet:')}</b><ul>${ws.reasons_nl.map((r, i) => html`<li key=${i}>${r}</li>`)}</ul></div>` : null}
    <div class="row"><button class="b-btn pri" disabled=${!ws.startEnabled || busy} onClick=${onStart}>${t('Starten')}</button>
      <span class="d">${t('Max. {s} s; daarna stopt AutoCAN vanzelf.', { s: recipe.max_seconds })}</span></div>
  </div>`;
}

function RunPanel({ run, rv, busy, onAnswer, onStop, recipe, ecuKey }) {
  if (!run) return html`<div class="b-empty">${t('Run laden…')}</div>`;
  return html`<div class="v6-stage v6-run">
    <div class="v6-runhead">
      <span class="v6-runstate"><${StatusMark} kind=${rv.mark} label=${rv.state_nl} size=${16} /><b>${rv.state_nl}</b></span>
      ${rv.final ? null : html`<span class="v6-count" aria-live="off">${t('Nog')} <b class="num">${rv.countdown_nl || '—'}</b></span>`}
      <span class="sp"></span>
      ${rv.can_stop ? html`<button class="b-btn danger v6-stop" onClick=${onStop}>${t('Stop')}</button>` : null}
    </div>
    ${run.onbevestigd ? html`<div class="b-note warn">${onbevestigdSentence()}.</div>` : null}
    ${run.ask && run.state === 'wacht_op_mens' ? html`<div class="v6-ask" role="alertdialog" aria-labelledby="v6-ask-q">
      <p id="v6-ask-q"><b>${run.ask.text_nl}</b></p>
      <div class="row"><button class="b-btn pri" disabled=${busy} onClick=${() => onAnswer('ok')}>${t('Ja, in orde')}</button>
      <button class="b-btn" disabled=${busy} onClick=${() => onAnswer('nee')}>${t('Nee, stoppen')}</button></div></div>` : null}
    <ol class="b-steps">${(run.steps || []).map((s) => html`<li key=${s.id} class=${s.state}>
      <${StatusMark} kind=${STEP_MARK[s.state] || 'unknown'} label=${tm(STEP_STATE_NL, s.state, s.state)} size=${12} />
      <span>${s.text_nl || s.type}</span>${s.detail_nl ? html`<span class="d">${s.detail_nl}</span>` : null}</li>`)}</ol>
    ${rv.final ? html`<${Result} run=${run} rv=${rv} recipe=${recipe} ecuKey=${ecuKey} />` : null}
  </div>`;
}

function Result({ run, rv, recipe, ecuKey }) {
  return html`<div class="v6-result">
    <div class=${`b-note ${rv.success ? 'ok' : run.state === 'niet_te_controleren' || run.state === 'gestopt' ? 'warn' : 'err'}`} role="status">
      <b>${tm(RUN_STATE_NL, run.state, t('Onbekende toestand'))}.</b> ${run.stop_reason_nl || (rv.success ? t('De module bevestigde het resultaat.') : '')}
    </div>
    ${(run.verify || []).length ? html`<div class="v6-sub">${t('Controle achteraf')}</div><ul class="v6-checks">${run.verify.map((v, i) => html`<li key=${i} class=${`c-${v.result}`}>
      <${StatusMark} kind=${VERIFY_MARK[v.result] || 'unknown'} label=${v.result === 'ok' ? t('in orde') : v.result === 'fout' ? t('niet in orde') : t('onbekend')} size=${13} />
      <span class="l">${v.text_nl}</span><span class="d">${v.detail_nl || ''}</span></li>`)}</ul>` : null}
    <div class="v6-sub">${t('Opruimen')}</div>
    <p class=${run.cleanup && run.cleanup.done ? '' : 'v6-err'}>${run.cleanup ? (run.cleanup.done ? '' : `${t('Niet bevestigd:')} `) + (run.cleanup.detail_nl || '') : t('Onbekend.')}</p>
    <div class="row">
      <a class="b-btn" href="#rapport">${t('Zet in rapport')}</a>
      <button class="b-btn" onClick=${() => go(`service?recipe=${enc(recipe.id)}&ecu=${enc(ecuKey || '')}`)}>${t('Opnieuw')}</button>
      ${ecuKey ? html`<button class="b-btn ghost" onClick=${() => go(`module?key=${enc(ecuKey)}&tab=dtc`)}>${t('Foutcodes van de module')}</button>` : null}
    </div>
  </div>`;
}
