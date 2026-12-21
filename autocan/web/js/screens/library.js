// Bibliotheek: ready-made Dutch scripts for any car, whatever the make. One-tap packs, search, categories, honest compatibility
// (text + icon), buttons to teach a script the buttons it needs, install, upload and download of .script files, export.
// Installing never turns a script on by itself; the person chooses that ("Laden en aanzetten", or later on Scripts).
import { html, useState, useEffect } from '../lib.js';
import { useHashParam } from '../nav.js';
import { Icon } from '../icons.js';
import { get, post, api, toast, errText, appState } from '../api.js';
import { useStore } from '../store.js';
import { Card, AsyncBtn, Btn, Status, Empty, Note, ErrorNote, Seg, SearchInput, Disclosure } from '../ui.js';
import { listOf, useExpert, FileBtn, PickFile } from './export.js';
import { t } from '../i18n.js';

const COMPAT = () => ({
  ja: { lvl: 'ok', text: t('Past bij je auto'), icon: 'checkCircle' },
  deels: { lvl: 'warn', text: t('Past gedeeltelijk'), icon: 'alert' },
  nee: { lvl: 'off', text: t('Past niet bij je auto'), icon: 'xCircle' },
});
const UNKNOWN = () => ({ lvl: 'off', text: t('Nog onbekend'), icon: 'minusCircle' });
/** `carKnown` false: AutoCAN has not seen this car yet, so "deels" only means "we cannot tell" and must not look like a warning. */
export const compatOf = (c, carKnown = true) => (!carKnown && c === 'deels' ? UNKNOWN() : COMPAT()[c] || UNKNOWN());
// One name per category, the same as autocan/script/library/header.py CATEGORIES (tests/scriptlib/test_library_names_one.py pins both).
// A pack that belongs to a category carries its name ("Accu", "Diesel", "Circuit en sprint" ...), so the same thing is never called two things.
export const CATEGORY = () => ({
  motor_beschermen: t('Motor beschermen'), accu: t('Accu'), brandstof: t('Brandstof'), onderhoud: t('Onderhoud'), rijstijl: t('Rijstijl'),
  track: t('Circuit en sprint'), opnames: t('Opnames'), comfort: t('Comfort'), diesel: t('Diesel'), elektrisch: t('Elektrisch en hybride'), merk: t('Per merk (alleen lezen)'),
});
export const catName = (c) => CATEGORY()[c] || c;
export const packTitle = (pack) => (pack && pack.category && CATEGORY()[pack.category]) || (pack && pack.name) || '';
/** "Past bij jouw auto." next to the badge "Past bij je auto" says the same twice: show only what the badge does not say. */
export const whyText = (it) => {
  const w = String((it && it.why) || '');
  return it && it.compatible === 'ja' ? w.replace(/^Past bij jouw auto\.\s*/, '') : w;
};
const DIFFICULTY = () => ({ makkelijk: t('Makkelijk'), gemiddeld: t('Gemiddeld'), gevorderd: t('Voor gevorderden'), moeilijk: t('Voor gevorderden'), easy: t('Makkelijk'), medium: t('Gemiddeld'), hard: t('Voor gevorderden') });

/** What a beginner still has to teach AutoCAN for a script that presses a button: one line per button, a link to Ontdekken with the name filled in.
 *  `kind` is the look of the "Leer deze knop" link: primary where it is the one next step, ghost where the script does not fit anyway. */
export function LearnBlock({ learn, readyText, kind = 'primary' }) {
  if (!learn || !learn.length) return null;
  const allReady = learn.every((x) => x.ready);
  return html`<div class="learn-block col" style="gap:6px;margin-top:8px" data-ready=${allReady ? '1' : '0'}>
    <div class="small" style="font-weight:600">${allReady ? t('Klaar voor gebruik') : t('Dit script bedient iets in je auto: leer eerst die knop')}</div>
    ${learn.map((x) => html`<div class="row wrap" key=${x.slug} style="gap:6px 12px;align-items:center">
      <span class="grow small" style="flex:1 1 220px"><b>${x.label_nl}</b>: ${x.state_nl}</span>
      ${x.ready ? html`<${Status} level="ok" icon="check">${t('Klaar')}<//>` : html`<a class=${`btn sm ${kind}`} href=${x.learn_url || t('#discover?leer={slug}', { slug: x.slug })}>${t('Leer deze knop')}</a>`}
    </div>`)}
    ${readyText && html`<p class="small muted" style="margin:0">${readyText}</p>`}
  </div>`;
}

/** One script: a single row (name, does it fit, chevron); the details, the buttons and the script text open on a tap. */
function ScriptRow({ it, onChanged, hideStatus = false, carKnown = true }) {
  const expert = useExpert();
  const [open, setOpen] = useState(false);
  const c = compatOf(it.compatible, carKnown);
  const blocked = it.compatible === 'nee';
  const needs = [...(it.needs_signals || []), ...(it.needs_actions || [])];
  const install = async () => {
    try {
      await post(`/api/scripts/library/${encodeURIComponent(it.id)}/install`, {});
      toast('ok', t('“{name}” staat bij Eigen scripts en staat nog uit. Zet het aan als je het wilt gebruiken.', { name: it.name }));
      onChanged();
    } catch (e) { toast('error', errText(e)); }
  };
  const enable = async () => {
    try {
      await post(`/api/scripts/${encodeURIComponent(it.installed_as)}/enable`, {});
      toast('ok', t('“{name}” staat aan.', { name: it.name }));
      onChanged();
    } catch (e) { toast('error', errText(e)); }
  };
  // Once loaded, the row says where it stands (on/off); before that, whether it fits this car.
  const head = it.installed ? (it.enabled ? { lvl: 'ok', icon: 'checkCircle', text: t('Staat aan') } : { lvl: 'off', icon: 'minusCircle', text: t('Geladen, staat uit') }) : c;
  return html`<div class="lib-row" data-script=${it.id}>
    <button type="button" class="lib-head" aria-expanded=${open} onClick=${() => setOpen(!open)}>
      <span class="grow col" style="gap:1px;min-width:0">
        <span class="t">${it.name}</span>
        <span class="small muted lib-desc">${it.description || t('Geen omschrijving.')}</span>
        ${!hideStatus && html`<span class=${`small st ${head.lvl} lib-st-under`}><${Icon} name=${head.icon} size=${14} />${head.text}</span>`}
      </span>
      ${!hideStatus && html`<span class=${`small st ${head.lvl} lib-st`}><${Icon} name=${head.icon} size=${15} />${head.text}</span>`}
      <span class=${`chev ${open ? 'open' : ''}`}><${Icon} name="chevRight" size=${16} /></span>
    </button>
    ${open && html`<div class="lib-body">
      ${it.installed && html`<div><${Status} level=${c.lvl} icon=${c.icon}>${c.text}<//></div>`}
      ${whyText(it) && html`<p class="small muted" style="margin:0">${whyText(it)}</p>`}
      <${LearnBlock} learn=${it.learn} readyText=${it.ready_nl} kind=${blocked ? 'ghost' : ''} />
      ${(it.difficulty || (expert && needs.length > 0)) && html`<div class="tiny faint">
        ${DIFFICULTY()[it.difficulty] || it.difficulty || ''}${expert && needs.length ? t('{v}Gebruikt: {join}', { v: it.difficulty ? ' · ' : '', join: needs.join(', ') }) : ''}
      </div>`}
      <div class="row wrap">
        ${it.installed ? html`${!it.enabled && html`<${AsyncBtn} sm kind="primary" icon="play" onClick=${enable}>${t('Zet aan')}<//>`}
            ${it.installed_as && html`<a class="btn sm" href=${`#scripts?tab=eigen&open=${encodeURIComponent(it.installed_as)}`}>${t('Bewerken')}</a>`}`
          : html`<${AsyncBtn} sm kind=${blocked ? 'ghost' : 'primary'} icon="download" disabled=${blocked} onClick=${install}>${t('Installeren')}<//>`}
        <${FileBtn} path=${`/api/scripts/library/${encodeURIComponent(it.id)}/download`} name=${`${it.id}.script`} kind="ghost">${t('Download .script')}<//>
      </div>
      ${it.text && html`<${Disclosure} summary=${html`<span class="small">${t('Bekijk het script')}</span>`}>
        ${(it.notes || []).length > 0 && html`<ul class="small muted" style="margin:0 0 8px;padding-left:18px">${it.notes.map((n, i) => html`<li key=${i}>${n}</li>`)}</ul>`}
        ${(it.sources || []).length > 0 && html`<p class="tiny faint" style="margin:0 0 8px">${t('Waar de getallen vandaan komen')}: ${it.sources.join(' · ')}</p>`}
        <pre class="prop-pre mono" style="overflow-x:auto">${it.text}</pre><//>`}
    </div>`}
  </div>`;
}

// How well a pack fits THIS car, from its own items: "Alle 10 passen bij je auto", "3 van 8 passen bij je auto".
function packFit(pack) {
  const items = pack.items || [];
  const total = items.length;
  const n = (k) => items.filter((i) => i.compatible === k).length;
  const ja = n('ja'), deels = n('deels'), nee = n('nee');
  const known = !/verbind je auto|connect your car/i.test(pack.summary_nl || '') && (ja + nee > 0);
  const score = total ? (ja + deels * 0.5) / total : 0;
  let text;
  if (!total) text = t('Dit pakket is leeg.');
  else if (!known) text = t('{total} {v}. Verbind je auto om te zien welke passen.', { total, v: total === 1 ? 'script' : 'scripts' });
  else if (ja === total) text = total === 1 ? t('Past bij je auto') : t('Alle {total} passen bij je auto', { total });
  else text = t('{ja} van {total} passen bij je auto{v}', { ja, total, v: deels ? t(' · {deels} misschien', { deels }) : '' });
  return { total, ja, deels, nee, known, score, text, lvl: !known ? 'off' : ja === total ? 'ok' : ja + deels > 0 ? 'info' : 'off' };
}
const scriptsWord = (n) => `${n} ${n === 1 ? 'script' : 'scripts'}`;

/** One-tap pack: what it holds, what fits THIS car (before anything is loaded), one main button and a quiet "only load". */
function PackCard({ pack, onChanged }) {
  const [res, setRes] = useState(null);
  const items = pack.items || [];
  const fit = packFit(pack);
  const load = async (enable) => {
    setRes(null);
    try {
      const r = await post(`/api/scripts/packs/${encodeURIComponent(pack.id)}/install`, {});
      const failed = [];
      if (enable) {
        for (const a of r.added || []) {
          try { await post(`/api/scripts/${encodeURIComponent(a.script_id)}/enable`, {}); } catch (e) { failed.push(`${a.name}: ${errText(e)}`); }
        }
      }
      // Say which of the switched-on scripts still lack a value from this car.
      const waiting = enable ? (r.added || []).filter((a) => a.compatible && a.compatible !== 'ja' && !failed.some((f) => f.startsWith(`${a.name}:`))) : [];
      const added = (r.added || []).length;
      // The message is built here from what really happened, so it never says "staan nog uit" and "staan aan" at once.
      const head = !added ? t('Er was niets nieuws te laden.')
        : enable ? (failed.length ? t('{scriptsWord} geladen. {v} aangezet, {length} lukte niet.', { scriptsWord: scriptsWord(added), v: added - failed.length, length: failed.length }) : t('{scriptsWord} geladen en aangezet.', { scriptsWord: scriptsWord(added) }))
        : t('{scriptsWord} geladen. Ze staan nog uit: zet ze aan bij Eigen scripts.', { scriptsWord: scriptsWord(added) });
      const extra = [(r.already || []).length ? t('{length} stond al klaar.', { length: (r.already || []).length }) : '', (r.skipped || []).length ? t('{length} past niet bij je auto en is overgeslagen.', { length: (r.skipped || []).length }) : ''].filter(Boolean).join(' ');
      setRes({ ...r, enabled: !!enable, enableFailed: failed, waiting, message: head, extra });
      toast(failed.length || (r.failed || []).length ? 'warn' : 'ok', head);
      onChanged();
    } catch (e) { toast('error', errText(e)); }
  };
  const todo = pack.to_install || 0;
  return html`<${Card} title=${packTitle(pack)} icon=${pack.icon || 'layers'} id=${`pack-${pack.id}`} cls="pack-card">
    <div class="col pack-body" data-pack=${pack.id}>
      <p class="small" style="margin:0">${pack.what_nl}</p>
      <span class=${`small st ${fit.lvl}`}><${Icon} name=${fit.lvl === 'ok' ? 'checkCircle' : fit.lvl === 'info' ? 'info' : 'minusCircle'} size=${15} />${fit.text}</span>
      ${pack.installed > 0 && html`<span class="small muted">${pack.installed} ${t('al geladen')}</span>`}
      <${Disclosure} summary=${html`<span class="small">${t('Wat zit erin?')}</span>`}>
        <div class="list">${items.map((it) => {
          const cc = compatOf(it.compatible, fit.known);
          return html`<div class="li" key=${it.id} style="padding:8px 0;align-items:flex-start">
            <span class="grow col" style="gap:1px;min-width:0"><span class="t" style="font-weight:550">${it.name}</span>
              <span class="s">${whyText(it) || it.description}</span></span>
            <${Status} level=${it.installed ? 'ok' : cc.lvl} icon=${it.installed ? 'check' : cc.icon}>${it.installed ? t('Al geladen') : cc.text}<//>
          </div>`;
        })}</div>
        ${pack.note_nl && html`<p class="tiny faint" style="margin:8px 0 0">${pack.note_nl}</p>`}
      <//>
      <div class="row wrap pack-actions">
        <${AsyncBtn} sm kind="primary" icon="play" disabled=${todo === 0} onClick=${() => load(true)}>${todo === 0 ? t('Alles staat al klaar') : t('Zet aan ({scriptsWord})', { scriptsWord: scriptsWord(todo) })}<//>
        ${todo > 0 && html`<${AsyncBtn} sm kind="ghost" onClick=${() => load(false)}>${t('Alleen laden')}<//>`}
      </div>
      ${res && html`<${Note} level=${res.ok && !res.enableFailed.length ? 'ok' : 'warn'} title=${res.enabled ? t('Aangezet') : t('Geladen, nog uit')}>
        <p style="margin:0">${res.message}${res.extra ? ` ${res.extra}` : ''}</p>
        ${(res.skipped || []).length > 0 && html`<ul class="small" style="margin:6px 0 0;padding-left:18px">${res.skipped.map((x) => html`<li key=${x.id}><b>${x.name}</b> ${t('is overgeslagen')}: ${x.why}</li>`)}</ul>`}
        ${(res.waiting || []).length > 0 && html`<p class="small" style="margin:6px 0 0">${t('Deze staan aan, maar doen waarschijnlijk niets zolang jouw auto de waarde niet doorgeeft die ze nodig hebben')}: ${res.waiting.map((x) => x.name).join(', ')}.</p>`}
        ${(res.enableFailed || []).length > 0 && html`<ul class="small" style="margin:6px 0 0;padding-left:18px">${res.enableFailed.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul>`}
      <//>`}
    </div>
  <//>`;
}

const ONLY_KEY = 'autocan.library.only';
const readOnly = () => { try { const v = localStorage.getItem(ONLY_KEY); return v === 'all' || v === 'mine' ? v : null; } catch (e) { return null; } };
const saveOnly = (v) => { try { localStorage.setItem(ONLY_KEY, v); } catch (e) { console.debug('filter niet bewaard', e && e.message); } };

export function LibraryScreen() {
  const [items, setItems] = useState(null);
  const [packs, setPacks] = useState(null);
  const [err, setErr] = useState(null);
  const hashQ = useHashParam('q');                 // #scripts?tab=bibliotheek&q=accu (a click on the car picture) fills the search
  const [q, setQ] = useState(hashQ || '');
  useEffect(() => { if (hashQ != null) setQ(hashQ); }, [hashQ]);
  const [cat, setCat] = useState('all');
  const [onlyPick, setOnlyPick] = useState(readOnly);     // null = automatic: "Passend" once AutoCAN knows the car
  const [openCats, setOpenCats] = useState({});           // categories showing all their scripts, not just the first few
  const [morePacks, setMorePacks] = useState(false);
  const [upBusy, setUpBusy] = useState(false);
  const [upErr, setUpErr] = useState(null);
  const [upRes, setUpRes] = useState(null);
  const load = async () => {
    setErr(null);
    try { setItems(listOf(await get('/api/scripts/library'), 'scripts')); } catch (e) { setErr(e); }
    try { const r = await get('/api/scripts/packs'); setPacks(r.items || []); } catch (e) { console.debug('pakketten laden', e && e.message); setPacks([]); }
  };
  useEffect(() => { load(); }, []);
  // After teaching a button on Ontdekken the person comes back: look again so "Klaar" shows without a manual refresh.
  useEffect(() => {
    const on = () => { if (!document.hidden) load(); };
    document.addEventListener('visibilitychange', on);
    window.addEventListener('focus', on);
    return () => { document.removeEventListener('visibilitychange', on); window.removeEventListener('focus', on); };
  }, []);
  const upload = async (file) => {
    setUpBusy(true); setUpErr(null); setUpRes(null);
    const form = new FormData();
    form.append('file', file);
    try {
      const r = await api('/api/scripts/upload', { method: 'POST', form, timeout: 30000 });
      setUpRes(r);
      toast(r && r.installed > 0 ? 'ok' : 'warn', (r && r.summary_nl) || t('Script toegevoegd. Het staat uit tot jij het aanzet.'));
      load();
    } catch (e) { setUpErr(e); } finally { setUpBusy(false); }
  };
  const all = items || [];
  // "nee" can also mean "a button is not taught yet", which says nothing about the car: only a connection or a sure fit does.
  const st = useStore(appState);
  const carKnown = ((st && st.conn && st.conn.state) === 'connected') || all.some((i) => i.compatible === 'ja');
  const only = onlyPick || (carKnown ? 'mine' : 'all');
  const setOnly = (v) => { setOnlyPick(v); saveOnly(v); };
  const cats = [...new Set(all.map((i) => i.category || 'overig'))].sort((a, b) => catName(a).localeCompare(catName(b), 'nl'));
  const term = q.trim().toLowerCase();
  const matches = all.filter((i) => (cat === 'all' || (i.category || 'overig') === cat)
    && (!term || `${i.name} ${i.description || ''} ${catName(i.category || '')}`.toLowerCase().includes(term)));
  // "Passend": what can work here, the rest folded away below. "Alles": every script in its category, each with its own label.
  const shown = only === 'all' ? matches : matches.filter((i) => i.compatible !== 'nee');
  const unfit = only === 'all' ? [] : matches.filter((i) => i.compatible === 'nee');
  const groups = [...new Set(shown.map((i) => i.category || 'overig'))].sort((a, b) => catName(a).localeCompare(catName(b), 'nl'));
  const uploadErrors = upErr && upErr.data && Array.isArray(upErr.data.errors) ? upErr.data.errors : [];
  const uploadRows = upRes && Array.isArray(upRes.results) ? upRes.results.filter((r) => r.status !== 'geinstalleerd') : [];
  // Packs: best fit first; packs where (almost) nothing fits this car go in a closed group.
  const ranked = (packs || []).map((p) => ({ p, f: packFit(p) })).sort((a, b) => b.f.score - a.f.score);
  const goodPacks = ranked.filter(({ f }) => !f.known || f.score >= 0.34);
  const PACKS_FIRST = 3;
  const firstPacks = goodPacks.slice(0, PACKS_FIRST);
  const restPacks = goodPacks.slice(PACKS_FIRST);
  const ROWS_FIRST = 4;
  const weakPacks = ranked.filter(({ f }) => f.known && f.score < 0.34);
  const fitCount = all.filter((i) => i.compatible === 'ja').length;
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Bibliotheek')}</h1><p>${t('Kant-en-klare scripts voor elke auto: waarschuwingen, logboeken en metingen. Begin met een pakket, of kies één script.')}</p></div>
      <div class="actions">
        <${PickFile} accept=".script,.zip,.txt" busy=${upBusy} onFile=${upload}>${t('Eigen script laden')}<//>
        <${FileBtn} path="/api/scripts/export.zip" name="autocan-scripts.zip">${t('Alles bewaren')}<//>
      </div></div>
    ${upErr && html`<${ErrorNote} title=${t('Dat script kon niet geladen worden')} error=${upErr} />`}
    ${uploadErrors.length > 0 && html`<${Note} level="warn" title=${t('Wat er niet klopt')}><ul>${uploadErrors.map((x, i) => html`<li key=${i}>${x.line != null ? t('Regel {line}: ', { line: x.line }) : ''}${x.msg}</li>`)}</ul><//>`}
    ${upRes && html`<${Note} level=${upRes.installed > 0 ? 'ok' : 'warn'} title=${t('Geladen bestand')}><p style="margin:0">${upRes.summary_nl}</p>
      ${uploadRows.length > 0 && html`<ul class="small" style="margin:6px 0 0;padding-left:18px">${uploadRows.map((r, i) => html`<li key=${i}><b>${r.file}</b>: ${r.reason || r.status}</li>`)}</ul>`}<//>`}
    ${goodPacks.length > 0 && html`<div class="sec-h" id="packs">${t('Scriptpakketten in één tik')}</div>
      <div class="grid g3 packs-grid">${(morePacks ? goodPacks : firstPacks).map(({ p }) => html`<${PackCard} key=${p.id} pack=${p} onChanged=${load} />`)}</div>
      ${restPacks.length > 0 && html`<div><${Btn} sm icon=${morePacks ? 'chevDown' : 'chevRight'} onClick=${() => setMorePacks(!morePacks)}>${morePacks ? t('Minder pakketten tonen') : t('Meer pakketten ({length})', { length: restPacks.length })}<//></div>`}`}
    ${weakPacks.length > 0 && html`<${Disclosure} summary=${html`<span class="small">${t('Minder passend bij je auto')} (${weakPacks.length})</span>`}>
      <div class="grid g3 packs-grid">${weakPacks.map(({ p }) => html`<${PackCard} key=${p.id} pack=${p} onChanged=${load} />`)}</div>
    <//>`}
    <div class="sec-h">${t('Alle scripts')}</div>
    <div class="col" style="gap:10px">
      <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek: koude motor, accu, diesel, roetfilter…')} />
      <div class="row wrap">
        ${cats.length > 1 && html`<div style="flex:1 1 200px;min-width:0"><select class="inp" value=${cat} aria-label=${t('Categorie')} onChange=${(e) => setCat(e.currentTarget.value)}>
          <option value="all">${t('Alle categorieën')}</option>${cats.map((c) => html`<option value=${c}>${catName(c)}</option>`)}</select></div>`}
        <${Seg} label=${t('Welke')} value=${only} onChange=${setOnly} options=${[{ value: 'mine', label: t('Passend'), n: carKnown ? matches.filter((i) => i.compatible !== 'nee').length : undefined }, { value: 'all', label: t('Alles'), n: matches.length }]} />
      </div>
      ${items && html`<p class="tiny faint" style="margin:0">${carKnown ? t('{fitCount} {v} zeker bij jouw auto. “Past gedeeltelijk” = de auto moet de waarde nog laten zien.', { fitCount, v: fitCount === 1 ? t('script werkt') : t('scripts werken') }) : t('Verbind je auto en doe een scan: dan zie je per script of het bij jouw auto past.')}</p>`}
    </div>
    ${err && html`<${ErrorNote} title=${t('De bibliotheek laden lukte niet')} error=${err} onRetry=${load} />`}
    ${!err && !items && html`<${Card}><div class="prog ind"><i></i></div><//>`}
    ${items && !shown.length && html`<${Card}>${term || cat !== 'all'
      ? html`<${Empty} icon="search" title=${t('Niets gevonden')} action=${html`<${Btn} kind="primary" onClick=${() => { setQ(''); setCat('all'); }}>${t('Toon alle scripts')}<//>`}>${t('Probeer een ander woord of kies een andere categorie.')}<//>`
      : html`<${Empty} icon="code" title=${t('Nog geen passend script')} action=${html`<${Btn} kind="primary" onClick=${() => setOnly('all')}>${t('Toon alle scripts')}<//>`}>${t('Voor deze auto past nog geen script zeker. Kijk bij Alles, of doe eerst een scan zodat AutoCAN weet wat je auto doorgeeft.')}<//>`}<//>`}
    ${groups.map((g) => {
      const rows = shown.filter((i) => (i.category || 'overig') === g);
      // The same label on every row says nothing: then it is said once, in the header.
      const looks = [...new Set(rows.map((i) => (i.installed ? 'installed' : i.compatible || 'onbekend')))];
      const same = rows.length > 1 && looks.length === 1 && looks[0] !== 'installed' ? compatOf(looks[0], carKnown) : null;
      const all = !!openCats[g] || !!term || rows.length <= ROWS_FIRST + 1;
      return html`<${Card} key=${g} title=${catName(g)} icon="code" sub=${scriptsWord(rows.length)} flush cls="lib-card"
        actions=${same && html`<${Status} level=${same.lvl} icon=${same.icon}>${same.text}<//>`}>
      <div class="list">${(all ? rows : rows.slice(0, ROWS_FIRST)).map((i) => html`<${ScriptRow} key=${i.id} it=${i} hideStatus=${!!same} carKnown=${carKnown} onChanged=${load} />`)}</div>
      ${!all && html`<div class="lib-more"><${Btn} sm kind="ghost" icon="chevDown" onClick=${() => setOpenCats({ ...openCats, [g]: true })}>${t('Toon alle')} ${rows.length}<//></div>`}
    <//>`; })}
    ${unfit.length > 0 && html`<${Disclosure} summary=${html`<span class="small">${t('Past niet bij je auto')} (${unfit.length})</span>`}>
      <section class="card flush lib-card"><div class="list">${unfit.map((i) => html`<${ScriptRow} key=${i.id} it=${i} carKnown=${carKnown} onChanged=${load} />`)}</div></section>
    <//>`}
    <p class="small faint" style="margin:0 2px"><${Icon} name="info" size=${14} /> ${t('Een script doet niets tot jij het aanzet. Scripts lezen alleen en melden; een script dat iets in de auto bedient werkt alleen met een knop die je zelf hebt aangeleerd. De noodstop werkt altijd.')}</p>
  </div>`;
}
