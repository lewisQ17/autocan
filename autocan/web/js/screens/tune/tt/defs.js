// Tunen > Kaarten: the hex view of a file (with the whole-file graph) and the definition editor.
import { html, useState, useEffect, useRef } from '../../../lib.js';
import { Btn, AsyncBtn, Seg, Note, Field, Disclosure, useConfirm } from '../../../ui.js';
import { toast, errText } from '../../../api.js';
import { fetchFile } from '../../v9/files-get.js';
import { TT } from './api.js';
import { parseAddress, hexAddr, toNumber } from './logic.js';
import { setSel, refreshTune, imageLabel } from '../common.js';
import { categoryName, CATEGORY_NL, fmt, decimalsFor, heatT, heatMix, minMax } from '../pure.js';
import { t, tc, tn } from '../../../i18n.js';

const VIEWS = [{ value: 'hex', label: 'hex' }, { value: 'u8', label: 'u8' }, { value: 's8', label: 'i8' }, { value: 'u16', label: 'u16' }, { value: 's16', label: 'i16' }, { value: 'u32', label: 'u32' }, { value: 'f32', label: 'float' }];
const PAGE_ROWS = 16;

/** The whole file (or a part) as lowest-highest bars; a marked column differs from the other file. Click to jump. */
function Overview({ data, at, onJump }) {
  const ref = useRef(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || !data) return;
    const w = el.clientWidth || 600, h = 90, r = window.devicePixelRatio || 1;
    el.width = w * r; el.height = h * r;
    const g = el.getContext('2d');
    g.scale(r, r);
    const css = (n, fb) => getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb;
    const known = data.max.filter((v) => v != null).concat(data.min.filter((v) => v != null));
    const lo = Math.min(...known, 0), hi = Math.max(...known, 1);
    const y = (v) => h - 6 - ((v - lo) / (hi - lo || 1)) * (h - 12);
    const n = data.min.length, bw = w / n;
    for (let i = 0; i < n; i++) {
      if (data.changed[i]) { g.fillStyle = css('--warn', '#e0a030'); g.fillRect(i * bw, h - 4, Math.max(1, bw), 4); }
      if (data.min[i] == null) continue;
      g.fillStyle = data.changed[i] ? css('--warn', '#e0a030') : css('--accent', '#52d0c3');
      g.fillRect(i * bw, y(data.max[i]), Math.max(1, bw - (bw > 3 ? 1 : 0)), Math.max(1, y(data.min[i]) - y(data.max[i])));
    }
    const span = data.end - data.start;
    if (at >= data.start && at < data.end && span) { g.fillStyle = css('--text', '#fff'); g.fillRect(((at - data.start) / span) * w, 0, 1.5, h); }
  }, [data, at]);
  const click = (e) => {
    if (!data) return;
    const box = e.currentTarget.getBoundingClientRect();
    onJump(data.start + Math.floor(((e.clientX - box.left) / box.width) * (data.end - data.start)));
  };
  return html`<canvas ref=${ref} onClick=${click} style="width:100%;height:90px;cursor:crosshair;display:block" role="img"
    aria-label=${t('Grafiek van het hele bestand. Klik om naar een adres te springen; gemarkeerde stukken verschillen van het andere bestand.')}></canvas>`;
}

export function HexView({ sel }) {
  const { base, image } = sel;
  const [other, setOther] = useState('');
  const [shown, setView] = useState('hex');
  const view = shown === 'hex' ? 'u8' : shown;           // hex is a way to write bytes, the server only knows number types
  const [endian, setEndian] = useState('big');
  const [offset, setOffset] = useState(0);
  const [picked, setPicked] = useState(null);
  const [addr, setAddr] = useState('');
  const [page, setPage] = useState(null);
  const [graph, setGraph] = useState(null);
  const [make, setMake] = useState(false);
  const [err, setErr] = useState(null);
  const narrow = typeof window !== 'undefined' && window.innerWidth < 640;
  const perRow = narrow ? 8 : 16;
  const length = perRow * PAGE_ROWS;
  useEffect(() => { setOffset(0); setPicked(null); }, [image]);
  useEffect(() => {
    let alive = true;
    TT.hex({ image, offset, length, view, endian, other }).then((r) => { if (alive) { setPage(r); setErr(null); } }).catch((e) => { if (alive) setErr(e); });
    return () => { alive = false; };
  }, [image, offset, view, endian, other, length]);
  useEffect(() => {
    let alive = true;
    TT.overview({ image, view, endian, other, buckets: narrow ? 256 : 768 }).then((r) => { if (alive) setGraph(r); }).catch((e) => { if (alive) setErr(e); });
    return () => { alive = false; };
  }, [image, view, endian, other]);
  const size = page ? page.size : 0;
  const jump = (a) => {
    const v = Math.max(0, Math.min(size - 1, a));
    setOffset(v - (v % perRow)); setPicked(v - (page ? v % page.step : 0));
  };
  const go = () => { const a = parseAddress(addr); if (a == null || a >= size) { toast('warn', t('Typ een adres binnen het bestand, bijvoorbeeld 0x1F00.')); return; } jump(a); };
  const nextDiff = async () => {
    try { const r = await TT.nextDiff(image, other, picked != null ? picked + (page ? page.step : 1) : offset); if (r.offset == null) toast('info', t('Geen verschil gevonden.')); else jump(r.offset); } catch (e) { toast('error', errText(e)); }
  };
  const others = base.images.filter((i) => i.id !== image);
  const perCells = page ? perRow / page.step : 0;
  const diff = new Set((page && page.diff) || []);
  const rows = [];
  if (page) {
    for (let i = 0; i < page.values.length; i += perCells) {
      const at = page.offset + i * page.step;
      rows.push(html`<tr key=${at}><th scope="row" class="tn-ax mono">${hexAddr(at)}</th>${page.values.slice(i, i + perCells).map((v, k) => {
        const a = at + k * page.step, from = a - page.offset;
        const changed = Array.from({ length: page.step }, (_, b) => diff.has(from + b)).some(Boolean);
        const text = v == null ? '—' : shown === 'hex' ? v.toString(16).toUpperCase().padStart(2, '0') : view === 'f32' ? Number(v.toPrecision(5)) : v;
        return html`<td key=${a}><button type="button" class=${`tn-c ${shown === 'hex' ? 'mono' : ''} ${changed ? 'chg' : ''} ${picked === a ? 'on' : ''}`} style="min-width:0;height:30px;padding:0 6px"
          aria-label=${changed ? t('Adres {a}, waarde {v}, anders in het andere bestand', { a: hexAddr(a), v: text }) : t('Adres {a}, waarde {v}', { a: hexAddr(a), v: text })}
          onClick=${() => { setPicked(a); setMake(false); }}>${text}</button></td>`;
      })}</tr>`);
    }
  }
  return html`<div class="stack" data-tt-hex>
    <div class="row wrap" style="gap:8px;align-items:flex-end">
      <${Field} label=${t('Vergelijk met')} cls="grow"><select class="inp" value=${other} onChange=${(e) => setOther(e.currentTarget.value)} aria-label=${t('Vergelijk met')}>
        <option value="">${t('Geen vergelijking')}</option>${others.map((i) => html`<option key=${i.id} value=${i.id}>${imageLabel(i)}</option>`)}</select><//>
      <${Field} label=${t('Adres')}><input class="inp mono" style="width:9em" value=${addr} placeholder="0x0000" aria-label=${t('Adres')}
        onInput=${(e) => setAddr(e.currentTarget.value)} onKeyDown=${(e) => { if (e.key === 'Enter') go(); }} /><//>
      <${Btn} sm onClick=${go}>${t('Ga')}<//>
    </div>
    <div class="row wrap" style="gap:8px"><${Seg} label=${t('Getaltype')} value=${shown} onChange=${setView} options=${VIEWS} />
      <${Seg} label=${t('Bytevolgorde')} value=${endian} onChange=${setEndian} options=${[{ value: 'big', label: t('Grote eerst') }, { value: 'little', label: t('Kleine eerst') }]} /></div>
    ${err && html`<${Note} level="warn">${errText(err)}<//>`}
    <${Overview} data=${graph} at=${picked != null ? picked : offset} onJump=${jump} />
    <div class="tn-gridwrap"><table class="tn-grid"><tbody>${rows}</tbody></table></div>
    <div class="row wrap" style="gap:8px">
      <${Btn} sm kind="ghost" disabled=${offset <= 0} onClick=${() => setOffset(Math.max(0, offset - length))}>${t('Vorige')}<//>
      <${Btn} sm kind="ghost" disabled=${offset + length >= size} onClick=${() => setOffset(offset + length)}>${t('Volgende')}<//>
      ${other && html`<${Btn} sm onClick=${nextDiff}>${t('Volgend verschil')}<//>`}
      <span class="grow"></span>
      ${picked != null && html`<${Btn} sm kind="primary" onClick=${() => setMake(true)}>${t('Maak hier een tabel ({a})', { a: hexAddr(picked) })}<//>`}
    </div>
    ${make && picked != null && html`<${MakeHere} sel=${sel} start=${{ address: hexAddr(picked), dtype: view, big_endian: endian === 'big' }} onDone=${() => setMake(false)} />`}
  </div>`;
}

/** "Make a table here": the table goes into an own definition (the chosen one when it is yours, else a new one). */
function MakeHere({ sel, start, onDone }) {
  const [own, setOwn] = useState(null);
  useEffect(() => { TT.own().then((r) => setOwn(r.own || [])).catch(() => setOwn([])); }, []);
  if (!own) return html`<div class="prog ind"><i></i></div>`;
  const target = sel.def && own.includes(sel.def) ? sel.def : null;
  return html`<div class="stack"><p class="small muted" style="margin:0">${target ? t('De tabel komt in je eigen definitie “{naam}”.', { naam: sel.defObj.name }) : t('De tabel komt in een nieuwe eigen definitie.')}</p>
    <${TableForm} key=${start.address} image=${sel.image} def=${target} start=${start} onSaved=${async (meta) => { await refreshTune(); setSel({ def: meta.id }); onDone(); }} onCancel=${onDone} /></div>`;
}

const EMPTY_AXIS = { mode: 'none', name: '', unit: '', address: '', dtype: 'u16', scale: 'X', values: '' };
const axisDraft = (a) => (!a ? EMPTY_AXIS : a.values ? { ...EMPTY_AXIS, mode: 'fixed', name: a.name, unit: a.unit, values: a.values.join(' ') }
  : { ...EMPTY_AXIS, mode: 'image', name: a.name, unit: a.unit, address: hexAddr(a.address), dtype: a.dtype, scale: a.scale, big_endian: a.big_endian });
const draftOf = (s) => ({ name: '', address: '', rows: '1', cols: '1', dtype: 'u16', big_endian: true, scale: 'X', unit: '', category: 'overig', description: '', phys_min: '', phys_max: '', column_major: false, role: null, ...s,
  ...(s && s.rows ? { rows: String(s.rows), cols: String(s.cols), address: hexAddr(s.address), phys_min: s.phys_min ?? '', phys_max: s.phys_max ?? '' } : {}),
  x: axisDraft(s && s.x_axis), y: axisDraft(s && s.y_axis) });

/** The form as the table object the server understands, or null while something needed is missing. */
function tableBody(d) {
  const address = parseAddress(d.address), rows = Number(d.rows), cols = Number(d.cols);
  if (address == null || !Number.isInteger(rows) || !Number.isInteger(cols) || rows < 1 || cols < 1) return null;
  const axis = (a, n) => {
    if (a.mode === 'none') return undefined;
    const head = { name: a.name || tc('ecu', 'As'), unit: a.unit };
    if (a.mode === 'fixed') return { ...head, values: a.values.trim().split(/[\s;]+/).map(toNumber) };
    return { ...head, address: parseAddress(a.address), count: n, dtype: a.dtype, big_endian: a.big_endian ?? d.big_endian, scale: a.scale || 'X' };
  };
  const out = { name: d.name.trim(), address, rows, cols, dtype: d.dtype, big_endian: d.big_endian, scale: d.scale || 'X', unit: d.unit, category: d.category, description: d.description, column_major: d.column_major, role: d.role };
  const x = axis(d.x, cols), y = axis(d.y, rows);
  if (x) out.x_axis = x;
  if (y) out.y_axis = y;
  for (const k of ['phys_min', 'phys_max']) { const v = toNumber(d[k]); if (v != null) out[k] = v; }
  return out;
}

function Preview({ data }) {
  const [lo, hi] = minMax(data.values);
  const dec = decimalsFor(data.values.slice(0, 16));
  return html`<div class="stack" style="gap:6px">
    ${data.forbidden_reason && html`<${Note} level="crit" icon="lock">${data.forbidden_reason}<//>`}
    <div class="tn-gridwrap" style="max-height:220px"><table class="tn-grid"><thead>${data.x && html`<tr><th></th>${data.x.slice(0, 16).map((v, i) => html`<th key=${i} class="tn-ax">${fmt(v, decimalsFor([data.x]))}</th>`)}</tr>`}</thead>
      <tbody>${data.values.slice(0, 16).map((row, r) => html`<tr key=${r}><th class="tn-ax">${data.y ? fmt(data.y[r], decimalsFor([data.y])) : r + 1}</th>${row.slice(0, 16).map((v, c) => html`<td key=${c}><span class="tn-c heat" style=${`--m:${heatMix(heatT(v, lo, hi))}%;display:block;line-height:30px;height:30px;text-align:right`}>${fmt(v, dec)}</span></td>`)}</tr>`)}</tbody></table></div>
  </div>`;
}

function AxisFields({ label, a, onChange }) {
  const set = (k) => (e) => onChange({ ...a, [k]: e.currentTarget.value });
  return html`<div class="row wrap" style="gap:8px;align-items:flex-end">
    <${Field} label=${label}><select class="inp" value=${a.mode} onChange=${set('mode')} aria-label=${label}><option value="none">${t('Geen')}</option><option value="image">${t('In het bestand')}</option><option value="fixed">${t('Vaste waarden')}</option></select><//>
    ${a.mode !== 'none' && html`<${Field} label=${t('Naam')}><input class="inp" style="width:9em" value=${a.name} onInput=${set('name')} aria-label=${t('Naam van de as')} /><//>
      <${Field} label=${t('Eenheid')}><input class="inp" style="width:5em" value=${a.unit} onInput=${set('unit')} aria-label=${t('Eenheid van de as')} /><//>`}
    ${a.mode === 'image' && html`<${Field} label=${t('Adres')}><input class="inp mono" style="width:8em" value=${a.address} onInput=${set('address')} aria-label=${t('Adres van de as')} /><//>
      <${Field} label=${t('Type')}><select class="inp" value=${a.dtype} onChange=${set('dtype')} aria-label=${t('Type van de as')}>${VIEWS.map((v) => html`<option key=${v.value} value=${v.value}>${v.label}</option>`)}</select><//>
      <${Field} label=${t('Formule (X = ruw)')}><input class="inp mono" style="width:9em" value=${a.scale} onInput=${set('scale')} aria-label=${t('Formule van de as')} /><//>`}
    ${a.mode === 'fixed' && html`<${Field} label=${t('Waarden (spaties ertussen)')} cls="grow"><input class="inp" value=${a.values} onInput=${set('values')} aria-label=${t('Vaste aswaarden')} /><//>`}
  </div>`;
}

export function TableForm({ image, def, start, original, onSaved, onCancel }) {
  const [d, setD] = useState(() => draftOf(start));
  const [pv, setPv] = useState(null);
  const [err, setErr] = useState(null);
  const body = tableBody(d);
  const key = JSON.stringify(body);
  useEffect(() => {
    if (!body) { setPv(null); setErr(null); return undefined; }
    let alive = true;
    const id = setTimeout(() => { TT.preview(image, { ...body, name: body.name || '?' }).then((r) => { if (alive) { setPv(r); setErr(null); } }).catch((e) => { if (alive) { setPv(null); setErr(e); } }); }, 350);
    return () => { alive = false; clearTimeout(id); };
  }, [key, image]);
  const set = (k) => (e) => setD({ ...d, [k]: e.currentTarget.value });
  const inp = (k, label, width, cls = '') => html`<${Field} label=${label}><input class=${`inp ${cls}`} style=${`width:${width}`} value=${d[k]} onInput=${set(k)} aria-label=${label} /><//>`;
  const save = async () => {
    try {
      const meta = await TT.saveTable({ image, def, table: body, ...(original ? { replace: original } : {}) });
      toast('ok', t('Definitie bewaard.'));
      await onSaved(meta);
    } catch (e) { toast('error', errText(e)); }
  };
  return html`<div class="stack" data-tt-tableform>
    <div class="row wrap" style="gap:8px;align-items:flex-end">
      ${inp('name', t('Naam'), '14em')}${inp('address', t('Adres'), '8em', 'mono')}${inp('rows', t('Rijen'), '4.5em', 'num')}${inp('cols', t('Kolommen'), '4.5em', 'num')}
      <${Field} label=${t('Type')}><select class="inp" value=${d.dtype} onChange=${set('dtype')} aria-label=${t('Type')}>${VIEWS.map((v) => html`<option key=${v.value} value=${v.value}>${v.label}</option>`)}</select><//>
      <${Field} label=${t('Bytevolgorde')}><select class="inp" value=${d.big_endian ? 'big' : 'little'} onChange=${(e) => setD({ ...d, big_endian: e.currentTarget.value === 'big' })} aria-label=${t('Bytevolgorde')}><option value="big">${t('Grote eerst')}</option><option value="little">${t('Kleine eerst')}</option></select><//>
      ${inp('scale', t('Formule (X = ruw)'), '10em', 'mono')}${inp('unit', t('Eenheid'), '5em')}
      <${Field} label=${t('Categorie')}><select class="inp" value=${d.category} onChange=${set('category')} aria-label=${t('Categorie')}>${Object.keys(CATEGORY_NL).map((c) => html`<option key=${c} value=${c}>${categoryName(c)}</option>`)}</select><//>
    </div>
    <${AxisFields} label=${t('X-as (kolommen)')} a=${d.x} onChange=${(x) => setD({ ...d, x })} />
    <${AxisFields} label=${t('Y-as (rijen)')} a=${d.y} onChange=${(y) => setD({ ...d, y })} />
    <${Disclosure} summary=${t('Uitleg en grenzen')}><div class="row wrap" style="gap:8px;align-items:flex-end">
      ${inp('description', t('Uitleg'), '22em')}${inp('phys_min', t('Laagste waarde'), '7em', 'num')}${inp('phys_max', t('Hoogste waarde'), '7em', 'num')}
      <label class="check"><input type="checkbox" checked=${d.column_major} onChange=${(e) => setD({ ...d, column_major: e.currentTarget.checked })} /> ${t('Kolom voor kolom opgeslagen')}</label>
    </div><//>
    ${err && html`<${Note} level="warn">${errText(err)}<//>`}
    ${pv && html`<${Preview} data=${pv} />`}
    <div class="row wrap" style="gap:8px"><${AsyncBtn} kind="primary" disabled=${!body || !body.name || !pv} onClick=${save}>${t('Tabel bewaren')}<//>
      <${Btn} kind="ghost" onClick=${onCancel}>${t('Annuleren')}<//></div>
  </div>`;
}

export function DefEditor({ sel }) {
  const { base, image, def } = sel;
  const [own, setOwn] = useState([]);
  const [detail, setDetail] = useState(null);
  const [edit, setEdit] = useState(null);            // {original, start}
  const [err, setErr] = useState(null);
  const [ask, confirmEl] = useConfirm();
  const [ident, setIdent] = useState({ name: '', address: '', text: '' });
  const load = async () => {
    try {
      const o = await TT.own();
      setOwn(o.own || []);
      const d = def ? await TT.def(def) : null;
      setDetail(d); setErr(null);
      if (d) setIdent({ name: d.name, address: (d.ecu_match || {}).internalidaddress || '', text: (d.ecu_match || {}).internalidstring || '' });
    } catch (e) { setErr(e); }
  };
  useEffect(() => { setEdit(null); load(); }, [def]);
  const mine = def && own.includes(def);
  const act = async (fn, next) => {
    try { const r = await fn(); await refreshTune(); if (next !== undefined) setSel({ def: next }); else if (r && r.id) { setSel({ def: r.id }); if (r.id === def) await load(); } } catch (e) { toast('error', errText(e)); }
  };
  const saveAs = async (fmt) => {
    const left = Number(await fetchFile(TT.exportUrl(def, fmt), `${detail.name}.${{ romraider: 'xml', mappack: 'json' }[fmt] || fmt}`, 'X-AutoCAN-Skipped')) || 0;
    if (left) toast('warn', tn('{n} tabel past niet in dit formaat en is weggelaten.', '{n} tabellen passen niet in dit formaat en zijn weggelaten.', left));
  };
  const removeDef = async () => {
    if (!(await ask({ title: t('Definitie verwijderen?'), body: t('Je eigen definitie “{naam}” wordt verwijderd.', { naam: detail.name }), confirmText: t('Verwijderen'), danger: true }))) return;
    await act(() => TT.deleteDef(def), (base.defs.find((x) => x.id !== def) || {}).id || null);
  };
  return html`<div class="stack" data-tt-defs>
    ${confirmEl}
    ${err && html`<${Note} level="warn">${errText(err)}<//>`}
    ${detail && html`<div class="row wrap" style="gap:8px">
      <${Btn} sm onClick=${() => act(() => TT.copyDef(def))}>${t('Kopie maken')}<//>
      <select class="inp" style="width:auto;height:32px" value="" aria-label=${t('Opslaan als')} onChange=${(e) => { const fmt = e.currentTarget.value; e.currentTarget.value = ''; if (fmt) saveAs(fmt); }}>
        <option value="">${t('Opslaan als')}</option><option value="xdf">XDF</option><option value="romraider">RomRaider XML</option><option value="a2l">A2L (ASAP2)</option>
        <option value="mappack">${t('Tabellenlijst (JSON)')}</option><option value="csv">CSV</option></select>
      <span class="grow"></span>
      ${mine && html`<${Btn} sm kind="ghost" icon="trash" onClick=${removeDef}>${t('Verwijderen')}<//>`}
    </div>`}
    ${detail && !mine && html`<p class="small muted" style="margin:0">${t('Een geïmporteerde definitie wijzig je niet zelf: maak eerst een kopie.')}</p>`}
    ${mine && detail && html`<${Disclosure} summary=${t('Naam en herkenning')}><div class="row wrap" style="gap:8px;align-items:flex-end">
      <${Field} label=${t('Naam')} cls="grow"><input class="inp" value=${ident.name} onInput=${(e) => setIdent({ ...ident, name: e.currentTarget.value })} aria-label=${t('Naam')} /><//>
      <${Field} label=${t('Adres van het kenmerk (hex)')}><input class="inp mono" style="width:8em" value=${ident.address} onInput=${(e) => setIdent({ ...ident, address: e.currentTarget.value })} aria-label=${t('Adres van het kenmerk (hex)')} /><//>
      <${Field} label=${t('Kenmerk in het bestand')}><input class="inp mono" value=${ident.text} onInput=${(e) => setIdent({ ...ident, text: e.currentTarget.value })} aria-label=${t('Kenmerk in het bestand')} /><//>
      <${AsyncBtn} sm onClick=${() => act(() => TT.saveDef(def, { name: ident.name, ecu_match: { internalidaddress: ident.address, internalidstring: ident.text } }))}>${t('Bewaren')}<//>
    </div><//>`}
    ${mine && detail && !edit && html`<div class="row"><${Btn} sm kind="primary" onClick=${() => setEdit({ original: null, start: {} })}>${t('Nieuwe tabel')}<//></div>`}
    ${!def && !edit && html`<div class="row"><${Btn} sm kind="primary" onClick=${() => setEdit({ original: null, start: {} })}>${t('Zelf een definitie beginnen')}<//></div>`}
    ${edit && html`<${TableForm} key=${edit.original || 'new'} image=${image} def=${mine ? def : null} start=${edit.start} original=${edit.original}
      onSaved=${async (meta) => { setEdit(null); await refreshTune(); setSel({ def: meta.id }); }} onCancel=${() => setEdit(null)} />`}
    ${detail && !edit && html`<div class="list tn-list">${detail.tables.slice(0, 300).map((tb) => html`<div class="li" key=${tb.name}>
      <span class="col grow" style="gap:1px;min-width:0"><span class="t ellipsis">${tb.name}</span><span class="s wrapline mono">${hexAddr(tb.address)} · ${tb.rows} × ${tb.cols} · ${tb.dtype === 's8' ? 'i8' : tb.dtype}${tb.unit ? ` · ${tb.unit}` : ''}${tb.forbidden ? ` · ${t('alleen bekijken')}` : ''}</span></span>
      ${mine && html`<${Btn} sm kind="ghost" onClick=${() => setEdit({ original: tb.name, start: tb })}>${t('Wijzigen')}<//>
        <${Btn} sm kind="ghost" icon="trash" label=${t('Tabel {name} verwijderen', { name: tb.name })} title=${t('Tabel {name} verwijderen', { name: tb.name })} onClick=${() => act(() => TT.deleteTable(def, tb.name))} />`}
    </div>`)}</div>`}
  </div>`;
}
