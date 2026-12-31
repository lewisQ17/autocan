// Tunen > Bestanden: files that tuners exchange. Intel HEX, Motorola S-record and raw .bin/.ori in and out, splitting a multi-region
// image (CAL + ASW) and combining the parts again, and several RomRaider/ECUFlash definition files at once (an include in another file).
// The backend decides and checks (record checksums, gaps, overlaps); nothing here has been tested on a real ECU.
import { html, useState } from '../../../lib.js';
import { Card, Btn, AsyncBtn, Note, Field } from '../../../ui.js';
import { api, UI_HEADER, ApiError } from '../../../api.js';
import { saveBlob } from '../../../widgets.js';
import { PickFile } from '../../export.js';
import { T, toast, errText, refreshTune } from '../common.js';

import { PRO_FORMATS } from '../../../names.js';
import { t, tn } from '../../../i18n.js';
const { FORMAT_NAMES, TXT } = PRO_FORMATS;
// Names live here until they live in names.js.

function uiToken() { try { return document.querySelector('meta[name="autocan-ui-token"]')?.content || '1'; } catch { return '1'; } }
const num = (s) => (String(s || '').trim() === '' ? undefined : String(s).trim());

function ImportCard({ onDone }) {
  const [o, setO] = useState({ base_address: '', fill: '255', size: '' });
  const [pre, setPre] = useState(null);
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const body = (f) => { const d = new FormData(); d.append('file', f); for (const k of ['base_address', 'fill', 'size']) if (num(o[k])) d.append(k, num(o[k])); d.append('label', f.name); return d; };
  const look = async (f) => {
    setFile(f); setPre(null); setBusy(true);
    try { const d = new FormData(); d.append('file', f); setPre(await api('/api/tune/formats/sniff', { method: 'POST', form: d, timeout: 60000 })); }
    catch (e) { setPre({ error: errText(e) }); } finally { setBusy(false); }
  };
  const doImport = async () => { const r = await api('/api/tune/formats/import', { method: 'POST', form: body(file), timeout: 120000 }); toast('ok', t('Beeld ingelezen ({n} bytes).', { n: r.size })); refreshTune(); onDone && onDone(r); };
  return html`<${Card} title=${t(TXT.title)} icon="upload" sub=${t(TXT.sub)} id="tn-fmt-import">
    <div class="stack" data-tune-formats>
      <${Note} level="info">${t(TXT.proprietary)}<//>
      <div class="row wrap" style="gap:10px"><${PickFile} accept=".bin,.ori,.hex,.ihex,.s19,.s28,.s37,.srec,.mot,.vbf,.odx,.odx-f,.pdx" busy=${busy} onFile=${look}>${t('Bestand kiezen')}<//>${file && html`<span class="small muted">${file.name}</span>`}</div>
      ${pre && pre.error && html`<${Note} level="crit">${pre.error}<//>`}
      ${pre && !pre.error && html`<p class="small" style="margin:0" data-fmt-preview>${FORMAT_NAMES[pre.format] ? t(FORMAT_NAMES[pre.format]) : String(pre.format).toUpperCase()}: ${t('{n} bytes', { n: pre.bytes })}${pre.runs ? `, ${t('{n} blokken, adressen {lo} tot {hi}', { n: pre.runs, lo: `0x${pre.low.toString(16).toUpperCase()}`, hi: `0x${pre.high.toString(16).toUpperCase()}` })}` : ''}${pre.gap_count ? `, ${tn('{n} gat ({b} bytes worden opgevuld)', '{n} gaten ({b} bytes worden opgevuld)', pre.gap_count, { b: pre.filled_bytes })}` : ''}.${(pre.notes || []).map((n) => ` ${n}`).join('')}</p>`}
      ${pre && !pre.error && pre.format !== 'bin' && html`<div class="grid" style="gap:8px">
        <${Field} label=${t(TXT.base)} hint=${t(TXT.baseHint)}><input class="inp" value=${o.base_address} onInput=${(e) => setO({ ...o, base_address: e.currentTarget.value })} /><//>
        <${Field} label=${t(TXT.fill)}><input class="inp" inputmode="numeric" value=${o.fill} onInput=${(e) => setO({ ...o, fill: e.currentTarget.value })} /><//>
        <${Field} label=${t(TXT.size)}><input class="inp" inputmode="numeric" value=${o.size} onInput=${(e) => setO({ ...o, size: e.currentTarget.value })} /><//></div>`}
      ${pre && !pre.error && html`<div><${AsyncBtn} kind="primary" onClick=${doImport}>${t('Als beeld inlezen')}<//></div>`}
    </div>
  <//>`;
}

function ExportCard({ image }) {
  const [fmt, setFmt] = useState('ihex');
  const [base, setBase] = useState('0');
  if (!image) return null;
  const go = async () => {
    const q = new URLSearchParams({ fmt, base: base || '0' });
    const res = await fetch(`/api/tune/formats/export/${encodeURIComponent(image.id)}?${q}`, { cache: 'no-store', headers: { [UI_HEADER]: uiToken() } });
    if (!res.ok) { let m = t('Exporteren lukte niet (fout {status}).', { status: res.status }); try { const j = JSON.parse(await res.text()); if (typeof j.error === 'string') m = j.error; } catch { /* generic */ } throw new ApiError(m, 'internal', res.status); }
    const named = /filename="?([^";]+)"?/.exec(res.headers.get('Content-Disposition') || '');
    saveBlob(await res.blob(), named ? named[1] : `beeld.${fmt}`);
  };
  return html`<${Card} title=${t('Beeld exporteren')} icon="download" sub=${image.label || String(image.id || '').slice(0, 8)} id="tn-fmt-export">
    <div class="row wrap" style="gap:10px;align-items:flex-end">
      <${Field} label=${t('Formaat')}><select class="inp" value=${fmt} onChange=${(e) => setFmt(e.currentTarget.value)}>${Object.entries(FORMAT_NAMES).map(([k, v]) => html`<option key=${k} value=${k}>${t(v)}</option>`)}</select><//>
      ${!['bin', 'ori'].includes(fmt) && html`<${Field} label=${t(TXT.base)}><input class="inp" value=${base} onInput=${(e) => setBase(e.currentTarget.value)} /><//>`}
      <${AsyncBtn} onClick=${go}>${t('Downloaden')}<//>
    </div>
  <//>`;
}

function DefsCard() {
  const [files, setFiles] = useState([]);
  const [romId, setRomId] = useState('');
  const [res, setRes] = useState(null);
  const send = async () => {
    const d = new FormData(); files.forEach((f) => d.append('file', f)); if (romId.trim()) d.append('rom_id', romId.trim());
    const r = await api('/api/tune/formats/defs', { method: 'POST', form: d, timeout: 120000 }); setRes(r); refreshTune(); toast('ok', t('Definities samengevoegd.'));
  };
  return html`<${Card} title=${t('Meerdere definitiebestanden samen')} icon="upload" sub=${t('RomRaider/ECUFlash: het basisbestand staat apart')} id="tn-fmt-defs">
    <div class="stack">
      <p class="small muted" style="margin:0">${t('Kies alle XML-bestanden tegelijk (het bestand van je auto en het basisbestand waarnaar het verwijst met include). AutoCAN koppelt ze via de xmlid.')}</p>
      <div class="row wrap" style="gap:10px"><${PickFile} accept=".xml" onFile=${(f) => setFiles([...files, f])}>${t('Bestand toevoegen')}<//>${files.map((f) => html`<span key=${f.name} class="small muted">${f.name}</span>`)}</div>
      <${Field} label=${t('ROM (xmlid, leeg = automatisch)')}><input class="inp" value=${romId} onInput=${(e) => setRomId(e.currentTarget.value)} /><//>
      <div><${AsyncBtn} kind="primary" disabled=${!files.length} onClick=${send}>${t('Samenvoegen en inlezen')}<//></div>
      ${res && html`<${Note} level="info" title=${`${res.tables} kaarten ingelezen`}>${[...(res.merge_notes || []), ...(res.merge_warnings || []).slice(1, 6)].join(' ')}<//>`}
    </div>
  <//>`;
}

function RegionsCard({ image }) {
  const [rows, setRows] = useState([{ name: 'CAL', start: '0', size: '' }]);
  const [res, setRes] = useState(null);
  if (!image) return null;
  const regions = () => rows.map((r) => ({ name: r.name, start: Number(r.start), size: Number(r.size) }));
  const call = async (store) => { const r = await api('/api/tune/formats/split', { method: 'POST', body: { image: image.id, regions: regions(), store }, timeout: 60000 }); setRes(r); if (store) { refreshTune(); toast('ok', t('Gebieden opgeslagen als beelden.')); } };
  const set = (i, k, v) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  return html`<${Card} title=${t('Beeld in gebieden splitsen')} icon="layers" sub=${t('Bijvoorbeeld CAL en ASW apart')} id="tn-fmt-regions">
    <div class="stack">
      ${rows.map((r, i) => html`<div key=${i} class="row wrap" style="gap:8px"><input class="inp" aria-label=${t('Naam')} value=${r.name} onInput=${(e) => set(i, 'name', e.currentTarget.value)} />
        <input class="inp" aria-label=${t('Start (byte)')} inputmode="numeric" value=${r.start} onInput=${(e) => set(i, 'start', e.currentTarget.value)} />
        <input class="inp" aria-label=${t('Grootte (bytes)')} inputmode="numeric" value=${r.size} onInput=${(e) => set(i, 'size', e.currentTarget.value)} /></div>`)}
      <div class="row" style="gap:8px"><${Btn} sm onClick=${() => setRows([...rows, { name: t('Gebied {n}', { n: rows.length + 1 }), start: '', size: '' }])}>${t('Gebied toevoegen')}<//>
        <${AsyncBtn} onClick=${() => call(false)}>${t('Bekijken')}<//><${AsyncBtn} kind="primary" onClick=${() => call(true)}>${t('Opslaan als beelden')}<//></div>
      ${res && html`<ul class="small" style="margin:0">${(res.items || []).map((it) => html`<li key=${it.name}>${t('{naam}: {n} bytes vanaf {start}', { naam: it.name, n: it.size, start: it.start })}${res.stored ? ` ${t('(opgeslagen)')}` : ''}</li>`)}</ul>`}
    </div>
  <//>`;
}

export default function FormatsPro({ image: given, onImported }) {
  const image = typeof given === 'string' ? { id: given } : given || null;   // an id alone still works (older callers)
  return html`<div class="stack" data-tune-pro-formats>
    <${ImportCard} onDone=${onImported} /><${ExportCard} image=${image} /><${RegionsCard} image=${image} /><${DefsCard} />
  </div>`;
}
