// Measuring inside a control unit (XCP or CCP) with an A2L file. Reading only; on the tab with signal files of the CAN screen.
import { html, useState, useRef, useEffect } from '../../lib.js';
import { api, get, post, attempt } from '../../api.js';
import { Btn, AsyncBtn, Note, ErrorNote, Field, SearchInput } from '../../ui.js';
import { autoNum, num, parseIdHex } from '../../format.js';
import { t, tn } from '../../i18n.js';
import { BUSES, useStatus } from './buses.js';

const hex = (v) => (v == null ? '' : v.toString(16).toUpperCase());
export const MAX_PICKED = 40;

/** What the form sends, or the sentence that says what is wrong. */
export function startBody(f, picked) {
  const tx = parseIdHex(f.tx), rx = parseIdHex(f.rx);
  if (tx == null || rx == null) return { error: t('Vul de twee CAN-adressen in (hexadecimaal).') };
  if (!picked.length) return { error: t('Kies minstens één meetwaarde.') };
  return { body: { names: picked, protocol: f.protocol, mode: f.mode, tx, rx, extended: f.extended || tx > 0x7FF || rx > 0x7FF, bus: Number(f.bus) || 0,
    station: parseInt(f.station || '0', 16) || 0, event: Number(f.event) || 0 } };
}

function Pick({ picked, setPicked }) {
  const [q, setQ] = useState('');
  const [hits, setHits] = useState({ items: [], total: 0 });
  useEffect(() => {
    let alive = true;
    const id = setTimeout(() => get(`${BUSES}/measure/names?q=${encodeURIComponent(q)}`).then((r) => alive && setHits(r), (e) => console.debug('a2l', e.message)), 200);
    return () => { alive = false; clearTimeout(id); };
  }, [q]);
  const toggle = (n) => setPicked(picked.includes(n) ? picked.filter((x) => x !== n) : picked.concat(n).slice(0, MAX_PICKED));
  return html`<div class="col" style="gap:8px">
    ${picked.length > 0 && html`<div class="chips">${picked.map((n) => html`<button type="button" class="chip" key=${n} aria-label=${t('{name} niet meer meten', { name: n })} onClick=${() => toggle(n)}>${n} ×</button>`)}</div>`}
    <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Zoek een meetwaarde')} />
    <div class="list" style="max-height:260px;overflow:auto">${hits.items.map((m) => html`<label class="li" key=${m.name}><input type="checkbox" checked=${picked.includes(m.name)} onChange=${() => toggle(m.name)} />
      <span class="grow col" style="gap:0;min-width:0"><span class="t ellipsis mono">${m.name}</span><span class="s">${m.text}${m.unit ? ` (${m.unit})` : ''}</span></span></label>`)}</div>
    ${hits.total > hits.items.length && html`<span class="tiny faint">${t('{a} van {n} getoond. Typ een deel van de naam.', { a: hits.items.length, n: num(hits.total) })}</span>`}
  </div>`;
}

export function Measure() {
  const [d, setD] = useStatus('measure', 700);
  const [f, setF] = useState(null);
  const [picked, setPicked] = useState([]);
  const [wrong, setWrong] = useState(null);
  const fileRef = useRef(null);
  const set = (patch) => setF((old) => ({ ...old, ...patch }));
  const file = d && d.file;
  useEffect(() => {
    if (file) setF({ protocol: file.protocol || 'xcp', mode: 'list', tx: hex(file.tx), rx: hex(file.rx), extended: file.extended, bus: '0', station: hex(file.station || 0), event: String(file.events.length ? file.events[0].id : 0) });
    setPicked([]);
  }, [file && file.name, file && file.count]);
  const upload = async (e) => {
    const x = e.currentTarget.files && e.currentTarget.files[0];
    e.currentTarget.value = '';
    if (!x) return;
    const form = new FormData();
    form.append('file', x, x.name);
    const r = await attempt(() => api(`${BUSES}/measure/file`, { method: 'POST', form, timeout: 120000 }));
    if (r) setD(r);
  };
  const start = async () => {
    const r = startBody(f, picked);
    setWrong(r.error || null);
    if (r.error) return;
    const got = await attempt(() => post(`${BUSES}/measure/start`, r.body, { timeout: 120000 }));
    if (got) setD(got);
  };
  const stop = async () => { const r = await attempt(() => post(`${BUSES}/measure/stop`, {}, { timeout: 15000 })); if (r) setD(r); };
  if (!d) return html`<div class="prog ind"><i></i></div>`;
  const on = d.state !== 'off';
  return html`<div class="col" style="gap:12px">
    <p class="small muted" style="margin:0">${t('Voor wie aan een eigen of vrijgegeven module werkt. Het A2L-bestand van de maker zegt welke waarden erin zitten. AutoCAN leest alleen: het wijzigt niets en opent geen slot.')}</p>
    <div class="row wrap" style="gap:8px"><input type="file" accept=".a2l" class="sr" ref=${fileRef} onChange=${upload} aria-label=${t('A2L-bestand kiezen')} />
      <${Btn} sm icon="upload" disabled=${on} onClick=${() => fileRef.current && fileRef.current.click()}>${file ? t('Ander A2L-bestand') : t('A2L-bestand laden')}<//>
      ${file && html`<span class="small">${file.name}: ${tn('{n} meetwaarde', '{n} meetwaarden', file.count)}</span>`}</div>
    ${file && file.warnings.map((w) => html`<p class="tiny faint" style="margin:0" key=${w}>${w}</p>`)}
    ${file && f && !on && html`
      <${Pick} picked=${picked} setPicked=${setPicked} />
      <div class="form-grid">
        <${Field} label=${t('Protocol')}><select class="inp" value=${f.protocol} onChange=${(e) => set({ protocol: e.currentTarget.value })}><option value="xcp">XCP</option><option value="ccp">CCP</option></select><//>
        <${Field} label=${t('Vragen naar (hex)')}><input class="inp mono" value=${f.tx} onInput=${(e) => set({ tx: e.currentTarget.value })} spellcheck="false" /><//>
        <${Field} label=${t('Antwoord van (hex)')}><input class="inp mono" value=${f.rx} onInput=${(e) => set({ rx: e.currentTarget.value })} spellcheck="false" /><//>
        <${Field} label=${t('Bus')}><input class="inp mono" inputmode="numeric" value=${f.bus} onInput=${(e) => set({ bus: e.currentTarget.value })} /><//>
        ${f.protocol === 'ccp' && html`<${Field} label=${t('Stationsadres (hex)')}><input class="inp mono" value=${f.station} onInput=${(e) => set({ station: e.currentTarget.value })} /><//>`}
        <${Field} label=${t('Hoe meten')}><select class="inp" value=${f.mode} onChange=${(e) => set({ mode: e.currentTarget.value })}>
          <option value="list">${t('Snel: de module stuurt zelf')}</option><option value="ask">${t('Waarde per waarde vragen')}</option></select><//>
        ${f.mode === 'list' && html`<${Field} label=${t('Ritme')}>${file.events.length ? html`<select class="inp" value=${f.event} onChange=${(e) => set({ event: e.currentTarget.value })}>
            ${file.events.map((x) => html`<option value=${x.id}>${x.name}${x.ms && !/\d ?ms/.test(x.name) ? ` (${autoNum(x.ms)} ms)` : ''}</option>`)}</select>`
          : html`<input class="inp mono" inputmode="numeric" value=${f.event} onInput=${(e) => set({ event: e.currentTarget.value })} />`}<//>`}
      </div>
      ${wrong && html`<${Note} level="crit">${wrong}<//>`}
      <div><${AsyncBtn} sm kind="primary" icon="play" onClick=${start}>${t('Start meting')}<//></div>`}
    ${d.error && html`<${ErrorNote} error=${d.error} />`}
    ${on && html`<div class="row" style="gap:10px"><${AsyncBtn} sm icon="stop" onClick=${stop}>${t('Stop meting')}<//><span class="small muted">${t('{n} berichten ontvangen', { n: num(d.frames) })}</span></div>`}
    ${d.values.length > 0 && html`<table class="tbl small"><tbody>${d.values.map((v) => html`<tr key=${v.name}><td role="rowheader" class="mono" style="overflow-wrap:anywhere">${v.name}</td>
      <td class="num">${v.value == null ? t('onbekend') : typeof v.value === 'number' ? autoNum(v.value) : v.value} ${v.unit}</td></tr>`)}</tbody></table>
      <p class="tiny faint" style="margin:0">${t('Deze waarden staan ook bij de signalen voor tegels, grafieken, meldingen en scripts (xcp.naam).')}</p>`}
  </div>`;
}
