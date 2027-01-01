// Screen 5 — CAN-monitor: the frame around the tabs of screens/can/: table, stream, conversations, DBC, find a signal, send.
import { html, useState, useEffect } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore, loadPref, savePref } from '../store.js';
import { appState, monitorTick, monitorStats, monitorView, mergeRows, clearMonitorView, get, post, attempt, refreshState } from '../api.js';
import { Card, Btn, AsyncBtn, Seg, Note, Field, Disclosure } from '../ui.js';
import { num, parseIdHex, DASH } from '../format.js';
import { usePoll } from './export.js';
import { messageKinds } from '../counts.js';
import { t, tc } from '../i18n.js';
import { CAN } from './can/state.js';
import { CanTable } from './can/table.js';
import { Stream } from './can/stream.js';
import { DbcManager } from './can/dbc.js';
import { DbcEditor } from './can/dbcedit.js';
import { Talks } from './can/talks.js';
import { ReplayBar } from './analyse/replaybar.js';
import { FindSignal } from './can/find.js';
import { SendTab } from './can/send.js';
import { Door } from './can/door.js';
import { NormalCheck } from './v9/buses.js';
import { CanopenRead, OtherLines } from './v9/buses-other.js';

const LOAD_WHY = () => ({ bitrate: t('De snelheid van deze bus is niet gekend.'), filter: t('Met een filter ziet AutoCAN maar een deel van het verkeer.'),
  speed: t('Deze opname speelt niet op ware snelheid af.'), fd: t('De snelheid van het CAN FD-deel is niet gekend.') });

/** How full each bus is and its error frames; nothing is shown for a bus whose bitrate is unknown. */
function useBusFigures(running) {
  const [buses, setBuses] = useState([]);
  usePoll(async () => {
    if (!running) { if (buses.length) setBuses([]); return; }
    try { setBuses((await get(`${CAN}/stats`, { timeout: 4000 })).buses || []); } catch (e) { console.debug('busbelasting', e.message); }
  }, 1000, [running]);
  return buses;
}

export function MonitorScreen() {
  const s = useStore(appState);
  useStore(monitorTick);
  const [tab, setTab] = useState(() => loadPref('canTab', 'table'));
  const [paused, setPaused] = useState(monitorView.paused);
  const [flt, setFlt] = useState(() => loadPref('canFilter', { bus: '', id: '', mask: '' }));
  const [fltErr, setFltErr] = useState(null);
  const mon = (s && s.monitor) || { running: false };
  const ad = s && s.conn && s.conn.adapter;
  const connected = s && s.conn && s.conn.state === 'connected';
  const canSniff = !!(ad && (ad.capabilities || []).includes('sniff'));
  const buses = (ad && ad.buses) || [];
  const figures = useBusFigures(!!mon.running);
  const known = figures.filter((b) => b.load_pct != null);
  const unknown = figures.filter((b) => b.load_pct == null && b.why);
  const missed = mon.running ? monitorStats.dropped || mon.dropped || 0 : 0;
  const errors = figures.reduce((n, b) => n + (b.errors || 0), 0);

  useEffect(() => {
    get('/api/monitor/table').then((r) => { mergeRows(r.rows); monitorTick.set((n) => n + 1); }, (e) => console.warn('monitortabel niet geladen:', e.message));
  }, []);
  const chooseTab = (v) => { setTab(v); savePref('canTab', v); };
  const start = async () => {
    setFltErr(null);
    const body = {};
    if (flt.bus !== '') body.bus = Number(flt.bus);
    if (flt.id.trim()) {
      const id = parseIdHex(flt.id), mask = flt.mask.trim() ? parseIdHex(flt.mask) : 0x1fffffff;
      if (id == null || mask == null) { setFltErr(t('Filter: ID en masker moeten hex zijn, bv. 7E8 en 7F0.')); return; }
      body.filters = [[id, mask]];
    }
    savePref('canFilter', flt);
    const r = await attempt(() => post('/api/monitor/start', body));
    if (r) refreshState();
  };
  const stop = async () => { const r = await attempt(() => post('/api/monitor/stop')); if (r) refreshState(); };
  const clear = async () => { await attempt(() => post('/api/monitor/clear')); clearMonitorView(); };
  const togglePause = () => { monitorView.paused = !paused; setPaused(!paused); };

  return html`<div class="page">
    <div class="ph"><div><h1>${t('CAN-monitor')}</h1><p>${t('Alle berichten op de bus, live. Gekleurde bytes veranderden net.')}</p></div>
      <div class="actions">
        ${mon.running && (tab === 'table' || paused) && html`<${Btn} icon=${paused ? 'play' : 'pause'} onClick=${togglePause}>${paused ? t('Verder') : t('Pauze')}<//>`}
        ${mon.running ? html`<${AsyncBtn} icon="stop" onClick=${stop}>${t('Stop')}<//>` : html`<${AsyncBtn} kind="primary" icon="play" onClick=${start} disabled=${!connected || !canSniff}>${t('Start')}<//>`}
      </div></div>
    ${ad && ad.kind === 'replay' && html`<${ReplayBar} duration=${() => null} />`}
    ${!connected && html`<${Note} level="info" title=${t('Geen adapter verbonden')}>${t('De monitor leest ruwe CAN-berichten.')} <a href="#connect">${t('Naar Verbinden ›')}</a><//>`}
    ${connected && !canSniff && html`<${Note} level="warn" title=${t('Deze adapter kan niet meelezen')}>${t('Kies een adapter die ruwe CAN ondersteunt (STN/vLinker, GVRET-adapter of een CAN-adapter).')}<//>`}
    ${connected && canSniff && (ad.capabilities || []).includes('exclusive_monitor') && html`<${Note} level="info">${t('Bij deze adapter pauzeert het meelezen kort wanneer AutoCAN diagnose doet (scan, waarden meten).')}<//>`}
    ${paused && html`<${Note} level="warn" icon="pause" title=${t('Gepauzeerd')}>${t('De tabel staat stil; de monitor loopt verder op de achtergrond.')}<//>`}

    <div class="tiles">
      <div class="tile" style="min-height:96px;height:auto"><span class="lbl"><${Icon} name="wave" size=${16} />${t('Berichten/s')}</span><span class="big num">${mon.running ? num(monitorStats.fps || mon.fps, 0) : DASH}</span></div>
      <div class="tile" style="min-height:96px;height:auto"><span class="lbl"><${Icon} name="list" size=${16} />${t('Soorten berichten')}</span><span class="big num">${num(messageKinds(null) ?? 0)}</span></div>
      <div class="tile" style="min-height:96px;height:auto" id="can-load"><span class="lbl"><${Icon} name="can" size=${16} />${t('Busbelasting')}</span>
        ${known.length === 1 && !unknown.length ? html`<span class="big num">${num(known[0].load_pct, 0)}<small>%</small></span>`
          : known.length || unknown.length ? html`<span class="col small" style="gap:2px;margin-top:6px">${known.map((b) => html`<span class="row" style="gap:8px" key=${b.index}><span class="grow ellipsis muted">${b.name}</span><span class="num">${num(b.load_pct, 0)} %</span></span>`)}
            ${unknown.map((b) => html`<span class="faint tiny" key=${b.index} title=${LOAD_WHY()[b.why]}>${b.name}: ${t('niet gekend')}</span>`)}</span>`
          : html`<span class="big num">${DASH}</span>`}</div>
      <div class="tile" style="min-height:96px;height:auto"><span class="lbl"><${Icon} name="alert" size=${16} />${t('Fouten op de bus')}</span><span class=${`big num ${errors ? 'c-warn' : ''}`}>${mon.running && figures.length ? num(errors) : DASH}</span>
        ${missed > 0 && html`<span class="small c-warn">${t('{n} berichten gemist', { n: num(missed) })}</span>`}</div>
    </div>

    ${!mon.running && html`<${Card} title=${t('Instellingen voor de monitor')} icon="filter" sub=${t('Optioneel: laat leeg om alles te zien')}>
      <div class="form-grid">
        <${Field} label=${t('Bus')}><select class="inp" value=${flt.bus} onChange=${(e) => setFlt({ ...flt, bus: e.currentTarget.value })}>
          <option value="">${t('Alle bussen')}</option>${buses.map((b) => html`<option value=${b.index}>${b.index} — ${b.name}</option>`)}</select><//>
        <div class="row" style="align-items:flex-end">
          <${Field} label=${t('Filter-ID (hex)')} cls="grow"><input class="inp mono" value=${flt.id} placeholder="7E8" onInput=${(e) => setFlt({ ...flt, id: e.currentTarget.value })} spellcheck="false" /><//>
          <${Field} label=${t('Masker (hex)')} cls="grow"><input class="inp mono" value=${flt.mask} placeholder="7F0" onInput=${(e) => setFlt({ ...flt, mask: e.currentTarget.value })} spellcheck="false" /><//>
        </div>
      </div>
      <p class="tiny faint" style="margin:8px 0 0">${t('Een bericht komt door als (ID & masker) = (filter-ID & masker). Bv. 7E8 + 7F0 toont 7E0–7EF.')}</p>
      ${fltErr && html`<div style="margin-top:8px"><${Note} level="crit">${fltErr}<//></div>`}
    <//>`}

    <div class="row wrap"><${Seg} label=${t('Weergave')} value=${tab} onChange=${chooseTab} options=${[
      { value: 'table', label: t('Tabel'), icon: 'list' }, { value: 'raw', label: tc('monitor', 'Stroom'), icon: 'wave' }, { value: 'talks', label: t('Gesprekken'), icon: 'chat' },
      { value: 'dbc', label: 'DBC', icon: 'doc' }, { value: 'find', label: t('Zoek signaal'), icon: 'search' }, { value: 'send', label: t('Zenden'), icon: s && s.settings && s.settings.allow_send ? 'send' : 'lock' }]} />
      <span class="spacer"></span>
      ${(tab === 'table' || tab === 'raw') && html`<${Btn} sm kind="ghost" icon="trash" onClick=${clear}>${t('Wis tabel')}<//>`}</div>

    ${tab === 'table' && html`<div class="card"><${Disclosure} summary=${t('Klopt dit verkeer? Vergelijk met normaal')}><${NormalCheck} running=${!!mon.running} /><//></div>`}
    ${tab === 'table' && html`<${CanTable} running=${!!mon.running} />`}
    ${tab === 'raw' && html`<${Stream} buses=${buses} running=${!!mon.running} />`}
    ${tab === 'talks' && html`<${Talks} /><${CanopenRead} /><${OtherLines} />`}
    ${tab === 'dbc' && html`<${DbcManager} /><${DbcEditor} />`}
    ${tab === 'find' && html`<${FindSignal} />`}
    ${tab === 'send' && html`<${SendTab} s=${s} buses=${buses} />`}
    ${(tab === 'table' || tab === 'raw') && html`<${Door} />`}
  </div>`;
}
