// Screen 6 — Modules (ECU's): module scan, identification, UDS DTCs per module, UDS console.
import { html, useState, useRef, useEffect } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { appState, vehicle, post, jobs, attempt, errText, ApiError } from '../api.js';
import { Card, Btn, AsyncBtn, Status, Empty, Note, ErrorNote, Field, JobCard, useLatestJob, Toggle } from '../ui.js';
import { useSgw, SgwLine } from '../sgw.js';
import { useExpert } from '../widgets.js';
import { openHelp } from '../help.js';
import { DtcItem } from './dtc.js';
import { hexId, hexBytes, cleanHex, isHex, parseIdHex, clock, needsWrite, isDiagId, isFunctionalId, UDS_QUICK, DASH, sgwMake } from '../format.js';
import { t, tc } from '../i18n.js';
import { KwpCard } from './obdx/kwp.js';
import { GiuliaModules } from './v9/giulia.js';

export const udsTarget = { tx: '', rx: '', x: false, bus: 0 }; // shared between list and console (per page load)

// ---------------------------------------------------------------- capability map: what can be read, what is blocked, and why
// Pure functions (tested in node). Everything says what we KNOW from the scan; what we cannot know stays "onbekend". Nothing here was tested on a real car.
const CRITICAL_RE = /motor|engine|versnelling|transmissie|gearbox|\brem(men)?\b|brake|airbag|stuur|steering|radar|camera|rijhulp|\b(abs|esc|esp|eps|tcm|ecm|pcm|srs|adas)\b/i;
const BODY_RE = /bcm|body|carrosserie|instrument|cluster|dashboard|radio|infotainment|audio|deur|door|stoel|seat|klimaat|climate|airco|hvac|licht|light|spiegel|mirror|raam|window/i;
/** 'kritiek' (read-only, always), 'carrosserie' (comfort/body: coding possible in principle) or 'onbekend'. Mirrors the guard's module allowlist idea (docs/V2.md rule 2). */
export function moduleKind(name) {
  const n = String(name || '');
  if (CRITICAL_RE.test(n)) return 'kritiek';
  if (BODY_RE.test(n)) return 'carrosserie';
  return 'onbekend';
}
const SGW_BLOCKS = new Set(['aanwezig', 'waarschijnlijk']);
const SGW_FREE = new Set(['afwezig', 'omzeild', 'ongefilterd']);
export const CAP_LOOK = () => ({ ja: ['ok', 'checkCircle', t('Kan')], nee: ['off', 'lock', t('Kan niet')], misschien: ['info', 'info', t('Misschien')], onbekend: ['off', 'minusCircle', t('Onbekend')] });

/** What AutoCAN can do with ONE module. ctx: {sgw: effective state, make, year, allowWrite}. Returns [{id, label, state, why}]. */
export function moduleCapabilities(e, ctx = {}) {
  const kind = moduleKind(e && e.name);
  const sgw = ctx.sgw || 'onbekend';
  const blocked = SGW_BLOCKS.has(sgw);
  const sgwMaybe = !blocked && !SGW_FREE.has(sgw) && sgwMake(ctx.make) === true && (ctx.year == null || ctx.year >= 2018);
  const dtcObj = e && e.dtcs && typeof e.dtcs === 'object' ? e.dtcs : null;
  const total = dtcObj ? Object.values(dtcObj).reduce((a, l) => a + (Array.isArray(l) ? l.length : 0), 0) : null;
  const idLen = (e && e.identification && e.identification.length) || 0;
  const pids = (e && e.supported_pids && e.supported_pids.length) || 0;
  const rows = [];
  rows.push(dtcObj
    ? { id: 'lezen', label: t('Foutcodes lezen'), state: 'ja', why: total ? t('Bij de scan gelezen: {total} code{v}.', { total, v: total === 1 ? '' : 's' }) : t('Bij de scan gelezen: geen codes.') }
    : { id: 'lezen', label: t('Foutcodes lezen'), state: 'onbekend', why: t('Nog niet gelezen. Open de module en tik op “Lees foutcodes” om te proberen.') });
  rows.push(idLen
    ? { id: 'naam', label: t('Naam en versie van de module'), state: 'ja', why: t('{idLen} gegeven{v} gelezen (bijvoorbeeld onderdeelnummer en softwareversie).', { idLen, v: idLen === 1 ? '' : 's' }) }
    : { id: 'naam', label: t('Naam en versie van de module'), state: 'nee', why: blocked
      ? t('Geen antwoord. De Security Gateway kan dit tegenhouden.')
      : t('Geen antwoord op de identificatievraag. Sommige modules geven die niet vrij.') });
  rows.push(pids
    ? { id: 'waarden', label: t('Meetwaarden (OBD)'), state: 'ja', why: t('{pids} waarde{v} te lezen, te zien bij Alle waarden.', { pids, v: pids === 1 ? '' : 'n' }) }
    : { id: 'waarden', label: t('Meetwaarden (OBD)'), state: 'nee', why: t('Deze module geeft geen standaardwaarden. Dat doen vooral de motor en soms de versnellingsbak. De rest zit in de merktaal.') });
  rows.push(blocked
    ? { id: 'wissen', label: t('Foutcodes wissen'), state: 'nee', why: t('De Security Gateway kan dit tegenhouden. Een garagetoestel dat bij de fabrikant is aangemeld kan het wel.') }
    : sgwMaybe
      ? { id: 'wissen', label: t('Foutcodes wissen'), state: 'onbekend', why: t('Bij {make} vanaf ongeveer 2018 blokkeert de Security Gateway dit vaak. AutoCAN weet nog niet of jouw auto er een heeft.', { make: ctx.make }) }
      : pids
        ? (SGW_FREE.has(sgw)
          ? { id: 'wissen', label: t('Foutcodes wissen'), state: 'ja', why: t('Kan via Foutcodes › Wissen, met bevestiging. De keuringstests beginnen dan opnieuw.') }
          : { id: 'wissen', label: t('Foutcodes wissen'), state: 'misschien', why: t('Kan via Foutcodes › Wissen, met bevestiging, tenzij de auto een beveiligde poort heeft. Dat weten we nog niet zeker.') })
        : { id: 'wissen', label: t('Foutcodes wissen'), state: 'onbekend', why: t('AutoCAN wist alleen via de standaardfunctie. Of deze module meedoet, weten we niet.') });
  if (kind === 'kritiek') rows.push({ id: 'coderen', label: t('Instellingen wijzigen'), state: 'nee', why: t('Dit is een module voor rijden of veiligheid. AutoCAN leest hier alleen, altijd.') });
  else if (kind === 'onbekend') rows.push({ id: 'coderen', label: t('Instellingen wijzigen'), state: 'nee', why: t('We herkennen deze module niet. Onbekend betekent: alleen lezen.') });
  else if (blocked) rows.push({ id: 'coderen', label: t('Instellingen wijzigen'), state: 'nee', why: t('De Security Gateway blokkeert schrijven op de OBD-poort.') });
  else if (!ctx.allowWrite) rows.push({ id: 'coderen', label: t('Instellingen wijzigen'), state: 'nee', why: t('Wijzigen in de auto toestaan staat uit bij Instellingen. Zet het aan als je weet wat je doet; AutoCAN maakt dan eerst een back-up.') });
  else rows.push({ id: 'coderen', label: t('Instellingen wijzigen'), state: 'misschien', why: t('Kan in principe via Functies, met een back-up, alleen bij stilstand en met jouw bevestiging. Of deze module het toelaat, weten we niet.') });
  return rows;
}

/** What the adapter can reach: one bus or more, and the second CAN bus (pins 12/13). adapter = State.conn.adapter or null. */
export function adapterSummary(adapter) {
  if (!adapter) return { name: null, buses: null, second: { state: 'onbekend', why: t('Er is geen adapter verbonden, dus we weten niet wat die kan.') } };
  const buses = Array.isArray(adapter.buses) ? adapter.buses.length : null;
  const second = buses == null ? { state: 'onbekend', why: t('We weten niet hoeveel CAN-bussen deze adapter heeft.') }
    : buses >= 2 ? { state: 'misschien', why: t('Deze adapter heeft {buses} bussen. De tweede kan modules op de pinnen 12 en 13 bereiken, als de kabel daarop is aangesloten.', { buses }) }
      : { state: 'nee', why: t('Deze adapter heeft één bus. Modules die alleen op de tweede bus hangen (pinnen 12 en 13) blijven onzichtbaar, ook al ziet een garage ze wel.') };
  return { name: adapter.name || adapter.kind || null, buses, second };
}

function CapRows({ rows }) {
  return html`<div class="list" style="margin:0">${rows.map((r) => { const [lvl, icon, word] = CAP_LOOK()[r.state] || CAP_LOOK().onbekend; return html`<div class="li" key=${r.id} style="padding:8px 0;align-items:flex-start">
    <span class="grow col" style="gap:2px;min-width:0"><span class="t">${r.label}</span><span class="s">${r.why}</span></span>
    <${Status} level=${lvl} icon=${icon}>${word}<//></div>`; })}</div>`;
}

/** Top card: what can this adapter and this car do at all, in plain words. */
function CapabilityCard({ ecus, s, v }) {
  const [{ data }] = useSgw();
  const ad = adapterSummary(s && s.conn && s.conn.adapter);
  const [lvl, icon, word] = CAP_LOOK()[ad.second.state] || CAP_LOOK().onbekend;
  const withId = ecus.filter((e) => e.identification && e.identification.length).length;
  return html`<${Card} title=${t('Wat kan ik bij deze auto lezen?')} icon="shield" sub=${t('Wat AutoCAN ziet, wat geblokkeerd is en waarom')}>
    <div class="col" style="gap:12px">
      <${SgwLine} data=${data} />
      <div class="small muted" style="margin:0">${ecus.length ? t('{length} module{v} gevonden, {withId} geven hun naam en versie.', { length: ecus.length, v: ecus.length === 1 ? '' : 's', withId }) : t('Nog geen modules gevonden: zoek ze hieronder.')}</div>
      <div class="li" style="padding:0;align-items:flex-start;border:0">
        <span class="grow col" style="gap:2px"><span class="t">${t('Tweede bus (pinnen 12 en 13')})${ad.name ? ` · ${ad.name}` : ''}</span><span class="s">${ad.second.why}</span></span>
        <${Status} level=${lvl} icon=${icon}>${word}<//></div>
      <p class="small muted" style="margin:0">${t('Een garage ziet meer omdat ze de merktaal, alle modules en een aanmelding bij de Security Gateway gebruikt.')} <a href="#dtc" onClick=${() => setTimeout(() => { const el = document.getElementById('garage-gap'); if (el) el.scrollIntoView({ block: 'start' }); }, 200)}>${t('Lees waarom ›')}</a>
        <button type="button" class="help-link" onClick=${() => openHelp('sgw')}>${t('wat is de Security Gateway?')}</button></p>
    </div>
  <//>`;
}

function EcuCard({ e, onConsole, ctx, expert }) {
  const [open, setOpen] = useState(false);
  const [dt, setDt] = useState({ list: null, error: null });
  const counts = Object.entries(e.dtcs || {}).map(([k, l]) => [k, (l || []).length]).filter(([, n]) => n);
  const total = counts.reduce((a, [, n]) => a + n, 0);
  const readUds = async () => {
    try {
      const r = await post(`/api/ecus/${encodeURIComponent(e.key)}/dtcs`, {}, { timeout: 20000 });
      setDt({ list: r.dtcs || [], error: null });
    } catch (err) { setDt({ list: null, error: err }); }
  };
  return html`<section class="card flush">
    <button class="li btnlike" style="border-top:0" aria-expanded=${open} onClick=${() => setOpen(!open)}>
      <span class="lead"><${Icon} name="chip" size=${17} /></span>
      <span class="grow col" style="gap:0;min-width:0"><span class="t ellipsis">${e.name}</span>
        ${expert ? html`<span class="s mono ellipsis">${e.address || `${hexId(e.tx_id, e.extended)} → ${hexId(e.rx_id, e.extended)}`} · ${t('bus')} ${e.bus} · ${(e.source || '').toUpperCase()}${e.extended ? ' · 29-bit' : ''}</span>` : null}</span>
      ${total ? html`<${Status} level="warn">${total}<//>` : html`<${Status} level="ok">OK<//>`}
      <span class=${`chev ${open ? 'open' : ''}`}><${Icon} name="chevRight" size=${16} /></span>
    </button>
    ${open && html`<div style="padding:0 16px 16px" class="col">
      ${e.identification && e.identification.length ? html`<table class="tbl"><tbody>${e.identification.map((d) => html`<tr key=${d.did}>
          <td class="muted" style="width:45%">${d.name}${expert ? html`<div class="tiny faint mono">DID ${typeof d.did === 'number' ? d.did.toString(16).toUpperCase().padStart(4, '0') : d.did}</div>` : null}</td>
          <td class="mono" style="overflow-wrap:anywhere">${d.value ?? DASH}</td></tr>`)}</tbody></table>`
        : html`<p class="small muted" style="margin:0">${t('Geen identificatie gelezen. Deze module geeft haar identificatie niet vrij of zit achter de Security Gateway.')}</p>`}
      ${e.supported_pids && e.supported_pids.length > 0 && html`<p class="small muted" style="margin:0">${e.supported_pids.length} ${t('waarden te lezen')}.</p>`}
      <div><h4>${t('Wat kan AutoCAN met deze module?')}</h4><${CapRows} rows=${moduleCapabilities(e, ctx)} /></div>
      <div class="row wrap">
        <${AsyncBtn} sm icon="alert" onClick=${readUds} disabled=${e.tx_id == null}>${expert ? t('Lees foutcodes (UDS)') : t('Lees foutcodes van deze module')}<//>
        ${expert && html`<${Btn} sm kind="ghost" icon="terminal" onClick=${() => onConsole(e)} disabled=${e.tx_id == null}>${t('UDS-console')}<//>`}
      </div>
      ${dt.error && html`<${ErrorNote} error=${dt.error} />`}
      ${dt.list && (dt.list.length ? html`<div class="list" style="margin:0 -16px">${dt.list.map((d, i) => html`<${DtcItem} key=${d.code + i} d=${d} />`)}</div>`
        : html`<${Status} level="ok">${t('Geen foutcodes in deze module')}<//>`)}
    </div>`}
  </section>`;
}

function UdsConsole({ s, consoleRef }) {
  const v = useStore(vehicle);
  const ecus = (v && v.ecus) || [];
  const allowWrite = !!(s && s.settings && s.settings.allow_write);
  const allowSend = !!(s && s.settings && s.settings.allow_send);
  const [tg, setT] = useState({ ...udsTarget });
  const [data, setData] = useState('22f190');
  const [hist, setHist] = useState([]);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const box = useRef(null);
  // Set during render (not in an effect): Preact runs effects after paint, so a quick select could otherwise hit null.
  consoleRef.current = (e) => setT({ tx: hexId(e.tx_id, e.extended), rx: e.rx_id != null ? hexId(e.rx_id, e.extended) : '', x: !!e.extended, bus: e.bus || 0 });
  useEffect(() => { Object.assign(udsTarget, tg); }, [tg]);
  useEffect(() => { // default target: the first module with a known request id (usually the engine, 7E0)
    if (!tg.tx) { const first = ecus.find((e) => e.tx_id != null); if (first) consoleRef.current(first); }
  }, [ecus.length]);
  useEffect(() => { if (box.current) box.current.scrollTop = box.current.scrollHeight; }, [hist.length]);
  const hex = cleanHex(data);
  const sid = isHex(hex) ? parseInt(hex.slice(0, 2), 16) : null;
  const txId = parseIdHex(tg.tx);
  const functional = txId != null && isFunctionalId(txId, tg.x);
  const locked = isHex(hex) && needsWrite(hex, functional) && !allowWrite;
  const send = async (payload = hex) => {
    setErr(null);
    const tx = parseIdHex(tg.tx);
    if (tx == null) { setErr(t('Kies een module of vul een zend-ID in (hex, bv. 7E0).')); return; }
    if (!isHex(payload)) { setErr(t('Vul hex-bytes in, bv. 22 F1 90.')); return; }
    if (needsWrite(payload, isFunctionalId(tx, tg.x)) && !allowWrite) { setErr(t('Wijzigen in de auto toestaan staat uit. Zet het aan bij Instellingen als je weet wat je doet.')); return; }
    if (!isDiagId(tx, tg.x) && !allowSend) { setErr(t('Dit is geen standaard diagnose-adres (7xx of 18DA/18DB). Zet “CAN-berichten zenden” aan bij Instellingen om andere ID’s te gebruiken.')); return; }
    const body = { tx_id: tx, extended: tg.x, bus: Number(tg.bus) || 0, data: payload };
    const rx = tg.rx.trim() ? parseIdHex(tg.rx) : null;
    if (rx != null) body.rx_id = rx;
    setBusy(true);
    const at = Date.now() / 1000;
    try {
      const r = await post('/api/uds', body, { timeout: 15000 });
      setHist((h) => [...h.slice(-49), { at, req: payload, tx, x: tg.x, r }]);
    } catch (e) {
      setHist((h) => [...h.slice(-49), { at, req: payload, tx, x: tg.x, error: errText(e), code: e instanceof ApiError ? e.code : null }]);
    } finally { setBusy(false); }
  };
  const txNow = parseIdHex(tg.tx);
  const selKey = (ecus.find((e) => e.tx_id != null && e.tx_id === txNow && !!e.extended === !!tg.x) || {}).key || '';
  return html`<${Card} title=${t('UDS-console')} icon="terminal" sub=${t('Stuur een diagnoseverzoek naar één module')}>
    <div class="col" style="gap:12px">
      <div class="form-grid">
        <${Field} label=${t('Module')}><select class="inp" value=${selKey} onChange=${(e) => { const m = ecus.find((x) => x.key === e.currentTarget.value); if (m) consoleRef.current(m); }}>
          <option value="">${ecus.length ? t('Kies een module…') : t('Nog geen modules — vul ID’s in')}</option>
          ${ecus.filter((e) => e.tx_id != null).map((e) => html`<option value=${e.key}>${e.name} (${hexId(e.tx_id, e.extended)})</option>`)}</select><//>
        <div class="row" style="align-items:flex-end">
          <${Field} label=${t('Zend-ID')} cls="grow"><input class="inp mono" value=${tg.tx} placeholder="7E0" onInput=${(e) => setT({ ...tg, tx: e.currentTarget.value })} spellcheck="false" /><//>
          <${Field} label=${t('Antwoord-ID')} cls="grow"><input class="inp mono" value=${tg.rx} placeholder=${t('auto')} onInput=${(e) => setT({ ...tg, rx: e.currentTarget.value })} spellcheck="false" /><//>
        </div>
      </div>
      <div class="row wrap" style="gap:6px 16px">
        <label class="check"><input type="checkbox" checked=${tg.x} onChange=${(e) => setT({ ...tg, x: e.currentTarget.checked })} />${t('29-bit')}</label>
        <label class="check">${t('Bus')} <input class="inp" type="number" min="0" max="7" style="width:64px;height:32px" value=${tg.bus} onInput=${(e) => setT({ ...tg, bus: e.currentTarget.value })} /></label>
      </div>
      <div class="chips">${UDS_QUICK.map((q) => html`<button key=${q.data} class="chip" title=${q.help} disabled=${busy} onClick=${() => { setData(q.data); send(q.data); }}>${q.label} <code>${hexBytes(q.data)}</code></button>`)}</div>
      <form class="row" onSubmit=${(e) => { e.preventDefault(); send(); }}>
        <input class="inp mono grow" value=${data} onInput=${(e) => setData(e.currentTarget.value)} placeholder="22 F1 90" aria-label=${t('Verzoek in hex')} spellcheck="false" autocomplete="off" />
        <${Btn} type="submit" kind="primary" icon=${locked ? 'lock' : 'send'} busy=${busy} disabled=${locked}>${tc('knop', 'Stuur')}<//>
      </form>
      ${locked && html`<${Note} level="warn" icon="lock" title=${t('Schrijfdienst geblokkeerd')}>${t('Dienst 0x')}${sid.toString(16).toUpperCase().padStart(2, '0')} ${t('kan instellingen wijzigen of een module resetten. Dit staat uit; zet')} <b>${t('Wijzigen in de auto toestaan')}</b> ${t('aan bij')} <a href="#settings">${t('Instellingen')}</a>.<//>`}
      ${err && html`<${Note} level="crit">${err}<//>`}
      ${hist.length > 0 && html`<div class="console" ref=${box}>${hist.map((h, i) => html`<div class="cx" key=${i}>
        <div class="rq">${clock(h.at)} → ${hexId(h.tx, h.x)}  ${hexBytes(h.req)}</div>
        ${h.error ? html`<div class="rs c-crit">${h.error}</div>` : h.r.ok
          ? html`<div class="rs"><span class="c-ok">✓</span> ${h.r.rx_id != null ? `${hexId(h.r.rx_id, h.x)}  ` : ''}${hexBytes(h.r.data)}</div>
              ${h.r.service && html`<div class="small muted">${h.r.service}</div>`}
              ${h.r.decoded && html`<div style="margin-top:4px;overflow-wrap:anywhere"><b>${h.r.decoded}</b></div>`}`
          : html`<div class="rs"><span class="c-warn">✕</span> ${hexBytes(h.r.data)}</div>
              <div class="small"><span class="c-warn">${t('Geweigerd')}${h.r.nrc != null ? t(' (NRC 0x{padStart})', { padStart: h.r.nrc.toString(16).toUpperCase().padStart(2, '0') }) : ''}:</span> ${h.r.nrc_text || t('onbekende reden')}</div>`}
      </div>`)}</div>`}
      <p class="tiny faint" style="margin:0">${t('Leesdiensten (10, 19, 22, 3E) zijn veilig. Schrijfdiensten (2E, 31, 14, 27, 11, 28, 85, 3D, 34–37) zijn geblokkeerd tenzij je ‘Wijzigen in de auto toestaan’ aanzet.')}</p>
    </div>
  <//>`;
}

export function EcuScreen() {
  const expert = useExpert();
  const s = useStore(appState);
  const v = useStore(vehicle);
  const job = useLatestJob(['ecu_scan', 'did_scan']);
  const [w29, setW29] = useState(true);
  const consoleRef = useRef(null);
  const consoleEl = useRef(null);
  const connected = s && s.conn && s.conn.state === 'connected';
  const running = job && job.state === 'running';
  const buses = (s && s.conn && s.conn.adapter && s.conn.adapter.buses) || [];
  const ecus = (v && v.ecus) || [];
  const [{ data: sgwData }] = useSgw();
  const sgwState = sgwData ? (sgwData.setting && sgwData.setting !== 'auto' ? sgwData.effective : null) || (sgwData.detected && sgwData.detected.state) : null;
  const ctx = { sgw: sgwState || 'onbekend', make: v && v.vin_info && v.vin_info.manufacturer, year: v && v.vin_info && v.vin_info.model_year, allowWrite: !!(s && s.settings && s.settings.allow_write) };
  const scan = async () => {
    const body = { include_29bit: w29 };
    if (buses.length > 1) body.buses = buses.map((b) => b.index);
    const j = await attempt(() => post('/api/ecus/scan', body, { timeout: 20000 }));
    if (j && j.id) jobs.set((x) => ({ ...x, [j.id]: j }));
  };
  const openConsole = (e) => {
    if (consoleRef.current) consoleRef.current(e);
    const el = document.getElementById('uds-console');
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Modules')}</h1><p>${t('Elke module (motor, ABS, airbag, carrosserie…) met haar identificatie en eigen foutcodes.')}</p></div>
      <div class="actions"><${Btn} kind="primary" icon="search" onClick=${scan} disabled=${!connected || running}>${t('Zoek alle modules')}<//></div></div>
    ${!connected && html`<${Note} level="info" title=${t('Geen adapter verbonden')}>${t('Verbind eerst een adapter.')} <a href="#connect">${t('Naar Verbinden ›')}</a><//>`}
    <${Card} title=${t('Modulescan')} icon="layers">
      <div class="col">
        ${expert && html`<${Toggle} checked=${w29} onChange=${setW29} title=${t('Ook 29-bit adressen proberen')} sub=${t('Nodig bij sommige merken (o.a. FCA, PSA); duurt langer.')} />`}
        ${job ? html`<${JobCard} job=${job} />` : html`<p class="small muted" style="margin:0">${expert ? t('De scan vraagt elk mogelijk adres kort “ben je daar?” (TesterPresent) en leest daarna de identificatie. Er wordt niets gewijzigd.') : t('De scan vraagt elke mogelijke module kort “ben je daar?” en leest daarna haar naam en versie. Er wordt niets gewijzigd.')}</p>`}
      </div>
    <//>
    <${CapabilityCard} ecus=${ecus} s=${s} v=${v} />
    <${GiuliaModules} connected=${!!connected} />
    ${ecus.length ? html`<div class="stack">${ecus.map((e) => html`<${EcuCard} key=${e.key} e=${e} onConsole=${openConsole} ctx=${ctx} expert=${expert} />`)}</div>`
      : html`<${Card}><${Empty} icon="layers" title=${t('Nog geen modules gevonden')} action=${!connected && html`<a class="btn primary" href="#connect">${t('Naar Verbinden')}</a>`}>${connected ? t('Druk op Zoek alle modules. Dat duurt 20 seconden tot enkele minuten.') : t('Modules zijn de kleine computers in je auto. Verbind eerst een adapter, dan zoekt AutoCAN ze voor je.')}<//><//>`}
    <${KwpCard} />
    ${expert && html`<div id="uds-console" ref=${consoleEl}><${UdsConsole} s=${s} consoleRef=${consoleRef} /></div>`}
  </div>`;
}
