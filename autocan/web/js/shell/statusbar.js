// Status bar (24 px, bottom): adapter, bus + load, frames/s, Accu, session, SGW, mode, emergency stop, clock.
// Polls GET /api/v6/status once a second; an older server without it (404) falls back to the app state (and asks again every 15 s).
import { html, useState, useEffect } from '../lib.js';
import { useStore, useElapsed } from '../store.js';
import { bytesText, elapsedClock } from '../format.js';
import { appState, get } from '../api.js';
import { statusSegments } from './status-model.js';
import { StatusMark } from './marks.js';
import { useBattery } from '../battery.js';
import { t } from '../i18n.js';
import { localeTag, decSep } from '../i18n-data.js';

export const statusStore = { last: null };

export function useV6Status() {
  const [st, setSt] = useState(null);
  useEffect(() => {
    let alive = true; let timer = null; let missing = false;
    const tick = async () => {
      if (document.visibilityState === 'hidden') { timer = setTimeout(tick, 2000); return; }
      try {
        const s = await get('/api/v6/status', { timeout: 4000 });
        missing = false;
        if (alive) { statusStore.last = s; setSt(s); }
      } catch (e) {
        missing = true;
        if (alive) { statusStore.last = null; setSt(null); }
        if (e && e.status !== 404) console.debug('status niet gelezen', e.message);
      }
      if (alive) timer = setTimeout(tick, missing ? 15000 : 1000);
    };
    tick();
    return () => { alive = false; clearTimeout(timer); };
  }, []);
  return st;
}

function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const i = setInterval(() => setNow(new Date()), 1000); return () => clearInterval(i); }, []);
  return html`<span class="num">${now.toLocaleTimeString(localeTag(), { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</span>`;
}

const BATT_MARK = { ok: null, warn: 'warn', crit: 'err' };

export function StatusBar({ status }) {
  const app = useStore(appState);
  const batt = useBattery();
  const rec = app && app.recording && app.recording.running ? app.recording : null;
  const recFor = useElapsed(rec ? rec.started : null);
  // Accu: the one battery value and word of the whole app (battery.js: live while fresh, else the scan), like Alle waarden and Thuis
  const segs = statusSegments(status, app).map((s) => (s.id === 'accu' && batt.v != null
    ? { ...s, value: `${batt.v.toFixed(1).replace('.', decSep())} V`, word: `${t(batt.text)}${batt.source === 'scan' ? ` ${t('(van de laatste scan)')}` : ''}`, mark: BATT_MARK[batt.level] ?? s.mark } : s));
  if (app && app.polling && app.polling.silent) {
    const i = segs.findIndex((s) => s.id === 'adapter');
    if (i >= 0) segs[i] = { ...segs[i], word: t('de auto antwoordt niet'), mark: 'warn' };
  }
  // a running CAN recording stays visible on every screen (it fills the disk): elapsed time and size
  if (rec) segs.splice(3, 0, { id: 'opname', label: t('Opname'), value: `${recFor != null ? `${elapsedClock(recFor)} · ` : ''}${bytesText(rec.bytes)}`, word: t('loopt'), mark: 'run' });
  return html`<footer class="b-stat" role="status" aria-live="off" aria-label=${t('Status')}>
    ${segs.map((s) => html`<span key=${s.id} data-seg=${s.id} title=${`${s.label}: ${s.word ? `${s.word} · ` : ''}${s.value}`}>
      ${s.mark && html`<${StatusMark} kind=${s.mark} size=${11} />`}
      ${s.label} <b class="num">${s.value}</b></span>`)}
    <span class="b-sp"></span>
    <span><${Clock} /></span>
  </footer>`;
}
