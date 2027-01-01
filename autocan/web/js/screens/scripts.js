// Eigen scripts: editor with per-line errors, name completion, dry run, on/off. Ready-made examples are in the Bibliotheek.
// A script only ever runs learned actions; the backend guard decides, this screen explains.
import { html, useState, useEffect, useRef, useMemo } from '../lib.js';
import { useStore, loadPref, savePref } from '../store.js';
import { hashParam } from '../nav.js';
import { appState, get, post, put, del, attempt, toast, errText, scriptEvents, signals, signalsTick } from '../api.js';
import { Card, Btn, AsyncBtn, Toggle, Note, ErrorNote, Empty, Status, useConfirm } from '../ui.js';
import { FileBtn } from './export.js';
import { LearnBlock, compatOf, whyText } from './library.js';
import { clock, dateTime } from '../format.js';
import { Icon } from '../icons.js';
import { alertLog } from './alerttap.js';
import { ControlTiles } from './script/tiles.js';
import { ScriptPanel } from './script/panel.js';
import { ScriptConsole } from './script/console.js';
import { highlight, toggleLine } from './script/logic.js';
import { ScriptHelp, insertExample } from './script/help.js';
import { t } from '../i18n.js';

// The example scripts that used to be a gallery here live in the Bibliotheek now (one place for ready-made scripts);
// "Begin vanuit de bibliotheek" below opens it, and a library script is edited here after installing (Bewerken).

// Fallback when the backend has no names endpoint; normally GET /api/scripts/names supplies everything.
const KEYWORDS = ['script', 'als', 'anders', 'zolang', 'elke', 'bij', 'foutcode', 'nieuw', 'start', 'einde', 'rit', 'doe', 'melding', 'log', 'lees', 'vraag', 'opname', 'stop', 'markeer', 'wacht', 'zet', 'en', 'of', 'niet', 'tijd_sinds', 'gem', 'min', 'max'];
const COMMON_SIGNALS = ['snelheid', 'toerental', 'koelvloeistof', 'gaspedaal', 'accu', 'versnelling', 'achteruit'];

// What this car gives (state.car.has, from the scan): false = it never gave it, null/undefined = not known yet. Used to keep suggestions
// and examples to things that can work on THIS car, so a beginner is never offered "versnelling" on a car that does not report a gear.
const NEEDS_HAS = [[/\b(achteruit|versnelling)\b/, 'gear'], [/\btoerental\b/, 'rpm'], [/\bkoelvloeistof\b/, 'coolant'], [/\bgaspedaal\b/, 'throttle']];
export const exampleFits = (text, has, haveActions) => {
  const t = String(text || '').toLowerCase();
  if (NEEDS_HAS.some(([re, k]) => re.test(t) && has && has[k] === false)) return false;
  if (/^\s*doe\s/m.test(t) && !haveActions) return false;       // presses a button: only offered once the person has taught one
  return true;
};
export const signalFits = (name, has) => !NEEDS_HAS.some(([re, k]) => re.test(name) && has && has[k] === false);

function wordBefore(text, caret) {
  const m = text.slice(0, caret).match(/[\p{L}_][\p{L}\p{N}_.]*$/u);
  return m ? m[0] : '';
}
function actionContext(text, caret) {
  const line = text.slice(text.lastIndexOf('\n', caret - 1) + 1, caret);
  return /^\s*doe\s+[\p{L}\p{N}_.]*$/u.test(line);
}

function normaliseErrors(errors) {
  const byLine = new Map();
  for (const e of errors || []) {
    const line = Number.isFinite(Number(e.line)) ? Number(e.line) : 0;
    const msg = typeof e === 'string' ? e : e.msg || e.message || t('Onbekende fout');
    byLine.set(line, [...(byLine.get(line) || []), msg]);
  }
  return byLine;
}

const INK = { kw: 'var(--accent)', str: 'var(--ok)', num: 'var(--warn)', com: 'var(--text-3)', '': 'var(--text)' };

function Editor({ value, onChange, errorLines, onCaret, taRef, words, breakpoints = [], paused, onBreakpoint }) {
  const gutter = useRef(null), back = useRef(null);
  const lines = value.split('\n');
  const sync = (e) => {
    const t = e.currentTarget;
    if (gutter.current) gutter.current.scrollTop = t.scrollTop;
    if (back.current) { back.current.scrollTop = t.scrollTop; back.current.scrollLeft = t.scrollLeft; }
  };
  const update = (e) => { onChange(e.currentTarget.value); onCaret(e.currentTarget.selectionStart); };
  return html`<div class="ed">
    <div class="ed-gutter" ref=${gutter} aria-hidden="true">
      ${lines.map((_, i) => html`<div key=${i} class=${errorLines.has(i + 1) ? 'e' : ''} onClick=${onBreakpoint ? () => onBreakpoint(i + 1) : undefined}
        style=${breakpoints.includes(i + 1) ? 'box-shadow:inset 3px 0 0 var(--crit);color:var(--crit)' : onBreakpoint ? 'cursor:pointer' : ''}>${i + 1}</div>`)}
    </div>
    <div class="ed-wrap">
      <div class="ed-back" ref=${back} aria-hidden="true">${lines.map((l, i) => html`<div key=${i} class=${errorLines.has(i + 1) ? 'err' : ''}
        style=${paused === i + 1 ? 'outline:1px solid var(--accent);outline-offset:-1px' : ''}>${l ? highlight(l, words).map(([kind, text], j) => html`<span key=${j} style=${`color:${INK[kind]}`}>${text}</span>`) : ' '}</div>`)}</div>
      <textarea ref=${taRef} class="ed-ta mono" style="color:transparent" value=${value} wrap="off" spellcheck="false" autocapitalize="off" autocomplete="off" autocorrect="off" aria-label=${t('Scripttekst')}
        onInput=${update} onScroll=${sync} onClick=${(e) => onCaret(e.currentTarget.selectionStart)} onKeyUp=${(e) => onCaret(e.currentTarget.selectionStart)}></textarea>
    </div>
  </div>`;
}

const BLANK = 'script "Mijn script"\nals snelheid > 100\n  melding "Te snel"\n';
const scriptsPath = (id) => `/api/scripts/${encodeURIComponent(id)}`;
const fieldId = (s) => s.id;

function ScriptList({ items, sel, onSel, onToggle, busyId }) {
  if (!items.length) return html`<${Empty} icon="code" title=${t('Nog geen scripts')} action=${html`<a class="btn primary" href="#scripts?tab=bibliotheek">${t('Naar Bibliotheek')}</a>`}>${t('Een script let voor jou op iets, bijvoorbeeld een koude motor of een lage accu, en meldt het. Begin met een kant-en-klaar script uit de bibliotheek, of schrijf er zelf een.')}<//>`;
  return html`<div class="list">${items.map((s) => html`<div class=${`li ${sel === s.id ? 'sel' : ''}`} key=${s.id}>
    <button class="grow script-open" onClick=${() => onSel(s)}>
      <span class="t ellipsis">${s.name || t('Naamloos script')}</span>
      <span class="s ellipsis">${s.fault ? html`<span class="c-crit">${s.fault}</span>` : s.valid === false || (s.errors && s.errors.length) ? html`<span class="c-crit">${t('Bevat fouten')}</span>` : s.enabled ? t('Aan') : t('Uit')}${(s.warnings || []).length ? t(' · {length} opmerking{v}', { length: s.warnings.length, v: s.warnings.length === 1 ? '' : 'en' }) : ''}</span>
    </button>
    <${Toggle} checked=${!!s.enabled} disabled=${busyId === s.id || s.valid === false} title="" onChange=${(on) => onToggle(s, on)} />
  </div>`)}</div>`;
}

/** Does this script work on this car, and is every button it uses taught? Asked of the text in the editor, so it follows what you type. */
function ScriptCheck({ text }) {
  const [r, setR] = useState(null);
  useEffect(() => {
    let dead = false;
    const run = async () => {
      try { const x = await post('/api/scripts/check', { text }); if (!dead) setR(x); } catch (e) { if (!dead) setR(null); }
    };
    const t = setTimeout(run, 500);
    const poll = setInterval(run, 6000);          // teaching a button on Ontdekken changes the answer; look again now and then
    return () => { dead = true; clearTimeout(t); clearInterval(poll); };
  }, [text]);
  if (!r || !r.valid || !r.compatible) return null;
  const c = compatOf(r.compatible);
  return html`<div class="col" id="script-check" style="gap:4px" data-compat=${r.compatible}>
    <div class="row wrap" style="gap:6px 12px"><${Status} level=${c.lvl} icon=${c.icon}>${c.text}<//><span class="small muted grow" style="flex:1 1 220px">${whyText(r)}</span></div>
    <${LearnBlock} learn=${r.learn} readyText=${r.ready_nl} />
  </div>`;
}

function DryRunResult({ result, onClose }) {
  if (!result) return null;
  const items = result.entries || [];
  const warnings = result.warnings || [];
  return html`<${Note} level=${result.ok === false ? 'crit' : 'ok'} title=${t('Resultaat droogtest (er is niets verzonden)')} icon="flask">
    <div class="col" style="gap:6px;margin-top:4px">
      ${result.fault && html`<div class="c-crit">${result.fault}</div>`}
      <div class="muted small">${result.duration_s != null ? t('{round} s bekeken', { round: Math.round(result.duration_s) }) : ''}${result.signals ? t(' · {length} signalen', { length: result.signals.length }) : ''}${result.truncated ? t(' · afgekapt') : ''}</div>
      ${items.length > 0 ? html`<ol class="dry">${items.slice(0, 80).map((it, i) => html`<li key=${i}><span class="mono tiny faint num">${it.offset_s != null ? `+${Math.round(it.offset_s)} s` : ''}</span> <b>${it.kind}</b>: ${it.text}${it.line ? html` <span class="faint">(${t('regel')} ${it.line})</span>` : ''}${it.note ? html` <span class="muted">${it.note}</span>` : ''}</li>`)}</ol>`
        : html`<div class="muted small">${t('Dit script deed niets in deze droogtest.')}</div>`}
      ${warnings.length > 0 && html`<ul class="small muted" style="margin:0;padding-left:18px">${warnings.map((w, i) => html`<li key=${i}>${typeof w === 'string' ? w : w.msg}</li>`)}</ul>`}
      <div><${Btn} sm kind="ghost" onClick=${onClose}>${t('Sluiten')}<//></div>
    </div>
  <//>`;
}

function ScriptLog() {
  const live = useStore(scriptEvents);
  const [initial, setInitial] = useState(null);
  const [err, setErr] = useState(null);
  const load = async () => { try { const r = await get('/api/scripts/log'); setInitial(r.items || r.runs || (Array.isArray(r) ? r : [])); setErr(null); } catch (e) { setErr(e); } };
  useEffect(() => { load(); }, []);
  const rows = [...live, ...(initial || [])].slice(0, 40);
  return html`<${Card} title=${t('Laatste acties van je scripts')} icon="doc">
    ${err ? html`<${ErrorNote} error=${err} onRetry=${load} />`
      : rows.length ? html`<div class="log" style="height:auto;max-height:220px;padding:0">${rows.map((l, i) => html`<div key=${i} style="grid-template-columns:70px minmax(0,1fr)"><span>${l.t ? clock(l.t) : ''}</span><span class="m">${l.script ? `${l.script}: ` : ''}${l.msg || l.text || ''}</span></div>`)}</div>`
      : html`<p class="small muted" style="margin:0">${t('Nog niets gebeurd.')}</p>`}
  <//>`;
}

/** The tab "Uitgevoerd": what scripts did. */
export function ScriptLogScreen() {
  const log = useStore(alertLog);
  return html`<div class="page"><div class="ph"><div><h1>${t('Uitgevoerd')}</h1><p>${t('Wat je meldingen en je scripts gedaan hebben.')}</p></div></div>
    <${Card} title=${t('Laatste meldingen')} icon="clock" sub=${t('Sinds je AutoCAN opende')}>
      ${log.length ? html`<div class="list">${log.slice(0, 10).map((e, i) => html`<div class="li" key=${i} style="padding-left:0;padding-right:0">
        <span class=${e.state === 'actief' ? (e.severity === 'ernstig' ? 'c-crit' : 'c-warn') : 'c-ok'}><${Icon} name=${e.state === 'actief' ? 'alert' : 'checkCircle'} /></span>
        <div class="grow col" style="gap:1px"><span class="t">${e.title_nl}</span><span class="s">${e.state === 'actief' ? (e.advice_nl || t('Afgegaan')) : t('Weer in orde')} · ${dateTime(e.t)}</span></div>
      </div>`)}</div>` : html`<p class="small muted" style="margin:0">${t('Er ging nog geen melding af.')}</p>`}
    <//>
    <${ScriptLog} /></div>`;
}

export function ScriptsScreen() {
  const s = useStore(appState);
  useStore(signalsTick);
  const [items, setItems] = useState(null);
  const [loadErr, setLoadErr] = useState(null);
  const [sel, setSel] = useState(null);           // script id, or null for an unsaved draft
  const [text, setText] = useState(() => loadPref('scriptDraft', BLANK));
  const [errors, setErrors] = useState(new Map());
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [caret, setCaret] = useState(0);
  const [dry, setDry] = useState(null);
  const [learned, setLearned] = useState([]);
  const [names, setNames] = useState(null);              // GET /api/scripts/names, optional
  const [warnings2, setWarnings2] = useState([]);
  const validateOk = useRef(true);
  const [recs, setRecs] = useState([]);
  const [recording, setRecording] = useState('');
  const [ask, dlg] = useConfirm();
  const [breakpoints, setBreakpoints] = useState([]);
  const [paused, setPaused] = useState(null);
  const taRef = useRef(null);

  const load = async () => {
    try {
      const r = await get('/api/scripts');
      setItems(r.items || r.scripts || (Array.isArray(r) ? r : []));
      setLoadErr(null);
    } catch (e) { setLoadErr(e); }
  };
  useEffect(() => {
    load();
    get('/api/learned').then((r) => setLearned(r.items || r.learned || (Array.isArray(r) ? r : []))).catch((e) => console.warn('geleerde acties', e));
    get('/api/recordings').then((r) => setRecs(r.items || [])).catch((e) => console.warn('opnames', e));
    get('/api/scripts/names').then((r) => { if (r && r.signals) setNames(r); }).catch((e) => console.debug('namen via eigen lijst', e.message));
  }, []);
  // Live check while typing, when the backend offers it. No endpoint: errors appear on Bewaren.
  useEffect(() => {
    if (!validateOk.current) return undefined;
    const id = setTimeout(async () => {
      try {
        const r = await post('/api/scripts/validate', { text });
        setErrors(normaliseErrors(r.errors));
        setWarnings2(r.warnings || []);
      } catch (e) {
        if (e.status === 404 || e.status === 405) validateOk.current = false;
        else console.debug('script controleren mislukt', e.message);
      }
    }, 400);
    return () => clearTimeout(id);
  }, [text]);
  // #scripts?tab=eigen&open=<id> (from the Bibliotheek: Bewerken) opens that script in the editor once the list is there.
  const openedFromAddress = useRef(false);
  useEffect(() => {
    const want = hashParam('open');
    if (!want || !items || openedFromAddress.current) return;
    const sc = items.find((x) => x.id === want);
    if (sc) { openedFromAddress.current = true; open(sc); }
  }, [items]);
  // Re-load when the backend reports that scripts changed.
  const scriptsKey = JSON.stringify(s && s.scripts && [s.scripts.enabled, s.scripts.running]);
  useEffect(() => { if (items) load(); }, [scriptsKey]);
  useEffect(() => { if (sel == null) savePref('scriptDraft', text); }, [text, sel]);

  const open = (sc) => { setSel(sc.id); setText(sc.text || ''); setErrors(normaliseErrors(sc.errors)); setDry(null); setBreakpoints([]); setPaused(null); };
  const startNew = (t) => { setBreakpoints([]); setPaused(null); setSel(null); setText(t); setErrors(new Map()); setDry(null); requestAnimationFrame(() => taRef.current && taRef.current.focus()); };

  const save = async () => {
    setSaving(true);
    try {
      const r = sel ? await put(scriptsPath(sel), { text }) : await post('/api/scripts', { text });
      setErrors(new Map());
      toast('ok', sel ? t('Script bewaard.') : t('Script aangemaakt. Het staat nog uit.'));
      if (r && fieldId(r) != null) setSel(fieldId(r));
      await load();
      return r || true;
    } catch (e) {
      if (e.data && Array.isArray(e.data.errors) && e.data.errors.length) {
        const m = normaliseErrors(e.data.errors);
        setErrors(m);
        toast('error', t('Het script bevat {v}.', { v: e.data.errors.length === 1 ? t('een fout') : t('{length} fouten', { length: e.data.errors.length }) }));
      } else { toast('error', errText(e)); }
      return null;
    } finally { setSaving(false); }
  };
  const toggle = async (sc, on) => {
    setBusyId(sc.id);
    await attempt(() => post(`${scriptsPath(sc.id)}/${on ? 'enable' : 'disable'}`, {}), on ? t('Script staat aan.') : t('Script staat uit.'));
    setBusyId(null);
    load();
  };
  const remove = async () => {
    if (!sel) { startNew(BLANK); return; }
    const ok = await ask({ title: t('Script verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p style="margin:0">${t('Dit script wordt verwijderd en stopt meteen als het liep.')}</p>` });
    if (!ok) return;
    const r = await attempt(() => del(scriptsPath(sel)), t('Script verwijderd.'));
    if (r !== undefined) { startNew(BLANK); load(); }
  };
  const dryRun = async () => {
    const saved = await save();
    if (!saved) return;
    const id = sel || (saved && saved.id);
    if (!id) return;
    const body = recording ? { recording } : {};
    const r = await attempt(() => post(t('{scriptsPath}/dry-run', { scriptsPath: scriptsPath(id) }), body, { timeout: 20000 }));
    if (r) setDry(r);
  };

  // ---- completion
  const word = wordBefore(text, caret);
  const inDoe = actionContext(text, caret);
  const actionNames = names ? names.actions : learned.filter((l) => l.kind === 'actie').map((l) => l.slug || l.name);
  const has = (s && s.car && s.car.has) || null;
  const commonSignals = COMMON_SIGNALS.filter((n) => signalFits(n, has));
  const signalNames = useMemo(() => {
    const fromServer = names ? names.signals.map((x) => x.name) : [];
    return [...new Set([...commonSignals, ...fromServer, ...signals.keys()])];
  }, [signals.size, names, has && has.gear, has && has.rpm]);
  const keywords = names ? [...names.keywords, ...names.functions.map((f) => f.name)] : KEYWORDS;
  const pool = inDoe ? actionNames : [...keywords, ...signalNames];
  const prefix = word.toLowerCase();
  const suggestions = (prefix.length ? pool.filter((n) => n.toLowerCase().startsWith(prefix) && n.toLowerCase() !== prefix) : (inDoe ? actionNames : commonSignals)).slice(0, 8);
  const accept = (name) => {
    const ta = taRef.current;
    const pos = ta ? ta.selectionStart : caret;
    const w = wordBefore(text, pos);
    const next = text.slice(0, pos - w.length) + name + text.slice(pos);
    const newPos = pos - w.length + name.length;
    setText(next);
    setCaret(newPos);
    requestAnimationFrame(() => { if (ta) { ta.focus(); ta.setSelectionRange(newPos, newPos); } });
  };
  const onTab = (e) => {
    if (e.key === 'Tab' && suggestions.length && word) { e.preventDefault(); accept(suggestions[0]); }
  };

  const info = sel && items ? items.find((x) => x.id === sel) : null;
  const words = useMemo(() => new Set(keywords.map((k) => k.toLowerCase())), [keywords.length]);
  const allErrors = [...errors.entries()].sort((a, b) => a[0] - b[0]);
  const warnings = (s && s.scripts && s.scripts.warnings) || [];
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Eigen scripts')}</h1><p>${t('Schrijf zelf een script in gewone woorden. Alleen een melding bij een grens, zoals een te warme motor? Dat doe je sneller bij')} <a href="#scripts?tab=meldingen">${t('Meldingen')}</a>${t('. Een script kan meer: noteren in het logboek, een opname starten of een knop bedienen die je zelf hebt aangeleerd.')}</p></div>
      <div class="actions"><a class="btn" href="#scripts?tab=bibliotheek" id="from-library">${t('Begin vanuit de bibliotheek ›')}</a><${Btn} icon="code" onClick=${() => startNew(BLANK)}>${t('Nieuw script')}<//></div></div>
    ${warnings.length > 0 && html`<${Note} level="warn" title=${t('Waarschuwingen')}><ul>${warnings.map((w, i) => html`<li key=${i}>${typeof w === 'string' ? w : `${w.script ? `${w.script}: ` : ''}${w.msg}`}</li>`)}</ul><//>`}
    ${loadErr && html`<${ErrorNote} error=${loadErr} onRetry=${load} />`}
    <div class="grid scripts-grid">
      <${Card} title=${t('Mijn scripts')} icon="list" flush sub=${items ? t('{length} script{v}', { length: items.length, v: items.length === 1 ? '' : 's' }) : null}>
        ${items && html`<${ScriptList} items=${items} sel=${sel} onSel=${open} onToggle=${toggle} busyId=${busyId} />`}
      <//>
      <${Card} title=${sel ? t('Script bewerken') : t('Script schrijven')} icon="code" sub=${sel ? null : t('Nog niet bewaard')}>
        <div class="col" style="gap:10px" onKeyDown=${onTab}>
          <${Editor} value=${text} onChange=${setText} errorLines=${errors} onCaret=${setCaret} taRef=${taRef} words=${words}
            breakpoints=${breakpoints} paused=${paused} onBreakpoint=${sel ? (n) => setBreakpoints((l) => toggleLine(l, n)) : undefined} />
          <div class="chips" aria-label=${t('Aanvullen')}>
            ${suggestions.map((n) => html`<button type="button" class="chip" key=${n} onClick=${() => accept(n)}>${n}</button>`)}
            ${!suggestions.length && html`<span class="tiny faint">${t('Typ om namen aan te vullen. Tab vult het eerste voorstel in.')}</span>`}
          </div>
          ${allErrors.length > 0 && html`<${Note} level="crit" title=${t('Fouten')}>
            <ul>${allErrors.flatMap(([line, msgs]) => msgs.map((m, i) => html`<li key=${`${line}-${i}`}>${line > 0 ? html`<b>${t('Regel')} ${line}:</b> ` : ''}${m}</li>`))}</ul>
          <//>`}
          ${!allErrors.length && warnings2.length > 0 && html`<${Note} level="warn" title=${t('Opmerkingen')}><ul>${warnings2.map((w, i) => html`<li key=${i}>${w.line ? html`<b>${t('Regel')} ${w.line}:</b> ` : ''}${w.msg}</li>`)}</ul><//>`}
          <${ScriptCheck} text=${text} />
          <div class="row wrap">
            <${AsyncBtn} kind="primary" icon="check" onClick=${save} busy=${saving}>${t('Bewaren')}<//>
            <${AsyncBtn} icon="flask" onClick=${dryRun} disabled=${saving}>${t('Droogtest')}<//>
            ${recs.length > 0 && html`<select class="inp" style="width:auto;max-width:220px;height:40px" value=${recording} aria-label=${t('Opname voor droogtest')} onChange=${(e) => setRecording(e.currentTarget.value)}>
              <option value="">${t('Met de waarden van nu')}</option>${recs.map((r) => html`<option value=${r.name} key=${r.name}>${r.name}</option>`)}</select>`}
            ${sel && html`<${FileBtn} path=${t('{scriptsPath}/download', { scriptsPath: scriptsPath(sel) })} name=${`${sel}.script`} kind="ghost">${t('Download .script')}<//>`}
            <span class="spacer"></span>
            <${AsyncBtn} kind="ghost" icon="trash" onClick=${remove}>${sel ? t('Verwijder') : t('Wis')}<//>
          </div>
          <p class="tiny faint" style="margin:0">${t('Droogtest voert het script uit op de cijfers, maar verstuurt niets naar de auto.')}</p>
          <${DryRunResult} result=${dry} onClose=${() => setDry(null)} />
          <${ScriptHelp} onInsert=${(ex, kind) => { setText(insertExample(text, caret, ex, kind)); toast('ok', t('Ingevoegd in je script.')); }} />
        </div>
      <//>
    </div>
    ${info && html`<${ScriptPanel} info=${info} dirty=${text !== info.text} recording=${recording} breakpoints=${breakpoints}
      onBreakpoints=${setBreakpoints} onPaused=${setPaused} onChange=${load} />`}
    <${ControlTiles} />
    <${ScriptConsole} />
    ${dlg}
  </div>`;
}
