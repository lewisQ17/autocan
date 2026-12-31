// CAN screen, tab Tabel: one row per id with live bytes, filters, the "ignore what moves now" notch and the detail of a row.
import { html, useState, useEffect } from '../../lib.js';
import { useStore, loadPref, savePref } from '../../store.js';
import { monitorTick, monitorRows, monitorStats, get } from '../../api.js';
import { Btn, Empty, SearchInput } from '../../ui.js';
import { hexId, num, clockMs, clock, DASH } from '../../format.js';
import { usePoll } from '../export.js';
import { t, tn } from '../../i18n.js';
import { CAN } from './state.js';
import { parseIds, idPasses, idTerm, withHidden } from './filter.js';
import { FilterBar } from './filterbar.js';
import { Tracker, isSilent, keyOf } from './tablelogic.js';

const tracker = new Tracker();        // lives as long as the page: another tab and back keeps the notch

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

// Time between two messages of this id since the monitor started; our own sent messages do not count.
function Interval({ r }) {
  const [iv, setIv] = useState(null);
  usePoll(async () => {
    try { setIv((await get(`${CAN}/row?bus=${r.bus}&id=${r.id}&x=${r.x ? 1 : 0}`, { timeout: 4000 })).interval); } catch (e) { console.debug('interval', e.message); }
  }, 1000, [r.bus, r.id, r.x]);
  if (!iv) return null;
  const ms = (v) => num(v, v < 10 ? 2 : v < 100 ? 1 : 0);
  return html`<div class="small muted num" id="can-interval">${t('Tijd tussen twee berichten: {avg} ms gemiddeld, {min} tot {max} ms', { avg: ms(iv.avg_ms), min: ms(iv.min_ms), max: ms(iv.max_ms) })}</div>`;
}

function CanRow({ item, onHide, onOnly }) {
  const [open, setOpen] = useState(false);
  const r = item.row;
  return html`<div>
    <button class="can-row" aria-expanded=${open} onClick=${() => setOpen(!open)}>
      <span class="faint">${r.bus}</span>
      <span class="id col" style="gap:0"><span>${hexId(r.id, r.x)}</span><span class="msg-inline tiny faint ellipsis">${r.msg || ''}</span></span>
      <span class="num">${num(r.hz, r.hz < 10 ? 1 : 0)}</span>
      <span class="num faint cnt">${r.count > 99999 ? `${num(r.count / 1000, 0)}k` : num(r.count)}</span>
      <${Bytes} d=${r.d} chg=${tracker.changes(r)} />
      <span class=${`ellipsis small msgc ${r.msg ? '' : 'faint'}`}>${r.msg || DASH}</span>
    </button>
    ${open && html`<div class="can-detail">
      <div class="col" style="gap:14px"><${BitGrid} d=${r.d} changed=${tracker.changed(r)} /><${FlipHeat} r=${r} /></div>
      <div class="col" style="gap:10px">
        <div class="small muted">${t('ID 0x')}${hexId(r.id, r.x)}${r.x ? ' (29-bit)' : ' (11-bit)'} · ${r.dlc} ${t('bytes · eerst')} ${clock(r.first)} · ${t('laatst')} ${clockMs(r.last)}</div>
        <${Interval} r=${r} />
        <div class="row wrap" style="gap:8px"><${Btn} sm onClick=${() => onOnly(r)}>${t('Toon alleen dit ID')}<//><${Btn} sm onClick=${() => onHide(r)}>${t('Verberg dit ID')}<//></div>
        ${r.signals && r.signals.length ? html`<div class="sig">${r.signals.map((sg) => html`<span key=${`n${sg.name}`} class="muted ellipsis">${sg.name}</span>
            <span key=${`v${sg.name}`} class="v">${sg.text || `${typeof sg.value === 'number' ? num(sg.value, Number.isInteger(sg.value) ? 0 : 2) : sg.value} ${sg.unit || ''}`}</span>`)}</div>`
          : html`<span class="small faint">${r.msg ? t('Geen signalen gedecodeerd.') : t('Onbekend bericht. Laad een DBC-bestand om de signalen te decoderen.')}</span>`}
      </div>
    </div>`}
  </div>`;
}

export function CanTable({ running }) {
  useStore(monitorTick);
  const [q, setQ] = useState('');
  const [sort, setSort] = useState('id');
  const [ids, setIds] = useState(() => loadPref('canIds', ''));
  const [hide, setHide] = useState(() => loadPref('canHide', { same: false, silent: false }));
  useEffect(() => { savePref('canIds', ids); }, [ids]);
  const flip = (k) => (e) => { const v = { ...hide, [k]: e.currentTarget.checked }; setHide(v); savePref('canHide', v); };
  const all = [...monitorRows.values()].map((it) => it.row);
  const now = monitorStats.t || Date.now() / 1000;
  if (!all.length && tracker.seen.size) tracker.clear();
  tracker.update(all, now);
  const f = parseIds(ids);
  const term = q.trim().toLowerCase();
  const rows = all.filter((r) => (!term || hexId(r.id, r.x).toLowerCase().includes(term.replace(/^0x/, '')) || (r.msg || '').toLowerCase().includes(term))
    && idPasses(f, r.bus, r.id, r.x) && !(hide.silent && isSilent(r, now)) && !(hide.same && tracker.isQuiet(r, now)));
  rows.sort(sort === 'hz' ? (a, b) => b.hz - a.hz : (a, b) => a.bus - b.bus || a.id - b.id);
  const hidden = all.length - rows.length;
  const learning = tracker.learning;
  const bits = tracker.ignored;
  return html`<section class="card flush">
    <div class="col" style="padding:12px 14px;gap:10px">
      <div class="row">
        <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek ID (7E8) of berichtnaam')} />
        <select class="inp" style="width:auto" value=${sort} aria-label=${t('Sorteer')} onChange=${(e) => setSort(e.currentTarget.value)}>
          <option value="id">${t('Op ID')}</option><option value="hz">${t('Op frequentie')}</option></select>
      </div>
      <${FilterBar} value=${ids} onChange=${setIds} bad=${f.bad} />
      <div class="row wrap" style="gap:8px 16px">
        <label class="check" title=${t('Alleen ID’s waarvan in de laatste 10 seconden iets veranderde')}><input type="checkbox" checked=${hide.same} onChange=${flip('same')} />${t('Verberg wat niet verandert')}</label>
        <label class="check" title=${t('ID’s die al enkele seconden niet meer gezonden worden')}><input type="checkbox" checked=${hide.silent} onChange=${flip('silent')} />${t('Verberg wat stil viel')}</label>
        <span class="spacer"></span>
        ${learning ? html`<span class="small muted" role="status">${t('Even luisteren: nog {n} s', { n: Math.max(1, Math.ceil(learning.until - now)) })}</span>`
          : html`<${Btn} sm icon="filter" disabled=${!running || !all.length} onClick=${() => { tracker.startNotch(now); monitorTick.set((n) => n + 1); }}
            title=${t('Luistert 5 seconden. Bits die vanzelf bewegen, lichten daarna niet meer op, zodat je ziet wat jij doet.')}>${t('Negeer wat nu beweegt')}<//>`}
        ${(learning || tracker.history.length > 0) && html`<${Btn} sm kind="ghost" onClick=${() => { tracker.undoNotch(); monitorTick.set((n) => n + 1); }}>${t('Maak ongedaan')}<//>`}
      </div>
      ${(hidden > 0 || bits > 0) && html`<div class="row wrap small muted" style="gap:4px 12px">
        ${bits > 0 && html`<span>${tn('{n} bit telt niet meer mee', '{n} bits tellen niet meer mee', bits)}</span>`}
        ${hidden > 0 && html`<span>${tn('{n} ID verborgen', '{n} ID’s verborgen', hidden)}</span>
          <${Btn} sm kind="ghost" onClick=${() => { setQ(''); setIds(''); setHide({ same: false, silent: false }); savePref('canHide', { same: false, silent: false }); }}>${t('Toon alles')}<//>`}
      </div>`}
    </div>
    ${rows.length ? html`<div class="can-scroll"><div class="can-table">
      <div class="can-head"><span>${t('Bus')}</span><span>ID</span><span>Hz</span><span class="cnt">${t('Aantal')}</span><span>${t('Bytes')}</span><span class="msgc">${t('Bericht')}</span></div>
      ${rows.map((r) => html`<${CanRow} key=${keyOf(r)} item=${{ row: r }} onHide=${(x) => setIds(withHidden(ids, idTerm(x, all)))} onOnly=${(x) => setIds(idTerm(x, all))} />`)}
    </div></div>` : html`<${Empty} icon="list" title=${all.length ? t('Geen berichten met deze filter') : t('Nog geen CAN-berichten')}>
      ${all.length ? (hide.same ? t('Er verandert nu niets. Bedien iets in de auto en kijk wat verschijnt.') : t('Pas de zoekterm of het filter aan.')) : t('Start de monitor. Zie je niets? Contact aan, juiste bus en bitrate (meestal 500 kbit/s).')}<//>`}
  </section>`;
}
