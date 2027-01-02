// Topologie (wiTECH-stijl): buses as lines, the gateway in the middle, every module a box with its status shape. Click = select
// (properties pane), double-click or Enter = open the module. A dense table shows the same data.
import { html, useState, useEffect, useRef } from '../../lib.js';
import { useStore } from '../../store.js';
import { useProps } from '../../shell/props.js';
import { t } from '../../i18n.js';
import { topologyLayout, hexId, MODULE_STATUS_NL, tm } from './model.js';
import { api, useGet, Sec, PageHead, StatusMark, ErrorLine, addr, fmtTime, go, enc, refreshTree } from './common.js';

const STATUS_NL = MODULE_STATUS_NL;
const ROLE_NL = {
  ecm: 'Motor', tcm: 'Versnellingsbak', abs: 'Remmen (ABS/ESC)', eps: 'Stuurbekrachtiging', epb: 'Parkeerrem', sas: 'Stuurhoeksensor', orc: 'Airbag',
  radar: 'Radar', camera: 'Camera', bcm: 'Carrosserie', ipc: 'Instrumenten', rfhub: 'Sleutelontvanger', hvac: 'Klimaat', radio: 'Radio', door: 'Deur',
  seat: 'Zetel', tpms: 'Bandenspanning', sgw: 'Gateway', immo: 'Startonderbreker', keyless: 'Sleutelloos', wcm: 'Draadloze module', peps: 'Sleutelloos starten', other: 'Overige',
};
const networkExplain = () => t('Dit is de kaart van de computers in de auto. Elke rechthoek is een module (een kleine computer, bv. voor de motor of de remmen). De lijnen zijn de kabels (bussen) waarover ze praten. In het midden zit de gateway: de poortwachter tussen de OBD-poort en de rest. De vorm voor elke naam zegt hoe het gaat: cirkel met vink = in orde, driehoek = foutcodes, achthoek = fout, slot = beveiligd, stippelcirkel = nog niet nagekeken. Klik een module aan voor details; dubbelklik om ze te openen.');
const statusLabel = (s) => tm(STATUS_NL, s, t('Onbekend'));

function moduleProps(m) {
  const id = m.ident || {};
  return {
    title: m.name,
    subtitle: `${m.short || ''}${addr(m) ? ` · ${addr(m)}` : ''}`,
    explain_nl: `${m.explain_nl || t('Een module is een kleine computer in de auto.')} ${m.critical
      ? t('Dit is een rijkritische module: AutoCAN leest ze uit, en past ze alleen aan via een gekeurd recept, bij stilstand en met jouw goedkeuring.')
      : t('Dit is een comfortmodule: coderen kan in Expert, altijd met back-up.')}`,
    groups: [
      { h: t('Module'), rows: [[t('Naam'), m.name], [t('Soort'), tm(ROLE_NL, m.role, t('Onbekend'))], [t('Rijkritisch'), m.critical ? t('ja') : t('nee')], [t('Status'), statusLabel(m.status)],
        [t('Foutcodes'), m.dtc_count == null ? t('onbekend') : String(m.dtc_count)]] },
      { h: t('Diagnose'), rows: [[t('Adres'), addr(m) || t('onbekend'), { mono: true }], [t('Adressering'), m.extended ? t('29 bit') : t('11 bit')], [t('Bus'), m.bus == null ? t('onbekend') : String(m.bus)]] },
      { h: t('Identificatie'), rows: [[t('Onderdeel'), id.part || t('onbekend'), { mono: true }], [t('Hardware'), id.hw || t('onbekend'), { mono: true }], [t('Software'), id.sw || t('onbekend'), { mono: true }], [t('Leverancier'), id.supplier || t('onbekend')]] },
    ],
    actions: [{ label: t('Openen'), kind: 'pri', onClick: () => go(`module?key=${enc(m.key)}&tab=ident`) }],
  };
}

function useScanJob(jobId) {
  const job = useStore(api.jobs, (j) => (jobId && j ? j[jobId] || null : null));
  return job;
}

export function TopologyScreen() {
  const topo = useGet('/api/v6/topology');
  const [view, setView] = useState('kaart');
  const [sel, setSel] = useState(null);
  const [jobId, setJobId] = useState(null);
  const [scanErr, setScanErr] = useState(null);
  const job = useScanJob(jobId);
  const data = topo.data;
  const modules = (data && data.modules) || [];
  const selMod = modules.find((m) => m.key === sel) || null;

  useEffect(() => {
    if (job && job.state && !['running', 'queued'].includes(job.state)) { setJobId(null); topo.reload(); refreshTree(); }
  }, [job && job.state]);

  const scan = async () => {
    setScanErr(null);
    try { const r = await api.post('/api/v6/topology/scan', {}); setJobId(r && r.job_id ? r.job_id : null); if (!r || !r.job_id) { topo.reload(); refreshTree(); } } catch (e) { setScanErr(e); }
  };
  const open = (m) => go(`module?key=${enc(m.key)}&tab=ident`);

  useProps(selMod ? moduleProps(selMod) : {
    title: '', explain_nl: networkExplain(),
  }, [selMod && selMod.key, selMod && selMod.status, data && data.scanned_at, modules.length]);

  const scanning = !!jobId;
  const dtcTotal = modules.some((m) => m.dtc_count != null) ? modules.reduce((n, m) => n + (m.dtc_count || 0), 0) : null;      // null: nobody asked the modules yet
  const head = html`<${PageHead} title=${t('Topologie')} sub=${t('Alle modules van je auto en via welke bus ze praten. Kies een module om ze te openen.')} /><${Sec} right=${html`<span>${data && data.scanned_at ? t('Gescand {tijd}', { tijd: fmtTime(data.scanned_at) }) : t('Nog niet gescand')}</span>`}>
    <span>${dtcTotal == null ? t('{modules} modules · {bussen} bussen · foutcodes per module nog niet gelezen', { modules: modules.length, bussen: data && data.buses ? data.buses.length : 0 }) : t('{modules} modules · {bussen} bussen · {codes} foutcodes', { modules: modules.length, bussen: data && data.buses ? data.buses.length : 0, codes: dtcTotal })}</span></${Sec}>`;
  const toolbar = html`<div class="b-toolbar">
    <div class="b-tabs" role="tablist" aria-label=${t('Weergave')}>
      <button role="tab" aria-selected=${view === 'kaart'} onClick=${() => setView('kaart')}>${t('Kaart')}</button>
      <button role="tab" aria-selected=${view === 'tabel'} onClick=${() => setView('tabel')}>${t('Tabel')}</button>
    </div>
    <span class="sp"></span>
    ${scanning ? html`<span class="v6-progress" role="status"><${StatusMark} kind="run" label=${t('Bezig')} size=${11} /> ${job && job.step ? job.step : t('Scan loopt')}${job && Number.isFinite(job.progress) ? ` · ${Math.round(job.progress * 100)} %` : ''}</span>` : null}
    <button class="b-btn pri" disabled=${scanning} onClick=${scan}>${t('Diepe scan')}</button>
  </div>`;

  let body;
  if (topo.loading && !data) body = html`<div class="b-empty">${t('Netwerk laden…')}</div>`;
  else if (!modules.length) body = html`<div class="b-empty"><p><b>${t('Nog geen modules.')}</b></p><p>${t('Verbind de adapter met de auto en kies')} <b>${t('Diepe scan')}</b>. ${t('Daarna verschijnt hier elke module met haar status.')}</p></div>`;
  else if (view === 'tabel') body = html`<${Table} modules=${modules} buses=${data.buses || []} sel=${sel} onSel=${setSel} onOpen=${open} />`;
  else body = html`<${NetMap} data=${data} sel=${sel} onSel=${setSel} onOpen=${open} />`;

  return html`<section class="v6 v6-topo">${head}${toolbar}<${ErrorLine} err=${topo.err || scanErr} />${body}</section>`;
}

function NetMap({ data, sel, onSel, onOpen }) {
  const L = topologyLayout(data.modules, data.buses);
  const byKey = new Map(data.modules.map((m) => [m.key, m]));
  const gw = L.gateway.key ? byKey.get(L.gateway.key) : null;
  const gwState = (data.gateway && data.gateway.state) || null;
  const key = (m) => (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); onOpen(m); } else if (ev.key === ' ') { ev.preventDefault(); onSel(m.key); } };
  // The whole map fits the pane when it can; below 72 % the names get too small to read, so then it scrolls.
  const wrap = useRef(null);
  const [fit, setFit] = useState(1);
  useEffect(() => {
    if (!wrap.current || typeof ResizeObserver === 'undefined') return undefined;
    let raf = 0;         // after the frame: resizing inside the callback would make the observer fire on itself
    const ro = new ResizeObserver(([e]) => { const w = e.contentRect.width; cancelAnimationFrame(raf); raf = requestAnimationFrame(() => setFit(Math.max(0.72, Math.min(1, w / L.width)))); });
    ro.observe(wrap.current);
    return () => { cancelAnimationFrame(raf); ro.disconnect(); };
  }, [L.width]);
  return html`<div class="b-scroll v6-map-wrap" ref=${wrap}>
    <div class="v6-map" style=${`width:${L.width}px;height:${L.height}px;zoom:${fit.toFixed(3)}`} role="group" aria-label=${t('Netwerkkaart')}>
      <svg class="v6-map-lines" width=${L.width} height=${L.height} aria-hidden="true">
        ${L.buses.map((b) => html`<g key=${b.index}><line x1=${b.x1} y1=${b.y} x2=${b.x2} y2=${b.y} /><text x=${b.x1 + 2} y=${b.y - 4}>${b.name}</text></g>`)}
        ${L.nodes.map((n) => { const busY = L.buses.find((b) => b.index === n.bus).y; const cx = n.x + n.w / 2; const y1 = n.y + n.h <= busY ? n.y + n.h : n.y;
          return html`<line key=${`s${n.key}`} class="stub" x1=${cx} y1=${y1} x2=${cx} y2=${busY} />`; })}
      </svg>
      <button class=${`v6-gw${gw && sel === gw.key ? ' on' : ''}`} style=${`left:${L.gateway.x}px;top:${L.gateway.y}px;width:${L.gateway.w}px;height:${L.gateway.h}px`}
        onClick=${() => gw && onSel(gw.key)} onDblClick=${() => gw && onOpen(gw)} onKeyDown=${gw ? key(gw) : undefined} disabled=${!gw}
        aria-label=${gwState ? t('Gateway, {state}', { state: gwState }) : t('Gateway')}>
        <${StatusMark} kind=${gw ? gw.status : 'unknown'} label=${gw ? t('Gateway') : t('Geen gateway gezien')} size=${14} />
        <b>${gw ? gw.short || 'SGW' : t('Gateway')}</b>
        <span class="mono">${gw ? hexId(gw.tx_id) : '?'}</span>
        <span class="d">${(data.gateway && data.gateway.label_nl) || (gw ? '' : t('niet gezien'))}</span>
      </button>
      ${L.nodes.map((n) => { const m = byKey.get(n.key); return html`<button key=${n.key} class=${`v6-node s-${m.status}${sel === m.key ? ' on' : ''}${m.critical ? ' crit' : ''}`}
        style=${`left:${n.x}px;top:${n.y}px;width:${n.w}px;height:${n.h}px`} aria-pressed=${sel === m.key}
        aria-label=${m.dtc_count ? t('{name}, {status}, {n} foutcodes', { name: m.name, status: tm(STATUS_NL, m.status, t('onbekend')), n: m.dtc_count }) : t('{name}, {status}', { name: m.name, status: tm(STATUS_NL, m.status, t('onbekend')) })}
        onClick=${() => onSel(m.key)} onDblClick=${() => onOpen(m)} onKeyDown=${key(m)}>
        <span class="r1"><${StatusMark} kind=${m.status} label=${statusLabel(m.status)} size=${12} /><b>${m.short || m.name}</b>${m.dtc_count ? html`<span class="n num">${m.dtc_count}</span>` : null}</span>
        <span class="r2"><span class="nm">${m.name}</span><span class="mono">${hexId(m.tx_id)}</span></span>
      </button>`; })}
    </div>
  </div>`;
}

function Table({ modules, buses, sel, onSel, onOpen }) {
  const busName = (i) => { const b = buses.find((x) => x.index === i); return b ? b.name : (i == null ? '' : String(i)); };
  return html`<div class="b-scroll"><table class="b-t">
    <thead><tr><th></th><th>${t('Module')}</th><th>${t('Kort')}</th><th>${t('Adres (tx → rx)')}</th><th>${t('Bus')}</th><th>${t('Hardware')}</th><th>${t('Software')}</th><th>${t('Rijkritisch')}</th><th class="r">${t('Foutcodes')}</th></tr></thead>
    <tbody>${modules.map((m) => html`<tr key=${m.key} class=${sel === m.key ? 'on' : ''} tabindex="0" aria-selected=${sel === m.key}
      onClick=${() => onSel(m.key)} onDblClick=${() => onOpen(m)} onKeyDown=${(e) => { if (e.key === 'Enter') onOpen(m); }}>
      <td><${StatusMark} kind=${m.status} label=${statusLabel(m.status)} size=${12} /></td>
      <td>${m.name}</td><td class="m">${m.short}</td><td class="m">${addr(m)}</td><td class="d">${busName(m.bus)}</td>
      <td class="d">${(m.ident && m.ident.hw) || ''}</td><td class="m">${(m.ident && m.ident.sw) || ''}</td><td class="d">${m.critical ? t('ja') : t('nee')}</td>
      <td class="r m">${m.dtc_count == null ? '·' : m.dtc_count}</td></tr>`)}</tbody>
  </table></div>`;
}
