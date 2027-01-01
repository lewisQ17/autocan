// V9 buses on the CAN screen: "compare with normal" (also for a recording), and the choices that belong to one signal file.
import { html, useState } from '../../lib.js';
import { get, post, del, attempt, errText } from '../../api.js';
import { Btn, AsyncBtn, Note, ErrorNote, Disclosure, useConfirm } from '../../ui.js';
import { dateTime, durText, num } from '../../format.js';
import { usePoll } from '../export.js';
import { t, tn } from '../../i18n.js';
import { idText } from '../analyse/pure.js';

export const BUSES = '/api/v9/buses';
/** Ask the server every `ms` while this part is on the screen. */
export function useStatus(path, ms = 1500) {
  const [st, setSt] = useState({ data: null, error: null });
  usePoll(async () => {
    try { setSt({ data: await get(`${BUSES}/${path}`, { timeout: 8000 }), error: null }); } catch (e) { setSt((s) => ({ ...s, error: errText(e) })); }
  }, ms, [path]);
  return [st.data, (data) => setSt({ data, error: null }), st.error];
}

export const shownBits = (hex) => {
  const out = [];
  (hex.match(/../g) || []).forEach((b, i) => { for (let bit = 7; bit >= 0; bit--) if (parseInt(b, 16) >> bit & 1) out.push(t('byte {b} bit {i}', { b: i, i: bit })); });
  return out.slice(0, 6).join(', ') + (out.length > 6 ? ' …' : '');
};

function Findings({ job }) {
  const first = job.findings.filter((f) => f.level === 2), rest = job.findings.filter((f) => f.level !== 2);
  const List = ({ rows }) => html`<div style="overflow-x:auto"><table class="tbl small"><thead><tr><th>ID</th><th>${t('Wat is er anders')}</th></tr></thead>
    <tbody>${rows.map((f) => html`<tr key=${`${f.kind}:${f.bus}:${f.id}:${f.x}`}><td class="mono">${idText(f.id, f.x)}<div class="tiny faint">${f.msg || ''} ${f.bus ? t('bus {n}', { n: f.bus }) : ''}</div></td>
      <td>${f.text}${f.bits ? html`<div class="tiny faint">${shownBits(f.bits)}</div>` : ''}</td></tr>`)}</tbody></table></div>`;
  return html`<div class="col" style="gap:10px">
    ${first.length ? html`<${Note} level="warn" title=${tn('{n} ding om na te kijken', '{n} dingen om na te kijken', first.length)}>${t('Dit is een aanwijzing, geen bewijs. Na een update of reparatie kan het gewoon kloppen.')}<//><${List} rows=${first} />`
      : html`<${Note} level="ok">${t('Niets verdachts: {n} berichten gedragen zich zoals normaal.', { n: num(job.checked) })}<//>`}
    ${rest.length > 0 && html`<${Disclosure} summary=${t('Kleinere verschillen ({n}), vaak gewoon een ander gebruik van de auto', { n: rest.length })}><${List} rows=${rest} /><//>`}
  </div>`;
}

/** Learn what is normal and compare. `name` = a recording; without it: the live traffic. */
export function NormalCheck({ name, running }) {
  const [d, setD, error] = useStatus('normal');
  const [ask, dlg] = useConfirm();
  const from = name ? { recording: name } : { seconds: 60 };
  const run = async (what, more) => { const r = await attempt(() => post(`${BUSES}/normal/${what}`, { ...from, ...more })); if (r) setD(r); };
  const relearn = async () => {
    if (await ask({ title: t('Opnieuw leren wat normaal is?'), confirmText: t('Opnieuw leren'), body: t('Wat AutoCAN eerder leerde voor deze auto, verdwijnt.') })) await run('learn');
  };
  const forget = async () => { const r = await attempt(() => del(`${BUSES}/normal`)); if (r) setD(r); };
  if (error && !d) return html`<${ErrorNote} error=${error} />`;
  if (!d) return html`<div class="prog ind"><i></i></div>`;
  const job = d.job, busy = job && job.state === 'busy', can = !busy && (name || running);
  return html`<div class="col" style="gap:12px">
    <p class="small muted" style="margin:0">${d.saved
      ? t('AutoCAN kent het gewone verkeer van deze auto: {n} berichten, geleerd op {d} uit {s}.', { n: num(d.saved.ids), d: dateTime(d.saved.made), s: durText(d.saved.seconds) })
      : t('Leer eerst het gewone verkeer van een auto die in orde is. Daarna ziet AutoCAN een extra kastje, valse berichten of een teller die springt. Er wordt niets verzonden.')}</p>
    ${busy ? html`<div class="col" style="gap:6px" aria-live="polite"><span class="small">${job.left ? t('Nog {n} s meelezen. Gebruik de auto gewoon.', { n: job.left }) : t('Bezig met rekenen.')}</span><div class="prog ind"><i></i></div></div>`
      : html`<div class="row wrap" style="gap:8px">
        ${d.saved && html`<${AsyncBtn} sm kind="primary" icon="search" disabled=${!can} onClick=${() => run('compare')}>${t('Vergelijk met normaal')}<//>`}
        ${d.saved ? html`<${AsyncBtn} sm disabled=${!can} onClick=${() => run('learn', { add: true })}>${t('Dit is ook normaal')}<//>
            <${AsyncBtn} sm kind="ghost" disabled=${!can} onClick=${relearn}>${t('Opnieuw leren')}<//><${AsyncBtn} sm kind="ghost" onClick=${forget}>${t('Vergeten')}<//>`
          : html`<${AsyncBtn} sm kind="primary" disabled=${!can} onClick=${() => run('learn')}>${name ? t('Deze opname is normaal') : t('Leer wat normaal is (1 minuut)')}<//>`}</div>
        ${!can && html`<p class="tiny faint" style="margin:0">${t('Start eerst de monitor.')}</p>`}`}
    ${job && job.state === 'error' && html`<${ErrorNote} error=${job.error} />`}
    ${job && job.state === 'done' && (job.source || null) === (name || null) && (job.findings ? html`<${Findings} job=${job} />` : html`<${Note} level="ok">${t('Geleerd.')}<//>`)}
    ${dlg}</div>`;
}

const KINDS = () => ({ lin: 'LIN', flexray: 'FlexRay', canopen: 'CANopen', n2k: 'NMEA 2000' });
export const kindText = (x) => KINDS()[x.kind] || null;

/** Behind a loaded file: "from any sender" for truck files, the device number for a CANopen EDS. */
export function FileChoice({ x, onDone }) {
  const [node, setNode] = useState(x.node == null ? '' : String(x.node));
  const set = async (body) => { const r = await attempt(() => post(`${BUSES}/file`, { name: x.name, ...body })); if (r) onDone(); };
  if (x.j1939 != null && x.source !== 'meegeleverd') {
    return html`<label class="check small"><input type="checkbox" checked=${x.j1939} onChange=${(e) => set({ j1939: e.currentTarget.checked })} />${t('Vrachtwagen of machine (J1939): de afzender telt niet mee')}</label>`;
  }
  if (x.kind === 'canopen' && 'node' in x) {
    return html`<form class="row" style="gap:8px;align-items:center" onSubmit=${(e) => { e.preventDefault(); const n = Number(node); set({ node: node.trim() && Number.isInteger(n) ? n : null }); }}>
      <label class="small">${t('Toestelnummer')} <input class="inp mono" style="width:70px" inputmode="numeric" value=${node} placeholder=${t('alle')} onInput=${(e) => setNode(e.currentTarget.value)} /></label>
      <${Btn} sm type="submit">${t('Toepassen')}<//></form>`;
  }
  return null;
}
