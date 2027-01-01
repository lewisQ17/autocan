// Global search: screens, signals, fault codes, functions and glossary. Sources are queried read-only and in parallel; a source
// that is unavailable just contributes nothing, and a stale reply never overwrites a newer one.
import { html, useState, useEffect, useRef } from './lib.js';
import { Icon } from './icons.js';
import { useStore } from './store.js';
import { pidsStore, refreshPids, signals, dtcStore, get } from './api.js';
import { Btn } from './ui.js';
import { GLOSSARY, openHelp } from './help.js';
import { useExpert } from './widgets.js';
import { tabMeta } from './nav.js';
import { t } from './i18n.js';
import { tx } from './i18n-data.js';

const CODE_RE = /^[PCBU][0-9A-F]{4}$/i;
const norm = (s) => String(s || '').toLowerCase();

async function dtcResults(q) {
  try {
    if (CODE_RE.test(q)) { const d = await get(`/api/kb/dtc/${encodeURIComponent(q.toUpperCase())}`, { timeout: 5000 }); return d ? [d] : []; }
    if (q.length < 3) return [];
    const r = await get(`/api/kb/dtc?q=${encodeURIComponent(q)}`, { timeout: 5000 });
    return (r.items || []).slice(0, 6);
  } catch (e) { console.debug('zoeken in foutcodes', e.message); return []; }
}
let functionsCache = null;
async function functionResults(q) {
  try {
    if (!functionsCache) functionsCache = (await get('/api/functions', { timeout: 5000 })).items || [];
  } catch (e) { console.debug('zoeken in functies', e.message); functionsCache = null; return []; }
  return functionsCache.filter((f) => norm(`${f.name_nl} ${f.what_nl} ${f.category}`).includes(q)).slice(0, 6);
}

// Places inside a screen (a tab). The words of the screens that were merged into a tab stay searchable and land on that tab:
// "mode 06" finds Zelftests motor, "dyno" finds Meten, "canbus" finds Monitor. Expert tabs only show up in Expert mode.
export const PLACES = tx([
  { route: 'home', tab: 'details', title: 'Details van de scan', sub: 'Chassisnummer, accu, keuringstests, modules en historie', icon: 'car', keywords: 'overzicht scan vin chassisnummer keuring readiness keuringstests accutest rapport garage aandrijfaccu cellen soh roetfilter dpf adblue nox cilinder misfire overslaan verstuiver compressie' },
  { route: 'dash', tab: 'waarden', title: 'Alle waarden', sub: 'Elke waarde die je auto geeft', icon: 'activity', keywords: 'live waarden pid sensoren grafiek' },
  { route: 'drive', tab: 'ritten', title: 'Ritten', sub: 'Score, gebeurtenissen en tips', icon: 'route', keywords: 'rit verbruik gps gpx' },
  { route: 'drive', tab: 'meten', title: 'Meten', sub: 'Optrekken, vermogen en rondetijden', subSimple: 'Optrekken en tijdmeting', icon: 'timer', keywords: 'prestaties 0-100 optrekken tijdmeting', expertWords: 'dyno vermogen koppel pk rondetijd circuit gps' },
  { route: 'dtc', tab: 'zelftests', title: 'Zelftests motor', sub: 'Wat de motorcomputer zelf test', icon: 'chip', keywords: 'mode 06 mode6 monitor katalysator zelftest slijtage' },
  { route: 'scripts', tab: 'meldingen', title: 'Meldingen', sub: 'Laat je waarschuwen met geluid', icon: 'flag', keywords: 'alarm waarschuwing geluid piep drempel te heet grens' },
  { route: 'scripts', tab: 'bibliotheek', title: 'Bibliotheek', sub: 'Kant-en-klare scripts', icon: 'doc', keywords: 'scriptbibliotheek voorbeelden scriptpakket pakket' },
  { route: 'scripts', tab: 'eigen', title: 'Eigen scripts', sub: 'Schrijf zelf scripts voor de auto', icon: 'code', keywords: 'automatisering regels script editor' },
  { route: 'scripts', tab: 'uitgevoerd', title: 'Uitgevoerd', sub: 'Wat er is uitgevoerd en gemeld', icon: 'doc', keywords: 'logboek scripts meldingen geschiedenis' },
  { route: 'functions', tab: 'coderen', title: 'Coderen', sub: 'Coderen met backup', icon: 'wrench', keywords: 'uds schrijven proxi' },
  { route: 'discover', tab: 'monitor', title: 'CAN-monitor', sub: 'Ruwe CAN-berichten op de bus', icon: 'list', keywords: 'can-monitor canbus berichten sniffer' },
  { route: 'discover', tab: 'opnames', title: 'Opnames', sub: 'Opnemen en afspelen', icon: 'record', keywords: 'opname replay log' },
  { route: 'connect', tab: 'test', title: 'Adapter testen', sub: 'Werkt je adapter echt?', icon: 'checkCircle', keywords: 'dokter kloon namaak echt snelheid speedtest' },
  { route: 'settings', tab: 'agents', title: 'Agents', sub: 'Externe programma\'s toegang geven', icon: 'chat', keywords: 'mcp toegang token koppelen' },
], ['keywords', 'expertWords']);

/** results shape: {kind, title, sub, icon, onPick} */
function localResults(q, routes, expert, go) {
  const out = [];
  for (const r of routes) {
    if (r.expert && !expert) continue;
    if (norm(`${r.label} ${t(r.label)} ${r.sub} ${t(r.sub)} ${r.keywords || ''}`).includes(q)) out.push({ kind: 'Scherm', title: t(r.label), sub: t(r.sub), icon: r.icon, onPick: () => go(r.navHash || r.id) });
  }
  for (const p of PLACES) {
    const meta = tabMeta(p.route, p.tab);
    if (meta && meta.expert && !expert) continue;
    // Words that only make sense in Expert (vermogen, rondetijden) are not searched, and the subtitle does not promise them, in Eenvoudig.
    const sub = !expert && p.subSimple ? p.subSimple : p.sub;
    if (norm(`${p.title} ${sub} ${p.keywords} ${expert ? p.expertWords || '' : ''}`).includes(q)) out.push({ kind: 'Onderdeel', title: p.title, sub, icon: p.icon, onPick: () => go(`${p.route}?tab=${p.tab}`) });
  }
  const seen = new Set();
  for (const m of pidsStore.get().pids || []) {
    if (!norm(`${m.name_nl} ${m.key} ${m.category}`).includes(q)) continue;
    seen.add(m.key);
    if (out.length < 24) out.push({ kind: 'Waarde', title: m.name_nl, sub: m.explain_nl || m.category || '', icon: 'activity', onPick: () => go('dash?tab=waarden') });
  }
  for (const [key, s] of signals) {
    if (seen.has(key) || (!expert && (key.startsWith('dbc.') || key.startsWith('geleerd.')))) continue;
    if (norm(`${s.label} ${key}`).includes(q) && out.length < 24) out.push({ kind: 'Waarde', title: s.label || key, sub: expert ? key : '', icon: 'activity', onPick: () => go('dash') });
  }
  for (const [k, v] of Object.entries(GLOSSARY)) {
    if (norm(`${v.t} ${t(v.t)} ${k}`).includes(q) && out.length < 24) out.push({ kind: 'Uitleg', title: t(v.t), sub: t(v.x), icon: 'info', onPick: () => openHelp(k) });
  }
  return out;
}

export function SearchOverlay({ open, onClose, routes, go }) {
  const [q, setQ] = useState('');
  const [remote, setRemote] = useState({ q: '', items: [] });
  const [sel, setSel] = useState(0);
  const inp = useRef(null);
  const seq = useRef(0);
  const expert = useExpert();
  useStore(pidsStore);
  useEffect(() => {
    // Reset when the overlay CLOSES, not when it opens: an effect that clears the box after opening can swallow what was typed
    // (or pasted by a password manager / dictation) in the first moments.
    if (!open) { setQ(''); setSel(0); setRemote({ q: '', items: [] }); return undefined; }
    functionsCache = null;                 // the list depends on the connected car
    if (!pidsStore.get().pids) refreshPids();
    const tm = setTimeout(() => inp.current && inp.current.focus(), 30);
    return () => clearTimeout(tm);
  }, [open]);
  useEffect(() => {
    if (!open || q.trim().length < 2) { setRemote({ q: '', items: [] }); return undefined; }
    const term = norm(q.trim());
    const id = ++seq.current;
    const tm = setTimeout(async () => {
      const [dtcs, fns] = await Promise.all([dtcResults(term), functionResults(term)]);
      if (id !== seq.current) return;
      const items = [];
      for (const d of dtcs) items.push({ kind: 'Foutcode', title: `${d.code || ''} ${d.title_nl || d.title_en || ''}`.trim(), sub: d.explain_nl || '', icon: 'alert', onPick: () => go('dtc') });
      for (const f of fns) items.push({ kind: 'Functie', title: f.name_nl, sub: f.what_nl || '', icon: 'wrench', onPick: () => go('functions') });
      setRemote({ q: term, items });
    }, 180);
    return () => clearTimeout(tm);
  }, [q, open]);
  if (!open) return null;
  const term = norm(q.trim());
  const stored = term.length >= 2 ? (dtcStore.get().dtcs || []).filter((d) => norm(`${d.code} ${d.title_nl}`).includes(term)).map((d) => ({ kind: 'Foutcode', title: `${d.code} ${d.title_nl || ''}`.trim(), sub: t('In je auto gevonden'), icon: 'alert', onPick: () => go('dtc') })) : [];
  const local = term.length >= 2 ? localResults(term, routes, expert, go) : [];
  const shownRemote = remote.q === term ? remote.items : [];
  const seen = new Set(), results = [];
  for (const r of [...stored, ...local, ...shownRemote]) { const k = `${r.kind}:${r.title}`; if (!seen.has(k)) { seen.add(k); results.push(r); } }
  const pick = (r) => { onClose(); r.onPick(); };
  const onKey = (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setSel((s) => Math.min(s + 1, results.length - 1)); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setSel((s) => Math.max(s - 1, 0)); }
    else if (e.key === 'Enter' && results[sel]) { e.preventDefault(); pick(results[sel]); }
    else if (e.key === 'Escape') onClose();
  };
  return html`<div class="sr-bg" onClick=${(e) => { if (e.target === e.currentTarget) onClose(); }}>
    <div class="sr-box" role="dialog" aria-modal="true" aria-label=${t('Zoeken in AutoCAN')}>
      <div class="sr-head">
        <${Icon} name="search" />
        <input ref=${inp} class="sr-input" type="search" value=${q} placeholder=${t('Zoek een waarde, foutcode, scherm of functie…')} aria-label=${t('Zoeken')}
          onInput=${(e) => { setQ(e.currentTarget.value); setSel(0); }} onKeyDown=${onKey} />
        <${Btn} sm kind="ghost" onClick=${onClose}>${t('Sluiten')}<//>
      </div>
      <div class="sr-list" role="listbox">
        ${term.length < 2 ? html`<div class="sr-hint muted small">${t('Typ minstens twee letters, bijvoorbeeld')} <b>P0420</b>, <b>${t('accu')}</b> ${t('of')} <b>${t('koelvloeistof')}</b>.</div>`
          : !results.length ? html`<div class="sr-hint muted small">${t('Niets gevonden voor “{zoek}”.', { zoek: q.trim() })}</div>`
          : results.map((r, i) => html`<button key=${`${r.kind}${r.title}`} type="button" role="option" aria-selected=${i === sel} class=${`sr-row ${i === sel ? 'on' : ''}`}
              onMouseEnter=${() => setSel(i)} onClick=${() => pick(r)}>
              <span class="lead"><${Icon} name=${r.icon} size=${17} /></span>
              <span class="col grow" style="gap:0;min-width:0"><span class="t ellipsis">${r.title}</span>${r.sub && html`<span class="s ellipsis">${r.sub}</span>`}</span>
              <span class="tiny faint nowrap">${t(r.kind)}</span>
            </button>`)}
      </div>
    </div>
  </div>`;
}
