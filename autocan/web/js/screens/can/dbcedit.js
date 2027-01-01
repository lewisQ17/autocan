// DBC editor: a new file or a copy of a loaded one. Signals are placed on a bit grid and shown against the bytes on the bus.
import { html, useState, useEffect } from '../../lib.js';
import { get, post, attempt, errText, monitorRows, monitorTick } from '../../api.js';
import { useStore } from '../../store.js';
import { Card, Btn, AsyncBtn, Note, ErrorNote, Field } from '../../ui.js';
import { autoNum, hexBytes } from '../../format.js';
import { t } from '../../i18n.js';
import { cellsOf, rangeOf, valueOf, hexToBytes, remember, undo, idText } from '../analyse/pure.js';

const SIGNAL = () => ({ name: 'SIGNAL', start: 0, length: 8, order: 'little', signed: false, float: false, factor: 1, offset: 0, min: null, max: null, unit: '', comment: '', choices: [], selector: false, mux: null, mux_by: null });
const numberOr = (v, fallback) => (String(v).trim() === '' ? fallback : Number.isFinite(Number(String(v).replace(',', '.'))) ? Number(String(v).replace(',', '.')) : v);
const choicesText = (c) => (c || []).map(([v, l]) => `${v}=${l}`).join('\n');
const parseChoices = (text) => text.split('\n').map((l) => l.split('=')).filter((p) => p.length > 1 && p[0].trim() !== '' && Number.isInteger(Number(p[0]))).map(([v, ...l]) => [Number(v), l.join('=')]);

/** A text field that keeps what you type and hands it over when you leave it (one undo step per change). */
function Lazy({ value, onCommit, cls = 'inp', area, ...rest }) {
  const [text, setText] = useState(String(value ?? ''));
  useEffect(() => setText(String(value ?? '')), [value]);
  const props = { class: cls, value: text, onInput: (e) => setText(e.currentTarget.value), onBlur: () => text !== String(value ?? '') && onCommit(text), ...rest };
  return area ? html`<textarea ...${props} rows="3"></textarea>` : html`<input ...${props} onKeyDown=${(e) => { if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur(); } }} />`;
}

function Grid({ message, current, onPlace }) {
  const [from, setFrom] = useState(null);
  const owner = new Map();
  message.signals.forEach((s, i) => (cellsOf(s.start, s.length, s.order, message.length) || []).forEach((c) => {
    if (!owner.has(c) || i === current) owner.set(c, i);
  }));
  const sig = message.signals[current];
  const msb = sig && (cellsOf(sig.start, sig.length, sig.order, message.length) || [])[0];
  // dragging picks a stretch; a tap or Enter moves the signal there and keeps its length
  const done = (to) => { if (from != null && sig) onPlace(from === to ? { start: to } : rangeOf(from, to, sig.order)); setFrom(null); };
  return html`<div style="overflow:auto;max-height:420px"><table class="tbl" style="table-layout:fixed;min-width:300px;user-select:none" aria-label=${t('Bitrooster')}>
    <thead><tr><th style="width:44px">byte</th>${[7, 6, 5, 4, 3, 2, 1, 0].map((b) => html`<th style="padding:4px;text-align:center">${b}</th>`)}</tr></thead>
    <tbody>${Array.from({ length: message.length }, (_, byte) => html`<tr key=${byte}><th>${byte}</th>
      ${[7, 6, 5, 4, 3, 2, 1, 0].map((bit) => {
        const c = byte * 8 + bit, i = owner.get(c), mine = i === current;
        return html`<td style="padding:1px"><button type="button" class="mono" aria-pressed=${String(mine)} aria-label=${t('byte {b} bit {i}', { b: byte, i: bit }) + (i == null ? '' : `: ${message.signals[i].name}`)}
          title=${i == null ? '' : message.signals[i].name}
          style=${`width:100%;height:30px;cursor:pointer;border-radius:3px;border:1px solid var(--line-2);color:var(--text);background:${mine ? 'var(--accent-soft)' : i == null ? 'transparent' : 'var(--glass-3)'};${mine ? 'border-color:var(--accent);' : ''}touch-action:none`}
          onPointerDown=${(e) => { e.preventDefault(); e.currentTarget.releasePointerCapture(e.pointerId); setFrom(c); }} onPointerUp=${() => done(c)}
          onClick=${(e) => { if (e.detail === 0 && sig) onPlace({ start: c }); }}>${i == null ? '' : mine ? (c === msb ? 'M' : '■') : i + 1}</button></td>`;
      })}</tr>`)}</tbody></table></div>`;
}

function SignalForm({ sig, selectors, onChange }) {
  const f = (label, key, props = {}, convert = (v) => v) => html`<${Field} label=${label}><${Lazy} value=${sig[key]} onCommit=${(v) => onChange({ [key]: convert(v) })} ...${props} /><//>`;
  const whole = (v) => numberOr(v, 0);
  return html`<div class="col" style="gap:10px">
    <div class="form-grid">
      ${f(t('Naam'), 'name')}
      ${f(t('Startbit'), 'start', { inputmode: 'numeric' }, whole)}
      ${f(t('Lengte (bits)'), 'length', { inputmode: 'numeric' }, whole)}
      <${Field} label=${t('Byte-volgorde')}><select class="inp" value=${sig.order} onChange=${(e) => onChange({ order: e.currentTarget.value })}>
        <option value="little">${t('Intel (lage byte eerst)')}</option><option value="big">${t('Motorola (hoge byte eerst)')}</option></select><//>
      ${f(t('Factor'), 'factor', { inputmode: 'decimal' }, (v) => numberOr(v, 1))}
      ${f(t('Offset'), 'offset', { inputmode: 'decimal' }, (v) => numberOr(v, 0))}
      ${f(t('Eenheid'), 'unit')}
      ${f(t('Minimum'), 'min', { inputmode: 'decimal' }, (v) => numberOr(v, null))}
      ${f(t('Maximum'), 'max', { inputmode: 'decimal' }, (v) => numberOr(v, null))}
      <${Field} label=${t('Alleen bij keuzewaarde')} help=${t('Leeg: altijd. Meerdere met komma\'s.')}><${Lazy} value=${(sig.mux || []).join(', ')} inputmode="numeric"
        onCommit=${(v) => { const list = v.split(',').map((x) => x.trim()).filter(Boolean).map(Number).filter(Number.isInteger); onChange({ mux: list.length ? list : null, mux_by: list.length ? sig.mux_by || selectors[0] || null : null }); }} /><//>
    </div>
    <div class="row wrap" style="gap:14px">
      <label class="check"><input type="checkbox" checked=${sig.signed} onChange=${(e) => onChange({ signed: e.currentTarget.checked })} />${t('met teken')}</label>
      <label class="check"><input type="checkbox" checked=${sig.selector} onChange=${(e) => onChange({ selector: e.currentTarget.checked })} />${t('is het keuzesignaal')}</label>
      <label class="check"><input type="checkbox" checked=${sig.float} onChange=${(e) => onChange({ float: e.currentTarget.checked })} />${t('kommagetal (32 of 64 bits)')}</label>
    </div>
    <${Field} label=${t('Waardetabel (een per regel: 0=uit)')}><${Lazy} area value=${choicesText(sig.choices)} onCommit=${(v) => onChange({ choices: parseChoices(v) })} /><//>
    ${f(t('Opmerking'), 'comment')}
  </div>`;
}

function Editor({ start, fileName, onClose }) {
  const [model, setModel] = useState(start);
  const [history, setHistory] = useState([]);
  const [mi, setMi] = useState(0);
  const [si, setSi] = useState(0);
  const [file, setFile] = useState(fileName);
  const [hex, setHex] = useState('');
  const [check, setCheck] = useState(null);
  useStore(monitorTick);
  const change = (next) => { setHistory(remember(history, model)); setModel(next); };
  const back = () => { const u = undo(history); if (u) { setHistory(u.history); setModel(u.state); } };
  const msg = model.messages[mi];
  const sig = msg && msg.signals[si];
  const setMsg = (patch) => change({ ...model, messages: model.messages.map((m, i) => (i === mi ? { ...m, ...patch } : m)) });
  const setSig = (patch) => setMsg({ signals: msg.signals.map((s, i) => (i === si ? { ...s, ...patch } : s)) });
  useEffect(() => {
    let alive = true;
    const timer = setTimeout(() => post('/api/v8/analyse/dbc/check', { model }, { timeout: 60000 })
      .then((r) => alive && setCheck(r), (e) => alive && setCheck({ errors: [errText(e)], warnings: [], text: null })), 400);
    return () => { alive = false; clearTimeout(timer); };
  }, [model]);
  const live = msg && [...monitorRows.values()].find((e) => e.row.id === msg.id && e.row.x === msg.x);
  const bytes = hex.trim() ? hexToBytes(hex) : live ? hexToBytes(live.row.d) : null;
  const addMessage = () => {
    let id = 0x100;
    while (model.messages.some((m) => m.id === id && !m.x)) id += 1;
    change({ ...model, messages: model.messages.concat([{ id, x: false, name: `MSG_${id.toString(16).toUpperCase()}`, length: 8, comment: '', signals: [] }]) });
    setMi(model.messages.length); setSi(0);
  };
  const addSignal = () => {
    let n = msg.signals.length + 1;
    while (msg.signals.some((s) => s.name === `SIGNAL_${n}`)) n += 1;
    const used = new Set(msg.signals.flatMap((s) => cellsOf(s.start, s.length, s.order, msg.length) || []));
    let at = 0;
    while (at + 8 < msg.length * 8 && Array.from({ length: 8 }, (_, k) => at + k).some((c) => used.has(c))) at += 8;
    setMsg({ signals: msg.signals.concat([{ ...SIGNAL(), name: `SIGNAL_${n}`, start: at, length: Math.max(1, Math.min(8, msg.length * 8)) }]) });
    setSi(msg.signals.length);
  };
  const save = async () => {
    const r = await attempt(() => post('/api/v8/analyse/dbc/save', { model, file }, { timeout: 60000 }), t('Bewaard en geladen.'));
    if (r) setFile(r.file);
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob([check.text], { type: 'application/octet-stream' }));
    const a = document.createElement('a');
    a.href = url; a.download = `${file || 'eigen'}.dbc`; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return html`<${Card} title=${t('DBC bewerken')} icon="doc" actions=${html`<${Btn} sm kind="ghost" icon="x" onClick=${onClose}>${t('Sluiten')}<//>`}>
    <div class="col" style="gap:14px">
      <div class="row wrap" style="gap:8px;align-items:flex-end">
        <${Field} label=${t('Bestandsnaam')}><input class="inp mono" value=${file} onInput=${(e) => setFile(e.currentTarget.value)} /><//>
        <${Btn} sm icon="refresh" onClick=${back} disabled=${!history.length}>${t('Ongedaan maken')}<//>
        <span class="spacer"></span>
        <${Btn} sm icon="download" onClick=${download} disabled=${!check || !check.text}>${t('Download')}<//>
        <${AsyncBtn} sm kind="primary" onClick=${save} disabled=${!check || !!check.errors.length || !file.trim()}>${t('Bewaar')}<//>
      </div>
      ${check && check.errors.length > 0 && html`<${Note} level="crit" title=${t('Nog niet te bewaren')}><ul>${check.errors.slice(0, 8).map((e) => html`<li>${e}</li>`)}</ul><//>`}
      ${check && check.warnings.length > 0 && html`<${Note} level="warn"><ul>${check.warnings.slice(0, 5).map((e) => html`<li>${e}</li>`)}</ul><//>`}
      <div class="row wrap" style="gap:8px;align-items:flex-end">
        ${model.messages.length > 0 && html`<${Field} label=${t('Bericht')} cls="grow"><select class="inp" value=${mi} onChange=${(e) => { setMi(Number(e.currentTarget.value)); setSi(0); }}>
          ${model.messages.map((m, i) => html`<option value=${i}>${idText(m.id, m.x)} ${m.name}</option>`)}</select><//>`}
        <${Btn} sm onClick=${addMessage}>${t('Nieuw bericht')}<//>
        ${msg && html`<${Btn} sm kind="ghost" icon="trash" onClick=${() => { change({ ...model, messages: model.messages.filter((_, i) => i !== mi) }); setMi(0); setSi(0); }}>${t('Verwijder bericht')}<//>`}
      </div>
      ${msg && html`
        <div class="form-grid">
          <${Field} label=${t('Naam van het bericht')}><${Lazy} value=${msg.name} onCommit=${(v) => setMsg({ name: v })} /><//>
          <${Field} label=${t('ID (hex)')}><${Lazy} cls="inp mono" value=${idText(msg.id, msg.x)} onCommit=${(v) => { const n = parseInt(v, 16); if (Number.isInteger(n)) setMsg({ id: n, x: msg.x || n > 0x7ff }); }} /><//>
          <${Field} label=${t('Lengte (bytes)')}><${Lazy} value=${msg.length} inputmode="numeric" onCommit=${(v) => setMsg({ length: Math.max(0, Math.min(64, parseInt(v, 10) || 0)) })} /><//>
          <${Field} label=${t('Opmerking')}><${Lazy} value=${msg.comment} onCommit=${(v) => setMsg({ comment: v })} /><//>
        </div>
        <label class="check"><input type="checkbox" checked=${msg.x} onChange=${(e) => setMsg({ x: e.currentTarget.checked })} />${t('29-bit ID')}</label>
        <${Field} label=${t('Bytes om mee te vergelijken')} help=${live && !hex.trim() ? t('Nu op de bus: {d}', { d: hexBytes(live.row.d) }) : t('Leeg: de bytes die nu op de bus staan.')}>
          <input class="inp mono" value=${hex} placeholder="00 11 22 33" onInput=${(e) => setHex(e.currentTarget.value)} spellcheck="false" /><//>
        <div class="row wrap" style="gap:6px;align-items:center">
          ${msg.signals.map((s, i) => {
            const v = bytes && valueOf(s, bytes);
            const label = v && (s.choices.find(([n]) => n === v.raw) || [])[1];
            return html`<button type="button" class="chip" key=${i} aria-pressed=${String(i === si)} style=${i === si ? 'border-color:var(--accent)' : ''} onClick=${() => setSi(i)}>
              <span class="faint">${i + 1}</span>${s.name}${v && html`<code>${label || autoNum(v.value)} ${label ? '' : s.unit}</code>`}</button>`;
          })}
          <${Btn} sm onClick=${addSignal} disabled=${!msg.length}>${t('Nieuw signaal')}<//>
        </div>
        ${sig && html`
          <p class="tiny faint" style="margin:0">${t('Sleep in het rooster om de bits van dit signaal te kiezen. M is het hoogste bit.')}</p>
          <${Grid} message=${msg} current=${si} onPlace=${setSig} />
          <${SignalForm} sig=${sig} selectors=${msg.signals.filter((s) => s.selector).map((s) => s.name)} onChange=${setSig} />
          <div><${Btn} sm kind="ghost" icon="trash" onClick=${() => { setMsg({ signals: msg.signals.filter((_, i) => i !== si) }); setSi(0); }}>${t('Verwijder signaal')}<//></div>`}`}
    </div>
  <//>`;
}

export function DbcEditor() {
  const [loaded, setLoaded] = useState([]);
  const [open, setOpen] = useState(null);
  const [pick, setPick] = useState('');
  const load = () => get('/api/dbc').then((r) => setLoaded((r.loaded || []).filter((d) => !d.kind)), (e) => console.warn('dbc', e.message));
  useEffect(() => { load(); }, []);
  const start = async () => {
    if (!pick) { setOpen({ model: { name: 'eigen', messages: [] }, file: 'eigen' }); return; }
    const r = await attempt(() => get(`/api/v8/analyse/dbc?name=${encodeURIComponent(pick)}`, { timeout: 60000 }));
    if (r) setOpen({ model: r.model, file: r.save_as });
  };
  if (open) return html`<${Editor} start=${open.model} fileName=${open.file} onClose=${() => { setOpen(null); load(); }} />`;
  return html`<div class="row wrap" style="gap:8px;align-items:flex-end">
    <${Field} label=${t('Zelf een DBC maken of aanpassen')}><select class="inp" value=${pick} onFocus=${load} onChange=${(e) => setPick(e.currentTarget.value)}>
      <option value="">${t('Nieuw, leeg bestand')}</option>${loaded.map((d) => html`<option value=${d.name}>${t('Kopie van {name}', { name: d.name })}</option>`)}</select><//>
    <${AsyncBtn} icon="doc" onClick=${start}>${t('Bewerk')}<//>
  </div>`;
}
