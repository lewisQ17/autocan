// Screen 5 — CAN-monitor: live ID table with bit-level change highlighting, raw stream, DBC manager, send panel.
import { html, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore, loadPref, savePref } from '../store.js';
import { appState, monitorTick, monitorRows, rawFrames, monitorStats, monitorView, mergeRows, clearMonitorView,
  get, post, del, api, attempt, refreshState, toast, errText } from '../api.js';
import { Card, Btn, AsyncBtn, Seg, Empty, Note, ErrorNote, Field, SearchInput, useConfirm } from '../ui.js';
import { hexId, hexBytes, num, clockMs, clock, parseIdHex, cleanHex, isHex, DASH } from '../format.js';
import { usePoll, listOf } from './export.js';
import { pearson } from './discover.js';
import { messageKinds } from '../counts.js';
import { t, tc } from '../i18n.js';

function Bytes({ d, chg }) {
  const bytes = (d || '').toUpperCase().match(/.{1,2}/g) || [];
  return html`<span class="bytes">${bytes.map((b, i) => html`<span key=${`${i}-${chg[i] || 0}`} class=${chg[i] ? 'c' : ''}>${b}</span>`)}</span>`;
}

function BitGrid({ d, changed }) {
  const n = Math.ceil((d || '').length / 2);
  const rows = [];
  for (let i = 0; i < n; i++) {
    const v = parseInt(d.slice(i * 2, i * 2 + 2), 16) || 0;
    const c = changed ? parseInt(changed.slice(i * 2, i * 2 + 2), 16) || 0 : 0;
    rows.push(html`<b key=${`l${i}`}>byte ${i}</b>`);
    for (let bit = 7; bit >= 0; bit--) {
      const one = (v >> bit) & 1, ch = (c >> bit) & 1;
      rows.push(html`<i key=${`${i}.${bit}`} class=${`${one ? 'one' : ''} ${ch ? 'chg' : ''}`} title=${t('byte {i} bit {bit}{v}', { i, bit, v: ch ? t(' — veranderde net') : '' })}>${one}</i>`);
    }
  }
  return html`<div><div class="bitgrid" aria-label=${t('Bits per byte (7 → 0)')}><b></b>${[7, 6, 5, 4, 3, 2, 1, 0].map((b) => html`<b key=${`h${b}`} style="text-align:center">${b}</b>`)}${rows}</div>
    <div class="tiny faint" style="margin-top:6px">${t('Omrand = veranderde in de laatste 2 s')}</div></div>`;
}

// Cumulative flip heatmap (READ/Cabana style): how often every bit of this message changed since it was first seen. Counters light up at the
// low bits, a flag or button is a single bright bit, constants stay dark. Data: GET /api/decode/bitflips (the automatic decoder's own counts).
function FlipHeat({ r }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  usePoll(async () => {
    try { setData(await get(`/api/decode/bitflips?bus=${r.bus}&id=${r.id}&x=${r.x ? 1 : 0}`, { timeout: 5000 })); setErr(null); }
    catch (e) { setErr(e); }
  }, 2000, [r.bus, r.id, r.x]);
  if (err && !data) return html`<p class="small faint" style="margin:0">${err.status === 404 ? t('Zet "Ontdekken" aan om hier de bit-heatmap te zien: die telt hoe vaak elke bit wisselt.') : t('De heatmap kon niet geladen worden.')}</p>`;
  if (!data) return html`<div class="prog ind"><i></i></div>`;
  const by = new Map(data.bits.map((b) => [`${b.byte}.${b.bit}`, b]));
  const max = Math.max(1, data.max_flips || 1);
  const cells = [];
  for (let byte = 0; byte < data.dlc; byte++) {
    cells.push(html`<b key=${`l${byte}`}>byte ${byte}</b>`);
    for (let bit = 7; bit >= 0; bit--) {
      const b = by.get(`${byte}.${bit}`) || { flips: 0, rate: 0 };
      const f = b.flips / max;
      cells.push(html`<i key=${`${byte}.${bit}`} class="heat" title=${t('byte {byte} bit {bit}: {flips} keer gewisseld ({num}/s)', { byte, bit, flips: b.flips, num: num(b.rate, 2) })}
        style=${`background:color-mix(in srgb, var(--accent) ${Math.round(f * 100)}%, transparent);${f > 0.55 ? 'color:var(--bg,#000)' : ''}`}>${b.flips > 0 ? (b.flips > 9 ? '+' : b.flips) : ''}</i>`);
    }
  }
  return html`<div id="flip-heat"><div class="sec-h" style="margin:0 0 4px">${t('Hoe vaak elke bit wisselde')}</div>
    <div class="bitgrid" role="img" aria-label=${t('Heatmap van bit-wisselingen')}><b></b>${[7, 6, 5, 4, 3, 2, 1, 0].map((b) => html`<b key=${`h${b}`} style="text-align:center">${b}</b>`)}${cells}</div>
    <div class="tiny faint" style="margin-top:6px">${data.frames} ${t('berichten over')} ${num(data.seconds, 0)} ${t('s. Een felle rij bits die telt = teller; één felle bit = vlag of knop; donker = ongewijzigd')}.</div></div>`;
}

// "Zoek een signaal dat lijkt op X": sample one known value (speed, rpm, a learned signal...) and every numeric field the decoder found, for
// a while, and rank the fields by how closely they move with it (Pearson). A strong match is a hint, not proof.
function FindSignal() {
  const [signals, setSignals] = useState([]);
  const [ref, setRef] = useState('');
  const [running, setRunning] = useState(false);
  const [n, setN] = useState(0);
  const buf = useRef({ ref: [], fields: new Map(), labels: new Map() });
  const [hits, setHits] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => {
    get('/api/signals', { timeout: 5000 }).then((r) => {
      const vals = (r && r.values) || {};
      const list = Object.entries(vals).filter(([, x]) => x && typeof x.v === 'number').map(([key, x]) => ({ key, label: x.label || key, unit: x.u || '' }));
      setSignals(list);
      setRef((cur) => cur || (list.find((x) => x.key === 'speed') || list[0] || {}).key || '');
    }, (e) => setErr(e));
  }, []);
  const analyse = () => {
    const B = buf.current;
    const out = [];
    for (const [k, series] of B.fields) {
      const pairs = [];
      for (let i = 0; i < Math.min(series.length, B.ref.length); i++) if (series[i] != null && B.ref[i] != null) pairs.push([series[i], B.ref[i]]);
      const r = pearson(pairs);
      if (r != null && Math.abs(r) >= 0.6) out.push({ key: k, r, n: pairs.length, label: B.labels.get(k) });
    }
    out.sort((a, b) => Math.abs(b.r) - Math.abs(a.r));
    setHits(out.slice(0, 12));
  };
  usePoll(async () => {
    if (!running || !ref) return;
    const B = buf.current;
    try {
      const [sg, ms] = await Promise.all([get('/api/signals', { timeout: 3000 }), get('/api/decode/messages', { timeout: 5000 })]);
      const rv = sg && sg.values && sg.values[ref] && typeof sg.values[ref].v === 'number' ? sg.values[ref].v : null;
      B.ref.push(rv);
      const seen = new Set();
      for (const m of listOf(ms, 'messages')) {
        for (const f of m.fields || []) {
          if (f.kind !== 'waarde' || typeof f.value !== 'number' || !Number.isFinite(f.value)) continue;
          const k = `${m.bus}:${m.id}:${m.x ? 1 : 0}:${f.start}:${f.len}`;
          seen.add(k);
          if (!B.fields.has(k)) { B.fields.set(k, new Array(B.ref.length - 1).fill(null)); B.labels.set(k, t('{hexId}{v} · bit {start}, {len} bit', { hexId: hexId(m.id, m.x), v: m.name ? ` (${m.name})` : '', start: f.start, len: f.len })); }
          B.fields.get(k).push(f.value);
        }
      }
      for (const [k, series] of B.fields) if (!seen.has(k)) series.push(null);
      for (const [k, series] of B.fields) if (series.length > 300) series.splice(0, series.length - 300);
      if (B.ref.length > 300) B.ref.splice(0, B.ref.length - 300);
      setN(B.ref.length);
      if (B.ref.length >= 12) analyse();
      setErr(null);
    } catch (e) { setErr(e); }
  }, 1000, [running, ref]);
  const start = () => { buf.current = { ref: [], fields: new Map(), labels: new Map() }; setHits(null); setN(0); setRunning(true); };
  const refOpt = signals.find((x) => x.key === ref);
  return html`<${Card} title=${t('Zoek een signaal dat lijkt op een bekende waarde')} icon="search" sub=${t('Kies een waarde die je al kent (snelheid, toeren) en AutoCAN zoekt welke CAN-velden meelopen')}>
    <div class="col" style="gap:10px" id="find-signal">
      <p class="small muted" style="margin:0">${t('Zet \"Ontdekken\" aan, rijd of rev een stukje en laat dit 20 tot 60 seconden lopen. Een veld dat niet verandert, kan niets laten zien. Alleen kijken, niets wordt gezonden.')}</p>
      ${err && html`<${ErrorNote} error=${err} />`}
      <div class="form-grid">
        <${Field} label=${t('Gezocht: lijkt op')}><select class="inp" aria-label=${t('Bekende waarde')} value=${ref} onChange=${(e) => { setRef(e.currentTarget.value); setRunning(false); }}>
          ${signals.length === 0 && html`<option value="">${t('Geen waarden bekend')}</option>`}
          ${signals.map((x) => html`<option value=${x.key} key=${x.key}>${x.label}${x.unit ? ` (${x.unit})` : ''}</option>`)}</select><//>
      </div>
      <div class="row">${running ? html`<${Btn} icon="stop" onClick=${() => setRunning(false)}>${t('Stop')}<//>` : html`<${Btn} kind="primary" icon="search" disabled=${!ref} onClick=${start}>${t('Zoek')}<//>`}
        <span class="small muted num">${n ? t('{n} metingen', { n }) : ''}</span></div>
      ${hits && !hits.length && html`<p class="small muted" style="margin:0">${t('Nog niets dat duidelijk meeloopt')}${refOpt ? t(' met {label}', { label: refOpt.label }) : ''}. ${t('Laat de waarde meer veranderen en wacht nog even')}.</p>`}
      ${hits && hits.length > 0 && html`<div class="list">${hits.map((h) => html`<div class="li" key=${h.key} style="padding-left:0;padding-right:0">
        <span class="grow col" style="gap:1px"><span class="t small">${h.label}</span>
          <span class="s">${Math.abs(h.r) >= 0.9 ? t('Loopt bijna gelijk mee') : t('Loopt ongeveer mee')}${h.r < 0 ? t(' (omgekeerd)') : ''} · ${h.n} ${t('metingen')}</span></span>
        <span class="num nowrap">r = ${num(h.r, 2)}</span></div>`)}</div>`}
      <p class="tiny faint" style="margin:0">${t('Een hoge overeenkomst is een aanwijzing, geen bewijs. Controleer het met de grafiek bij Ontdekken.')}</p>
    </div>
  <//>`;
}

function CanRow({ item }) {
  const [open, setOpen] = useState(false);
  const r = item.row;
  return html`<div>
    <button class="can-row" aria-expanded=${open} onClick=${() => setOpen(!open)}>
      <span class="faint">${r.bus}</span>
      <span class="id col" style="gap:0"><span>${hexId(r.id, r.x)}</span><span class="msg-inline tiny faint ellipsis">${r.msg || ''}</span></span>
      <span class="num">${num(r.hz, r.hz < 10 ? 1 : 0)}</span>
      <span class="num faint cnt">${r.count > 99999 ? `${num(r.count / 1000, 0)}k` : num(r.count)}</span>
      <${Bytes} d=${r.d} chg=${item.chg} />
      <span class=${`ellipsis small msgc ${r.msg ? '' : 'faint'}`}>${r.msg || DASH}</span>
    </button>
    ${open && html`<div class="can-detail">
      <div class="col" style="gap:14px"><${BitGrid} d=${r.d} changed=${r.changed} /><${FlipHeat} r=${r} /></div>
      <div class="col" style="gap:10px">
        <div class="small muted">${t('ID 0x')}${hexId(r.id, r.x)}${r.x ? ' (29-bit)' : ' (11-bit)'} · ${r.dlc} ${t('bytes · eerst')} ${clock(r.first)} · ${t('laatst')} ${clockMs(r.last)}</div>
        ${r.signals && r.signals.length ? html`<div class="sig">${r.signals.map((sg) => html`<span key=${`n${sg.name}`} class="muted ellipsis">${sg.name}</span>
            <span key=${`v${sg.name}`} class="v">${sg.text || `${typeof sg.value === 'number' ? num(sg.value, Number.isInteger(sg.value) ? 0 : 2) : sg.value} ${sg.unit || ''}`}</span>`)}</div>`
          : html`<span class="small faint">${r.msg ? t('Geen signalen gedecodeerd.') : t('Onbekend bericht. Laad een DBC-bestand om de signalen te decoderen.')}</span>`}
      </div>
    </div>`}
  </div>`;
}

function Table({ q, sort }) {
  useStore(monitorTick);
  const term = q.trim().toLowerCase();
  let items = [...monitorRows.values()];
  if (term) items = items.filter(({ row: r }) => hexId(r.id, r.x).toLowerCase().includes(term.replace(/^0x/, '')) || (r.msg || '').toLowerCase().includes(term));
  items.sort(sort === 'hz' ? (a, b) => b.row.hz - a.row.hz : (a, b) => a.row.bus - b.row.bus || a.row.id - b.row.id);
  if (!items.length) {
    return html`<${Empty} icon="list" title=${monitorRows.size ? t('Geen berichten met deze filter') : t('Nog geen CAN-berichten')}>
      ${monitorRows.size ? t('Pas de zoekterm aan.') : t('Start de monitor. Zie je niets? Contact aan, juiste bus en bitrate (meestal 500 kbit/s).')}<//>`;
  }
  return html`<div class="can-scroll"><div class="can-table">
    <div class="can-head"><span>${t('Bus')}</span><span>ID</span><span>Hz</span><span class="cnt">${t('Aantal')}</span><span>${t('Bytes')}</span><span class="msgc">${t('Bericht')}</span></div>
    ${items.map((it) => html`<${CanRow} key=${`${it.row.bus}:${it.row.id}:${it.row.x}`} item=${it} />`)}
  </div></div>`;
}

function RawStream() {
  useStore(monitorTick);
  const box = useRef(null);
  const stick = useRef(true);
  useEffect(() => { const el = box.current; if (el && stick.current) el.scrollTop = el.scrollHeight; });
  const onScroll = (e) => { const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 30; };
  const frames = rawFrames.slice(-200);
  if (!frames.length) return html`<${Empty} icon="wave" title=${t('Geen ruwe stroom')}>${t('Start de monitor; hier verschijnen de laatste 200 berichten.')}<//>`;
  return html`<div class="raw" ref=${box} onScroll=${onScroll}>${frames.map((f, i) => html`<div key=${i} class=${f.err ? 'err' : f.tx ? 'tx' : ''}>${clockMs(f.t)}  ${f.b}  ${hexId(f.id, f.x).padStart(8, ' ')}  [${(f.d || '').length / 2}]  ${hexBytes(f.d)}${f.tx ? t('   ← verzonden') : ''}${f.err ? t('   foutframe') : ''}</div>`)}</div>`;
}

function DbcManager() {
  const [st, setSt] = useState({ data: null, error: null });
  const fileRef = useRef(null);
  const load = async () => {
    try { setSt({ data: await get('/api/dbc'), error: null }); } catch (e) { setSt({ data: null, error: errText(e) }); }
  };
  useEffect(() => { load(); }, []);
  const loadBundled = async (name) => { const r = await attempt(() => post('/api/dbc/load', { name }), t('{name} geladen.', { name })); if (r) load(); };
  const remove = async (name) => { const r = await attempt(() => del(`/api/dbc/${encodeURIComponent(name)}`), t('{name} verwijderd.', { name })); if (r) load(); };
  const upload = async (e) => {
    const f = e.currentTarget.files && e.currentTarget.files[0];
    e.currentTarget.value = '';
    if (!f) return;
    if (!/\.dbc$/i.test(f.name)) { toast('error', t('Kies een .dbc-bestand.')); return; }
    if (f.size > 20 * 1024 * 1024) { toast('error', t('Dit bestand is groter dan 20 MB.')); return; }
    const fd = new FormData();
    fd.append('file', f, f.name);
    const r = await attempt(() => api('/api/dbc/load', { method: 'POST', form: fd, timeout: 60000 }), t('{name} geladen.', { name: f.name }));
    if (r) load();
  };
  const d = st.data;
  const loadedNames = new Set(((d && d.loaded) || []).map((x) => x.name));
  return html`<div class="stack">
    <p class="small muted" style="margin:0">${t('Een DBC-bestand beschrijft welke signalen (snelheid, stuurhoek, deuren…) in welke CAN-berichten zitten. Daarmee worden ruwe bytes leesbare waarden.')}</p>
    ${st.error && html`<${ErrorNote} error=${st.error} onRetry=${load} />`}
    ${!d && !st.error && html`<div class="prog ind"><i></i></div>`}
    ${d && html`<${Card} title=${t('Geladen')} icon="checkCircle" flush>
      ${d.loaded && d.loaded.length ? html`<div class="list" style="margin-top:6px">${d.loaded.map((x) => html`<div class="li" key=${x.name}>
          <div class="grow col" style="gap:0"><span class="t ellipsis">${x.name}</span><span class="s">${num(x.messages)} ${t('berichten')} · ${x.source === 'upload' ? t('zelf geladen') : x.source || 'meegeleverd'}</span></div>
          <${Btn} sm kind="ghost" icon="trash" label=${t('{name} verwijderen', { name: x.name })} title=${t('Verwijderen')} onClick=${() => remove(x.name)} /></div>`)}</div>`
        : html`<div class="small muted" style="padding:0 16px 16px">${t('Nog geen DBC geladen.')}</div>`}
    <//>
    <${Card} title=${t('Meegeleverd')} icon="doc" flush>
      ${d.available && d.available.length ? html`<div class="list" style="margin-top:6px">${d.available.map((x) => html`<div class="li" key=${x.name}>
          <div class="grow col" style="gap:0"><span class="t ellipsis">${x.name}</span><span class="s">${x.description || ''}</span></div>
          ${loadedNames.has(x.name) ? html`<span class="st ok small"><${Icon} name="check" size=${15} />${t('Geladen')}</span>` : html`<${AsyncBtn} sm onClick=${() => loadBundled(x.name)}>${t('Laad')}<//>`}</div>`)}</div>`
        : html`<div class="small muted" style="padding:0 16px 16px">${t('Geen meegeleverde DBC-bestanden.')}</div>`}
    <//>`}
    <div class="row"><input type="file" accept=".dbc" class="sr" ref=${fileRef} onChange=${upload} aria-label=${t('DBC-bestand kiezen')} />
      <${Btn} icon="upload" onClick=${() => fileRef.current && fileRef.current.click()}>${t('Eigen .dbc laden')}<//></div>
  </div>`;
}

function SendPanel({ s }) {
  const allow = !!(s && s.settings && s.settings.allow_send);
  const ad = s && s.conn && s.conn.adapter;
  const canSend = !!(ad && (ad.capabilities || []).includes('send'));
  const buses = (ad && ad.buses) || [];
  const [f, setF] = useState({ bus: 0, id: '', x: false, data: '' });
  const [err, setErr] = useState(null);
  const [ask, dlg] = useConfirm();
  const confirmed = useRef(false);
  const send = async () => {
    setErr(null);
    const id = parseIdHex(f.id);
    const data = cleanHex(f.data);
    if (id == null || id > (f.x ? 0x1fffffff : 0x7ff)) { setErr(f.x ? t('ID moet tussen 0 en 1FFFFFFF liggen (hex).') : t('ID moet tussen 0 en 7FF liggen (hex). Vink 29-bit aan voor langere ID’s.')); return; }
    if (data && !isHex(data)) { setErr(t('Data moet hex zijn, bv. 02 10 03 of 021003.')); return; }
    if (data.length / 2 > 64 || (data.length / 2 > 8 && !(ad.capabilities || []).includes('fd'))) { setErr(t('Maximaal 8 bytes (64 bij CAN FD).')); return; }
    if (!confirmed.current) {
      const ok = await ask({ title: t('Bericht zenden?'), danger: true, confirmText: t('Zend'), body: html`<p>${t('Je zendt een echt bericht op de CAN-bus van de auto. Dat kan functies aansturen of modules verstoren. Nooit tijdens het rijden.')}</p><p class="small">${t('Deze vraag komt één keer per bezoek aan dit scherm.')}</p>` });
      if (!ok) return;
      confirmed.current = true;
    }
    await attempt(() => post('/api/send', { bus: Number(f.bus), id, extended: f.x, data }), t('Verzonden.'));
  };
  return html`<div class="stack">
    ${!allow && html`<${Note} level="info" icon="lock" title=${t('Zenden staat uit')}>${t('AutoCAN leest standaard alleen. Zelf berichten zenden kan echte functies in de auto aansturen (verlichting, sloten, dashboard) en andere modules storen. Zet')} <b>${t('CAN-berichten zenden')}</b> ${t('aan bij')} <a href="#settings">${t('Instellingen')}</a> ${t('als je weet wat je doet.')}<//>`}
    ${allow && !canSend && html`<${Note} level="warn" title=${t('Deze adapter kan niet zenden')}>${ad ? t('ELM327-adapters en luister-only adapters kunnen geen vrije CAN-berichten zenden.') : t('Verbind eerst een adapter.')}<//>`}
    <fieldset disabled=${!allow || !canSend} style="border:0;padding:0;margin:0;min-width:0">
      <div class="form-grid" style=${!allow || !canSend ? 'opacity:.5' : ''}>
        <${Field} label=${t('Bus')}><select class="inp" value=${f.bus} onChange=${(e) => setF({ ...f, bus: e.currentTarget.value })}>
          ${(buses.length ? buses : [{ index: 0, name: 'Bus 0' }]).map((b) => html`<option value=${b.index}>${b.index} — ${b.name}</option>`)}</select><//>
        <${Field} label=${t('ID (hex)')}><input class="inp mono" value=${f.id} placeholder="7E0" onInput=${(e) => setF({ ...f, id: e.currentTarget.value })} spellcheck="false" /><//>
        <${Field} label=${t('Data (hex)')} cls="span2"><input class="inp mono" value=${f.data} placeholder="02 10 03 00 00 00 00 00" onInput=${(e) => setF({ ...f, data: e.currentTarget.value })} spellcheck="false" /><//>
        <label class="check"><input type="checkbox" checked=${f.x} onChange=${(e) => setF({ ...f, x: e.currentTarget.checked })} />${t('29-bit ID')}</label>
      </div>
      ${err && html`<div style="margin-top:10px"><${Note} level="crit">${err}<//></div>`}
      <div class="row" style="margin-top:12px"><${AsyncBtn} kind="danger" icon="send" onClick=${send}>${t('Zend')}<//></div>
    </fieldset>
    ${dlg}
  </div>`;
}

export function MonitorScreen() {
  const s = useStore(appState);
  useStore(monitorTick);
  const [tab, setTab] = useState(() => loadPref('canTab', 'table'));
  const [q, setQ] = useState('');
  const [sort, setSort] = useState('id');
  const [paused, setPaused] = useState(monitorView.paused);
  const [flt, setFlt] = useState(() => loadPref('canFilter', { bus: '', id: '', mask: '' }));
  const [fltErr, setFltErr] = useState(null);
  const mon = (s && s.monitor) || { running: false };
  const ad = s && s.conn && s.conn.adapter;
  const connected = s && s.conn && s.conn.state === 'connected';
  const canSniff = !!(ad && (ad.capabilities || []).includes('sniff'));
  const buses = (ad && ad.buses) || [];

  useEffect(() => {
    get('/api/monitor/table').then((r) => { mergeRows(r.rows); monitorTick.set((n) => n + 1); }, (e) => console.warn('monitortabel niet geladen:', e.message));
  }, []);
  const chooseTab = (t) => { setTab(t); savePref('canTab', t); };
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
        ${mon.running && html`<${Btn} icon=${paused ? 'play' : 'pause'} onClick=${togglePause}>${paused ? t('Verder') : t('Pauze')}<//>`}
        ${mon.running ? html`<${AsyncBtn} icon="stop" onClick=${stop}>${t('Stop')}<//>` : html`<${AsyncBtn} kind="primary" icon="play" onClick=${start} disabled=${!connected || !canSniff}>${t('Start')}<//>`}
      </div></div>
    ${!connected && html`<${Note} level="info" title=${t('Geen adapter verbonden')}>${t('De monitor leest ruwe CAN-berichten.')} <a href="#connect">${t('Naar Verbinden ›')}</a><//>`}
    ${connected && !canSniff && html`<${Note} level="warn" title=${t('Deze adapter kan niet meelezen')}>${t('Kies een adapter die ruwe CAN ondersteunt (STN/vLinker, GVRET-adapter of een CAN-adapter).')}<//>`}
    ${connected && canSniff && (ad.capabilities || []).includes('exclusive_monitor') && html`<${Note} level="info">${t('Bij deze adapter pauzeert het meelezen kort wanneer AutoCAN diagnose doet (scan, waarden meten).')}<//>`}
    ${paused && html`<${Note} level="warn" icon="pause" title=${t('Gepauzeerd')}>${t('De tabel staat stil; de monitor loopt verder op de achtergrond.')}<//>`}

    <div class="tiles">
      <div class="tile" style="height:96px"><span class="lbl"><${Icon} name="wave" size=${16} />${t('Berichten/s')}</span><span class="big num">${mon.running ? num(monitorStats.fps || mon.fps, 0) : DASH}</span></div>
      <div class="tile" style="height:96px"><span class="lbl"><${Icon} name="list" size=${16} />${t('Soorten berichten')}</span><span class="big num">${num(messageKinds(null) ?? 0)}</span></div>
      <div class="tile" style="height:96px"><span class="lbl"><${Icon} name="can" size=${16} />${t('Bus')}</span><span class="big" style="font-size:20px">${mon.running ? (mon.bus == null ? t('Alle') : (buses.find((b) => b.index === mon.bus) || {}).name || mon.bus) : DASH}</span></div>
      <div class="tile" style="height:96px"><span class="lbl"><${Icon} name="alert" size=${16} />${t('Gemist')}</span><span class=${`big num ${(monitorStats.dropped || mon.dropped) ? 'c-warn' : ''}`}>${mon.running ? num(monitorStats.dropped || mon.dropped || 0) : DASH}</span></div>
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
      { value: 'table', label: t('Tabel'), icon: 'list' }, { value: 'raw', label: tc('monitor', 'Stroom'), icon: 'wave' },
      { value: 'dbc', label: 'DBC', icon: 'doc' }, { value: 'find', label: t('Zoek signaal'), icon: 'search' }, { value: 'send', label: t('Zenden'), icon: s && s.settings && s.settings.allow_send ? 'send' : 'lock' }]} />
      <span class="spacer"></span>
      ${(tab === 'table' || tab === 'raw') && html`<${Btn} sm kind="ghost" icon="trash" onClick=${clear}>${t('Wis tabel')}<//>`}</div>

    ${tab === 'table' && html`<section class="card flush">
      <div class="row" style="padding:12px 14px">
        <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek ID (7E8) of berichtnaam')} />
        <select class="inp" style="width:auto" value=${sort} aria-label=${t('Sorteer')} onChange=${(e) => setSort(e.currentTarget.value)}>
          <option value="id">${t('Op ID')}</option><option value="hz">${t('Op frequentie')}</option></select>
      </div>
      <${Table} q=${q} sort=${sort} />
    </section>`}
    ${tab === 'raw' && html`<section class="card flush"><${RawStream} /></section>`}
    ${tab === 'dbc' && html`<${DbcManager} />`}
    ${tab === 'find' && html`<${FindSignal} />`}
    ${tab === 'send' && html`<${Card} title=${t('Bericht zenden')} icon="send"><${SendPanel} s=${s} /><//>`}
  </div>`;
}
