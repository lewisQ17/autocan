// Translation (docs/I18N.md). gettext-style: the Dutch source text IS the key, so the code stays readable and Dutch is always the fallback.
// Pure module (no preact, no store): it runs in node for the unit test. The React-side hook is js/i18n-hook.js.
//   t('Nieuw rapport')                       -> 'New report' in English, the Dutch text otherwise
//   t('Verbonden met {naam}', { naam: x })   -> placeholders are filled in both languages
//   tn('{n} foutcode', '{n} foutcodes', n)   -> plural pick; {n} is filled in automatically
// Catalogs: i18n/en/<area>.json = {"Dutch source": "English"} (a plural entry is ["one", "many"]), listed in i18n/en/index.json.
export const LANGS = ['nl', 'en'];
export const DEFAULT_LANG = 'nl';
export const LANG_LABEL = { nl: 'Nederlands', en: 'English' };
const KEY = 'autocan.lang';

let lang = DEFAULT_LANG;
let catalog = Object.create(null);
let loaded = false;
const listeners = new Set();

const norm = (l) => (typeof l === 'string' && /^en/i.test(l) ? 'en' : 'nl');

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
  try { if (typeof document !== 'undefined' && document.documentElement) document.documentElement.lang = l === 'en' ? 'en' : 'nl-BE'; } catch { /* no DOM */ }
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
export function resetCatalog() { catalog = Object.create(null); loaded = false; version++; }

/** Read access for js/i18n-server.js (server texts). */
export const catalogEntries = () => catalog;
export const catalogText = (s) => { const e = Object.prototype.hasOwnProperty.call(catalog, s) ? catalog[s] : null; return typeof e === 'string' && e ? e : null; };

/** Fetch every area file listed in i18n/en/index.json ({"areas": ["nav", ...]}). Works the same in ?mock=1 (plain static files, not /api). */
export async function loadCatalogs({ fetchFn, base } = {}) {
  if (loaded) return true;
  const f = fetchFn || (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
  if (!f) return false;
  const root = base || new URL('../i18n/en/', import.meta.url).href;
  try {
    const idx = await (await f(`${root}index.json`)).json();
    const parts = await Promise.all((idx.areas || []).map(async (a) => {
      try { return await (await f(`${root}${a}.json`)).json(); } catch (e) { console.warn('vertaling niet geladen', a, e); return {}; }
    }));
    let gloss = {};
    try { gloss = await (await f(`${root}../glossary.json`)).json(); } catch { /* optional */ }
    [gloss, ...parts].forEach(addCatalog);   // glossary first: an area file wins over it
    loaded = true;
    return true;
  } catch (e) {
    console.warn('vertalingen niet geladen; Nederlands blijft staan', e);
    return false;
  }
}

/** Switch language: loads the catalogs for English first, saves the choice, updates <html lang>, notifies listeners (re-render). */
export async function setLang(l, { save = true, ...opts } = {}) {
  const next = norm(l);
  if (next === 'en') await loadCatalogs(opts);
  lang = next;
  if (save) { try { localStorage.setItem(KEY, next); } catch { /* private mode */ } }
  applyToPage(next);
  rememberForServer(next);
  listeners.forEach((fn) => { try { fn(next); } catch (e) { console.error(e); } });
  return next;
}

/** Boot: pick the language and (for English) load the catalogs before the first paint. */
export async function initI18n(opts = {}) {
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
  if (lang === 'en') {
    const e = catalog[src];
    if (typeof e === 'string' && e) return fill(e, kw);
  }
  return fill(src, kw);
}

/** Same text, other meaning: tc('ecu', 'Beeld') looks up "ecu|Beeld" first. */
export function tc(ctx, text, kw) {
  if (lang === 'en') {
    const e = catalog[`${ctx}|${text}`];
    if (typeof e === 'string' && e) return fill(e, kw);
  }
  return t(text, kw);
}

/** Plural: tn('{n} foutcode', '{n} foutcodes', n). English catalog entry under the `one` text: ["{n} fault code", "{n} fault codes"]. */
export function tn(one, many, n, kw) {
  const all = { n, ...(kw || {}) };
  if (lang === 'en') {
    const e = catalog[String(one)];
    if (Array.isArray(e) && e.length >= 2 && e[0] && e[1]) return fill(n === 1 ? e[0] : e[1], all);
  }
  return fill(n === 1 ? String(one) : String(many), all);
}
