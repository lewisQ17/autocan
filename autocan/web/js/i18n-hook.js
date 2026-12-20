// Re-render hook: a component that calls useLang() re-renders when the language changes. App calls it once, so the whole tree follows.
import { useState, useEffect } from './lib.js';
import { getLang, subscribe } from './i18n.js';

export function useLang() {
  const [l, setL] = useState(getLang());
  useEffect(() => subscribe(setL), []);
  return l;
}
