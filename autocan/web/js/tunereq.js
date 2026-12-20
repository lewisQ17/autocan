// The number of open Tunen requests of an outside AI (docs/V4.md "v4.2"), for the badge on the Tunen menu entry. One poll for the whole
// app, only while the page is visible; the request list itself lives in Tunen > AI. Reading the count changes nothing.
import { useEffect } from './lib.js';
import { createStore, useStore } from './store.js';
import { get } from './api.js';
import { tn } from './i18n.js';

export const tuneRequestsOpen = createStore(0, 'tuneRequestsOpen');
const EVERY_MS = 15000;
let timer = null;

export function setTuneRequestsOpen(n) {
  tuneRequestsOpen.set(Number.isFinite(n) && n > 0 ? Math.floor(n) : 0);
}

async function poll() {
  if (typeof document !== 'undefined' && document.hidden) return;
  try { const r = await get('/api/tune/requests'); setTuneRequestsOpen(r && r.open); } catch { /* no backend or no Tunen: no badge */ }
}

/** Open requests, polled every 15 s. */
export function useTuneRequestsOpen() {
  useEffect(() => {
    if (!timer) { poll(); timer = setInterval(poll, EVERY_MS); }
    return undefined;
  }, []);
  return useStore(tuneRequestsOpen);
}

/** "3 verzoeken wachten op jouw toestemming" for screen readers and the title. */
export const openText = (n) => tn('{n} verzoek wacht op jouw toestemming', '{n} verzoeken wachten op jouw toestemming', n);
