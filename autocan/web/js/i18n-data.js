// Translate-on-read view of a table of Dutch texts (labels, tips, explanations) that has to exist at module load, where t() must not
// be called yet (docs/I18N.md rule 5). tx(TABLE) gives back the same table, but every string you read from it goes through t() at the
// moment of reading, so a screen that renders `NAMES.scan` shows the language that is active now. Dutch stays the fallback.
// Keys named in SKIP (ids, icons, addresses, search keywords) are technical tokens and are never translated.
import { t, getLang, langInfo } from './i18n.js';

const SKIP = new Set(['id', 'icon', 'hash', 'navHash', 'action', 'kind', 'route', 'tab', 'key', 'data', 'keywords', 'type', 'level', 'items', 'expert', 'hidden']);
const cache = new WeakMap();

function wrap(v, skip, key) {
  if (typeof v === 'string') return skip.has(key) ? v : t(v);
  if (v && typeof v === 'object') return proxyOf(v, skip);
  return v;
}

function proxyOf(obj, skip) {
  let byObj = cache.get(obj);
  if (!byObj) { byObj = new Map(); cache.set(obj, byObj); }
  const id = skip === SKIP ? '' : [...skip].join(',');
  if (byObj.has(id)) return byObj.get(id);
  const p = new Proxy(obj, {
    get(target, prop, recv) {
      const v = Reflect.get(target, prop, recv);
      if (typeof prop === 'symbol' || typeof v === 'function') return v;
      return wrap(v, skip, prop);
    },
  });
  byObj.set(id, p);
  return p;
}

/** tx(table, ['extraKeyToLeaveAlone']) -> the same table, read through t(). */
export function tx(table, extraSkip = null) {
  const skip = extraSkip ? new Set([...SKIP, ...extraSkip]) : SKIP;
  return proxyOf(table, skip);
}

/** Locale for dates, times and numbers shown to the viewer ('nl-BE' by default). */
export const localeTag = () => langInfo(getLang()).locale;
/** Decimal sign for numbers that are formatted by hand. */
export const decSep = () => (1.5).toLocaleString(localeTag()).replace(/\d/g, '') || '.';
