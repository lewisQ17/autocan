// Minimal observable stores + a Preact hook. Listeners that throw are logged, never swallowed silently.
import { useState, useEffect, useRef } from './lib.js';

export function createStore(initial, name = 'store') {
  let value = initial;
  const subs = new Set();
  return {
    name,
    get: () => value,
    set(next) {
      value = typeof next === 'function' ? next(value) : next;
      for (const fn of [...subs]) {
        try { fn(value); } catch (e) { console.error(`[${name}] listener fout`, e); }
      }
    },
    subscribe(fn) { subs.add(fn); return () => subs.delete(fn); },
  };
}

/** Re-render when `sel(store value)` changes (shallow identity). */
export function useStore(store, sel = (x) => x) {
  const [, force] = useState(0);
  const selRef = useRef(sel);
  selRef.current = sel;
  const cur = sel(store.get());
  const last = useRef(cur);
  last.current = cur;
  useEffect(() => {
    const check = (v) => {
      const n = selRef.current(v);
      if (n !== last.current) { last.current = n; force((x) => x + 1); }
    };
    const off = store.subscribe(check);
    check(store.get()); // catch updates between render and subscribe
    return off;
  }, [store]);
  return cur;
}

/** localStorage helpers: per-viewer conveniences only; may be unavailable (private mode). */
export function loadPref(key, fallback) {
  try {
    const raw = localStorage.getItem('autocan.' + key);
    return raw == null ? fallback : JSON.parse(raw);
  } catch (e) {
    console.warn('voorkeur niet leesbaar', key, e);
    return fallback;
  }
}
export function savePref(key, value) {
  try { localStorage.setItem('autocan.' + key, JSON.stringify(value)); }
  catch (e) { console.warn('voorkeur niet bewaard', key, e); }
}

/** Seconds since `startedTs` (epoch seconds), re-rendered every second while `startedTs` is set. */
export function useElapsed(startedTs) {
  const [, force] = useState(0);
  useEffect(() => {
    if (!startedTs) return undefined;
    const t = setInterval(() => force((x) => x + 1), 1000);
    return () => clearInterval(t);
  }, [startedTs]);
  return startedTs ? Math.max(0, Date.now() / 1000 - startedTs) : null;
}
