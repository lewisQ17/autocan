// UDS log dock under the workspace (210 px, hidden by default, Expert only): what AutoCAN sent (tx), what came back (rx) and refusals
// (NRC), in colour AND with a text label. Filter per module. Lines arrive on the WebSocket ('uds'); the first open fetches the backlog.
import { html, useState, useEffect, useRef, useMemo } from '../lib.js';
import { useStore } from '../store.js';
import { udsLog, pushUds, get } from '../api.js';
import { t, tn } from '../i18n.js';
import { localeTag } from '../i18n-data.js';

const DIR = { tx: ['→', 'tx', 'verstuurd'], rx: ['←', 'rx', 'antwoord'], nrc: ['✕', 'nrc', 'geweigerd'], info: ['·', 'info', 'info'] };   // the word (3rd) is translated when drawn
const hexId = (id) => (id == null ? '' : Number(id).toString(16).toUpperCase());
const time = (ts) => {
  const d = new Date((ts || 0) * 1000);
  return `${d.toLocaleTimeString(localeTag(), { hour: '2-digit', minute: '2-digit', second: '2-digit' })}.${String(d.getMilliseconds()).padStart(3, '0')}`;
};

let loaded = false;
async function loadBacklog() {
  if (loaded) return;
  loaded = true;
  try { const r = await get('/api/v6/udslog?since=0', { timeout: 6000 }); if (r && Array.isArray(r.entries)) pushUds(r.entries); }
  catch (e) { loaded = false; if (e && e.status !== 404) console.debug('UDS-log niet gelezen', e.message); }
}

export function UdsLogDock({ onClose }) {
  const all = useStore(udsLog);
  const [mod, setMod] = useState('');
  const pre = useRef(null);
  const stick = useRef(true);
  useEffect(() => { loadBacklog(); }, []);
  const mods = useMemo(() => [...new Set(all.map((e) => e.ecu_key).filter(Boolean))].sort(), [all]);
  const rows = mod ? all.filter((e) => e.ecu_key === mod) : all;
  const shown = rows.slice(-400);
  useEffect(() => { const el = pre.current; if (el && stick.current) el.scrollTop = el.scrollHeight; }, [shown.length, mod]);
  const onScroll = () => { const el = pre.current; if (el) stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24; };
  return html`<section class="b-logdock" aria-label=${t('UDS-log')}>
    <div class="b-sec"><b>${t('UDS-log')}</b><span>${tn('{n} regel', '{n} regels', rows.length)}</span>
      <label class="b-sr" for="b-log-mod">${t('Filter op module')}</label>
      <select id="b-log-mod" value=${mod} onChange=${(e) => setMod(e.target.value)}>
        <option value="">${t('alle modules')}</option>${mods.map((k) => html`<option key=${k} value=${k}>${k}</option>`)}
      </select>
      <span class="b-sp"></span>
      <button class="b-btn ghost" onClick=${() => udsLog.set([])} title=${t('Maakt alleen deze weergave leeg')}>${t('Leegmaken')}</button>
      <button class="b-btn ghost" onClick=${onClose} aria-label=${t('UDS-log verbergen')}>${t('Verbergen')}</button>
    </div>
    <pre ref=${pre} onScroll=${onScroll} tabindex="0">${shown.length ? shown.map((e) => {
      const [arrow, cls, word] = DIR[e.dir] || DIR.info;
      const ids = e.dir === 'rx' ? hexId(e.rx_id ?? e.tx_id) : hexId(e.tx_id);
      return html`<div key=${e.seq}><span class="t">${time(e.t)}</span> <span class=${cls}>${arrow} ${t(word).padEnd(9)} ${ids.padStart(3)}  ${e.hex || ''}</span>  ${e.service_nl || ''}${e.note_nl ? ` · ${e.note_nl}` : ''}</div>`;
    }) : html`<span>${t('Nog niets verstuurd. Hier verschijnt elk diagnoseverzoek en elk antwoord.')}</span>`}</pre>
  </section>`;
}
