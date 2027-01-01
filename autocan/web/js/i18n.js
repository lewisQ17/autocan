// Translation (docs/I18N.md). gettext-style: the Dutch source text IS the key, so the code stays readable and Dutch is always the fallback.
// Pure module (no preact, no store): it runs in node for the unit test. The React-side hook is js/i18n-hook.js.
//   t('Nieuw rapport')                       -> 'New report' in English, the Dutch text otherwise
//   t('Verbonden met {naam}', { naam: x })   -> placeholders are filled in both languages
//   tn('{n} foutcode', '{n} foutcodes', n)   -> plural pick; {n} is filled in automatically
// Catalogs: i18n/en/<area>.json = {"Dutch source": "English"} (a plural entry is ["one", "many"]), listed in i18n/en/index.json.
// Another language is a folder i18n/<code>/ of the same shape; the server finds it (loadLanguages). What it lacks shows in English, then Dutch.
export const LANGS = ['nl', 'en'];                // loadLanguages adds to it in place
export const DEFAULT_LANG = 'nl';
export const LANG_LABEL = { nl: 'Nederlands', en: 'English' };
const INFO = { nl: { locale: 'nl-BE' }, en: { locale: 'en-GB' } };
/** {locale, machine, coverage} of a language. */
export const langInfo = (l = lang) => INFO[l] || INFO.nl;
const KEY = 'autocan.lang';

let lang = DEFAULT_LANG;
let catalog = Object.create(null);
let own = Object.create(null);                    // the part of `catalog` in the language itself, not the English below it: it has its own plural rule
let loaded = '';
const listeners = new Set();

function norm(l) {
  if (typeof l !== 'string') return 'nl';
  if (/^en/i.test(l)) return 'en';
  const low = l.trim().toLowerCase();
  return [low, low.split('-')[0]].find((x) => LANGS.includes(x)) || 'nl';
}

/** The languages this server has next to Dutch and English. No answer (the demo, an older server): just those two. */
export async function loadLanguages(fetchFn) {
  try {
    const f = fetchFn || fetch.bind(globalThis);
    for (const x of (await (await f('/api/v9/program/languages')).json()).languages || []) {
      if (!/^[a-z]{2,3}(-[a-z0-9]{2,8})?$/.test(x.code) || INFO[x.code]) continue;
      INFO[x.code] = { locale: x.locale, machine: !!x.machine, coverage: x.coverage };
      LANG_LABEL[x.code] = String(x.name);
      LANGS.push(x.code);
    }
  } catch { /* the two languages that are always there */ }
}

/** The language this viewer chose (localStorage), else the browser language: en* -> en, everything else -> nl. */
export function detectLang() {
  try {
    const raw = localStorage.getItem(KEY);
    if (raw) return norm(raw.replace(/"/g, ''));
  } catch { /* private mode */ }
  try { if (typeof navigator !== 'undefined' && navigator.language) return norm(navigator.language); } catch { /* no navigator */ }
  return DEFAULT_LANG;
}

function applyToPage(l) {
  try { if (typeof document !== 'undefined' && document.documentElement) document.documentElement.lang = l === 'nl' ? 'nl-BE' : l; } catch { /* no DOM */ }
}

/** Downloads and printed reports are opened by address, without our request header: the server reads this cookie then (autocan/i18n.py). */
function rememberForServer(l) {
  try { if (typeof document !== 'undefined') document.cookie = `autocan_lang=${l}; path=/; max-age=31536000; SameSite=Strict`; } catch { /* no DOM */ }
}

/** The viewer picks another language: text that already came from the server is in the old one, so the page loads again. */
export async function switchLang(l) {
  if (norm(l) === lang) return;
  await setLang(l);
  try { if (new URLSearchParams(location.search).get('mock') !== '1') location.reload(); } catch { /* no page */ }
}

export const getLang = () => lang;
export const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };

/** Merge catalog entries (used by loadCatalogs and by tests). */
let version = 0;   // bumps when the catalog changes (js/i18n-server.js rebuilds its index)
export const catalogVersion = () => version;
export function addCatalog(entries) { Object.assign(catalog, entries || {}); version++; }
export function resetCatalog() { catalog = Object.create(null); own = Object.create(null); loaded = ''; version++; }

/** Read access for js/i18n-server.js (server texts). */
export const catalogEntries = () => catalog;
export const catalogText = (s) => { const e = Object.prototype.hasOwnProperty.call(catalog, s) ? catalog[s] : null; return typeof e === 'string' && e ? e : null; };

/** A text of the language itself, so not the English that stands in for it. */
export const ownText = (s) => { const e = Object.prototype.hasOwnProperty.call(own, s) ? own[s] : null; return typeof e === 'string' && e ? e : null; };

/** Every area file of one language folder, as a list of catalogs. */
async function readFolder(f, root) {
  const idx = await (await f(`${root}index.json`)).json();
  return Promise.all((idx.areas || []).map(async (a) => {
    try { return await (await f(`${root}${a}.json`)).json(); } catch (e) { console.warn('vertaling niet geladen', a, e); return {}; }
  }));
}

/** Fetch every area file listed in i18n/en/index.json ({"areas": ["nav", ...]}), and those of `l` over them. Works the same in ?mock=1 (plain static files, not /api). */
export async function loadCatalogs({ fetchFn, base, l = 'en' } = {}) {
  if (loaded === l) return true;
  if (loaded) resetCatalog();
  const f = fetchFn || (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
  if (!f) return false;
  const root = base || new URL('../i18n/en/', import.meta.url).href;
  try {
    const parts = await readFolder(f, root);
    let gloss = {};
    try { gloss = await (await f(`${root}../glossary.json`)).json(); } catch { /* optional */ }
    [gloss, ...parts].forEach(addCatalog);   // glossary first: an area file wins over it
    if (l !== 'en') {
      try { own = Object.assign(Object.create(null), ...await readFolder(f, new URL(`../${l}/`, root).href)); addCatalog(own); } catch (e) { console.warn('taal niet geladen; Engels blijft staan', l, e); }
    }
    loaded = l;
    return true;
  } catch (e) {
    console.warn('vertalingen niet geladen; Nederlands blijft staan', e);
    return false;
  }
}

/** Switch language: loads the catalogs for English first, saves the choice, updates <html lang>, notifies listeners (re-render). */
export async function setLang(l, { save = true, ...opts } = {}) {
  const next = norm(l);
  if (next !== 'nl') await loadCatalogs({ ...opts, l: next });
  lang = next;
  if (save) { try { localStorage.setItem(KEY, next); } catch { /* private mode */ } }
  applyToPage(next);
  rememberForServer(next);
  listeners.forEach((fn) => { try { fn(next); } catch (e) { console.error(e); } });
  return next;
}

/** Boot: pick the language and (for English) load the catalogs before the first paint. */
export async function initI18n(opts = {}) {
  const list = loadLanguages(opts.fetchFn);
  let want = '';
  try { want = localStorage.getItem(KEY) || navigator.language || ''; } catch { /* private mode */ }
  if (!/^"?(nl|en)/i.test(want)) await list;       // only somebody with another language has to wait for the list
  await setLang(detectLang(), { save: false, ...opts });
  return lang;
}

function fill(s, kw) {
  if (!kw) return s;
  return s.replace(/\{(\w+)\}/g, (m, k) => (Object.prototype.hasOwnProperty.call(kw, k) && kw[k] != null ? String(kw[k]) : m));
}

/** Translate one Dutch source text. Unknown text falls back to the Dutch. */
export function t(text, kw) {
  const src = String(text);
  if (lang !== 'nl') {
    const e = catalog[src];
    if (typeof e === 'string' && e) return fill(e, kw);
  }
  return fill(src, kw);
}

/** Same text, other meaning: tc('ecu', 'Beeld') looks up "ecu|Beeld" first. */
export function tc(ctx, text, kw) {
  if (lang !== 'nl') {
    const e = catalog[`${ctx}|${text}`];
    if (typeof e === 'string' && e) return fill(e, kw);
  }
  return t(text, kw);
}

const RULES = {};
/** The form of a plural entry for n: ["one", "many"], or {"one", "few", "many", "other"} for a language with more forms. */
export function form(e, l, n) {
  if (l !== 'en') { try { RULES[l] = RULES[l] || new Intl.PluralRules(l); } catch { RULES[l] = null; } }
  const cat = l !== 'en' && RULES[l] && typeof n === 'number' ? RULES[l].select(n) : n === 1 ? 'one' : 'other';
  if (Array.isArray(e)) return e.length >= 2 && e[0] && e[1] ? e[cat === 'one' ? 0 : 1] : null;
  return e && typeof e === 'object' ? e[cat] || e.other || null : null;
}

/** Plural: tn('{n} foutcode', '{n} foutcodes', n). English catalog entry under the `one` text: ["{n} fault code", "{n} fault codes"]. */
export function tn(one, many, n, kw) {
  const all = { n, ...(kw || {}) };
  if (lang !== 'nl') {
    const key = String(one);
    const e = (own[key] && form(own[key], lang, n)) || form(catalog[key], 'en', n);
    if (e) return fill(e, all);
  }
  return fill(n === 1 ? String(one) : String(many), all);
}
