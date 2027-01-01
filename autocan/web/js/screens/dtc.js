// Screen 3 — Foutcodes: grouped codes with explanations, freeze frame, KB search, clear (confirmed).
import { html, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { appState, vehicle, dtcStore, refreshDtcs, setDtcs, get, post, toast, errText, attempt } from '../api.js';
import { Card, Btn, AsyncBtn, Status, Empty, Note, ErrorNote, Seg, SearchInput, Dialog, Disclosure } from '../ui.js';
import { DTC_KIND, SEVERITY_TEXT, levelClass, ago, num, makeOf, sgwMake } from '../format.js';
import { useExpert, ExportButton, useNotMeaning } from '../widgets.js';
import { SgwNote, useSgw } from '../sgw.js';
import { DRIVE, loadAdvice, DriveVerdictCard } from '../verdict.js';
import { useHashParam, setHashParam } from '../nav.js';
import { zoneOfCode, zoneById } from '../zones.js';
import { lazyScreen } from './tabs.js';
import { openHelp } from '../help.js';
import { trText } from '../i18n-server.js';
import { t } from '../i18n.js';
import { WorkshopCard } from './obdx/workshop.js';
import { TruckCard } from './obdx/truck.js';
import { ComplaintPanel, FlowForCode } from './v9/knowledge_flow.js';
import { WiringHelp } from './v9/knowledge_help.js';

const SEV_ICON = { info: 'info', 'let op': 'alert', ernstig: 'octagon' };

// ---------------------------------------------------------------- "Kan ik rijden?" (GET /api/dtc/{code}/advice)
const RELATION = () => ({
  oorzaak: t('is waarschijnlijk de oorzaak van deze code'),
  gevolg: t('is waarschijnlijk een gevolg van deze code'),
  kan_oorzaak_zijn: t('kan een gevolg van deze code zijn'),
  kan_gevolg_zijn: t('kan de oorzaak van deze code zijn'),
});
function DriveAdvice({ code }) {
  const [state, setState] = useState({ loading: true, a: null, failed: false });
  useEffect(() => {
    let alive = true;
    loadAdvice(code).then((a) => { if (alive) setState({ loading: false, a, failed: false }); },
      (e) => { console.warn('advies niet geladen', code, e.message); if (alive) setState({ loading: false, a: null, failed: true }); });
    return () => { alive = false; };
  }, [code]);
  if (state.loading) return html`<div><h4>${t('Voor deze code')}</h4><div class="prog ind"><i></i></div></div>`;
  if (state.failed || !state.a) return html`<div><h4>${t('Voor deze code')}</h4><p class="muted">${t('Dat weten we voor deze code niet. Laat het nakijken als de auto zich vreemd gedraagt.')}</p></div>`;
  const a = state.a;
  const [lvl, txt, icon] = DRIVE[a.drive] || ['off', t('Onbekend'), 'minusCircle'];
  // `related` items are {relation, pattern, codes_present, why_nl, text_nl}; only the ones that match codes this car really has are useful
  const related = (Array.isArray(a.related) ? a.related : []).filter((r) => typeof r === 'string' || (r && Array.isArray(r.codes_present) ? r.codes_present.length > 0 : !!(r && (r.code || r.text_nl))));
  const cost = a.cost_hint && typeof a.cost_hint === 'object' ? a.cost_hint : (a.cost_hint ? { text_nl: String(a.cost_hint) } : null);
  return html`<div><h4>${t('Voor deze code')}</h4>
    <${Status} level=${lvl} icon=${icon}>${txt}<//>
    ${a.why && html`<p style="margin-top:6px">${a.why}</p>`}
    ${cost && cost.text_nl && html`<p class="small muted" style="margin-top:4px">${cost.text_nl}${cost.note_nl ? ` ${cost.note_nl}` : ''}</p>`}
    ${Array.isArray(a.first_checks) && a.first_checks.length > 0 && html`<div style="margin-top:10px"><h4>${t('Kijk eerst na')}</h4><ul>${a.first_checks.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul></div>`}
    ${related.length > 0 && html`<div style="margin-top:10px"><h4>${t('Oorzaak of gevolg?')}</h4>
      <ul>${related.map((r, i) => (typeof r === 'string'
        ? html`<li key=${i}><span class="mono">${r}</span>${t(': hangt hier waarschijnlijk mee samen. Los meestal eerst de oorzaak op; het gevolg verdwijnt dan vaak vanzelf.')}</li>`
        : html`<li key=${i}>${r.text_nl || `${(r.codes_present || [r.code]).filter(Boolean).join(', ')} ${RELATION()[r.relation] || t('hangt hiermee samen')}.`}${r.why_nl || r.why ? ` ${r.why_nl || r.why}` : ''}</li>`))}</ul></div>`}
  </div>`;
}

/** One DTC row that expands into explanation, causes, status bits and freeze frame. */
export function DtcItem({ d, freeze, open: open0 = false }) {
  const expert = useExpert();
  const [open, setOpen] = useState(open0);
  const c = levelClass(d.severity);
  // A code AutoCAN has no meaning for (manufacturer specific, not in a data pack) has no real severity either: never show a made-up one.
  const unknownMeaning = !d.curated && ['Manufacturer specific code', 'Unknown generic code', 'Invalid code'].includes(d.title_en);
  const ff = freeze && freeze.find((f) => f.dtc === d.code && (!f.ecu || !d.ecu || f.ecu === d.ecu));
  const nm = useNotMeaning()(d.code, d);
  return html`<div class="dtc">
    <button class="dtc-row" aria-expanded=${open} onClick=${() => setOpen(!open)}>
      <span class=${`c-${c}`}><${Icon} name=${SEV_ICON[d.severity] || 'info'} title=${SEVERITY_TEXT[d.severity] || ''} /></span>
      <span class="dtc-code">${d.code}</span>
      <span class="grow col" style="gap:1px;min-width:0">
        <span class="clamp2" style="font-weight:550">${d.title_nl || d.title_en || t('Geen omschrijving bekend')}</span>
        <span class="small muted ellipsis">${(expert ? [t(d.system || ''), d.generic === false ? t('merkspecifiek') : d.generic ? t('algemeen (SAE)') : null, d.ftb_text] : [t(d.system || '')]).filter(Boolean).join(' · ')}</span>
      </span>
      <span class=${`small nowrap st sev-txt ${unknownMeaning ? 'off' : c}`} style="font-weight:500">${unknownMeaning ? t('Onbekend') : (SEVERITY_TEXT[d.severity] || '')}</span>
      <span class=${`chev ${open ? 'open' : ''}`}><${Icon} name="chevRight" size=${16} /></span>
    </button>
    ${open && html`<div class="dtc-body">
      <div class="col" style="gap:14px">
        <div><h4>${t('Wat betekent dit?')}</h4><p>${d.explain_nl || t('Voor deze code is nog geen uitleg beschikbaar. Zoek de code op met het merk van je auto erbij.')}</p>
          ${d.title_en && d.title_en !== d.title_nl && html`<p class="small faint" style="margin-top:6px">${d.title_en}</p>`}</div>
        ${nm && nm.not_nl && nm.not_nl.length > 0 && html`<div class="not-meaning"><h4>${t('Wat dit niet betekent')}</h4>
          <ul>${nm.not_nl.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul>
          ${nm.often_nl && html`<p class="small muted" style="margin-top:6px"><b>${t('In de praktijk:')}</b> ${nm.often_nl}</p>`}
          <p class="tiny faint" style="margin-top:4px">${nm.source_nl || t('Algemene werkplaatskennis; geen uitspraak van de fabrikant.')}</p></div>`}
        ${(d.known || []).map((k, i) => html`<div key=${i}><h4>${t('Bekend bij de {models}', { models: k.models.join(t(' en ')) })}</h4>
          <p><b>${k.title_nl}</b> <span class="small muted">${[...k.for_nl, k.years && `${k.years[0]}-${k.years[1]}`].filter(Boolean).join(', ')}</span></p><p>${k.what_nl}</p><p>${k.check_nl}</p>
          <p class="tiny faint" style="margin-top:4px">${t('Bron')}: ${k.sources.map((s) => s.name).join(', ')}</p></div>`)}
        <${FlowForCode} code=${d.code} />
        <${DriveAdvice} code=${d.code} />
        ${d.causes_nl && d.causes_nl.length > 0 && html`<div><h4>${t('Mogelijke oorzaken')}</h4><ul>${d.causes_nl.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul></div>`}
        <div><h4>${t('Ernst')}</h4>${unknownMeaning
          ? html`<${Status} level="off" icon="minusCircle">${t('Ernst onbekend')}<//>
            <p class="small muted" style="margin-top:4px">${t('Voor deze code kennen we de betekenis niet, dus ook niet hoe ernstig hij is. Rij voorzichtig en laat hem uitlezen met een diagnoseapparaat van het merk.')}</p>`
          : html`<${Status} level=${c}>${SEVERITY_TEXT[d.severity] || t('Onbekend')}<//>
            <p class="small muted" style="margin-top:4px">${d.severity === 'ernstig' ? t('Laat dit snel nakijken; rij voorzichtig of niet verder als de auto zich vreemd gedraagt.') : d.severity === 'let op' ? t('Niet acuut, maar laat het nakijken bij het volgende onderhoud.') : t('Informatief; meestal geen actie nodig.')}</p>`}</div>
      </div>
      <div class="col" style="gap:14px">
        ${d.kind && html`<div><h4>${t('Soort')}</h4><p class="small">${DTC_KIND[d.kind] ? `${DTC_KIND[d.kind].label} — ${DTC_KIND[d.kind].help}` : d.kind}</p></div>`}
        ${expert && d.status && d.status.length > 0 && html`<div><h4>${t('Statusbits')}</h4><div class="bits">${d.status.map(([t, on], i) => html`<div key=${i}>
          <span class=${on ? 'c-acc' : 'faint'}><${Icon} name=${on ? 'checkCircle' : 'minusCircle'} size=${15} /></span><span class=${on ? '' : 'faint'}>${t}</span></div>`)}</div></div>`}
        ${ff && ff.values && ff.values.length > 0 && html`<div><h4>${t('Momentopname bij de fout (freeze frame)')}</h4>
          <table class="tbl small"><tbody>${ff.values.map((v, i) => html`<tr key=${i}><td class="muted">${v.label_nl}</td><td class="num" style="text-align:right">${v.text || `${num(v.value, 1)} ${v.unit || ''}`}</td></tr>`)}</tbody></table></div>`}
        ${expert && (d.ftb != null || d.ecu) && html`<div class="small faint">${d.ecu ? t('Module: {ecu}', { ecu: d.ecu }) : ''}${d.ftb != null ? t(' · foutsoort 0x{toUpperCase}', { toUpperCase: d.ftb.toString(16).padStart(2, '0').toUpperCase() }) : ''}</div>`}
      </div>
    </div>`}
  </div>`;
}

/** A code found by complaint: the same row; the explanation is fetched when it is opened for the first time. */
function ComplaintItem({ d }) {
  const [full, setFull] = useState(null);
  return html`<div onClick=${() => { if (!full) get(`/api/kb/dtc/${encodeURIComponent(d.code)}`).then(setFull, (e) => console.warn('code niet geladen', d.code, e.message)); }}><${DtcItem} d=${full || d} /></div>`;
}

const KIND_ORDER = ['stored', 'pending', 'permanent', 'uds'];

function Grouped({ dtcs, freeze }) {
  const expert = useExpert();
  const byEcu = new Map();
  for (const d of dtcs) {
    const k = d.ecu || t('Onbekende module');
    if (!byEcu.has(k)) byEcu.set(k, []);
    byEcu.get(k).push(d);
  }
  return html`${[...byEcu.entries()].map(([ecu, list]) => html`<section class="card flush dtc-group" key=${ecu}>
    <div class="ch"><span class="ic-wrap"><${Icon} name="chip" /></span><div class="col" style="gap:0"><h2>${trText(ecu)}</h2><span class="sub">${list.length} ${t('code')}${list.length === 1 ? '' : 's'}</span></div></div>
    <div class="list" style="margin-top:6px">
      ${KIND_ORDER.filter((k) => list.some((d) => d.kind === k)).map((k) => html`
        <div class="group-h" key=${k}><span>${!expert && k === 'uds' ? t('Uit een module') : DTC_KIND[k].label}</span><span class="faint" style="font-weight:400">${DTC_KIND[k].help}</span></div>
        ${list.filter((d) => d.kind === k).map((d, i) => html`<${DtcItem} key=${`${k}${d.code}${i}`} d=${d} freeze=${freeze} />`)}`)}
      ${list.filter((d) => !KIND_ORDER.includes(d.kind)).map((d, i) => html`<${DtcItem} key=${`x${d.code}${i}`} d=${d} freeze=${freeze} />`)}
    </div>
  </section>`)}`;
}

/** "Waarom ziet de garage meer dan ik?": the honest reasons, plus what AutoCAN sees on this car right now. Folded: it is background, not a task. */
export function GarageGapCard() {
  const [{ data }] = useSgw();
  const v = useStore(vehicle);
  const expert = useExpert();
  const ecus = (v && v.ecus) || [];
  const make = makeOf(v);
  const gateway = sgwMake(make) === true;     // only a make with a documented gateway gets that reason
  const term = (t, label) => html`<button type="button" class="help-link" onClick=${() => openHelp(t)}>${label}</button>`;
  // The Modules screen is Expert; a car owner finds the same list, in plain words, in the details of the scan on Thuis.
  const modulesLink = expert ? html`<a href="#ecus">${t('Naar Modules ›')}</a>` : html`<a href="#home?tab=details">${t('Bekijk ze bij Thuis ›')}</a>`;
  let n = 0;
  return html`<section class="card garage-gap" id="garage-gap">
    <${Disclosure} summary=${html`<span class="col gg-sum"><b>${t('Waarom ziet de garage meer dan ik?')}</b><span class="small muted">${t('Een garage leest vaak meer codes dan een app met een eenvoudige adapter.')}</span></span>`}>
      <div class="col gg-body">
        <div><h4>${++n}. ${t('Algemeen of merkspecifiek')}</h4>
          <p>${t('Een diagnoseaansluiting kent twee talen: de algemene (OBD-II, over de motor en de uitlaat) en de eigen taal van het merk voor al de rest, zoals remmen, airbags, carrosserie en klimaat. Een goedkope adapter met een algemene app leest vooral de eerste')}. ${term('merkspecifiek', t('wat betekent dit?'))}</p></div>
        <div><h4>${++n}. ${t('Veel modules, niet één')}</h4>
          <p>${t('Een moderne auto heeft tientallen computers, modules genoemd. De algemene taal praat meestal alleen met de motor en soms de versnellingsbak. Een garage vraagt elke module apart')}.
            ${ecus.length ? t(' AutoCAN vond er in jouw auto {length}.', { length: ecus.length }) : t(' AutoCAN weet nog niet hoeveel er in jouw auto zitten: een diepe scan zoekt ze.')} ${modulesLink}</p></div>
        ${gateway && html`<div><h4>${++n}. ${t('De Security Gateway')}</h4><${SgwNote} variant="volledig" data=${data} /></div>`}
        <div><h4>${++n}. ${t('Jouw adapter')}</h4>
          <p>${t('Een eenvoudige adapter heeft één bus. Sommige modules hangen op een tweede bus (pinnen 12 en 13 van de OBD-poort) die zo\'n adapter niet bereikt')}. ${term('tweedecan', t('wat betekent dit?'))}</p></div>
        <p class="small muted" style="margin:0">${t('Heb je een code van de garage die hier niet staat? Zoek hem op bij')} <b>${t('Opzoeken')}</b> ${t('bovenaan: dan weet je wat hij betekent en wat niet. Reken er niet op dat AutoCAN alles ziet wat een garage ziet.')}</p>
      </div>
    <//>
  </section>`;
}

function ClearDialog({ open, onClose, make }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const doClear = async () => {
    setBusy(true);
    try {
      const r = await post('/api/dtc/clear', { confirm: true }, { timeout: 30000 });
      setResult(r);
      if (r && r.ok) toast('ok', t('Foutcodes gewist.'));
      else toast('warn', t('Niet alle modules hebben de codes gewist.'));
      refreshDtcs();
    } catch (e) {
      toast('error', errText(e));
    } finally { setBusy(false); }
  };
  const close = () => { setResult(null); onClose(); };
  if (result) {
    const left = (result.dtcs_after || []).length;
    return html`<${Dialog} open=${open} title=${result.ok ? t('Codes gewist') : t('Gedeeltelijk gewist')} level=${result.ok ? 'ok' : 'warn'} cancelText=${t('Sluiten')} onCancel=${close}>
      <p>${left ? t('Er staan nog {left} code{v}. Permanente codes en codes van een probleem dat nog bestaat, komen meteen terug.', { left, v: left === 1 ? '' : 's' }) : t('Er staan geen codes meer. De keuringstests beginnen opnieuw.')}</p>
    <//>`;
  }
  const fca = sgwMake(make) === true;
  return html`<${Dialog} open=${open} title=${t('Foutcodes wissen?')} level="warn" danger confirmText=${t('Ja, wis de codes')} busy=${busy} onConfirm=${doClear} onCancel=${close}>
    <ul>
      <li><b>${t('Het probleem is niet opgelost.')}</b> ${t('Alleen de melding verdwijnt; het motorlampje gaat uit.')}</li>
      <li><b>${t('De keuringstests beginnen opnieuw.')}</b> ${t('Ze staan terug op “nog niet klaar”. Dat duurt enkele ritten; tot dan kan de keuring de auto weigeren.')}</li>
      <li>${t('De momentopname (freeze frame) gaat verloren — noteer ze eerst als een garage ze nodig heeft.')}</li>
      <li>${t('Blijft het probleem bestaan, dan')} <b>${t('komt de code terug')}</b>${t('. Permanente codes kun je niet wissen.')}</li>
    </ul>
    <p class="small">${t('Doe dit met het contact aan en de motor uit.')}</p>
    ${fca && html`<p class="small"><${SgwNote} help=${false} /></p>`}
  <//>`;
}

function KbSearch() {
  const [q, setQ] = useState('');
  const [res, setRes] = useState({ items: null, error: null, loading: false });
  const seq = useRef(0);
  useEffect(() => {
    const term = q.trim();
    if (term.length < 2) { setRes({ items: null, error: null, loading: false }); return undefined; }
    const my = ++seq.current;
    setRes((r) => ({ ...r, loading: true }));
    const t = setTimeout(async () => {
      try {
        const exact = /^[PCBU][0-9A-F]{4}$/i.test(term);
        const r = exact ? { items: [await get(`/api/kb/dtc/${encodeURIComponent(term.toUpperCase())}`)] } : await get(`/api/kb/dtc?q=${encodeURIComponent(term)}`);
        if (my === seq.current) setRes({ items: r.items || [], error: null, loading: false });
      } catch (e) {
        if (my === seq.current) setRes({ items: [], error: e.code === 'no_data' || e.status === 404 ? null : errText(e), loading: false });
      }
    }, 250);
    return () => clearTimeout(t);
  }, [q]);
  return html`<div class="stack">
    <${Card} title=${t('Zoek een foutcode')} icon="search" sub=${t('Werkt ook zonder auto: code (P0420) of trefwoord (katalysator)')}>
      <${SearchInput} value=${q} onInput=${setQ} placeholder=${t('Bv. P0420, U0101 of lambda')} />
    <//>
    ${res.error && html`<${ErrorNote} error=${res.error} />`}
    ${res.items && (res.items.length ? html`<section class="card flush"><div class="list">${res.items.map((d, i) => html`<${DtcItem} key=${d.code + i} d=${d} open=${res.items.length === 1} />`)}</div></section>`
      : html`<${Card}><${Empty} icon="search" title=${t('Niets gevonden')}>${t('Controleer de code (letter + 4 tekens) of probeer een ander woord.')}<//><//>`)}
  </div>`;
}

// Loaded on demand (Expert only), so a failing file can never take Foutcodes down with it.
const SelftestsPanel = lazyScreen(() => import('./selftests.js'), 'SelftestsPanel', 'Zelftests motor');

/** Zelftests motor (mode 06): an Expert section of Foutcodes. #dtc?tab=zelftests (the old #selftests) opens it; in Eenvoudig it is not there at all. */
function ZelftestsSection() {
  const expert = useExpert();
  const asked = useHashParam('tab') === 'zelftests';
  const ref = useRef(null);
  useEffect(() => { if (expert && asked && ref.current && ref.current.scrollIntoView) ref.current.scrollIntoView({ block: 'start' }); }, [expert, asked]);
  if (!expert) return null;
  return html`<section class="card" id="zelftests-motor" data-section="zelftests" ref=${ref}>
    <${Disclosure} key=${String(asked)} defaultOpen=${asked} summary=${html`<b>${t('Zelftests motor')}</b><span class="small muted" style="margin-left:8px">${t('Wat de motorcomputer van zichzelf meet (mode 06)')}</span>`}>
      <${SelftestsPanel} />
    <//>
  </section>`;
}

export function DtcScreen() {
  const s = useStore(appState);
  const v = useStore(vehicle);
  const st = useStore(dtcStore);
  const flow = useHashParam('zoek');          // #dtc?zoek=misfire opens the step by step search
  const [tab, setTab] = useState(flow ? 'klacht' : 'codes');
  useEffect(() => { if (flow) setTab('klacht'); }, [flow]);
  const [clearOpen, setClearOpen] = useState(false);
  const [freeze, setFreeze] = useState(null);
  const [kindFilter, setKindFilter] = useState('all');
  const connected = s && s.conn && s.conn.state === 'connected';
  useEffect(() => {
    if (st.dtcs == null && !st.loading) refreshDtcs();
    get('/api/freeze').then((r) => setFreeze(r.frames || []), (e) => console.warn('freeze frame niet geladen:', e.message));
  }, []);
  const reread = async () => {
    const r = await attempt(() => post('/api/dtc/read', {}, { timeout: 30000 }));
    if (r) setDtcs(r);
  };
  // #dtc?zone=remmen (a click on the car picture): only the codes of that part of the car, with a chip to clear the filter.
  const zoneParam = useHashParam('zone');
  const zone = zoneById(zoneParam);
  const every = st.dtcs || [];
  const all = zone ? every.filter((d) => zoneOfCode(d.code, d.ecu, d.title_nl || d.title_en) === zone.id) : every;
  const list = kindFilter === 'all' ? all : all.filter((d) => d.kind === kindFilter);
  const count = (k) => all.filter((d) => d.kind === k).length;
  const expert = useExpert();
  // Only the kinds this car really has: four chips of which three say 0 only push the codes down (and off a phone screen).
  const kinds = [...KIND_ORDER.filter((k) => count(k) > 0).map((k) => ({ value: k, label: !expert && k === 'uds' ? t('Uit een module') : DTC_KIND[k].label, n: count(k) }))];
  useEffect(() => { if (kindFilter !== 'all' && !count(kindFilter)) setKindFilter('all'); }, [all.length]);
  const make = v && v.vin_info && v.vin_info.manufacturer;
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Foutcodes')}</h1><p>${t('Elke code met uitleg in gewone taal, mogelijke oorzaken en de toestand op het moment van de fout.')}</p></div>
      <div class="actions"><${Seg} label=${t('Weergave')} value=${tab} onChange=${(x) => { if (flow) setHashParam('zoek', null); setTab(x); }} options=${[{ value: 'codes', label: t('In de auto'), icon: 'car' }, { value: 'klacht', label: t('Klacht'), icon: 'chat' }, { value: 'kb', label: t('Opzoeken'), icon: 'search' }]} /></div></div>
    ${tab === 'klacht' ? html`<${ComplaintPanel} flow=${flow} Item=${ComplaintItem} />` : tab === 'kb' ? html`<${KbSearch} />` : html`
      ${zone && html`<div class="row wrap dtc-zone-filter">
        <span class="dtc-zone-chip" data-zone=${zone.id} style="display:inline-flex;align-items:center;gap:6px;min-height:44px;padding:0 6px 0 14px;border:1px solid var(--line);border-radius:999px">
          <span>${t('Filter:')} <b>${zone.name}</b></span>
          <button type="button" class="btn ghost sm" aria-label=${t('Filter {name} wissen', { name: zone.name })} title=${t('Filter wissen')} onClick=${() => setHashParam('zone', null)}
            style="min-width:44px;min-height:44px"><${Icon} name="x" size=${16} /></button>
        </span>
        <span class="small muted">${all.length ? t('{length} van {length2} foutcode{v}', { length: all.length, length2: every.length, v: every.length === 1 ? '' : 's' }) : t('Geen foutcodes in dit onderdeel')}</span>
      </div>`}
      ${kinds.length > 1 && html`<div class="dtc-kinds"><${Seg} label=${t('Soort')} value=${kindFilter} onChange=${setKindFilter} options=${[{ value: 'all', label: t('Alle'), n: all.length }, ...kinds]} /></div>`}
      <div class="row wrap dtc-tools">
        <${AsyncBtn} sm kind="primary" icon="refresh" onClick=${reread} disabled=${!connected}>${t('Opnieuw lezen')}<//>
        ${all.length > 0 && html`<${ExportButton} filename="autocan-foutcodes" rows=${() => all.map((d) => ({ code: d.code, omschrijving: d.title_nl || d.title_en || '', soort: d.kind || '', ernst: d.severity || '', module: d.ecu || '' }))} />`}
        ${!connected && html`<span class="small muted">${t('Verbind de adapter om opnieuw te lezen.')}</span>`}
      </div>
      ${st.read_at && html`<span class="tiny faint" style="margin-top:-8px">${t('Gelezen')} ${ago(st.read_at)}</span>`}
      ${st.error && html`<${ErrorNote} title=${t('Foutcodes laden lukte niet')} error=${st.error} onRetry=${refreshDtcs} />`}
      ${st.dtcs == null && st.loading && html`<div class="prog ind"><i></i></div>`}
      ${!all.length && zone && every.length > 0 && !st.loading && !st.error && html`<${Card}><${Empty} icon="checkCircle" title=${t('Geen foutcodes bij {toLowerCase}', { toLowerCase: zone.name.toLowerCase() })}>
        ${t('Er staan wel foutcodes bij andere onderdelen.')} <button type="button" class="help-link" onClick=${() => setHashParam('zone', null)}>${t('Toon alle foutcodes')}</button><//><//>`}
      ${!all.length && !(zone && every.length > 0) && !st.loading && !st.error && html`<${Card}><${Empty} icon=${st.read_at ? 'checkCircle' : 'alert'} title=${st.read_at ? t('Geen foutcodes') : t('Nog geen foutcodes gelezen')}>
        ${st.read_at ? t('De auto meldt geen fouten. Mooi zo.') : connected ? html`${t('Druk op Opnieuw lezen of doe een scan op')} <a href="#home">${t('Thuis ›')}</a>`
          : html`${t('Foutcodes zijn de meldingen die je auto zelf bewaart als er iets mis is. Verbind eerst de adapter.')} <a href="#connect">${t('Naar Verbinden ›')}</a> ${t('Een code van de garage opzoeken kan ook zonder auto, bij Opzoeken.')}`}<//><//>`}
      ${all.length > 0 && !list.length && html`<p class="muted small">${t('Geen codes van deze soort.')}</p>`}
      <${DriveVerdictCard} variant="volledig" />
      ${list.length > 0 && html`<${Grouped} dtcs=${list} freeze=${freeze} />`}
      ${all.length > 0 && !zone && html`<div class="dtc-clear">
        <${Btn} sm kind="ghost danger" icon="trash" onClick=${() => setClearOpen(true)} disabled=${!connected}>${t('Wissen…')}<//>
        <span class="small muted">${t('Wissen lost niets op: alleen de melding verdwijnt. Doe het pas na een herstelling.')}</span>
      </div>`}
      <${TruckCard} />
      <${WorkshopCard} />
      <${WiringHelp} />
      <${GarageGapCard} />
      <${ZelftestsSection} />
      <${ClearDialog} open=${clearOpen} onClose=${() => setClearOpen(false)} make=${make} />`}
  </div>`;
}
