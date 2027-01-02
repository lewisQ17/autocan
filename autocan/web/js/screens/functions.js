// Functies: per car what exists and whether it is on, off or unknown; why unknown; what you need; source, confidence and risk; plan flow.
// Facts come from the backend recipes (docs/research/features.md); this screen never decides what is true or allowed.
import { html, useState, useEffect, useRef } from '../lib.js';
import { useHashParam } from '../nav.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { appState, vehicle, get, post, api, toast, errText, attempt, freshSignal } from '../api.js';
import { Card, Btn, AsyncBtn, Status, Empty, Note, ErrorNote, Field, Seg, SearchInput, Dialog, Kv, Disclosure, JobCard, useLatestJob } from '../ui.js';
import { riskInfo, num, DASH } from '../format.js';
import { confidenceText, listOf, useExpert, SourceLinks, PickFile } from './export.js';
import { startScan } from './overview.js';
import { NAMES, countText } from '../names.js';
import { LearnCard } from './functionslearn.js';
import { AfterRecipes } from '../afterrecipes.js';
import { t } from '../i18n.js';

const STATE = () => ({
  aan: { lvl: 'ok', text: t('Staat aan'), icon: 'checkCircle' },
  uit: { lvl: 'off', text: t('Staat uit'), icon: 'xCircle' },
  onbekend: { lvl: 'info', text: t('Weten we nog niet'), icon: 'info' },
});
const stateOf = (s) => STATE()[s] || STATE().onbekend;
// "Kan AutoCAN dit?" follows the backend's stage, so the sentence never contradicts the reason below it.
const STAGE_TEXT = () => ({ sgw: t('Op deze auto nu niet: de Security Gateway staat in de weg.'), zoek_blok: t('Ja, zodra het juiste blok gevonden en bevestigd is.'), bevestig_blok: t('Ja, zodra jij het gevonden blok bevestigt.'), nummering: t('Ja, zodra de nummering vaststaat.'), kies_model: t('Nog niet: AutoCAN moet eerst je model kennen.') });
const CATEGORY = () => ({ comfort: t('Comfort'), verlichting: t('Verlichting'), spiegels: t('Spiegels'), rijden: t('Rijden'), rijhulp: t('Rijhulp'), veiligheid: t('Veiligheid'), info: t('Informatie'), methode: t('Werkwijze') });
const catName = (c) => CATEGORY()[c] || c || t('Overig');
const APPLY = () => ({
  ja: t('AutoCAN kan dit zelf, met een backup vooraf.'),
  via_tool: t('AutoCAN kan dit nog niet. Je krijgt te zien wat bekend is en hoe AutoCAN het kan leren.'),
  nee: t('Dit kan niet met AutoCAN en we kennen geen veilige manier.'),
});

// Only recipes that say a module must be aligned afterwards get this line, with the tool the recipe names (make-neutral otherwise).
function alignLine(fn) {
  if (!fn || fn.requires_alignment !== true) return null;
  if (fn.can_apply === 'ja') return t('Daarna moeten de andere modules nog afgestemd worden. Dat doe je op dit scherm, bij Andere modules afstemmen.');
  return t('Daarna moeten de andere modules nog afgestemd worden (Andere modules afstemmen).');
}
// Jargon from the recipes, in plain words for Eenvoudig.
const plainWords = (t, expert) => (expert ? String(t || '') : String(t || '')
  .replace(/\bproxi[- ]?blok\b/gi, 'het instellingenblok van de module')
  .replace(/\bde proxi\b/gi, 'het instellingenblok van de module')
  .replace(/\bproxi\b/gi, 'instellingenblok')
  .replace(/\s*\(?uit de open lijst van OBDb\)?/gi, ''));
const capFirst = (t) => { const s = String(t || '').trim(); return s ? s[0].toUpperCase() + s.slice(1) : s; };
const isEmptyNeed = (n) => /^\s*(onbekend|nog onbekend|niets|geen)\.?\s*$/i.test(String(n || ''));

const CHECK = { ok: { lvl: 'ok', icon: 'checkCircle' }, nee: { lvl: 'crit', icon: 'xCircle' }, onbekend: { lvl: 'warn', icon: 'info' } };

// One tap per function: checklist, the concrete warning, then a plain "write" confirmation; result, what you still do yourself, one tap back.
function ToggleFlow({ fn, want, onClose, onChanged }) {
  const label = want === 'aan' ? t('Aanzetten') : t('Uitzetten');
  const [pre, setPre] = useState(null);
  const [preErr, setPreErr] = useState(null);
  const [checking, setChecking] = useState(false);
  const [plan, setPlan] = useState(null);
  const [planErr, setPlanErr] = useState(null);
  const [ask, setAsk] = useState(false);
  const [ack, setAck] = useState(false);
  const [charger, setCharger] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [undoneOk, setUndoneOk] = useState(null);
  const [safetyAck, setSafetyAck] = useState(false);
  const loadPre = async () => {
    setChecking(true); setPreErr(null);
    try { setPre(await get(`/api/functions/${encodeURIComponent(fn.id)}/preflight?want=${want}`, { timeout: 15000 })); }
    catch (e) { setPreErr(e); } finally { setChecking(false); }
  };
  useEffect(() => { loadPre(); }, [fn.id, want]);
  const makePlan = async () => {
    setPlanErr(null);
    try { setPlan(await post(`/api/functions/${encodeURIComponent(fn.id)}/plan`, { want, ...(fn.safety_relevant && safetyAck ? { safety_confirm: true } : {}) }, { timeout: 30000 })); }
    catch (e) { setPlanErr(e); }
  };
  const write = async () => {
    setBusy(true);
    try {
      const r = await post('/api/coding/apply', { plan_id: plan.plan_id, confirm: true, charger_connected: charger }, { timeout: 60000 });
      setResult(r); setAsk(false);
      toast(r.ok && r.verified ? 'ok' : 'error', r.ok && r.verified ? t('Geschreven en teruggelezen.') : r.explain || t('Schrijven is niet gelukt.'));
      onChanged();
    } catch (e) { toast('error', errText(e)); setAsk(false); }
    finally { setBusy(false); }
  };
  const undo = async () => {
    setBusy(true);
    try {
      const r = await post(`/api/coding/backups/${encodeURIComponent(result.backup)}/restore`, { confirm: true, charger_connected: charger }, { timeout: 60000 });
      setUndoneOk(r.ok && r.verified); toast(r.ok && r.verified ? 'ok' : 'error', r.ok && r.verified ? t('Teruggezet en gecontroleerd.') : r.explain || t('Terugzetten is niet gelukt.'));
      onChanged();
    } catch (e) { toast('error', errText(e)); }
    finally { setBusy(false); }
  };
  const blocked = pre && pre.blockers_nl && pre.blockers_nl.length > 0;
  const done = result && result.ok && result.verified;
  const diff = plan && plan.plan && (plan.plan.diff || []);
  return html`<div class="col" style="gap:10px;padding:12px 14px;border-radius:var(--radius-s);border:1px solid var(--line-2)">
    <div class="row"><b class="grow">${label}: ${fn.name_nl}</b><${Btn} sm kind="ghost" icon="x" label=${t('Sluiten')} title=${t('Sluiten')} onClick=${onClose} /></div>
    ${!pre && !preErr && html`<div class="prog ind"><i></i></div>`}
    ${preErr && html`<${ErrorNote} title=${t('Controle lukte niet')} error=${preErr} onRetry=${loadPre} />`}
    ${pre && !result && html`<div class="col" style="gap:6px">
      <div class="sec-h" style="margin:0">${t('Controle voor je begint')}</div>
      ${pre.checks.map((c) => { const st = CHECK[c.state] || CHECK.onbekend; return html`<div class="row" key=${c.key} style="align-items:flex-start;gap:8px">
        <span class=${`c-${st.lvl}`}><${Icon} name=${st.icon} size=${16} /></span>
        <span class="grow col" style="gap:0"><span class="small" style="font-weight:550">${c.label_nl}</span><span class="small muted">${c.detail_nl}</span></span>
      </div>`; })}
      <div><${Btn} sm kind="ghost" icon="refresh" busy=${checking} onClick=${loadPre}>${t('Opnieuw controleren')}<//></div>
    </div>`}
    ${pre && !result && !plan && html`<${Note} level="warn" title=${t('Wat er verandert')}>${want === 'aan' ? t('Dit zet de functie aan') : t('Dit zet de functie uit')} ${t('in de carrosseriecomputer. Dat is geen klik in een menu: de module krijgt een nieuwe instelling, en dat is op een echte auto niet getest door AutoCAN')}.<//>`}
    ${pre && !plan && !blocked && !result && fn.safety_relevant && html`<${Note} level="crit" title=${t('Dit raakt je veiligheid')}>
      <p style="margin:0 0 8px">${fn.name_nl} ${t('beschermt jou of anderen, of is wettelijk geregeld. Wijzigen kan je verzekering raken en is op de openbare weg soms verboden')}.</p>
      <label class="check"><input type="checkbox" checked=${safetyAck} onChange=${(e) => setSafetyAck(e.currentTarget.checked)} /><span>${t('Ik begrijp dat dit mijn eigen verantwoordelijkheid is')}</span></label>
    <//>`}
    ${pre && !plan && !blocked && !result && html`<div><${AsyncBtn} kind="primary" icon="doc" disabled=${fn.safety_relevant && !safetyAck} onClick=${makePlan}>${t('Toon wat er verandert')}<//></div>`}
    ${pre && blocked && !plan && !result && html`<${Note} level="warn" title=${t('Nog niet')}>${t('Los eerst op wat hierboven niet klopt.')}<//>`}
    ${planErr && html`<${ErrorNote} title=${t('Dit wordt geweigerd')} error=${planErr} onRetry=${makePlan} />`}
    ${plan && !result && html`<div class="col" style="gap:8px">
      ${plan.explain_nl && html`<p class="small muted" style="margin:0">${plan.explain_nl}</p>`}
      ${(diff || []).map((d) => html`<div class="small row" key=${d.byte}><span class="grow">${d.name}</span><span class="mono">${String(d.before).toUpperCase()} → <b class="c-acc">${String(d.after).toUpperCase()}</b></span></div>`)}
      ${(plan.warnings_nl || []).length > 0 && html`<${Note} level="warn" title=${t('Let op')}><ul>${plan.warnings_nl.map((w, i) => html`<li key=${i}>${w}</li>`)}</ul><//>`}
      ${(plan.after_steps || []).length > 0 && html`<${Note} level="info" title=${t('Daarna doe jij zelf nog')} icon="wrench"><ul>${plan.after_steps.map((w, i) => html`<li key=${i}>${w}</li>`)}</ul><//>`}
      <${AfterRecipes} ids=${plan.after_recipes || (plan.plan && plan.plan.after_recipes)} />
      ${!plan.nothing_to_do && html`<div class="row wrap"><${Btn} kind="danger solid" icon="alert" onClick=${() => { setAck(false); setAsk(true); }}>${label} (${t('schrijven')})…<//></div>`}
    </div>`}
    ${result && html`<div class="col" style="gap:8px">
      ${undoneOk !== true && html`<${Status} level=${done ? 'ok' : 'crit'}>${done ? (want === 'aan' ? t('Staat aan, teruggelezen en gecontroleerd') : t('Staat uit, teruggelezen en gecontroleerd')) : result.explain || t('Niet gelukt')}<//>`}
      ${result.explain && done && html`<p class="small muted" style="margin:0">${result.explain}</p>`}
      ${(result.after_steps || []).length > 0 && html`<${Note} level="info" title=${t('Dit moet nog')} icon="wrench"><ul>${result.after_steps.map((w, i) => html`<li key=${i}>${w}</li>`)}</ul><//>`}
      <${AfterRecipes} ids=${result.after_recipes} />
      ${undoneOk === true && html`<${Status} level="ok">${t('Teruggezet naar hoe het stond')}<//>`}
      ${result.backup && undoneOk !== true && html`<div class="row wrap"><${Btn} kind="ghost" icon="backup" busy=${busy} onClick=${undo}>${t('Terugzetten')}<//>
        <span class="small muted">${t('Zet de instelling terug zoals voor het schrijven (back-up van AutoCAN).')}</span></div>`}
    </div>`}
    <${Dialog} open=${ask} title=${t('{label}: echt schrijven naar de auto?', { label })} danger confirmText=${`Ja, ${label.toLowerCase()}`} busy=${busy} confirmDisabled=${!ack}
      onCancel=${() => setAsk(false)} onConfirm=${write}>
      <ul>
        <li>${t('Motor uit, contact aan, auto stil. Nog niet op een echte auto getest door AutoCAN.')}</li>
        <li>${t('AutoCAN maakt eerst automatisch een back-up en leest na het schrijven terug ter controle.')}</li>
        <li>${t('Verander één ding tegelijk. Bevalt het niet? Tik daarna op')} <b>${t('Terugzetten')}</b>.</li>
        ${alignLine(fn) && html`<li>${alignLine(fn)}</li>`}
      </ul>
      ${fn.safety_relevant && html`<${Note} level="crit" title=${t('Dit raakt je veiligheid')}>${t('Dit kan wettelijk verboden zijn en je verzekering raken.')}<//>`}
      <label class="check" style="margin-top:12px"><input type="checkbox" checked=${charger} onChange=${(e) => setCharger(e.currentTarget.checked)} /><span>${t('Er hangt een acculader aan de auto')}</span></label>
      <label class="check" style="margin-top:6px"><input type="checkbox" checked=${ack} onChange=${(e) => setAck(e.currentTarget.checked)} /><span>${t('Ik heb dit gelezen en neem het risico zelf')}</span></label>
    <//>
  </div>`;
}

function PlanResult({ plan: res, fn, onClose, onDone }) {
  const expert = useExpert();
  const plan = { ...res, ...(res.plan || {}), warnings: res.warnings_nl || (res.plan && res.plan.warnings) || res.warnings || [], after_steps: res.after_steps || (res.plan && res.plan.after_steps) || [],
    after_recipes: res.after_recipes || (res.plan && res.plan.after_recipes) || [] };
  const s = useStore(appState);
  const allowWrite = !!(s && s.settings && s.settings.allow_write);
  const [open, setOpen] = useState(false);
  const [ack, setAck] = useState(false);
  const [charger, setCharger] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const canWrite = !!plan.plan_id;
  const steps = plan.steps_nl || fn.steps_nl || [];
  const speed = freshSignal(['speed']);
  const speedZero = speed && speed.v === 0;
  const apply = async () => {
    setBusy(true);
    try {
      const r = await post('/api/coding/apply', { plan_id: plan.plan_id, confirm: true, charger_connected: charger }, { timeout: 60000 });
      setResult(r); setOpen(false);
      toast(r.ok && r.verified ? 'ok' : 'error', r.ok && r.verified ? t('Geschreven en gecontroleerd.') : r.explain || t('Schrijven is niet gelukt.'));
      onDone();
    } catch (e) { toast('error', errText(e)); setOpen(false); }
    finally { setBusy(false); }
  };
  return html`<div class="col" style="gap:10px;padding:12px 14px;border-radius:var(--radius-s);border:1px solid var(--line-2)">
    <div class="row"><b class="grow">${canWrite ? t('Plan (nog niets geschreven)') : t('Wat bekend is')}</b>
      <${Btn} sm kind="ghost" icon="x" label=${t('Sluiten')} title=${t('Sluiten')} onClick=${onClose} /></div>
    ${plan.explain_nl && html`<p class="small muted" style="margin:0">${plan.explain_nl}</p>`}
    ${plan.index_base_warning_nl && html`<${Note} level="warn" title=${t('Bytenummers')}>${plan.index_base_warning_nl}<//>`}
    ${expert && (plan.changes_nl || []).length > 0 && html`<div><div class="sec-h" style="margin:0 0 4px">${t('Wat er moet veranderen')}</div>
      <ul class="small" style="margin:0;padding-left:18px">${plan.changes_nl.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul></div>`}
    ${canWrite && (plan.diff || []).length > 0 && html`<div class="small">${plan.diff.map((d) => html`<div key=${d.byte} class="row"><span class="grow">${d.name || t('Instelling op plaats {byte}', { byte: d.byte })}</span><span class="mono">${String(d.before ?? '??').toUpperCase()} → <b class="c-acc">${String(d.after ?? '??').toUpperCase()}</b></span></div>`)}</div>`}
    ${steps.length > 0 && html`<ol class="small" style="margin:0;padding-left:18px">${steps.map((x, i) => html`<li key=${i} style="margin:3px 0">${x}</li>`)}</ol>`}
    ${(plan.warnings || []).length > 0 && html`<${Note} level="warn" title=${t('Let op')}><ul>${plan.warnings.map((w, i) => html`<li key=${i}>${w}</li>`)}</ul><//>`}
    ${(plan.after_steps || []).length > 0 && html`<${Note} level="info" title=${t('Daarna doe jij zelf nog')} icon="wrench"><ul>${plan.after_steps.map((w, i) => html`<li key=${i}>${w}</li>`)}</ul><//>`}
    ${!result && html`<${AfterRecipes} ids=${plan.after_recipes} />`}
    ${!canWrite && html`<p class="small" style="margin:0"><a data-want href=${`#bijdragen?wil=${encodeURIComponent(fn.name_nl || fn.id)}`}>${t('Deel dat je dit wil kunnen')}</a></p>`}
    ${canWrite && !result && html`<div class="row wrap">
      <${Btn} kind="danger solid" icon="alert" onClick=${() => setOpen(true)}>${t('Schrijven…')}<//>
      ${!allowWrite && html`<span class="small muted">${t('Zet eerst')} <a href="#settings">${NAMES.schrijven}</a> ${t('aan.')}</span>`}
    </div>`}
    ${result && html`<${Status} level=${result.ok && result.verified ? 'ok' : 'crit'}>${result.ok && result.verified ? t('Geschreven en teruggelezen: klopt') : result.explain || t('Niet gelukt')}<//>`}
    ${result && html`<${AfterRecipes} ids=${result.after_recipes || plan.after_recipes} />`}
    <${Dialog} open=${open} title=${t('Echt schrijven naar de auto?')} danger confirmText=${t('Ja, schrijf nu')} busy=${busy} confirmDisabled=${!ack || !allowWrite}
      onCancel=${() => { setOpen(false); setAck(false); }} onConfirm=${apply}>
      <ul>
        <li>${t('De auto moet stilstaan, contact aan, motor uit')}. ${speedZero ? html`<span class="c-ok">${t('Snelheid 0 gemeten.')}</span>` : html`<span class="c-warn">${t('Snelheid onbekend: AutoCAN weigert tot ze 0 is.')}</span>`}</li>
        <li>${t('AutoCAN maakt eerst automatisch een backup en leest na het schrijven terug ter controle.')}</li>
        <li>${t('Nooit getest op een echte auto. Gebruik een acculader.')}</li>
        <li>${t('Verander één ding tegelijk. Met de back-up zet je het later terug (Coderen › Back-ups).')}</li>
        ${alignLine(fn) && html`<li>${alignLine(fn)}</li>`}
      </ul>
      ${fn.safety_relevant && html`<${Note} level="crit" title=${t('Dit raakt je veiligheid')}>${t('Dit kan wettelijk verboden zijn en je verzekering raken.')}<//>`}
      <label class="check" style="margin-top:12px"><input type="checkbox" checked=${charger} onChange=${(e) => setCharger(e.currentTarget.checked)} /><span>${t('Er hangt een acculader aan de auto')}</span></label>
      <label class="check" style="margin-top:6px"><input type="checkbox" checked=${ack} onChange=${(e) => setAck(e.currentTarget.checked)} /><span>${t('Ik heb dit gelezen en neem het risico zelf')}</span></label>
    <//>
  </div>`;
}

// Byte masks like (|= 0x8C) mean nothing to an owner: Expert only.
const plainText = (t, expert) => (expert ? t : String(t || '').replace(/\s*\(\|=\s*0x[0-9A-Fa-f]+\)/g, ''));

// The status word of one row: "Staat aan", "Weten we nog niet" or, when AutoCAN cannot read this make, "Uitleg met bron".
const rowStatus = (fn) => (fn.unreadable && (fn.state || 'onbekend') === 'onbekend' ? { lvl: 'info', text: t('Uitleg met bron'), icon: 'info' } : stateOf(fn.state));

function FunctionRow({ fn, onChanged, hideStatus = false }) {
  const expert = useExpert();
  const veh = useStore(vehicle);
  const ecus = (veh && veh.ecus) || [];
  const [where, setWhere] = useState({ ecu: '', did: '' });
  const blockKnown = !!(fn.apply && fn.apply.block_known);
  const canPlan = fn.can_apply !== 'ja' || blockKnown || (where.ecu && /^[0-9a-f]{1,4}$/i.test(where.did));
  const [open, setOpen] = useState(false);
  const [plan, setPlan] = useState(null);
  const [safetyOpen, setSafetyOpen] = useState(false);
  const [safetyAck, setSafetyAck] = useState(false);
  const [toggle, setToggle] = useState(null);
  const applyInfo = fn.apply || {};
  const st = rowStatus(fn);
  const risk = riskInfo(fn.risk);
  // "Kan AutoCAN dit?": the backend's own reason when there is one, else the stage/apply sentence; never both.
  const canText = applyInfo.why_not_nl || STAGE_TEXT()[applyInfo.stage] || APPLY()[fn.can_apply] || t('Nog onbekend.');
  const seen = new Set([canText, fn.tool, fn.hardware_needed, fn.how_known].filter(Boolean).map((x) => String(x).trim().toLowerCase()));
  const needs = [...new Set((applyInfo.needs_nl || []).map((n) => String(n || '').trim()))]
    .filter((n) => n && !isEmptyNeed(n) && !seen.has(n.toLowerCase()) && ![...seen].some((x) => x.includes(n.toLowerCase().replace(/\.$/, ''))));
  const howKnown = capFirst(plainWords(fn.how_known, expert)) || t('Dat kunnen we op deze auto nog niet nagaan.');
  const hasTool = fn.hardware_needed || fn.tool;
  const makePlan = async () => {
    const body = { ...(fn.safety_relevant ? { safety_confirm: true } : {}), ...(fn.can_apply === 'ja' && !blockKnown ? { ecu: where.ecu, did: parseInt(where.did, 16) } : {}) };
    const r = await attempt(() => post(`/api/functions/${encodeURIComponent(fn.id)}/plan`, body, { timeout: 30000 }));
    if (r) setPlan(r);
  };
  const start = () => { if (fn.safety_relevant) { setSafetyAck(false); setSafetyOpen(true); } else return makePlan(); return undefined; };
  return html`<div class="dtc fn-row">
    <button type="button" class="dtc-row" aria-expanded=${open} onClick=${() => setOpen(!open)}>
      ${!hideStatus && html`<span class=${`fn-ic c-${st.lvl}`}><${Icon} name=${st.icon} title=${st.text} /></span>`}
      <span class="grow col" style="gap:1px;min-width:0">
        <span class="fn-title">${fn.name_nl}</span>
        <span class="small muted clamp2">${plainWords(plainText(fn.what_nl, expert), expert)}</span>
        ${!hideStatus && html`<span class=${`small st ${st.lvl} fn-st-under`}><${Icon} name=${st.icon} size=${14} />${st.text}</span>`}
      </span>
      ${!hideStatus && html`<span class=${`small st ${st.lvl} fn-st-side`}>${st.text}</span>`}
      <span class=${`chev ${open ? 'open' : ''}`}><${Icon} name="chevRight" size=${16} /></span>
    </button>
    ${open && html`<div class="dtc-body">
      <div class="col" style="gap:14px">
        <div><h4>${t('Hoe weten we dat?')}</h4><p>${howKnown}</p>
          ${fn.state_detail_nl && html`<p class="small muted" style="margin-top:4px">${plainWords(fn.state_detail_nl, expert)}</p>`}
          ${fn.reading_nl && html`<p class="small muted" style="margin-top:4px">${plainWords(fn.reading_nl, expert)}</p>`}
          ${fn.check_nl && html`<p class="small muted" style="margin-top:4px">${t('Zo zie je zelf of het aan staat')}: ${fn.check_nl}</p>`}</div>
        ${(fn.warnings_nl || []).length > 0 && html`<${Note} level="warn" title=${t('Let op')}><ul>${fn.warnings_nl.map((w, i) => html`<li key=${i}>${plainWords(w, expert)}</li>`)}</ul><//>`}
        ${fn.safety_relevant && html`<${Note} level="crit" title=${t('Raakt je veiligheid')}>${t('Wijzigen vraagt een extra bevestiging. Programma\'s van buitenaf mogen dit nooit.')}<//>`}
        <div><h4>${t('Kan AutoCAN dit?')}</h4><p>${plainWords(canText, expert)}</p>
          ${fn.can_apply !== 'ja' && !fn.safety_relevant && html`<p class="small"><a href=${`#functions?leer=${encodeURIComponent(fn.name_nl)}`}>${t('Leer dit zelf op jouw auto')}</a></p>`}
          ${needs.length > 0 && html`<ul class="small muted" style="margin:6px 0 0;padding-left:18px">${needs.map((n, i) => html`<li key=${i}>${plainWords(n, expert)}</li>`)}</ul>`}
        </div>
        ${applyInfo.button && html`<${Note} level="info" title=${t('Zo doe je het veilig')} icon="shield"><ul>
          <li>${t('AutoCAN maakt eerst een back-up van de module.')}</li>
          <li>${t('Verander één ding tegelijk en kijk of het werkt.')}</li>
          <li>${t('Bevalt het niet? Met')} <b>${t('Terugzetten')}</b> ${t('staat alles weer zoals het was.')}</li></ul><//>`}
        ${applyInfo.button && !toggle && html`<div class="row wrap">
          ${fn.state !== 'aan' && html`<${Btn} kind="primary" icon="power" onClick=${() => setToggle('aan')}>${t('Aanzetten')}<//>`}
          ${fn.state !== 'uit' && html`<${Btn} kind="ghost" icon="power" onClick=${() => setToggle('uit')}>${t('Uitzetten')}<//>`}
        </div>`}
        ${toggle && html`<${ToggleFlow} fn=${fn} want=${toggle} onClose=${() => setToggle(null)} onChanged=${onChanged} />`}
        ${fn.steps_hidden_nl && html`<p class="small muted" style="margin:0">${fn.steps_hidden_nl}</p>`}
        ${(fn.steps_nl || []).length > 0 && !plan && (applyInfo.stage === 'tool' || fn.can_apply !== 'ja'
          ? html`<div><h4>${t('Stappen')}</h4><ol style="margin:0;padding-left:18px;font-size:14px">${fn.steps_nl.map((x, i) => html`<li key=${i} style="margin:3px 0">${x}</li>`)}</ol></div>`
          : html`<${Disclosure} summary=${t('Wat bekend is en hoe AutoCAN het leert')}><ol style="margin:0;padding-left:18px;font-size:14px">${fn.steps_nl.map((x, i) => html`<li key=${i} style="margin:3px 0">${x}</li>`)}</ol><//>`)}
        ${plan && html`<${PlanResult} plan=${plan} fn=${fn} onClose=${() => setPlan(null)} onDone=${onChanged} />`}
        ${fn.can_apply === 'ja' && applyInfo.stage === 'catalogus' && !blockKnown && !plan && html`<div class="form-grid">
          <${Field} label=${t('Module')} help=${!ecus.length ? t('Doe eerst een Diepe scan.') : t('Waar deze instelling in staat.')}>
            <select class="inp" value=${where.ecu} disabled=${!ecus.length} onChange=${(e) => setWhere({ ...where, ecu: e.currentTarget.value })}>
              <option value="">${t('Kies…')}</option>${ecus.map((e) => html`<option value=${e.key} key=${e.key}>${e.name}</option>`)}</select><//>
          <${Field} label=${t('Plaats in de module')} help=${t('Niet zeker? Zoek ze bij Coderen (Expert).')}>
            <input class="inp mono" value=${where.did} placeholder=${t('bv. f1a5')} spellcheck="false" onInput=${(e) => setWhere({ ...where, did: e.currentTarget.value.trim() })} /><//>
        </div>`}
        ${fn.can_apply !== 'nee' && !plan && !applyInfo.button && (applyInfo.stage === 'catalogus' || applyInfo.stage === 'tool' || fn.can_apply === 'via_tool') && html`<div class="row"><${AsyncBtn} kind="primary" icon="doc" disabled=${!canPlan} onClick=${start}>${fn.can_apply === 'ja' ? t('Maak een plan') : t('Toon wat ik moet doen')}<//></div>`}
      </div>
      <div class="col" style="gap:14px">
        <div><h4>${t('Wat heb je nodig?')}</h4><p>${hasTool && !isEmptyNeed(hasTool) ? plainWords(hasTool, expert) : t('Niets extra gemeld.')}</p></div>
        <div><h4>${t('Risico')}</h4><${Status} level=${risk.level} icon=${risk.icon}>${risk.text}<//></div>
        <div><h4>${t('Hoe zeker is dit?')}</h4><p>${fn.confidence_label || confidenceText(fn.confidence)}${fn.reported_for ? t(' · gemeld voor {reported_for}', { reported_for: fn.reported_for }) : ''}</p>
          ${fn.confidence_nl && html`<p class="small muted" style="margin-top:4px">${fn.confidence_nl}</p>`}</div>
        <div><h4>${t('Bronnen')}</h4><div class="small"><${SourceLinks} sources=${fn.sources} />${fn.source_note_nl && html`<p class="small muted" style="margin-top:4px">${fn.source_note_nl}</p>`}</div></div>
        ${expert && fn.recipe != null && html`<div><h4>${t('Recept')}</h4><pre class="prop-pre mono" style="overflow-x:auto">${typeof fn.recipe === 'string' ? fn.recipe : JSON.stringify(fn.recipe, null, 2)}</pre></div>`}
      </div>
    </div>`}
    <${Dialog} open=${safetyOpen} title=${t('Dit raakt je veiligheid')} level="crit" danger confirmText=${t('Ik begrijp het, ga verder')} confirmDisabled=${!safetyAck}
      onCancel=${() => setSafetyOpen(false)} onConfirm=${() => { setSafetyOpen(false); makePlan(); }}>
      <p style="margin:0 0 8px"><b>${fn.name_nl}</b> ${t('beschermt jou of anderen, of is wettelijk geregeld.')}</p>
      <p class="small" style="margin:0">${t('Wijzigen kan je verzekering raken en is op de openbare weg soms verboden. Er wordt nu alleen een plan gemaakt; er wordt nog niets geschreven.')}</p>
      <label class="check" style="margin-top:12px"><input type="checkbox" checked=${safetyAck} onChange=${(e) => setSafetyAck(e.currentTarget.checked)} /><span>${t('Ik begrijp dat dit mijn eigen verantwoordelijkheid is')}</span></label>
    <//>
  </div>`;
}

// The block AutoCAN read in the car itself, in plain words. A pasted read-out has its own list, so that one is not shown twice.
function OwnBlock() {
  const [view, setView] = useState(null);
  useEffect(() => { let off = false; api('/api/functions/proxi').then((r) => { if (!off) setView(r); }).catch(() => {}); return () => { off = true; }; }, []);
  const rows = listOf(view, 'rows');
  if (!view || !view.loaded || view.source === 'proxi_dump' || !rows.some((r) => (r.meanings || []).length)) return null;
  return html`<${Disclosure} summary=${t('Wat je auto over zichzelf zegt')}><${BlockMeaning} rows=${rows} /><//>`;
}

function FindCard({ block, onChanged }) {
  const job = useLatestJob(['functions_scan']);
  const running = job && job.state === 'running';
  const [err, setErr] = useState(null);
  const [starting, setStarting] = useState(false);
  const [ask, setAsk] = useState(null);       // the block or candidate being confirmed
  const [ack, setAck] = useState(false);
  const [base, setBase] = useState('');
  const [busy, setBusy] = useState(false);
  const lastDone = useRef(null);
  useEffect(() => {
    if (job && job.state !== 'running' && job.id !== lastDone.current) { lastDone.current = job.id; onChanged(); }
  }, [job && job.id, job && job.state]);
  const start = async () => {
    setStarting(true); setErr(null);
    try { await post('/api/functions/scan', {}); } catch (e) { setErr(e); } finally { setStarting(false); }
  };
  const openConfirm = (c, needsBase) => { setAck(false); setBase(''); setAsk({ ...c, needs_base_choice: needsBase }); };   // the numbering is never pre-filled: a human chooses it
  const confirm = async () => {
    setBusy(true);
    try {
      await post('/api/functions/block/confirm', { ecu: ask.ecu || (block && block.ecu), did: ask.did, confirm: true, ...(ask.needs_base_choice && base !== '' ? { index_base: Number(base) } : {}) }, { timeout: 30000 });
      toast('ok', t('Blok bevestigd.')); setAsk(null); onChanged();
    } catch (e) { toast('error', errText(e)); }
    finally { setBusy(false); }
  };
  const b = block || { state: 'geen', summary_nl: t('Nog niet gezocht.') };
  const found = b.block;
  const cands = (b.candidates || []).filter((c) => !found || c.did !== found.did);
  return html`<${Card} title=${t('Zoek mijn instellingen')} icon="search" sub=${t('AutoCAN leest de carrosseriecomputer, alleen lezen. Daarna zie je per functie of ze aan of uit staat.')}>
    <div class="col" style="gap:10px">
      <p class="small muted" style="margin:0">${b.summary_nl}</p>
      ${running ? html`<${JobCard} job=${job} title=${t('Zoeken')} percent=${false} />` : html`<div class="row wrap"><${AsyncBtn} kind=${found && found.confirmed ? 'ghost' : 'primary'} icon="search" busy=${starting} onClick=${start}>${b.state === 'geen' ? t('Zoek mijn instellingen') : t('Opnieuw zoeken')}<//></div>`}
      ${err && html`<${ErrorNote} title=${t('Zoeken lukte niet')} error=${err} onRetry=${start} />`}
      ${job && job.state === 'error' && html`<${Note} level="warn" title=${t('Zoeken lukte niet')}>${job.error || t('Er ging iets mis tijdens het zoeken.')}<//>`}
      ${found && html`<div class="col" style="gap:6px;padding:10px 12px;border-radius:var(--radius-s);border:1px solid var(--line-2)">
        <div class="row wrap"><b class="grow">${found.confirmed ? t('Bevestigd blok') : t('AutoCAN denkt dit gevonden te hebben')}</b>
          <${Status} level=${found.confirmed ? 'ok' : 'warn'} icon=${found.confirmed ? 'checkCircle' : 'alert'}>${found.confirmed ? t('Door jou bevestigd') : t('Nog niet bevestigd')}<//></div>
        <div class="small muted">${t('Module')} ${found.ecu_name || found.ecu}. ${t('Plaats in de module')}: <span class="mono">${(found.did_hex || '').toUpperCase()}</span>, ${found.length} bytes.</div>
        <div><div class="sec-h" style="margin:4px 0">${t('Waarom AutoCAN dit denkt')}</div>
          <ul class="small" style="margin:0;padding-left:18px">${(found.reasons_nl || []).map((r, i) => html`<li key=${i} style="margin:2px 0">${r}</li>`)}</ul></div>
        ${!found.confirmed && html`<div class="row wrap" style="margin-top:4px"><${Btn} kind="primary" icon="check" onClick=${() => openConfirm(found, found.needs_base_choice)}>${t('Dit klopt, bevestigen…')}<//></div>`}
        ${found.confirmed && found.needs_base_choice && html`<div class="row wrap" style="margin-top:4px"><${Btn} kind="primary" icon="check" onClick=${() => openConfirm(found, true)}>${t('Kies de nummering…')}<//></div>`}
        <${OwnBlock} key=${`${found.did}:${found.confirmed}`} />
      </div>`}
      ${cands.length > 0 && html`<div class="col" style="gap:6px">
        <div class="sec-h" style="margin:0">${found ? t('Ook gezien') : t('Mogelijke blokken')}</div>
        ${cands.map((c) => html`<div key=${c.did} class="col" style="gap:4px;padding:8px 0;border-top:1px solid var(--line-2)">
          <div class="row wrap"><span class="mono small grow">${(c.did_hex || '').toUpperCase()} · ${c.length} bytes</span>
            <${Btn} sm kind="ghost" onClick=${() => openConfirm({ ...c, ecu: b.ecu, needs_base_choice: true }, true)}>${t('Dit is mijn blok…')}<//></div>
          <ul class="small muted" style="margin:0;padding-left:18px">${(c.reasons_nl || []).map((r, i) => html`<li key=${i}>${r}</li>`)}</ul>
        </div>`)}
      </div>`}
      ${b.state === 'geen' && html`<p class="small muted" style="margin:0">${t('Dit kan een kwartier tot ruim een half uur duren en verandert niets aan de auto. Je mag dit scherm verlaten; AutoCAN zoekt verder. Zolang jij het gevonden blok niet bevestigt, schrijft AutoCAN niets.')}</p>`}
    </div>
    <${Dialog} open=${!!ask} title=${t('Is dit jouw blok?')} icon="alert" confirmText=${t('Ja, dit is het')} busy=${busy} confirmDisabled=${!ack || (ask && ask.needs_base_choice && base === '')}
      onCancel=${() => setAsk(null)} onConfirm=${confirm}>
      <p class="small" style="margin:0 0 8px">${t('AutoCAN kan niet bewijzen dat dit de instellingen van je auto zijn. Het is een gok op basis van wat er in het blok staat. Na je bevestiging kan AutoCAN hier echt in schrijven.')}</p>
      ${ask && ask.needs_base_choice && ask.base != null && html`<p class="small muted" style="margin:0 0 8px">${t('De inhoud van het blok wijst naar tellen vanaf')} ${ask.base}, ${t('maar dat is niet bewezen: de vaste tekst OUTPUT-SIT staat er niet op de verwachte plek')}.</p>`}
      ${ask && ask.needs_base_choice && html`<${Field} label=${t('Bytes tellen vanaf')} help=${t('Kies dit alleen als je het zeker weet, bijvoorbeeld uit je eigen uitlezing.')}>
        <select class="inp" style="max-width:220px" value=${base} onChange=${(e) => setBase(e.currentTarget.value)}><option value="">${t('Kies…')}</option><option value="0">0</option><option value="1">1</option></select><//>`}
      <label class="check" style="margin-top:12px"><input type="checkbox" checked=${ack} onChange=${(e) => setAck(e.currentTarget.checked)} /><span>${t('Ik heb gelezen waarom AutoCAN dit denkt en het klopt')}</span></label>
    <//>
  <//>`;
}

const ALIGN_STATE = () => ({
  gelijk: ['ok', 'checkCircle', t('Gelijk')], verschilt: ['warn', 'alert', t('Moet afgestemd worden')], ander_blok: ['off', 'minusCircle', t('Heeft dit blok niet')],
  niet_leesbaar: ['off', 'info', t('Niet te lezen')], nooit: ['off', 'minusCircle', t('Blijft altijd ongemoeid')],
  naamloos: ['off', 'minusCircle', t('Naam onbekend, blijft ongemoeid')],
});

// After a change every module that keeps a copy of the settings must get the same block (proxi alignment). Look first (read only), then write.
export function AlignCard({ onChanged }) {
  const job = useLatestJob(['align_survey', 'align_apply']);
  const running = job && job.state === 'running';
  const [st, setSt] = useState(null);
  const [err, setErr] = useState(null);
  const [ask, setAsk] = useState(false);
  const [word, setWord] = useState('');
  const [charger, setCharger] = useState(false);
  const [busy, setBusy] = useState(false);
  const load = async () => { try { setSt(await get('/api/functions/align', { timeout: 15000 })); } catch (e) { setErr(e); } };
  useEffect(() => { if (!running) load(); }, [job && job.id, job && job.state]);
  useEffect(() => { if (job && job.kind === 'align_apply' && job.state !== 'running') onChanged(); }, [job && job.id, job && job.state]);
  const survey = async () => { setErr(null); try { await post('/api/functions/align/survey', {}); } catch (e) { setErr(e); } };
  if (!st) return err ? html`<${ErrorNote} title=${t('Modules nakijken lukte niet')} error=${err} onRetry=${load} />` : null;
  const mods = st.modules || [];
  const targets = mods.filter((m) => m.state === 'verschilt');
  const rest = mods.filter((m) => m.state !== 'verschilt');
  const last = st.last_run;
  const apply = async () => {
    setBusy(true); setErr(null);
    try { await post('/api/functions/align/apply', { confirm: true, confirm_text: word, modules: targets.map((m) => m.key), charger_connected: charger }, { timeout: 30000 }); }
    catch (e) { setErr(e); } finally { setBusy(false); setAsk(false); setWord(''); }
  };
  const row = (m) => { const [lvl, icon, text] = ALIGN_STATE()[m.state] || ALIGN_STATE().niet_leesbaar;
    return html`<div key=${m.key} class="row wrap" style="padding:8px 0;border-top:1px solid var(--line-2)"><span class="grow">${m.name}${m.why && html`<span class="small muted" style="display:block">${m.why}</span>`}</span><${Status} level=${lvl} icon=${icon}>${text}<//></div>`; };
  return html`<${Card} title=${t('Andere modules afstemmen')} icon="layers" id="afstemmen" sub=${t('Stuur, remmen, camera en andere modules bewaren dezelfde instellingen. Na een wijziging moeten ze weer gelijk zijn.')}>
    <div class="col" style="gap:10px">
      <p class="small muted" style="margin:0">${st.summary_nl}</p>
      ${st.problem_nl && html`<${Note} level="crit" title=${t('Zo niet afstemmen')}>${st.problem_nl}<//>`}
      ${running ? html`<${JobCard} job=${job} title=${job.kind === 'align_apply' ? t('Afstemmen') : t('Nakijken')} />` : html`<div class="row wrap">
        <${AsyncBtn} kind=${targets.length ? 'ghost' : 'primary'} icon="search" onClick=${survey}>${t('Modules nakijken')}<//>
        ${targets.length > 0 && !st.problem_nl && html`<${Btn} kind="danger solid" icon="alert" onClick=${() => { setWord(''); setAsk(true); }}>${t('Afstemmen…')}<//>`}</div>`}
      ${err && html`<${ErrorNote} title=${t('Dat lukte niet')} error=${err} />`}
      ${job && job.state === 'error' && html`<${Note} level="warn" title=${t('Dat lukte niet')}>${job.error}<//>`}
      ${last && !running && html`<${Note} level=${last.ok ? 'ok' : 'crit'} title=${last.ok ? ((last.not_aligned || []).length ? t('Afgestemd, op enkele modules na') : t('Alles is gelijk')) : t('Afstemmen is niet afgerond')}>${last.explain}<//>`}
      ${targets.length > 0 && html`<div>${targets.map(row)}</div>`}
      ${rest.length > 0 && html`<${Disclosure} summary=${t('Alle andere modules ({n})', { n: rest.length })}>${rest.map(row)}<//>`}
    </div>
    <${Dialog} open=${ask} title=${t('{n} modules afstemmen?', { n: targets.length })} danger confirmText=${t('Ja, afstemmen')} busy=${busy} confirmDisabled=${word.trim().toLowerCase() !== st.confirm_word}
      onCancel=${() => setAsk(false)} onConfirm=${apply}>
      <ul>
        <li>${t('Dit schrijft ook naar stuur, remmen en airbag. Nog nooit op een echte auto getest.')}</li>
        <li>${t('Elke module krijgt eerst een back-up. Weigert er één, dan zet AutoCAN alles terug.')}</li>
        <li>${t('Motor uit, contact aan, auto stil, acculader erop. Laat de kabel zitten tot het klaar is.')}</li>
      </ul>
      <label class="check" style="margin-top:12px"><input type="checkbox" checked=${charger} onChange=${(e) => setCharger(e.currentTarget.checked)} /><span>${t('Er hangt een acculader aan de auto')}</span></label>
      <${Field} label=${t('Typ {word} om te bevestigen', { word: st.confirm_word })}><input class="inp" autocomplete="off" autocapitalize="off" value=${word} onInput=${(e) => setWord(e.currentTarget.value)} /><//>
    <//>
  <//>`;
}

// What the settings block of the car says, in plain words: only bytes something is known about. Used for a pasted read-out and for the block read in the car.
function BlockMeaning({ rows }) {
  const expert = useExpert();
  const known = rows.filter((r) => (r.meanings || []).length || (r.hints || []).length || r.header_nl || r.candidates);
  const named = known.flatMap((r) => (r.meanings || []).map((m) => ({ ...m, key: `${r.index}:${m.item_id}` })));
  return html`
    ${named.length > 0 && html`<div class="list" data-block-meaning>${named.map((m) => {
      const st = m.state === 'uitleg' ? null : stateOf(m.state);
      return html`<div class="li" key=${m.key} style="padding-left:0;padding-right:0;align-items:flex-start">
        <span class="grow col" style="gap:1px"><span class="t small">${m.name_nl}</span>${st || m.source_note_nl ? html`<span class="s">${st ? m.reading_nl || m.label_nl || '' : m.source_note_nl}</span>` : null}</span>
        ${st ? html`<${Status} level=${st.lvl} icon=${st.icon}>${st.text}<//>` : html`<span class="small" style="text-align:right;max-width:55%">${m.reading_nl}${m.confidence === 'onbevestigd' ? html` <span class="muted">(${t('onzeker')})</span>` : null}</span>`}
      </div>`;
    })}</div>`}
    ${expert && known.length > 0 && html`<div style="overflow-x:auto"><table class="tbl small"><thead><tr><th>${t('Byte')}</th><th>${t('Waarde')}</th><th>${t('Bits')}</th><th>${t('Betekenis')}</th></tr></thead>
      <tbody>${known.map((b) => html`<tr key=${b.index}><td class="num">${b.byte ?? `${b.index}?`}</td><td class="mono">${b.hex ?? DASH}</td><td class="mono tiny">${b.bits ?? DASH}</td>
        <td>${[...(b.meanings || []).map((m) => `${m.label_nl || m.name_nl}${m.reading_nl ? `: ${m.reading_nl}` : ''}`), ...(b.hints || []).map((h) => t('{topic_nl} (alleen onderwerp)', { topic_nl: h.topic_nl })), b.header_nl].filter(Boolean).join(' · ') || t('Onbekend')}</td></tr>`)}</tbody></table></div>`}`;
}

function ProxiCard({ onImported }) {
  const expert = useExpert();
  const [hex, setHex] = useState('');
  const [base, setBase] = useState('');
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState(null);
  const [err, setErr] = useState(null);
  const send = async (opts) => {
    setBusy(true); setErr(null); setRes(null);
    try { const r = await api('/api/functions/proxi/import', { method: 'POST', timeout: 20000, ...opts }); setRes(r); onImported(); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const baseArg = base === '' ? {} : { index_base: Number(base) };
  const byHex = () => send({ body: { hex: hex.trim(), ...baseArg } });
  const byFile = (file) => { const form = new FormData(); form.append('file', file); if (base !== '') form.append('index_base', base); send({ form }); };
  const rows = listOf(res, 'rows');
  return html`<${Card} title=${t('Ik heb een uitlezing van een ander programma')} icon="doc" sub=${t('Plak de uitlezing van een ander diagnoseprogramma')}>
    <div class="col" style="gap:10px">
      <p class="small muted" style="margin:0">${t('AutoCAN leest alleen wat erin staat en schrijft niets naar de auto. Zo zie je welke functies aan of uit staan.')}</p>
      <${Field} label=${t('Uitlezing')}><textarea class="inp mono" rows="3" value=${hex} placeholder=${t('Bv. 4F 55 54 50 55 54 …')} spellcheck="false" onInput=${(e) => setHex(e.currentTarget.value)}></textarea><//>
      ${expert && html`<${Field} label=${t('Bytes tellen vanaf')} help=${t('Automatisch leidt het af uit de uitlezing; kies zelf als je het zeker weet.')}>
        <select class="inp" style="max-width:220px" value=${base} onChange=${(e) => setBase(e.currentTarget.value)}><option value="">${t('Automatisch')}</option><option value="0">0</option><option value="1">1</option></select><//>`}
      <div class="row wrap">
        <${AsyncBtn} sm kind="primary" icon="search" busy=${busy} disabled=${!hex.trim()} onClick=${byHex}>${t('Lees uit')}<//>
        <${PickFile} accept=".txt,.csv,.bin,.hex" busy=${busy} onFile=${byFile}>${t('Bestand kiezen')}<//>
      </div>
      ${err && html`<${ErrorNote} title=${t('Lezen lukte niet')} error=${err} />`}
      ${res && html`<${Note} level=${res.index_base && res.index_base.base != null ? 'ok' : 'warn'} title=${t('{v} bytes gelezen', { v: res.length ?? rows.length })}>${res.summary_nl || t('Gelezen.')}${res.note_nl ? html`<div class="small" style="margin-top:6px">${res.note_nl}</div>` : ''}<//>`}
      ${(res && res.warnings || []).map((w, i) => html`<${Note} key=${i} level="warn">${w}<//>`)}
      <${BlockMeaning} rows=${rows} />
    </div>
  <//>`;
}

// Merk/model/jaar kiezen: alleen om recepten te bekijken, nooit om iets te schrijven. De keuze wordt per auto (chassisnummer) in deze browser onthouden.
const PICK_KEY = 'autocan.functions.pick';
const makeLabel = (m) => (/^[a-z]{1,3}$/.test(String(m || '')) ? String(m).toUpperCase() : String(m || '').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()));
function readPick(vin) {
  try { const all = JSON.parse(localStorage.getItem(PICK_KEY) || '{}'); const p = all[vin || 'geen']; return p && typeof p === 'object' ? p : {}; } catch (e) { return {}; }
}
function savePick(vin, pick) {
  try { const all = JSON.parse(localStorage.getItem(PICK_KEY) || '{}'); all[vin || 'geen'] = pick; localStorage.setItem(PICK_KEY, JSON.stringify(all)); } catch (e) { console.debug('keuze niet bewaard', e && e.message); }
}
// Welk model is deze auto? Dat zegt het chassisnummer niet altijd, en schrijven kan pas als het recept voor dit model gemeld is. Dit is wat de mens zelf zegt.
function ModelCard({ suggestions, compact, current, onSaved }) {
  const [custom, setCustom] = useState('');
  const [busy, setBusy] = useState(false);
  const save = async (model) => {
    const value = String(model || '').trim();
    if (!value) { toast('error', t('Vul eerst een model in.')); return; }
    setBusy(true);
    try { await post('/api/vehicle/profile', { model: value }, { timeout: 15000 }); toast('ok', t('Model bewaard: {value}.', { value })); setCustom(''); onSaved(); }
    catch (e) { toast('error', errText(e)); }
    finally { setBusy(false); }
  };
  const form = html`<div class="col" style="gap:10px">
    ${suggestions.length > 0 && html`<div class="row wrap" id="model-choices">${suggestions.map((m) => html`<${Btn} key=${m} kind=${compact ? 'ghost' : 'primary'} disabled=${busy || makeLabel(m) === makeLabel(current)} onClick=${() => save(makeLabel(m))}>${makeLabel(m)}<//>`)}</div>`}
    <div class="row wrap" style="align-items:flex-end;gap:8px">
      <div class="grow" style="min-width:180px"><${Field} label=${t('Ander model')}><input class="inp" aria-label=${t('Ander model')} value=${custom} placeholder=${t('Bv. Tonale')} maxlength="40" onInput=${(e) => setCustom(e.currentTarget.value)} /><//></div>
      <${Btn} kind="ghost" disabled=${busy || !custom.trim()} onClick=${() => save(custom)}>${t('Bewaar')}<//>
    </div>
  </div>`;
  if (compact) return html`<${Disclosure} summary=${t('Verkeerd model? Aanpassen')}>${form}<//>`;
  return html`<div id="model-card"><${Note} level="info" title=${t('Welk model is je auto?')}>${t('Het chassisnummer zegt niet welk model dit is, en sommige functies zijn alleen voor bepaalde modellen gemeld. Kies het zelf: pas dan kan AutoCAN ze aan- of uitzetten.')}<//><div style="margin-top:10px">${form}</div></div>`;
}

function MakePicker({ makes, pick, onPick, known }) {
  const [model, setModel] = useState(pick.model || '');
  const [year, setYear] = useState(pick.year || '');
  useEffect(() => { setModel(pick.model || ''); setYear(pick.year || ''); }, [pick.make]);
  const commit = (patch) => onPick({ ...pick, ...patch });
  return html`<div class="col" style="gap:8px" id="make-picker">
    <div class="form-grid">
      <${Field} label=${t('Merk')} help=${t('Alleen om te bekijken wat er voor een merk bestaat. AutoCAN schrijft nooit naar een ander merk dan jouw auto.')}>
        <select class="inp" aria-label=${t('Merk')} value=${pick.make || ''} onChange=${(e) => commit({ make: e.currentTarget.value || undefined, ...(e.currentTarget.value ? {} : { model: undefined, year: undefined }) })}>
          <option value="">${known ? t('Mijn auto ({known})', { known }) : t('Kies een merk om te bekijken')}</option>
          ${makes.map((m) => html`<option value=${m} key=${m}>${makeLabel(m)}</option>`)}</select><//>
      ${pick.make && html`<${Field} label=${t('Model (mag leeg)')}><input class="inp" value=${model} placeholder=${t('Bv. Golf')} maxlength="40" onInput=${(e) => setModel(e.currentTarget.value)} onBlur=${() => commit({ model: model.trim() || undefined })} /><//>
        <${Field} label=${t('Jaar (mag leeg)')}><input class="inp" inputmode="numeric" value=${year} placeholder=${t('Bv. 2019')} maxlength="4" onInput=${(e) => setYear(e.currentTarget.value.replace(/\D/g, ''))} onBlur=${() => commit({ year: year ? Number(year) : undefined })} /><//>`}
    </div>
  </div>`;
}

// One line instead of the full matrix: what AutoCAN knows for this make, with the details folded away (data: GET /api/car).
const KNOW_WORD = () => ({ ja: 'ja', beperkt: 'deels', nee: 'nee', onbekend: t('nog onbekend') });
const KNOW_LOOK = () => ({ ja: ['ok', 'checkCircle', 'Ja'], beperkt: ['info', 'info', t('Gedeeltelijk')], nee: ['off', 'minusCircle', t('Nog niet')], onbekend: ['off', 'minusCircle', t('Nog onbekend')] });
function KnowledgeLine({ count, readsInCar }) {
  const expert = useExpert();
  const [k, setK] = useState(null);
  const make = useStore(appState, (st) => (st && st.car && st.car.make) || null);
  useEffect(() => { let stop = false; get('/api/car', { timeout: 8000 }).then((r) => { if (!stop) setK(r); }, (e) => console.debug('auto-kennis', e && e.message)); return () => { stop = true; }; }, [make]);
  if (!k || !k.make) return null;
  const row = (key) => (k.rows || []).find((r) => r.key === key);
  const word = (key) => { const r = row(key); return r ? (KNOW_WORD()[r.state] || r.state) : t('nog onbekend'); };
  const parts = [count ? t('{countText} met uitleg', { countText: countText('functie', count) }) : t('nog geen functies'), t('foutcodes {word}', { word: word('codes') }), t('extra waarden {word}', { word: word('waarden') })];
  const textOf = (r) => {
    if (r.key === 'functies' && count) {
      return readsInCar ? t('{countText} met bron en uitleg. Of een functie aan staat, weet AutoCAN pas na het uitlezen van de auto.', { countText: countText('functie', count) })
        : t('{countText} met bron en uitleg. AutoCAN kan dit merk nog niet uitlezen of aanpassen.', { countText: countText('functie', count) });
    }
    return plainWords(r.text_nl, expert);
  };
  return html`<div class="fn-know" id="car-knowledge">
    <p class="small" style="margin:0"><b>${t('Voor {merk}:', { merk: k.make })}</b> ${parts.join(' · ')}</p>
    <${Disclosure} summary=${html`<span class="small">${t('Wat weet AutoCAN over dit merk?')}</span>`}>
      <div class="list">${(k.rows || []).map((r) => {
        const [lvl, icon, w] = KNOW_LOOK()[r.state] || KNOW_LOOK().onbekend;
        return html`<div class="li" key=${r.key} style="padding-left:0;padding-right:0;align-items:flex-start">
          <span class="grow col" style="gap:3px;min-width:0"><span class="t">${r.title_nl}</span><span class="s">${textOf(r)}</span></span>
          <${Status} level=${lvl} icon=${icon}>${w}<//></div>`;
      })}</div>
      ${(k.notes_nl || []).map((n, i) => html`<p class="small muted" style="margin:10px 0 0" key=${i}>${n}</p>`)}
    <//>
  </div>`;
}

export function FunctionsScreen() {
  const s = useStore(appState);
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const hashQ = useHashParam('q');                 // #functions?q=spiegels (a click on the car picture) fills the search
  const [q, setQ] = useState(hashQ || '');
  useEffect(() => { if (hashQ != null) setQ(hashQ); }, [hashQ]);
  const [filter, setFilter] = useState('all');
  const vin = s && s.vehicle && s.vehicle.vin;
  const connected = !!(s && s.conn && s.conn.state === 'connected');
  const scanJob = useLatestJob(['scan']);
  const scanning = !!(scanJob && scanJob.state === 'running');
  const [pick, setPick] = useState(() => readPick(vin));
  useEffect(() => { setPick(readPick(vin)); }, [vin]);
  const query = pick.make ? `?${new URLSearchParams({ make: pick.make, ...(pick.model ? { model: pick.model } : {}), ...(pick.year ? { year: String(pick.year) } : {}) })}` : '';
  const load = async () => {
    setErr(null);
    try { setData(await get(`/api/functions${query}`)); } catch (e) { setErr(e); }
  };
  useEffect(() => { load(); }, [vin, query]);
  const onPick = (p) => { setPick(p); savePick(vin, p); };
  const readsInCar = !!data && data.reads_in_car !== false;       // only some recipes (written for one body computer) let AutoCAN read or write in the car
  const all = listOf(data).map((f) => (readsInCar ? f : { ...f, unreadable: true }));
  const count = (k) => all.filter((f) => (f.state || 'onbekend') === k).length;
  const term = q.trim().toLowerCase();
  const shown = all.filter((f) => (filter === 'all' || (f.state || 'onbekend') === filter)
    && (!term || `${f.name_nl} ${f.what_nl || ''} ${catName(f.category)}`.toLowerCase().includes(term)));
  const cats = [...new Set(shown.map((f) => f.category || 'overig'))];
  const car = data && data.car;
  const modelNeeded = all.some((f) => f.apply && f.apply.stage === 'kies_model') || !!(car && car.make && !car.model);      // without it nobody can say a shared setting fits
  const modelHints = [...new Set(all.flatMap((f) => (f.apply && f.apply.models) || []))];
  const carName = typeof car === 'string' ? car : car && [car.make, car.model, car.year].filter(Boolean).join(' ');
  const knownMake = car && typeof car === 'object' && car.make ? makeLabel(car.make) : (typeof car === 'string' ? car : null);
  // One count, one way to write it (names.js).
  const summaryLine = !data ? null : all.length
    ? t('{countText} gevonden{v}.{v2}', { countText: countText('functie', all.length), v: carName ? t(' voor {carName}', { carName }) : '', v2: readsInCar && count('onbekend') ? t(' Van {count} weten we nog niet of ze aan staan.', { count: count('onbekend') }) : '' })
    : data.summary_nl;
  const emptyAction = connected
    ? (!scanning && html`<${AsyncBtn} kind="primary" icon="search" onClick=${() => startScan(true)}>${t('Lees mijn auto')}<//>`)
    : html`<a class="btn primary" href="#connect">${t('Naar Verbinden')}</a>`;
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Functies')}</h1><p>${t('Wat bestaat er voor jouw auto, staat het aan, en kun je het aanzetten? Elke functie met bron, risico en hoe zeker we zijn.')}</p></div></div>
    ${err && html`<${ErrorNote} title=${t('Functies laden lukte niet')} error=${err} onRetry=${load} />`}
    ${!err && !data && html`<${Card}><div class="prog ind"><i></i></div><//>`}
    ${data && html`
      <${Card} title=${carName || t('Auto nog niet herkend')} icon="car" sub=${summaryLine}>
        <div class="col" style="gap:12px">
        ${!pick.make && all.length > 0 && html`<${KnowledgeLine} count=${all.length} readsInCar=${readsInCar} />`}
        ${data.makes_available && data.makes_available.length > 0 && html`<${MakePicker} makes=${data.makes_available} pick=${pick} onPick=${onPick} known=${knownMake} />`}
        ${!pick.make && modelNeeded && html`<${ModelCard} suggestions=${modelHints} onSaved=${load} />`}
        ${!pick.make && !modelNeeded && car && car.model && html`<${ModelCard} compact suggestions=${modelHints} current=${car.model} onSaved=${load} />`}
        ${pick.make && html`<${Note} level="info" title=${t('Je bekijkt {makeLabel}', { makeLabel: makeLabel(pick.make) })}>${t('Dit is een lijst om te bekijken. Je kiest zelf een merk, dus AutoCAN weet niet of het bij je auto past: wijzigen kan alleen voor de auto die verbonden is.')}<//>`}
        ${!all.length && car && car.make ? html`<${Empty} icon="wrench" title=${t('Nog geen functies voor {make}', { make: car.make })}>${t('Voor jouw merk hebben we nog geen uitleg met een bron, en we verzinnen er geen. Hieronder kun je zelf leren wat een instelling in jouw auto doet. Foutcodes, Alle waarden, ritten en export werken gewoon.')}<//>`
          : !all.length ? html`<${Empty} icon="wrench" title=${t('Nog niets bekend')} action=${emptyAction}>${connected ? t('AutoCAN weet nog niet welke auto dit is. Lees je auto een keer uit, dat verandert niets.') : t('Hier zie je welke functies je auto heeft en of ze aan staan. Verbind eerst je auto, of kies hierboven een merk om te bekijken.')}<//>
          ${scanning && html`<${JobCard} job=${scanJob} title=${t('Auto uitlezen')} />`}`
          : html`<div class="col" style="gap:10px">
            <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek: spiegels, ruiten, gordel…')} />
            ${readsInCar ? html`<${Seg} label=${t('Toestand')} value=${filter} onChange=${setFilter} options=${[
              { value: 'all', label: t('Alles'), n: all.length }, { value: 'aan', label: t('Aan'), n: count('aan') },
              { value: 'uit', label: t('Uit'), n: count('uit') }, { value: 'onbekend', label: t('Onbekend'), n: count('onbekend') }]} />` : null}
            <p class="tiny faint fn-note"><${Icon} name="info" size=${13} /> ${t('Uitleg met bron, geen garantie: alles komt uit fora en handleidingen en is niet op jouw auto getest.')}</p>
          </div>`}
        </div>
      <//>
      ${all.length > 0 && !shown.length && html`<p class="muted small">${t('Niets gevonden met deze filter.')}</p>`}
      ${cats.map((c) => {
        const rows = shown.filter((f) => (f.category || 'overig') === c);
        const sts = [...new Set(rows.map((f) => rowStatus(f).text))];
        const same = rows.length > 1 && sts.length === 1 ? rowStatus(rows[0]) : null;
        return html`<section class="card flush" key=${c}>
          <div class="ch fn-cat-h"><h2 class="grow">${catName(c)}</h2>${same && html`<${Status} level=${same.lvl} icon=${same.icon}>${same.text}<//>`}</div>
          <div class="list" style="margin-top:6px">${rows.map((f) => html`<${FunctionRow} key=${f.id} fn=${f} hideStatus=${!!same} onChanged=${load} />`)}</div>
        </section>`;
      })}
      ${all.length > 0 && readsInCar && data.block && html`<${FindCard} block=${data.block} onChanged=${load} />`}
      ${readsInCar && data.block && data.block.state === 'bevestigd' && html`<${AlignCard} onChanged=${load} />`}
      ${(readsInCar || data.explains_dump) && html`<${ProxiCard} onImported=${load} />`}
      <${LearnCard} car=${car && typeof car === 'object' ? car : null} />`}
  </div>`;
}
