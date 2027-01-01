// A recording opened without a car: messages with a time slider, graphs, a search over all bits and the conversations.
import { html, useState, useEffect } from '../../lib.js';
import { post, errText } from '../../api.js';
import { Card, Btn, AsyncBtn, Seg, Note, ErrorNote, Field, SearchInput, Empty } from '../../ui.js';
import { num, autoNum, hexBytes, dateTime, durText } from '../../format.js';
import { t } from '../../i18n.js';
import { Talks } from '../can/talks.js';
import { Charts } from './chart.js';
import { useOpen, useView, rec } from './open.js';
import { idText, sparkPath, addSpec, dropSpec } from './pure.js';
import { Formula, Against, SaveSignals, CrcFind } from '../v9/files-analyse.js';
import { NormalCheck } from '../v9/buses.js';

const secs = (v) => `${num(v, 2)} s`;
const same = (a, b) => a.id === b.id && a.x === b.x && a.bus === b.bus;

export function Bytes({ hex, mark }) {
  const bytes = hex ? hex.match(/../g) : [];
  return html`<span class="mono" style="overflow-wrap:anywhere">${bytes.map((b, i) => {
    const hot = mark && parseInt(mark.slice(i * 2, i * 2 + 2) || '0', 16);
    return html`<span key=${i} class=${hot ? 'c-warn' : ''} style=${hot ? 'font-weight:700;text-decoration:underline' : ''}>${b.toUpperCase()}</span> `;
  })}</span>`;
}

function Detail({ name, row, stats, onGraph }) {
  const sig = useView(rec(name, `signals?id=${row.id}&x=${row.x ? 1 : 0}`));
  const [raw, setRaw] = useState({ start: '7', length: '8', order: 'big', signed: false });
  const signals = (sig.data && sig.data.signals) || [];
  const shown = new Map((row.signals || []).map((s) => [s.name, s.text]));
  const bits = (stats.changed || '').match(/../g) || [];
  return html`<div class="col" style="gap:10px">
    <div class="small muted">${t('Eerst op {a}, laatst op {b}.', { a: secs(stats.first), b: secs(stats.last) })}</div>
    <div class="small">${t('Bits die ergens veranderden (bit 7 tot 0 per byte):')}
      <span class="mono"> ${bits.map((b) => parseInt(b, 16).toString(2).padStart(8, '0')).join(' ')}</span></div>
    ${signals.length > 0 && html`<div class="chips">${signals.map((s) => html`<button type="button" class="chip" key=${s.name}
        onClick=${() => onGraph({ id: row.id, x: row.x, bus: row.bus, signal: s.name })}>${s.name}<code>${shown.get(s.name) || ''}</code></button>`)}</div>`}
    <form class="row wrap" style="gap:8px;align-items:flex-end" onSubmit=${(e) => { e.preventDefault(); onGraph({ id: row.id, x: row.x, bus: row.bus, start: Number(raw.start), length: Number(raw.length), order: raw.order, signed: raw.signed }); }}>
      <${Field} label=${t('Startbit')}><input class="inp mono" style="width:80px" inputmode="numeric" value=${raw.start} onInput=${(e) => setRaw({ ...raw, start: e.currentTarget.value })} /><//>
      <${Field} label=${t('Lengte (bits)')}><input class="inp mono" style="width:80px" inputmode="numeric" value=${raw.length} onInput=${(e) => setRaw({ ...raw, length: e.currentTarget.value })} /><//>
      <${Field} label=${t('Byte-volgorde')}><select class="inp" value=${raw.order} onChange=${(e) => setRaw({ ...raw, order: e.currentTarget.value })}>
        <option value="big">${t('Motorola (hoge byte eerst)')}</option><option value="little">${t('Intel (lage byte eerst)')}</option></select><//>
      <label class="check"><input type="checkbox" checked=${raw.signed} onChange=${(e) => setRaw({ ...raw, signed: e.currentTarget.checked })} />${t('met teken')}</label>
      <${Btn} type="submit" sm icon="wave">${t('Grafiek van deze bits')}<//>
    </form>
    <${CrcFind} name=${name} row=${row} />
  </div>`;
}

function Messages({ name, info, moment, setMoment, onGraph }) {
  const [q, setQ] = useState('');
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState(null);
  const table = useView(rec(name, `table?offset=${offset}&q=${encodeURIComponent(q)}`));
  const at = useView(rec(name, `at?t=${moment}&offset=${offset}&q=${encodeURIComponent(q)}`));
  if (table.error) return html`<${ErrorNote} error=${table.error} />`;
  if (!table.data) return html`<div class="prog ind"><i></i></div>`;
  const now = (at.data && at.data.rows) || [];
  return html`<div class="col" style="gap:12px">
    <div class="row wrap" style="gap:10px;align-items:center">
      <label class="grow col" style="gap:2px;min-width:200px"><span class="small muted">${t('Moment: {s} s', { s: num(moment, 2) })}</span>
        <input type="range" min="0" max=${info.duration} step="0.01" value=${moment} onInput=${(e) => setMoment(Number(e.currentTarget.value))} /></label>
      ${info.marks.length > 0 && html`<select class="inp" style="width:auto" aria-label=${t('Ga naar markering')} value="" onChange=${(e) => e.currentTarget.value !== '' && setMoment(Number(e.currentTarget.value))}>
        <option value="">${t('Ga naar markering')}</option>${info.marks.map(([s, note]) => html`<option value=${s}>${secs(s)} ${note}</option>`)}</select>`}
    </div>
    <${SearchInput} value=${q} onInput=${(v) => { setQ(v); setOffset(0); }} placeholder=${t('Zoek ID (7E8) of berichtnaam')} />
    <div style="overflow-x:auto"><table class="tbl">
      <thead><tr><th>ID</th><th>${t('Waarde op dit moment')}</th><th>${t('Aantal')}</th><th>${t('Per seconde')}</th></tr></thead>
      <tbody>${table.data.rows.map((e) => {
        const row = now.find((r) => same(r, e));
        const key = `${e.bus}:${e.id}:${e.x}`;
        return html`<tr key=${key}>
          <td><button type="button" class="btn sm ghost mono" aria-expanded=${open === key} onClick=${() => setOpen(open === key ? null : key)}>${idText(e.id, e.x)}</button>
            <div class="tiny faint">${e.msg || ''} ${e.bus ? t('bus {n}', { n: e.bus }) : ''} ${e.fd ? 'FD' : ''}</div></td>
          <td>${row ? html`<${Bytes} hex=${row.d} mark=${row.changed} />
              ${row.signals && row.signals.length > 0 && html`<div class="tiny muted">${row.signals.slice(0, 4).map((s) => `${s.name}: ${s.text}`).join(' · ')}</div>`}`
            : html`<span class="faint">${t('nog niet gezien')}</span>`}
            ${open === key && row && html`<div style="margin-top:10px"><${Detail} name=${name} row=${row} stats=${e} onGraph=${onGraph} /></div>`}</td>
          <td class="num">${num(e.count)}</td><td class="num">${e.hz == null ? t('onbekend') : autoNum(e.hz)}</td>
        </tr>`;
      })}</tbody></table></div>
    ${table.data.total > 100 && html`<div class="row" style="gap:8px">
      <${Btn} sm disabled=${!offset} onClick=${() => setOffset(Math.max(0, offset - 100))}>${t('Vorige')}<//>
      <span class="small muted">${t('{a} tot {b} van {n}', { a: offset + 1, b: Math.min(offset + 100, table.data.total), n: table.data.total })}</span>
      <${Btn} sm disabled=${offset + 100 >= table.data.total} onClick=${() => setOffset(offset + 100)}>${t('Volgende')}<//></div>`}
  </div>`;
}

function Graphs({ name, info, specs, setSpecs }) {
  const [zoom, setZoom] = useState(null);
  const [st, setSt] = useState({ data: null, error: null });
  useEffect(() => {
    if (!specs.length) { setSt({ data: null, error: null }); return undefined; }
    let alive = true;
    post(rec(name, 'series'), { specs, t0: zoom && zoom[0], t1: zoom && zoom[1], points: 800 }, { timeout: 120000 })
      .then((data) => alive && setSt({ data, error: null }), (e) => alive && setSt({ data: null, error: errText(e) }));
    return () => { alive = false; };
  }, [name, specs, zoom]);
  const save = html`<${SaveSignals} name=${name} specs=${specs} zoom=${zoom} />`;
  if (!specs.length) return html`<div class="col" style="gap:10px"><${Empty} icon="wave" title=${t('Nog geen grafiek')}>${t('Open een bericht en kies een signaal of een bitbereik, of zoek eerst.')}<//>${save}</div>`;
  const last = specs.length - 1;
  if (st.error) return html`<div class="col" style="gap:10px"><${ErrorNote} error=${st.error} /><div><${Btn} sm onClick=${() => setSpecs(dropSpec(specs, last))}>${t('Laatste grafiek weghalen')}<//></div></div>`;
  if (!st.data || st.data.series.length !== specs.length) return html`<div class="prog ind"><i></i></div>`;
  const series = st.data.series.map((s, i) => ({ ...s, key: specs[i].key, title: s.id == null ? s.label : `${idText(s.id, s.x)} ${s.label}` }));
  return html`<div class="col" style="gap:10px">
    ${zoom && html`<div><${Btn} sm icon="refresh" onClick=${() => setZoom(null)}>${t('Hele opname')}<//></div>`}
    <${Charts} series=${series} t0=${st.data.t0} t1=${st.data.t1} onZoom=${(a, b) => setZoom([a, b])} onRemove=${(i) => setSpecs(dropSpec(specs, i))} />
    <${Formula} specs=${specs} onAdd=${(spec) => setSpecs(addSpec(specs, spec))} />
    ${specs.length > 1 && html`<${Against} name=${name} specs=${specs} series=${series} zoom=${zoom} />`}
    ${save}
  </div>`;
}

const WIDTHS = [1, 2, 4, 8, 12, 16, 24, 32];

function Search({ name, info, moment, onGraph }) {
  const [f, setF] = useState({ widths: [8, 16], order: 'both', criterion: 'rises', value: '', window: '5', mark: null });
  const [res, setRes] = useState({ data: null, error: null });
  const set = (patch) => setF({ ...f, ...patch });
  const run = async () => {
    const value = /^0x/i.test(f.value.trim()) ? parseInt(f.value, 16) : Number(f.value);
    try {
      const data = await post(rec(name, 'search'), { widths: f.widths, orders: f.order === 'both' ? ['big', 'little'] : [f.order], criterion: f.criterion,
        value: f.value.trim() && Number.isInteger(value) ? value : null, mark: f.mark == null ? moment : f.mark, window: Number(f.window) || 5 }, { timeout: 120000 });
      setRes({ data, error: null });
    } catch (e) { setRes({ data: null, error: errText(e) }); }
  };
  return html`<div class="col" style="gap:12px">
    <fieldset class="row wrap" style="gap:10px;border:0;padding:0;margin:0"><legend class="small muted">${t('Breedte in bits')}</legend>
      ${WIDTHS.map((w) => html`<label class="check" key=${w}><input type="checkbox" checked=${f.widths.includes(w)}
        onChange=${(e) => set({ widths: e.currentTarget.checked ? f.widths.concat(w) : f.widths.filter((x) => x !== w) })} />${w}</label>`)}</fieldset>
    <div class="row wrap" style="gap:8px;align-items:flex-end">
      <${Field} label=${t('Byte-volgorde')}><select class="inp" value=${f.order} onChange=${(e) => set({ order: e.currentTarget.value })}>
        <option value="both">${t('Beide')}</option><option value="big">${t('Motorola (hoge byte eerst)')}</option><option value="little">${t('Intel (lage byte eerst)')}</option></select><//>
      <${Field} label=${t('Wat zoek je')}><select class="inp" value=${f.criterion} onChange=${(e) => set({ criterion: e.currentTarget.value })}>
        <option value="rises">${t('Loopt alleen op')}</option><option value="equals">${t('Heeft een bepaalde waarde')}</option><option value="marker">${t('Verandert op een moment')}</option></select><//>
      ${f.criterion === 'equals' && html`<${Field} label=${t('Waarde (getal of 0x..)')}><input class="inp mono" value=${f.value} onInput=${(e) => set({ value: e.currentTarget.value })} /><//>`}
      ${f.criterion === 'marker' && html`<${Field} label=${t('Moment')}><select class="inp" value=${f.mark == null ? '' : f.mark} onChange=${(e) => set({ mark: e.currentTarget.value === '' ? null : Number(e.currentTarget.value) })}>
          <option value="">${t('Stand van de schuif ({s} s)', { s: num(moment, 2) })}</option>${info.marks.map(([s, note]) => html`<option value=${s}>${secs(s)} ${note}</option>`)}</select><//>
        <${Field} label=${t('Seconden ervoor en erna')}><input class="inp mono" style="width:90px" inputmode="decimal" value=${f.window} onInput=${(e) => set({ window: e.currentTarget.value })} /><//>`}
      <${AsyncBtn} kind="primary" icon="search" onClick=${run}>${t('Zoek')}<//>
    </div>
    ${res.error && html`<${ErrorNote} error=${res.error} />`}
    ${res.data && !res.data.total && html`<p class="small muted">${t('Niets gevonden.')}</p>`}
    ${res.data && res.data.total > 0 && html`
      <div class="small muted">${tn2(res.data)} ${res.data.sampled ? t('Gezocht in een steekproef van de berichten.') : ''}</div>
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>ID</th><th>${t('Bits')}</th><th>${t('Bereik')}</th><th>${t('Verloop')}</th><th></th></tr></thead>
        <tbody>${res.data.hits.map((h) => html`<tr key=${`${h.bus}:${h.id}:${h.start}:${h.length}:${h.order}`}>
          <td class="mono">${idText(h.id, h.x)}<div class="tiny faint">${h.msg || ''}</div></td>
          <td class="mono">${h.start}|${h.length}<div class="tiny faint">${h.order === 'big' ? 'Motorola' : 'Intel'}</div></td>
          <td class="num">${h.min} – ${h.max}</td>
          <td><svg width="96" height="24" aria-hidden="true"><path d=${sparkPath(h.spark, 96, 24)} fill="none" stroke="var(--accent)" stroke-width="1.6" /></svg></td>
          <td><${Btn} sm onClick=${() => onGraph({ id: h.id, x: h.x, bus: h.bus, start: h.start, length: h.length, order: h.order })}>${t('Grafiek')}<//></td>
        </tr>`)}</tbody></table></div>`}
  </div>`;
}
const tn2 = (d) => (d.total > d.hits.length ? t('{a} van {n} vondsten getoond.', { a: d.hits.length, n: d.total }) : '');

export function Viewer({ name, onClose }) {
  const job = useOpen(name);
  const head = useView(job.state === 'ready' ? rec(name, 'table?offset=0') : null);
  const [tab, setTab] = useState('messages');
  const [picked, setMoment] = useState(null);
  const [specs, setSpecs] = useState([]);
  const info = head.data;
  const moment = picked ?? (info ? info.duration : 0);            // opens at the end: there every message has been seen
  const onGraph = (spec) => { setSpecs((s) => addSpec(s, spec)); setTab('graphs'); };
  return html`<${Card} title=${name} icon="doc" sub=${info ? `${info.started ? `${dateTime(info.started)} · ` : ''}${info.no_times ? t('zonder tijden') : durText(info.duration)} · ${t('{n} berichten', { n: num(info.frames) })}` : null}
      actions=${html`<${Btn} sm kind="ghost" icon="x" onClick=${onClose}>${t('Sluiten')}<//>`}>
    <div class="col" style="gap:12px">
      ${job.state === 'busy' && html`<div class="col" style="gap:6px"><span class="small muted">${t('Opname wordt ingelezen: {n} berichten', { n: num(job.frames || 0) })}</span><div class="prog ind"><i></i></div></div>`}
      ${job.state === 'error' && html`<${ErrorNote} error=${job.error} />`}
      ${head.error && html`<${ErrorNote} error=${head.error} />`}
      ${info && info.warnings.map((w) => html`<${Note} level="warn" key=${w}>${w}<//>`)}
      ${info && html`
        <${Seg} label=${t('Weergave')} value=${tab} onChange=${setTab} options=${[{ value: 'messages', label: t('Berichten') }, { value: 'graphs', label: t('Grafiek') },
          { value: 'search', label: t('Zoeken') }, { value: 'talks', label: t('Gesprekken') }, { value: 'normal', label: t('Normaal?') }]} />
        ${tab === 'messages' && html`<${Messages} name=${name} info=${info} moment=${moment} setMoment=${setMoment} onGraph=${onGraph} />`}
        ${tab === 'graphs' && html`<${Graphs} name=${name} info=${info} specs=${specs} setSpecs=${setSpecs} />`}
        ${tab === 'search' && html`<${Search} name=${name} info=${info} moment=${moment} onGraph=${onGraph} />`}
        ${tab === 'talks' && html`<${Talks} name=${name} />`}
        ${tab === 'normal' && html`<${NormalCheck} name=${name} />`}`}
    </div>
  <//>`;
}
