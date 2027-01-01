// Under the conversations of the CAN screen: reading one value of a CANopen device, old trucks (J1708) and a sensor wire (SENT).
import { html, useState, useRef, useEffect } from '../../lib.js';
import { api, get, post, attempt } from '../../api.js';
import { Btn, AsyncBtn, Note, ErrorNote, Field, Empty, Disclosure } from '../../ui.js';
import { autoNum, num, hexBytes } from '../../format.js';
import { t, tn } from '../../i18n.js';
import { Charts } from '../analyse/chart.js';
import { idText } from '../analyse/pure.js';
import { BUSES, useStatus, kindText } from './buses.js';

function FileBtn({ accept, label, path, onData, children }) {
  const ref = useRef(null);
  const [busy, setBusy] = useState(false);
  const pick = async (e) => {
    const f = e.currentTarget.files && e.currentTarget.files[0];
    e.currentTarget.value = '';
    if (!f) return;
    const form = new FormData();
    form.append('file', f, f.name);
    setBusy(true);
    const r = await attempt(() => api(`${BUSES}/${path}`, { method: 'POST', form, timeout: 120000 }));
    setBusy(false);
    if (r) onData(r);
  };
  return html`<input type="file" class="sr" accept=${accept} ref=${ref} onChange=${pick} aria-label=${label} /><${Btn} sm icon="upload" busy=${busy} onClick=${() => ref.current && ref.current.click()}>${children}<//>`;
}

/** "1018.02" -> [0x1018, 2]; without a dot the second number is 0. */
export function parseObject(text) {
  const m = /^\s*(?:0x)?([0-9a-f]{1,4})(?:[.:\s]+(?:0x)?([0-9a-f]{1,2}))?\s*$/i.exec(text);
  return m ? [parseInt(m[1], 16), parseInt(m[2] || '0', 16)] : null;
}

export function CanopenRead() {
  const [live] = useStatus('live', 3000);
  const [f, setF] = useState({ node: '', object: '1008' });
  const [out, setOut] = useState([]);
  const nets = (live && live.canopen) || [];
  if (!nets.length) return null;
  const nodes = nets.flatMap((b) => b.nodes.map((n) => ({ ...n, bus: b.bus, key: `${b.bus}:${n.node}` })));
  const chosen = nodes.find((n) => n.key === f.node) || nodes[0], at = parseObject(f.object);
  const read = async () => {
    const r = await attempt(() => post(`${BUSES}/canopen/read`, { bus: chosen.bus, node: chosen.node, index: at[0], sub: at[1] }, { timeout: 60000 }));
    if (r) setOut([r, ...out].slice(0, 20));
  };
  return html`<section class="card"><div class="ch"><h2>${t('Machine of toestel (CANopen)')}</h2></div><div class="col" style="gap:12px">
    <ul class="small" style="margin:0">${nodes.map((n) => html`<li key=${n.key}>${t('Toestel {n}: {s}', { n: n.node, s: n.state })}</li>`)}</ul>
    <form class="row wrap" style="gap:8px;align-items:flex-end" onSubmit=${(e) => e.preventDefault()}>
      <${Field} label=${t('Toestel')}><select class="inp" value=${chosen.key} onChange=${(e) => setF({ ...f, node: e.currentTarget.value })}>${nodes.map((n) => html`<option value=${n.key}>${n.node}</option>`)}</select><//>
      <${Field} label=${t('Gegeven (hex, bv. 1018.01)')}><input class="inp mono" value=${f.object} onInput=${(e) => setF({ ...f, object: e.currentTarget.value })} spellcheck="false" /><//>
      <${AsyncBtn} sm disabled=${!at} onClick=${read}>${t('Lees waarde')}<//></form>
    ${out.length > 0 && html`<table class="tbl small"><tbody>${out.map((r, i) => html`<tr key=${i}><td role="rowheader">${r.node}: ${r.name}</td><td style="overflow-wrap:anywhere">${r.text}</td></tr>`)}</tbody></table>`}
    <p class="tiny faint" style="margin:0">${t('AutoCAN vraagt alleen waarden op. Schrijven naar een toestel doet het niet.')}</p></div></section>`;
}

export function TruckModules({ d }) {
  return html`<div class="col" style="gap:10px">
    ${d.vin && html`<div class="small">${t('Chassisnummer')}: <b class="mono">${d.vin}</b></div>`}
    ${d.modules.map((m) => html`<div key=${m.mid}><b class="small">${m.name_nl || t('Module {n}', { n: m.mid })}</b>
      ${m.faults && (m.faults.length ? html`<ul class="small" style="margin:0">${m.faults.map((x, i) => html`<li key=${i}>${x.active ? t('Actieve storing') : t('Oude storing')}: ${x.kind} ${x.id} FMI ${x.fmi}${x.label_nl ? `, ${x.label_nl}` : ''}${x.fmi_nl ? `, ${x.fmi_nl}` : ''}</li>`)}</ul>` : html`<div class="small muted">${t('Geen storingen.')}</div>`)}
      ${m.values.length > 0 && html`<table class="tbl small"><tbody>${m.values.map((v) => html`<tr key=${v.pid}><td role="rowheader">${v.label_nl || `PID ${v.pid}`}</td>
        <td class="num" style="overflow-wrap:anywhere">${v.value == null ? v.text : `${autoNum(v.value)} ${v.unit}`}</td></tr>`)}</tbody></table>`}</div>`)}
    <div class="tiny faint">${tn('{n} bericht gelezen', '{n} berichten gelezen', d.count)}${d.bad ? `, ${t('{n} onleesbaar', { n: num(d.bad) })}` : ''}</div></div>`;
}

function OldTruck() {
  const [live, setLive] = useStatus('j1708', 1500);
  const [file, setFile] = useState(null);
  const [ports, setPorts] = useState(null);
  const [port, setPort] = useState('');
  const on = live && live.running;
  const look = async () => { const r = await attempt(() => get(`${BUSES}/j1708/ports`)); if (r) { setPorts(r.ports); setPort(r.ports.length ? r.ports[0].path : ''); } };
  const act = async (what, body) => { const r = await attempt(() => post(`${BUSES}/j1708/${what}`, body)); if (r) { setLive(r); setFile(null); } };
  return html`<div class="col" style="gap:12px">
    <p class="small muted" style="margin:0">${t('Vrachtwagens en bussen van voor ongeveer 2005 praten over twee draden naast of in plaats van CAN. Open een logbestand, of lees mee met een gewone USB-naar-RS485-adapter (A op pin F, B op pin G van de ronde stekker). AutoCAN luistert alleen.')}</p>
    <div class="row wrap" style="gap:8px"><${FileBtn} accept=".txt,.log,.csv" label=${t('Logbestand kiezen')} path="j1708/file" onData=${setFile}>${t('Logbestand openen')}<//>
      ${on ? html`<${AsyncBtn} sm icon="stop" onClick=${() => act('stop', {})}>${t('Stop')}<//><span class="small mono">${live.port}</span>`
        : ports === null ? html`<${AsyncBtn} sm onClick=${look}>${t('Adapter kiezen')}<//>`
          : ports.length ? html`<select class="inp" style="width:auto;max-width:100%" aria-label=${t('Poort')} value=${port} onChange=${(e) => setPort(e.currentTarget.value)}>${ports.map((p) => html`<option value=${p.path}>${p.text}</option>`)}</select>
              <${AsyncBtn} sm icon="play" onClick=${() => act('start', { port })}>${t('Meelezen')}<//>`
            : html`<span class="small muted">${t('Geen seriële poort gevonden.')}</span>`}</div>
    ${live && live.error && html`<${ErrorNote} error=${live.error} />`}
    ${file ? html`<b class="small">${file.name}</b>${!file.checked && html`<${Note} level="info">${t('De controlebyte ontbreekt in dit bestand. Een leesfout valt dus niet op.')}<//>`}<${TruckModules} d=${file} />`
      : live && live.count ? html`<${TruckModules} d=${live} />${live.raw.length > 0 && html`<${Disclosure} summary=${t('Laatste berichten')}><div class="mono small">${live.raw.slice(-12).map((r, i) => html`<div key=${i}>${hexBytes(r.d)}</div>`)}</div><//>`}`
        : on ? html`<${Empty} icon="wave" title=${t('Nog niets gehoord')}>${t('Staat het contact aan? Draai anders de twee draden om.')}<//>` : null}
  </div>`;
}

/** LIN and FlexRay frames of an ASC log, with the names and values of a loaded LDF or FIBEX. */
function BusLog() {
  const [d, setD] = useState(null);
  const [lines, setLines] = useState([]);
  const [zoom, setZoom] = useState(null);
  const show = (r) => { setD(r); setLines([]); setZoom(null); };
  useEffect(() => { get(`${BUSES}/log`).then((r) => r.name && show(r), (e) => console.debug('log', e.message)); }, []);
  const add = async (r, s) => {
    const got = await attempt(() => get(`${BUSES}/log/line?row=${r.row}&signal=${encodeURIComponent(s.name)}`, { timeout: 60000 }));
    if (got) setLines([...lines, { ...got, id: r.id, bus: r.bus, title: `${r.name || idText(r.id)} · ${s.name}` }].slice(-8));
  };
  const end = Math.max(0.001, ...lines.flatMap((x) => x.t.slice(-1)));
  return html`<div class="col" style="gap:12px">
    <p class="small muted" style="margin:0">${t('Deuren, ruiten en stoelen praten vaak over LIN, en sommige auto\'s hebben ook FlexRay. Open een logbestand (.asc) van een adapter die dat kan opnemen. Laad bij DBC het LDF- of FIBEX-bestand, dan krijgen de berichten namen en waarden.')}</p>
    <div class="row wrap" style="gap:8px"><${FileBtn} accept=".asc,.txt" label=${t('ASC-bestand kiezen')} path="log" onData=${show}>${t('ASC openen')}<//>
      ${d && html`<span class="small">${d.name}: ${tn('{n} bericht gelezen', '{n} berichten gelezen', d.count)}</span>`}</div>
    ${d && html`<div style="overflow-x:auto;max-height:420px"><table class="tbl small"><thead><tr><th>${t('Bericht')}</th><th>${t('Waarden')}</th></tr></thead><tbody>${d.rows.map((r) => html`<tr key=${r.row}>
      <td><span class="mono">${idText(r.id)}</span> ${r.name || ''}<div class="tiny faint">${kindText(r)}${r.channel ? ` ${r.channel}` : ''} · ${num(r.count)}×${r.ms != null ? ` · ${autoNum(r.ms)} ms` : ''}</div>
        ${r.bad > 0 && html`<div class="tiny c-warn">${t('{n} met een fout', { n: num(r.bad) })}</div>`}</td>
      <td>${r.signals.length ? r.signals.map((s) => html`<div key=${s.name} style="overflow-wrap:anywhere">${s.graph ? html`<button type="button" class="btn sm ghost" style="white-space:normal;text-align:left;height:auto;padding-left:0" title=${t('Toon als grafiek')} onClick=${() => add(r, s)}>${s.name}: ${s.text}</button>` : `${s.name}: ${s.text}`}</div>`)
        : html`<span class="mono">${hexBytes(r.data)}</span>`}</td></tr>`)}</tbody></table></div>`}
    ${lines.length > 0 && html`<${Charts} series=${lines} t0=${zoom ? zoom[0] : 0} t1=${zoom ? zoom[1] : end} onZoom=${(a, b) => setZoom([a, b])} onRemove=${(i) => setLines(lines.filter((_, k) => k !== i))} />
      ${zoom && html`<div><${Btn} sm onClick=${() => setZoom(null)}>${t('Hele opname')}<//></div>`}`}
  </div>`;
}

function Sent() {
  const [d, setD] = useState(null);
  const [zoom, setZoom] = useState(null);
  const end = d && d.t.length ? d.t[d.t.length - 1] : 1;
  const series = d ? [{ label: t('Signaal 1'), title: t('Signaal 1'), unit: '', t: d.t, v: d.a }].concat(d.nibbles === 6 ? [{ label: t('Signaal 2'), title: t('Signaal 2'), unit: '', t: d.t, v: d.b }] : []) : [];
  return html`<div class="col" style="gap:12px">
    <p class="small muted" style="margin:0">${t('Druk-, stand- en luchtmassasensoren sturen vaak een SENT-signaal over een draad. Open een CSV van een logic analyser of scope: eerst de tijd in seconden, dan het niveau.')}</p>
    <div class="row wrap" style="gap:8px"><${FileBtn} accept=".csv,.txt" label=${t('CSV-bestand kiezen')} path="sent" onData=${(r) => { setD(r); setZoom(null); }}>${t('CSV openen')}<//>
      ${d && html`<a class="btn sm" href=${`${BUSES}/sent.csv`} download="sent.csv">${t('Waarden downloaden')}</a>`}</div>
    ${d && html`<div class="small">${t('{n} berichten, 1 tik duurt {u} µs', { n: num(d.count), u: autoNum(d.tick_us) })}${d.bad ? html`, <span class="c-warn">${t('{n} met een fout', { n: num(d.bad) })}</span>` : ''}</div>
      ${d.t.length > 1 && html`<${Charts} series=${series} t0=${zoom ? zoom[0] : 0} t1=${zoom ? zoom[1] : end} onZoom=${(a, b) => setZoom([a, b])} onRemove=${() => setD(null)} />`}
      ${zoom && html`<div><${Btn} sm onClick=${() => setZoom(null)}>${t('Hele opname')}<//></div>`}
      <p class="tiny faint" style="margin:0">${t('Dit zijn ruwe getallen van 0 tot 4095. Wat ze betekenen, staat in het blad van de sensor.')}</p>
      ${d.slow.length > 0 && html`<${Disclosure} summary=${t('Extra gegevens van de sensor')}><table class="tbl small"><tbody>${[...new Map(d.slow.map((x) => [x.id, x.value]))].map(([id, v]) => html`<tr key=${id}><td role="rowheader">${t('Nummer {n}', { n: id })}</td><td class="num">${v}</td></tr>`)}</tbody></table><//>`}`}
  </div>`;
}

export function OtherLines() {
  return html`<div class="card col" style="gap:14px">
    <${Disclosure} summary=${t('LIN of FlexRay uit een logbestand')}><${BusLog} /><//>
    <${Disclosure} summary=${t('Oude vrachtwagen of bus (J1708)')}><${OldTruck} /><//>
    <${Disclosure} summary=${t('Sensorsignaal uit een meetbestand (SENT)')}><${Sent} /><//></div>`;
}
