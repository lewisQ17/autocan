// The 12 V battery: ONE value and ONE text for the whole app (status bar, Thuis, Rijden, Mijn scherm, Alle waarden).
// The value is the live reading while it is fresh (younger than LIVE_MAX_AGE_S), otherwise the voltage of the last scan.
// Never a guess: nothing fresh and no scan means unknown.
import { useState, useEffect } from './lib.js';
import { useStore } from './store.js';
import { appState, signalsTick, freshSignal } from './api.js';
import { batteryInfo } from './format.js';

export const BATTERY_LIVE_KEYS = ['afgeleid.accu', 'ecu_voltage'];   // aliases of the same signal (see widgets.js aliases)
export const LIVE_MAX_AGE_S = 5;

/**
 * Pure choice between a live signal ({v, t}) and the scan ({v, t}). Returns
 * {v, level, text, source: 'live'|'scan'|null, t} where t is epoch seconds of the reading (or null).
 */
export function pickBattery(live, scan) {
  let v = null, source = null, t = null;
  if (live && typeof live.v === 'number' && Number.isFinite(live.v)) { v = live.v; source = 'live'; t = live.t ?? null; }
  else if (scan && typeof scan.v === 'number' && Number.isFinite(scan.v)) { v = scan.v; source = 'scan'; t = scan.t ?? null; }
  const info = batteryInfo(v);
  return { v, level: info.level, text: info.text, source, t };
}

export function useBattery() {
  const scanV = useStore(appState, (s) => (s && s.vehicle && typeof s.vehicle.battery_v === 'number' ? s.vehicle.battery_v : null));
  const scanT = useStore(appState, (s) => (s && s.vehicle && s.vehicle.scanned_at) || null);
  // Re-render only when the rounded live value (or its presence) changes, not on every message.
  useStore(signalsTick, () => { const s = freshSignal(BATTERY_LIVE_KEYS, LIVE_MAX_AGE_S); return s ? Math.round(s.v * 10) : null; });
  const [, tick] = useState(0);
  const live = freshSignal(BATTERY_LIVE_KEYS, LIVE_MAX_AGE_S);
  useEffect(() => {   // when messages stop nothing re-renders: look again so a stale reading falls back to the scan
    if (!live) return undefined;
    const id = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(id);
  }, [!!live]);
  return pickBattery(live, { v: scanV, t: scanT });
}
