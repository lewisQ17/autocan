// CAN screen, tab Stroom: every message in order out of the long buffer on the server. Live it follows the newest; scrolling back or
// "Bevries" keeps a still copy to read, search and save as a recording.
import { html, useState, useEffect, useRef } from '../../lib.js';
import { get, post, attempt, errText, toast } from '../../api.js';
import { Btn, AsyncBtn, Empty, Note } from '../../ui.js';
import { hexId, hexBytes, clockMs, num } from '../../format.js';
import { t, tn } from '../../i18n.js';
import { CAN } from './state.js';
import { parseIds } from './filter.js';
import { FilterBar } from './filterbar.js';

const LIVE_ROWS = 300;
const PAGE = 300;
const MAX_ROWS = 1500;                 // rows on the page; older ones are fetched again when needed
export const BYTES_OK = /^(\s*(\?\?|\.\.|[0-9a-f]{2}))*\s*$/i;

/** Rows to keep after adding a page at one end: never more than MAX_ROWS, dropped at the other end. */
export function joinRows(rows, more, atStart, max = MAX_ROWS) {
  const all = atStart ? [...more, ...rows] : [...rows, ...more];
  return all.length <= max ? all : atStart ? all.slice(0, max) : all.slice(all.length - max);
}
const span = (a, b) => (a == null ? null : [Math.min(a, b ?? a), Math.max(a, b ?? a)]);

export function Stream({ buses, running }) {
  const [ids, setIds] = useState('');
  const [bytes, setBytes] = useState('');
  const [bus, setBus] = useState('');
  const [ice, setIce] = useState(null);             // null = live, else {first, head, count}
  const [rows, setRows] = useState([]);
  const [info, setInfo] = useState(null);
  const [err, setErr] = useState(null);
  const [sel, setSel] = useState([null, null]);     // [first, last] marked message number
  const [cur, setCur] = useState(null);
  const box = useRef(null);
  const busy = useRef(false);
  const keep = useRef(null);                        // scroll position to restore after rows were added at the top
  const f = parseIds(ids);
  const okBytes = BYTES_OK.test(bytes);
  const query = `ids=${encodeURIComponent(f.bad ? '' : ids)}&bus=${bus}&bytes=${okBytes ? encodeURIComponent(bytes.replace(/\s+/g, '')) : ''}${ice ? '&frozen=1' : ''}`;
  const load = async (extra, put) => {
    if (busy.current) return;
    busy.current = true;
    try {
      const r = await get(`${CAN}/stream?${query}&${extra}`, { timeout: 10000 });
      setInfo(r); setErr(null); put(r.frames);
    } catch (e) {
      if (ice && e.status === 404) { setIce(null); return; }        // the still copy is gone (AutoCAN restarted)
      setErr(errText(e));
    } finally { busy.current = false; }
  };
  // live: the newest rows, a few times a second
  useEffect(() => {
    let stop = false, timer = null;
    const newest = () => load(`limit=${ice ? PAGE : LIVE_ROWS}`, (fr) => { if (!stop) setRows(fr); });
    if (ice) { newest(); return () => { stop = true; }; }
    const loop = async () => { if (document.visibilityState !== 'hidden') await newest(); if (!stop) timer = setTimeout(loop, 400); };
    loop();
    return () => { stop = true; clearTimeout(timer); };
  }, [query]);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    if (keep.current != null) { el.scrollTop = el.scrollHeight - keep.current; keep.current = null; } else if (!ice) el.scrollTop = el.scrollHeight;
  }, [rows]);
  const freeze = async (on) => {
    const r = await attempt(() => post(`${CAN}/stream/freeze`, { on }));
    if (r) { setSel([null, null]); setCur(null); setIce(on ? r : null); }
  };
  const older = () => { if (rows.length) { keep.current = box.current ? box.current.scrollHeight - box.current.scrollTop : null; load(`before=${rows[0].n}&limit=${PAGE}`, (fr) => { if (fr.length) setRows((x) => joinRows(x, fr, true)); else keep.current = null; }); } };
  const newer = () => { if (rows.length) load(`after=${rows[rows.length - 1].n}&limit=${PAGE}`, (fr) => { if (fr.length) { const el = box.current, top = el ? el.scrollTop : 0, h = 19.2; const drop = Math.max(0, rows.length + fr.length - MAX_ROWS); setRows((x) => joinRows(x, fr, false)); if (el && drop) requestAnimationFrame(() => { el.scrollTop = Math.max(0, top - drop * h); }); } }); };
  const onScroll = (e) => {
    const el = e.currentTarget;
    const fromEnd = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (!ice) { if (fromEnd > 160 && !busy.current && rows.length > 30) freeze(true); return; }
    if (el.scrollTop < 60) older(); else if (fromEnd < 40) newer();
  };
  const mark = (n) => { setCur(n); setSel(([a, b]) => (a == null || b != null ? [n, null] : [a, n])); };
  const onKey = (e) => {
    if (!ice || !rows.length) return;
    const at = Math.max(0, rows.findIndex((x) => x.n === cur));
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, PageDown: at + 20, PageUp: at - 20 }[e.key];
    if (to != null) {
      e.preventDefault();
      const row = rows[Math.max(0, Math.min(rows.length - 1, to))];
      setCur(row.n);
      const node = box.current && box.current.querySelector(`[data-n="${row.n}"]`);
      if (node) node.scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Enter' && cur != null) { e.preventDefault(); mark(cur); } else if (e.key === 'Escape') setSel([null, null]);
  };
  const range = span(sel[0], sel[1]);
  const save = async () => {
    const body = { frozen: !!ice, ids: f.bad ? '' : ids, bus: bus === '' ? null : Number(bus), bytes: okBytes && bytes.trim() ? bytes : null };
    if (range && sel[1] != null) { body.from = range[0]; body.to = range[1]; }
    const r = await attempt(() => post(`${CAN}/stream/save`, body, { timeout: 60000 }));
    if (r) toast('ok', t('{n} berichten bewaard als {name}. Je vindt ze bij Opnames.', { n: num(r.frames), name: r.name }));
  };
  const cls = (x) => `${x.err ? 'err' : x.tx ? 'tx' : ''}`;
  const line = (x) => html`<div key=${x.n} data-n=${x.n} class=${cls(x)} role="option" aria-selected=${range && x.n >= range[0] && x.n <= range[1] ? 'true' : 'false'}
    style=${range && x.n >= range[0] && x.n <= range[1] ? 'background:var(--accent-soft)' : ice && x.n === cur ? 'background:var(--sel)' : ''}
    >${clockMs(x.t)}  ${(x.dt == null ? '' : num(x.dt, x.dt < 100 ? 1 : 0)).padStart(7)}  ${x.b}  ${hexId(x.id, x.x).padStart(8, ' ')}  [${(x.d || '').length / 2}]  ${hexBytes(x.d)}${x.tx ? t('   ← verzonden') : ''}${x.err ? t('   foutframe') : ''}</div>`;
  return html`<section class="card flush">
    <div class="col" style="padding:12px 14px;gap:10px">
      <${FilterBar} value=${ids} onChange=${setIds} bad=${f.bad} />
      <div class="row wrap" style="gap:8px">
        <input class="inp mono" style="flex:1 1 170px;min-width:150px" value=${bytes} placeholder=${t('Bytes: 02 ?? 0D')} aria-label=${t('Filter op bytes, ?? is om het even')} aria-invalid=${okBytes ? undefined : 'true'}
          spellcheck="false" onInput=${(e) => setBytes(e.currentTarget.value)} />
        ${buses.length > 1 && html`<select class="inp" style="width:auto" value=${bus} aria-label=${t('Bus')} onChange=${(e) => setBus(e.currentTarget.value)}>
          <option value="">${t('Alle bussen')}</option>${buses.map((b) => html`<option value=${b.index} key=${b.index}>${b.index} — ${b.name}</option>`)}</select>`}
        <${AsyncBtn} sm icon=${ice ? 'play' : 'pause'} pressed=${!!ice} disabled=${!rows.length && !ice} onClick=${() => freeze(!ice)}>${ice ? t('Weer live') : t('Bevries')}<//>
        <${AsyncBtn} sm icon="download" disabled=${!rows.length} onClick=${save}>${range && sel[1] != null ? t('Bewaar selectie als opname') : t('Bewaar als opname')}<//>
      </div>
      ${!okBytes && html`<span class="small c-crit" role="alert">${t('Schrijf de bytes als hex, met ?? voor een byte die er niet toe doet, bv. 02 ?? 0D.')}</span>`}
      <div class="small muted" role=${ice ? 'status' : undefined}>${ice ? (sel[0] == null ? t('Bevroren. Scrol terug voor oudere berichten; tik een begin en een einde aan om alleen dat stuk te bewaren.')
        : sel[1] == null ? t('Begin gekozen. Tik nu het laatste bericht aan.') : t('Selectie van bericht {a} tot {b}.', { a: num(range[0]), b: num(range[1]) }))
        : info ? tn('{n} bericht in het geheugen. Scrol terug om te bevriezen.', '{n} berichten in het geheugen. Scrol terug om te bevriezen.', info.count) : ''}</div>
    </div>
    ${err && !rows.length && html`<div style="padding:0 14px 14px"><${Note} level="warn">${err}<//></div>`}
    ${rows.length ? html`<div style="overflow-x:auto">
      <div class="raw" ref=${box} onScroll=${onScroll} tabindex="0" role="listbox" aria-multiselectable="true" aria-label=${t('Berichten: tijd, ms sinds het vorige met dit ID, bus, ID, lengte, bytes')} onKeyDown=${onKey}
        onClick=${(e) => { const d = ice && e.target.closest('[data-n]'); if (d) mark(Number(d.dataset.n)); }}>${rows.map(line)}</div></div>`
      : !err && html`<${Empty} icon="wave" title=${info && info.count ? t('Geen berichten met deze filter') : t('Geen ruwe stroom')}>${info && info.count ? t('Pas het filter aan.') : running ? t('Wachten op het eerste bericht.') : t('Start de monitor; hier verschijnt elk bericht in volgorde.')}<//>`}
  </section>`;
}
