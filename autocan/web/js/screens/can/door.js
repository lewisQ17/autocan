// CAN screen, bottom: let other programs on this computer watch the traffic (GVRET over TCP, only to look).
import { html, useState } from '../../lib.js';
import { get, put, attempt } from '../../api.js';
import { Btn, Disclosure, Field, Note, Toggle } from '../../ui.js';
import { num } from '../../format.js';
import { usePoll } from '../export.js';
import { t, tn } from '../../i18n.js';
import { CAN } from './state.js';

function DoorPanel() {
  const [st, setSt] = useState(null);
  const [port, setPort] = useState(null);           // null = not edited
  usePoll(async () => { try { setSt(await get(`${CAN}/door`, { timeout: 5000 })); } catch (e) { console.debug('ingang', e.message); } }, 2000, []);
  if (!st) return html`<div class="prog ind"><i></i></div>`;
  const p = port == null ? String(st.port) : port;
  const send = async (body) => { const r = await attempt(() => put(`${CAN}/door`, body)); if (r) { setSt(r); setPort(null); } };
  return html`<div class="col" style="gap:12px;max-width:640px" id="can-door">
    <${Toggle} checked=${st.enabled} title=${t('Andere programma’s laten meekijken')} sub=${t('Alleen op deze computer en alleen om te kijken: wat een programma probeert te zenden, wordt weggegooid.')}
      onChange=${(on) => send({ enabled: on, port: Number(p) || st.port })} />
    <div class="row wrap" style="gap:12px;align-items:flex-end">
      <${Field} label=${t('Poort')}><input class="inp num" style="width:110px" inputmode="numeric" value=${p} onInput=${(e) => setPort(e.currentTarget.value)} /><//>
      ${port != null && port !== String(st.port) && html`<${Btn} onClick=${() => send({ enabled: st.enabled, port: Number(port) })}>${t('Bewaar')}<//>`}
    </div>
    <p class="small muted" style="margin:0">${t('Stel in het andere programma een GVRET-verbinding over het netwerk in, met adres {host} en poort {port}. Kan het alleen met poort 23 verbinden, kies dan 23; op macOS en Linux mag dat enkel met beheerdersrechten.', { host: st.host, port: st.port })}</p>
    ${st.problem && html`<${Note} level="warn">${st.problem}<//>`}
    ${st.running && !st.monitor && html`<${Note} level="info">${t('Start de monitor: een programma ziet hetzelfde als de monitor.')}<//>`}
    ${st.clients.map((c) => html`<div class="small" key=${c.peer}><span class="mono">${c.peer}</span> · ${tn('{n} bericht doorgegeven', '{n} berichten doorgegeven', c.sent, { n: num(c.sent) })}${c.dropped ? ` · ${tn('{n} gemist, het programma leest te traag', '{n} gemist, het programma leest te traag', c.dropped, { n: num(c.dropped) })}` : ''}</div>`)}
    ${st.ignored > 0 && html`<div class="small muted">${tn('{n} bericht van een programma weggegooid.', '{n} berichten van een programma weggegooid.', st.ignored, { n: num(st.ignored) })}</div>`}
  </div>`;
}
export function Door() {
  return html`<${Disclosure} summary=${t('Andere programma’s laten meekijken')}><${DoorPanel} /><//>`;
}
