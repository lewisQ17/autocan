// One message of the send list: a line with its state and Start/Stop, and the editor below it.
import { html, useState, useEffect } from '../../lib.js';
import { Icon } from '../../icons.js';
import { get, post, errText } from '../../api.js';
import { Btn, AsyncBtn, Field, Note, SearchInput } from '../../ui.js';
import { hexId, hexBytes, num } from '../../format.js';
import { t, tn } from '../../i18n.js';
import { CAN } from './state.js';
import { ALGOS, algoName, isCrc, dataBytes, modeText, toApi, visibleSignals } from './sendmodel.js';

const val = (e) => e.currentTarget.value;

/** Search a message in the loaded DBC files. */
function DbcPick({ onPick, onClose }) {
  const [q, setQ] = useState('');
  const [res, setRes] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => {
    let off = false;
    const timer = setTimeout(() => { get(`${CAN}/dbc/messages?q=${encodeURIComponent(q)}`).then((r) => { if (!off) { setRes(r); setErr(null); } }, (e) => { if (!off) setErr(errText(e)); }); }, 200);
    return () => { off = true; clearTimeout(timer); };
  }, [q]);
  return html`<div class="col" style="gap:8px">
    <div class="row"><${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek op naam, ID of signaal')} /><${Btn} sm kind="ghost" onClick=${onClose}>${t('Annuleren')}<//></div>
    ${err && html`<${Note} level="warn">${err}<//>`}
    ${res && (res.messages.length ? html`<div class="list" style="max-height:240px;overflow:auto;border:1px solid var(--line);border-radius:var(--radius-s)">${res.messages.map((m) => html`<button type="button" class="li btnlike" key=${`${m.db}:${m.name}`} onClick=${() => onPick(m)}>
        <span class="mono nowrap">${hexId(m.id, m.x)}</span><span class="grow col" style="gap:0"><span class="t ellipsis">${m.name}</span><span class="s ellipsis">${m.db} · ${tn('{n} signaal', '{n} signalen', m.signals)}</span></span></button>`)}</div>`
      : html`<span class="small muted">${t('Niets gevonden. Laad bij de tab DBC het bestand van jouw auto.')}</span>`)}
    ${res && res.more && html`<span class="tiny faint">${t('Er zijn er meer. Typ een stuk van de naam.')}</span>`}
  </div>`;
}

function Signals({ dbc, onChange }) {
  const [info, setInfo] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => {
    let off = false;
    get(`${CAN}/dbc/message?db=${encodeURIComponent(dbc.db)}&name=${encodeURIComponent(dbc.message)}`).then((r) => { if (!off) { setInfo(r); setErr(null); } }, (e) => { if (!off) setErr(errText(e)); });
    return () => { off = true; };
  }, [dbc.db, dbc.message]);
  if (err) return html`<${Note} level="warn">${err}<//>`;
  if (!info) return html`<div class="prog ind"><i></i></div>`;
  const list = visibleSignals(info.signals, dbc.signals);
  const set = (name, v) => {
    const signals = { ...dbc.signals, [name]: v };
    const shown = new Set(visibleSignals(info.signals, signals).map((s) => s.name));
    onChange({ ...dbc, signals: Object.fromEntries(Object.entries(signals).filter(([k, x]) => shown.has(k) && x != null)) });
  };
  return html`<div class="form-grid" style="grid-template-columns:repeat(auto-fill,minmax(170px,1fr))">${list.map((s) => {
    const v = dbc.signals[s.name] ?? s.initial;
    const label = `${s.name}${s.unit ? ` (${s.unit})` : ''}`;
    if (s.choices) {
      return html`<${Field} label=${label} key=${s.name}><select class="inp" value=${String(v)} onChange=${(e) => set(s.name, Number(val(e)))}>
        ${!s.choices.some((c) => c.value === Number(v)) && html`<option value=${String(v)}>${v}</option>`}
        ${s.choices.map((c) => html`<option value=${String(c.value)} key=${c.value}>${c.value} — ${c.text}</option>`)}</select><//>`;
    }
    return html`<${Field} label=${label} key=${s.name} help=${s.min != null ? t('{a} tot {b}', { a: s.min, b: s.max }) : ''}>
      <input class="inp num" type="number" step="any" min=${s.min} max=${s.max} value=${v} onChange=${(e) => set(s.name, val(e) === '' ? null : Number(val(e)))} /><//>`;
  })}</div>`;
}

function Mods({ d, size, set }) {
  const mods = d.mods || [];
  const change = (i, patch) => set({ mods: mods.map((m, k) => (k === i ? { ...m, ...patch } : m)) });
  const small = (label, m, i, key, help) => html`<${Field} label=${label} help=${help}><input class="inp num" style="width:84px" inputmode="numeric" value=${m[key]} onInput=${(e) => change(i, { [key]: val(e) })} /><//>`;
  const last = Math.max(0, size - 1);
  return html`<div class="col" style="gap:10px">
    ${mods.map((m, i) => html`<div class="row wrap" style="gap:10px;align-items:flex-end" key=${i} role="group" aria-label=${m.kind === 'counter' ? t('Teller') : t('Checksum')}>
      ${m.kind === 'counter' ? html`<b class="small" style="width:72px;align-self:center">${t('Teller')}</b>
        ${small(t('In byte'), m, i, 'byte')}${small(t('Vanaf bit'), m, i, 'low')}${small(t('Aantal bits'), m, i, 'bits')}${small(t('Stap'), m, i, 'step')}`
      : html`<b class="small" style="width:72px;align-self:center">${t('Checksum')}</b>
        ${small(t('In byte'), m, i, 'byte')}
        <${Field} label=${t('Soort')}><select class="inp" style="width:auto" value=${m.algo} onChange=${(e) => { const a = val(e); const crc = isCrc(a) ? 255 : 0; change(i, { algo: a, init: crc, xorout: crc }); }}>
          ${ALGOS.map((a) => html`<option value=${a} key=${a}>${algoName(a)}</option>`)}</select><//>
        ${small(t('Over byte'), m, i, 'from')}${small(t('tot en met'), m, i, 'to')}
        ${isCrc(m.algo) && html`${small(t('Beginwaarde'), m, i, 'init')}${small(t('Eind-XOR'), m, i, 'xorout')}`}`}
      <${Btn} sm kind="ghost" icon="x" label=${t('Verwijderen')} title=${t('Verwijderen')} onClick=${() => set({ mods: mods.filter((_, k) => k !== i) })} /></div>`)}
    ${mods.length < 8 && size > 0 && html`<div class="row wrap" style="gap:8px">
      <${Btn} sm onClick=${() => set({ mods: [...mods, { kind: 'counter', byte: Math.max(0, last - 1), low: 0, bits: 4, step: 1 }] })}>${t('Teller toevoegen')}<//>
      <${Btn} sm onClick=${() => set({ mods: [...mods, { kind: 'checksum', byte: last, algo: 'xor', from: 0, to: Math.max(0, last - 1), init: 0, xorout: 0 }] })}>${t('Checksum toevoegen')}<//></div>`}
    ${mods.length > 0 && html`<p class="tiny faint" style="margin:0">${t('Bytes tellen vanaf 0. Een teller gaat bij elk bericht verder vanaf de waarde in de data; een checksum wordt daarna berekend en telt zichzelf nooit mee.')}</p>`}
  </div>`;
}

/** What leaves: the server builds the first three messages exactly as it will send them. */
function Preview({ d, onData }) {
  const [res, setRes] = useState(null);
  const made = toApi(d);
  const key = made.row ? JSON.stringify(made.row) : '';
  useEffect(() => {
    if (!made.row) { setRes({ error: made.error }); return undefined; }
    let off = false;
    const timer = setTimeout(() => {
      post(`${CAN}/send/check`, { row: made.row }, { timeout: 8000 }).then((r) => { if (!off) { setRes(r); onData(r.row); } }, (e) => { if (!off) setRes({ error: errText(e) }); });
    }, 300);
    return () => { off = true; clearTimeout(timer); };
  }, [key, made.error]);
  if (!res || (!d.dbc && !d.idText.trim() && !d.data.trim())) return null;      // nothing typed yet is not a mistake
  if (res.error) return html`<${Note} level="warn">${res.error}<//>`;
  const rows = [...new Set(res.data)];
  return html`<div class="col" style="gap:6px">
    <div class="small muted">${rows.length > 1 ? t('De eerste drie berichten:') : t('Dit wordt verstuurd:')}</div>
    <div class="mono small">${rows.map((x, i) => html`<div key=${i}>${hexId(res.row.can_id, res.row.extended)}  ${hexBytes(x) || t('(geen data)')}</div>`)}</div>
    ${res.problem && html`<${Note} level="warn" title=${t('Dit bericht zal geweigerd worden')}>${res.problem}<//>`}</div>`;
}

function Editor({ d, set, buses }) {
  const [pick, setPick] = useState(false);
  const [size, setSize] = useState(dataBytes(d));
  const bus = (value, onChange, label) => html`<${Field} label=${label}><select class="inp" value=${value} onChange=${(e) => onChange(Number(val(e)))}>
    ${buses.map((b) => html`<option value=${b.index} key=${b.index}>${b.index} — ${b.name}</option>`)}</select><//>`;
  return html`<div class="col" style="gap:14px;padding:4px 16px 16px">
    ${pick ? html`<${DbcPick} onClose=${() => setPick(false)} onPick=${(m) => { setPick(false); set({ dbc: { db: m.db, message: m.name, signals: {} }, label: d.label || m.name, idText: m.id.toString(16).toUpperCase(), extended: m.x, mods: [] }); }} />` : null}
    <div class="form-grid" style="grid-template-columns:repeat(auto-fit,minmax(150px,1fr))">
      ${bus(d.bus, (v) => set({ bus: v }), t('Bus'))}
      ${!d.dbc && html`<${Field} label=${t('ID (hex)')}><input class="inp mono" value=${d.idText} placeholder="3C0" spellcheck="false" onInput=${(e) => set({ idText: val(e) })} /><//>
        <${Field} label=${t('Data (hex)')} cls="span2"><input class="inp mono" value=${d.data} placeholder="02 10 03 00 00 00 00 00" spellcheck="false" onInput=${(e) => { set({ data: val(e) }); setSize(dataBytes({ data: val(e) })); }} /><//>`}
      <${Field} label=${t('Naam (mag leeg)')}><input class="inp" maxlength="80" value=${d.label} onInput=${(e) => set({ label: val(e) })} /><//>
    </div>
    <div class="row wrap" style="gap:8px 16px">
      ${!d.dbc && html`<label class="check"><input type="checkbox" checked=${d.extended} onChange=${(e) => set({ extended: e.currentTarget.checked })} />${t('29-bit ID')}</label>`}
      ${!pick && html`<${Btn} sm icon="doc" onClick=${() => setPick(true)}>${d.dbc ? t('Ander bericht uit DBC') : t('Kies uit DBC')}<//>`}
      ${d.dbc && html`<${Btn} sm kind="ghost" onClick=${() => set({ dbc: null })}>${t('Zelf bytes typen')}<//>`}
    </div>
    ${d.dbc && html`<div class="col" style="gap:8px"><b class="small">${d.dbc.message} <span class="faint">${d.dbc.db}</span></b><${Signals} dbc=${d.dbc} onChange=${(x) => set({ dbc: x })} /></div>`}
    <div class="form-grid" style="grid-template-columns:repeat(auto-fit,minmax(150px,1fr))">
      <${Field} label=${t('Wanneer')}><select class="inp" value=${d.mode} onChange=${(e) => set({ mode: val(e) })}>
        <option value="once">${t('Eén keer')}</option><option value="every">${t('Steeds opnieuw')}</option><option value="count">${t('Een aantal keer')}</option><option value="on">${t('Als een bericht binnenkomt')}</option></select><//>
      ${d.mode === 'count' && html`<${Field} label=${t('Aantal keer')}><input class="inp num" inputmode="numeric" value=${d.count} onInput=${(e) => set({ count: val(e) })} /><//>`}
      ${(d.mode === 'every' || d.mode === 'count') && html`<${Field} label=${t('Tijd ertussen (ms)')}><input class="inp num" inputmode="numeric" value=${d.every_ms} onInput=${(e) => set({ every_ms: val(e) })} /><//>`}
      ${d.mode === 'on' && html`${bus(d.on.bus, (v) => set({ on: { ...d.on, bus: v } }), t('Van bus'))}
        <${Field} label=${t('Bericht met ID (hex)')}><input class="inp mono" value=${d.on.idText} placeholder="3C1" spellcheck="false" onInput=${(e) => set({ on: { ...d.on, idText: val(e) } })} /><//>
        <${Field} label=${t('Wacht daarna (ms)')}><input class="inp num" inputmode="numeric" value=${d.delay_ms} onInput=${(e) => set({ delay_ms: val(e) })} /><//>`}
    </div>
    <${Mods} d=${d} size=${size} set=${set} />
    <${Preview} d=${d} onData=${(row) => { setSize(row.data.length / 2); if (d.dbc && row.data !== d.made) set({ made: row.data }); }} />
  </div>`;
}

const STATE_TEXT = () => ({ running: t('Bezig'), done: t('Klaar'), stopped: t('Gestopt'), refused: t('Geweigerd') });
export function SendRow({ d, run, set, remove, copy, start, stop, buses, disabled, open, toggle }) {
  const busy = !!(run && run.state === 'running');
  const bytes = busy || (run && run.last) ? run.last : d.dbc ? d.made : null;
  const why = run && !busy && run.reason;
  return html`<div style="border-top:1px solid var(--line)" id=${`send-${d.id}`}>
    <div class="li" style="border-top:0;flex-wrap:wrap">
      <button type="button" class="row grow" style="background:none;border:0;padding:0;text-align:left;cursor:pointer;color:inherit;flex:1 1 200px;gap:10px" aria-expanded=${open} onClick=${toggle}>
        <span class=${`chev ${open ? 'open' : ''}`}><${Icon} name="chevRight" size=${15} /></span>
        <span class="col grow" style="gap:1px;min-width:0"><span class="t ellipsis">${d.label || (d.idText ? `${t('ID')} ${d.idText.toUpperCase()}` : t('Nieuw bericht'))}</span>
          <span class="s ellipsis">${d.label && d.idText ? `${d.idText.toUpperCase()} · ` : ''}<span class="mono">${bytes ? hexBytes(bytes) : d.data.toUpperCase()}</span></span>
          <span class="s">${modeText(d)}</span></span>
      </button>
      ${run && html`<span class=${`small nowrap ${run.state === 'refused' ? 'c-crit' : busy ? 'c-ok' : 'muted'}`}>${STATE_TEXT()[run.state]} · <span class="num">${tn('{n} verstuurd', '{n} verstuurd', run.sent, { n: num(run.sent) })}</span></span>`}
      ${busy ? html`<${AsyncBtn} sm icon="stop" onClick=${stop}>${t('Stop')}<//>` : html`<${AsyncBtn} sm icon="send" disabled=${disabled} onClick=${start}>${d.mode === 'once' ? t('Zend') : t('Start')}<//>`}
      ${why && html`<div class=${`small ${run.state === 'refused' ? 'c-crit' : 'muted'}`} style="flex:1 0 100%" role=${run.state === 'refused' ? 'alert' : undefined}>${why}</div>`}
    </div>
    ${open && html`<${Editor} d=${d} set=${set} buses=${buses} />
      <div class="row wrap" style="gap:8px;padding:0 16px 14px"><${Btn} sm kind="ghost" icon="layers" onClick=${copy}>${t('Dupliceer')}<//><${Btn} sm kind="ghost" icon="trash" disabled=${busy} onClick=${remove}>${t('Verwijderen')}<//>
        ${busy && html`<span class="small muted">${t('Wijzigingen gelden na opnieuw starten.')}</span>`}</div>`}
  </div>`;
}
