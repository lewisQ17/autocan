// Playing part of a recording onto the bus (with a check first), random messages for the simulator, and "narrow down": which message did it?
import { html, useState, useEffect } from '../../lib.js';
import { get, post, attempt, toast, errText } from '../../api.js';
import { Card, AsyncBtn, Btn, Field, Note, Progress, Disclosure, Empty, Kv } from '../../ui.js';
import { hexId, hexBytes, num, durText, dateTime, clockMs } from '../../format.js';
import { usePoll } from '../export.js';
import { openTab } from '../../nav.js';
import { t, tn } from '../../i18n.js';
import { CAN, act } from './state.js';
import { parseIds } from './filter.js';

const val = (e) => e.currentTarget.value;
const isBusy = (r) => !!(r && r.state === 'running');
const openBisect = (st) => !!(st && st.bisect && (st.bisect.phase === 'ask' || st.bisect.phase === 'send'));

/** Text fields -> body for the server, or {error}. */
export function playBody(f) {
  const sec = (v) => (String(v).trim() === '' ? null : Number(String(v).replace(',', '.')));
  const from = sec(f.from), to = sec(f.to);
  if ([from, to].some((v) => v != null && !(v >= 0))) return { error: t('Vul de tijd in als seconden, bv. 12,5.') };
  if (from != null && to != null && to <= from) return { error: t('De eindtijd moet na de begintijd liggen.') };
  if (parseIds(f.ids).bad) return { error: t('Ik begrijp "{w}" niet. Schrijf bv. 7E8, 100-1FF of !3C0 (uitroepteken = weglaten).', { w: parseIds(f.ids).bad }) };
  if (!f.name) return { error: t('Kies eerst een opname.') };
  return { body: { name: f.name, ids: f.ids, from_s: from, to_s: to, bus: f.bus === '' ? null : Number(f.bus), speed: Number(f.speed) || 1 } };
}

function RunLine({ run, title }) {
  if (!run) return null;
  return html`<div class="col" style="gap:6px"><div class="row small"><span class="grow">${title}</span><span class="num muted">${num(run.sent)} / ${num(run.total)}</span></div>
    ${isBusy(run) && html`<${Progress} value=${run.total ? run.sent / run.total : 0} />`}
    ${run.reason && html`<${Note} level="warn" title=${run.state === 'refused' ? t('Geweigerd') : t('Gestopt')}>${run.reason}<//>`}</div>`;
}

export function PlayPanel({ st, buses, ready, mayI }) {
  const [items, setItems] = useState(null);
  const [f, setF] = useState({ name: '', ids: '', from: '', to: '', bus: '', speed: '1' });
  const [plan, setPlan] = useState(null);               // {key, ...answer of /play/check}
  const [err, setErr] = useState(null);
  useEffect(() => { get('/api/recordings', { timeout: 30000 }).then((r) => setItems(r.items || []), (e) => { setItems([]); setErr(errText(e)); }); }, []);
  const set = (p) => setF((x) => ({ ...x, ...p }));
  const key = JSON.stringify(f);
  const good = plan && plan.key === key ? plan : null;  // changed fields: check again
  const check = async () => {
    const b = playBody(f);
    if (b.error) { setErr(b.error); return; }
    setErr(null);
    try { setPlan({ ...(await post(`${CAN}/play/check`, b.body, { timeout: 120000 })), key }); } catch (e) { setPlan(null); setErr(errText(e)); }
  };
  const run = async (path) => { const b = playBody(f); if (!b.error && await mayI()) await act(path, b.body); };
  const play = st && st.play;
  const busy = isBusy(play) || openBisect(st) || isBusy(st && st.fuzz);
  const input = (k, extra = {}) => html`<input class="inp" value=${f[k]} onInput=${(e) => set({ [k]: val(e) })} ...${extra} />`;
  if (items && !items.length && !err) return html`<${Card}><${Empty} icon="record" title=${t('Nog geen opnames')} action=${html`<${Btn} onClick=${() => openTab('discover', 'opnames')}>${t('Naar Opnames')}<//>`}>${t('Neem eerst CAN-verkeer op; daarna kan je er een stuk van afspelen.')}<//><//>`;
  return html`<${Card} title=${t('Opname op de bus afspelen')} icon="play" sub=${t('Kies een stuk en kijk eerst na wat er verstuurd zou worden')}>
    <div class="col" style="gap:14px" id="can-play">
      <div class="form-grid" style="grid-template-columns:repeat(auto-fit,minmax(150px,1fr))">
        <${Field} label=${t('Opname')} cls="span2"><select class="inp" value=${f.name} onChange=${(e) => set({ name: val(e) })}><option value="">${items ? t('Kies een opname') : t('Laden…')}</option>
          ${(items || []).map((x) => html`<option value=${x.name} key=${x.name}>${x.name} · ${dateTime(x.started)}${x.duration_s != null ? ` · ${durText(x.duration_s)}` : ''}</option>`)}</select><//>
        <${Field} label=${t('Alleen deze ID’s')} cls="span2">${input('ids', { class: 'inp mono', placeholder: t('leeg = alles, of 3C0, 100-1FF, !3C1'), spellcheck: false })}<//>
        <${Field} label=${t('Vanaf seconde')}>${input('from', { inputmode: 'decimal', placeholder: '0' })}<//>
        <${Field} label=${t('Tot seconde')}>${input('to', { inputmode: 'decimal', placeholder: t('einde') })}<//>
        <${Field} label=${t('Zenden op')}><select class="inp" value=${f.bus} onChange=${(e) => set({ bus: val(e) })}><option value="">${t('Dezelfde bus als in de opname')}</option>
          ${buses.map((b) => html`<option value=${b.index} key=${b.index}>${b.index} — ${b.name}</option>`)}</select><//>
        <${Field} label=${t('Tempo')}><select class="inp" value=${f.speed} onChange=${(e) => set({ speed: val(e) })}>${['0.25', '0.5', '1', '2', '5'].map((v) => html`<option value=${v} key=${v}>${num(Number(v), Number(v) < 1 ? (v === '0.25' ? 2 : 1) : 0)}×</option>`)}</select><//>
      </div>
      ${err && html`<${Note} level="crit">${err}<//>`}
      ${good && html`<div class="col" style="gap:10px" role="status">
        <${Kv} items=${[[t('Gekozen berichten'), num(good.chosen)], [t('Worden verstuurd'), num(good.will_send)], [t('Worden overgeslagen'), num(good.refused_total)], [t('Duurt'), durText(good.seconds)]]} />
        ${good.stretched && html`<p class="small muted" style="margin:0">${t('Dit duurt langer dan in de opname: op een auto vertrekken er hoogstens 2 berichten per seconde.')}</p>`}
        ${good.blocked && html`<${Note} level="info">${good.blocked}<//>`}
        ${good.refused.length > 0 && html`<${Disclosure} summary=${t('Waarom worden er berichten overgeslagen?')}><div class="list">${good.refused.map((r) => html`<div class="li" key=${`${r.bus}:${r.id}:${r.x}`} style="padding-left:0;padding-right:0">
          <span class="mono nowrap">${hexId(r.id, r.x)}</span><span class="grow small">${r.reason}</span><span class="num small muted nowrap">${num(r.count)}×</span></div>`)}</div><//>`}
        ${good.ids.length > 1 && html`<${Disclosure} summary=${t('ID’s in dit stuk')}><div class="row wrap" style="gap:6px">${good.ids.map((x) => html`<${Btn} sm kind="ghost" key=${`${x.bus}:${x.id}:${x.x}`} title=${t('Alleen dit ID')} onClick=${() => set({ ids: `${x.bus}:${x.id.toString(16).toUpperCase()}` })}><span class="mono">${hexId(x.id, x.x)}</span> <span class="faint num">${num(x.count)}×</span><//>`)}</div><//>`}
      </div>`}
      <div class="row wrap" style="gap:8px">
        ${isBusy(play) ? html`<${AsyncBtn} icon="stop" onClick=${() => act('/send/stop', {})}>${t('Stop')}<//>`
          : good ? html`<${AsyncBtn} kind="danger" icon="play" disabled=${!ready || !good.will_send || busy} onClick=${() => run('/play/start')}>${t('Speel af')}<//>
            <${AsyncBtn} icon="search" disabled=${!ready || good.will_send < 2 || busy} title=${t('Stuurt telkens de helft en vraagt of het gebeurde, tot één bericht overblijft')} onClick=${() => run('/bisect/start')}>${t('Zoek welk bericht het doet')}<//>`
          : html`<${AsyncBtn} kind="primary" icon="check" disabled=${!f.name} onClick=${check}>${t('Kijk na')}<//>`}
      </div>
      <${RunLine} run=${play} title=${play ? play.name : ''} />
    </div>
  <//>`;
}

export function FuzzPanel({ st, buses, ready }) {
  const [f, setF] = useState({ from: '100', to: '1FF', bytes: '?? ?? ?? ?? ?? ?? ?? ??', bus: String(buses[buses.length > 1 ? 1 : 0].index), rate: '20', count: '200', extended: false });
  const [log, setLog] = useState([]);
  const set = (p) => setF((x) => ({ ...x, ...p }));
  const fz = st && st.fuzz;
  usePoll(async () => { if (fz) { try { setLog((await get(`${CAN}/fuzz/log?limit=200`)).frames); } catch (e) { console.debug('fuzz', e.message); } } }, 1000, [!!fz]);
  const start = () => {
    const hex = (v) => (/^(0x)?[0-9a-f]{1,8}$/i.test(v.trim()) ? parseInt(v, 16) : null);
    const body = { id_from: hex(f.from), id_to: hex(f.to), extended: f.extended, bus: Number(f.bus), bytes: f.bytes, rate: Math.round(Number(f.rate)) || 0, count: Math.round(Number(f.count)) || 0 };
    if (body.id_from == null || body.id_to == null) { toast('error', t('Vul het eerste en laatste ID in als hex, bv. 100 en 1FF.')); return undefined; }
    return act('/fuzz/start', body);
  };
  const save = async () => { const r = await attempt(() => post(`${CAN}/fuzz/save`, {})); if (r) toast('ok', t('{n} berichten bewaard als {name}. Je vindt ze bij Opnames.', { n: num(r.frames), name: r.name })); };
  const inp = (k, extra = {}) => html`<input class="inp mono" value=${f[k]} spellcheck="false" onInput=${(e) => set({ [k]: val(e) })} ...${extra} />`;
  const busy = isBusy(fz) || isBusy(st && st.play) || openBisect(st);
  return html`<${Card} title=${t('Willekeurige berichten')} icon="flask" sub=${t('Alleen op de simulator: om te zien hoe die op onzin reageert')}>
    <div class="col" style="gap:14px" id="can-fuzz">
      <div class="form-grid" style="grid-template-columns:repeat(auto-fit,minmax(130px,1fr))">
        <${Field} label=${t('Eerste ID (hex)')}>${inp('from')}<//><${Field} label=${t('Laatste ID (hex)')}>${inp('to')}<//>
        <${Field} label=${t('Bus')}><select class="inp" value=${f.bus} onChange=${(e) => set({ bus: val(e) })}>${buses.map((b) => html`<option value=${b.index} key=${b.index}>${b.index} — ${b.name}</option>`)}</select><//>
        <${Field} label=${t('Berichten per seconde')}>${inp('rate', { inputmode: 'numeric' })}<//><${Field} label=${t('Aantal')}>${inp('count', { inputmode: 'numeric' })}<//>
        <${Field} label=${t('Bytes')} cls="span2" help=${t('Per byte een waarde (10), een bereik (00-0F) of ?? voor alles')}>${inp('bytes')}<//>
      </div>
      <label class="check"><input type="checkbox" checked=${f.extended} onChange=${(e) => set({ extended: e.currentTarget.checked })} />${t('29-bit ID')}</label>
      <div class="row wrap" style="gap:8px">
        ${isBusy(fz) ? html`<${AsyncBtn} icon="stop" onClick=${() => act('/send/stop', {})}>${t('Stop')}<//>` : html`<${AsyncBtn} kind="primary" icon="play" disabled=${!ready || busy} onClick=${start}>${t('Start')}<//>`}
        ${fz && !isBusy(fz) && fz.logged > 0 && html`<${AsyncBtn} icon="search" disabled=${!ready || busy || fz.logged < 2} onClick=${() => act('/bisect/start', { source: 'fuzz' })}>${t('Zoek welk bericht het deed')}<//>
          <${AsyncBtn} icon="download" onClick=${save}>${t('Bewaar als opname')}<//>`}
      </div>
      <${RunLine} run=${fz} title=${fz && fz.skipped ? tn('{n} rijkritisch ID overgeslagen', '{n} rijkritische ID’s overgeslagen', fz.skipped) : t('Verstuurd')} />
      ${log.length > 0 && html`<div class="raw" style="height:220px;padding:8px 0" tabindex="0" role="log" aria-live="off" aria-label=${t('Verstuurde berichten')}>${[...log].reverse().map((x) => html`<div key=${x.n}>${clockMs(x.t)}  ${hexId(x.id, x.x).padStart(8, ' ')}  ${hexBytes(x.d)}</div>`)}</div>`}
    </div>
  <//>`;
}

const frameLine = (x) => `${x.b}  ${hexId(x.id, x.x)}  ${hexBytes(x.d)}`;
/** One question at a time: did it happen? */
export function BisectPanel({ b, ready }) {
  const [closed, setClosed] = useState(null);
  if (!b || b.phase === 'stopped' && !(b.run && b.run.reason)) return null;
  const token = `${b.source}:${b.run ? b.run.started : 0}`;
  if (closed === token) return null;
  const say = (happened) => act('/bisect/answer', { happened });
  const over = b.phase === 'found' || b.phase === 'lost' || b.phase === 'stopped';
  return html`<${Card} title=${t('Welk bericht doet het?')} icon="search" sub=${b.source}>
    <div class="col" style="gap:12px" id="can-bisect">
      ${b.phase === 'send' && html`<${RunLine} run=${b.run} title=${b.round === 1 ? t('Eerst alles één keer. Let op wat er in de auto gebeurt.') : t('Ronde {n}: let op wat er gebeurt.', { n: b.round })} />`}
      ${b.phase === 'ask' && html`<div role="status"><b>${tn('Er is {n} bericht verstuurd. Gebeurde het?', 'Er zijn {n} berichten verstuurd. Gebeurde het?', b.testing)}</b>
        <div class="small muted">${b.rounds_left ? tn('Nog ongeveer {n} ronde.', 'Nog ongeveer {n} rondes.', b.rounds_left) : t('Dit is de laatste controle.')}</div></div>
        <div class="row wrap" style="gap:8px"><${AsyncBtn} kind="primary" disabled=${!ready} onClick=${() => say(true)}>${t('Ja')}<//><${AsyncBtn} disabled=${!ready} onClick=${() => say(false)}>${t('Nee')}<//>
          <${AsyncBtn} kind="ghost" icon="refresh" disabled=${!ready} onClick=${() => act('/bisect/again', {})}>${t('Zend nog eens')}<//></div>`}
      ${b.phase === 'found' && html`<${Note} level="ok" title=${t('Gevonden: dit bericht doet het')}><div class="mono">${frameLine(b.found)}</div><//>`}
      ${b.phase === 'lost' && html`<${Note} level="warn" title=${t('Geen enkel bericht alleen doet het')}>${b.round === 1 ? t('Ook alles samen deed niets. Kies een ander of langer stuk, of zend het nog eens.') : t('Waarschijnlijk zijn er meer berichten samen nodig, of was een antwoord fout. Neem het laatste antwoord terug of begin opnieuw.')}<//>`}
      ${b.phase === 'stopped' && html`<${Note} level="warn" title=${t('Gestopt')}>${b.run.reason}<//>`}
      ${(b.phase === 'ask' || b.phase === 'send') && b.frames.length > 0 && html`<${Disclosure} summary=${t('Berichten van deze ronde')}><div class="mono small" style="overflow-x:auto">${b.frames.map((x, i) => html`<div key=${i} style="white-space:pre">${frameLine(x)}</div>`)}${b.testing > b.frames.length ? html`<div class="faint">…</div>` : null}</div><//>`}
      <div class="row wrap" style="gap:8px">
        ${b.can_undo && b.phase !== 'send' && html`<${AsyncBtn} sm kind="ghost" onClick=${() => act('/bisect/undo', {})}>${t('Laatste antwoord terugnemen')}<//>`}
        ${over ? html`<${Btn} sm kind="ghost" onClick=${() => setClosed(token)}>${t('Sluiten')}<//>` : html`<${AsyncBtn} sm kind="ghost" icon="stop" onClick=${() => act('/bisect/stop', {})}>${t('Stop met zoeken')}<//>`}
      </div>
    </div>
  <//>`;
}
