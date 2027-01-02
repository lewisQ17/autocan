// Thuis: "Hoe gaat het met mijn auto?" — ONE verdict, what to do next, whether you can drive, four tiles, and the details of the last scan
// folded underneath (Eenvoudig: closed, Expert: open; #home?tab=details opens it). The old screen Overzicht lives in that folded part.
import { html, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore, loadPref, savePref } from '../store.js';
import { appState, get } from '../api.js';
import { Card, Btn, Note, DemoNote, Status, JobCard, useLatestJob } from '../ui.js';
import { Help } from '../help.js';
import { num, levelClass, LEVEL_ICON, ago, DASH } from '../format.js';
import { ExportButton, useExpert } from '../widgets.js';
import { useHashParam } from '../nav.js';
import { useBattery } from '../battery.js';
import { countNum } from '../names.js';
import { ScanButtons, startScan } from '../scanbuttons.js';
import { verdictFrom, useVerdict, DriveVerdictCard } from '../verdict.js';
import { ScanDetails } from './overview.js';
import { CarAuto, useWant3d } from '../carauto.js';
import { ZONE_ORDER, zoneName, useZoneStates } from '../zones.js';
import { ZonePanel, useWide, useRevealCar } from './zonepanel.js';
import { StatusMark } from '../shell/marks.js';
import { t } from '../i18n.js';
import { HelpAsk } from './v7/helpmee.js';
import { DueBanner } from './v9/garage-fleet.js';

const MARK_OF = { ok: 'ok', warn: 'warn', crit: 'err', info: 'unknown', none: 'unknown' };

export { verdictFrom };                          // the judgement itself lives in verdict.js
export { batteryInfo } from '../format.js';      // one judgement for the whole app: format.js
export const startHomeScan = () => startScan(false);

function useProfile(connected) {
  const [p, setP] = useState(null);
  useEffect(() => {
    let alive = true;
    if (connected) get('/api/vehicle/profile', { timeout: 6000 }).then((r) => { if (alive) setP(r); }).catch((e) => console.debug('voertuigprofiel', e.message));
    return () => { alive = false; };
  }, [connected]);
  return p;
}

/** What AutoCAN can do, for someone who has not connected yet: three plain lines, no promises about a real car. */
const CAN_DO = () => ([
  ['alert', t('Lezen of je auto een foutmelding heeft, en uitleggen wat die betekent.')],
  ['car', t('Zeggen of je rustig verder kunt rijden of beter eerst naar een garage gaat.')],
  ['gauge', t('Tonen wat je auto nu meet, zoals temperatuur en accu.')],
]);

function Verdict({ d, v, go, connected, empty }) {
  const c = levelClass(d.level);
  // ONE main button per state: "Bekijk foutcodes" when there are codes, else the scan (or "Naar Verbinden" without an adapter).
  const ctaFirst = d.next.findIndex((n) => n.cta && n.cta.route);
  const codesFirst = d.next.some((n) => n.cta && n.cta.route === 'dtc');
  return html`<section class=${`card hv-card ${codesFirst ? 'hv-codes' : ''}`}><div class=${`summary ${c}`}>
    <div class="big-ic"><${Icon} name=${LEVEL_ICON[c]} /></div>
    <div class="grow">
      <h2>${d.title}</h2>
      ${d.lines.length === 1 ? html`<p class="hv-line">${d.lines[0]}</p>`
        : d.lines.length > 1 && html`<ul>${d.lines.map((l, i) => html`<li key=${i}>${l}</li>`)}</ul>`}
      ${v && v.scanned_at && html`<div class="tiny faint" style="margin-top:8px">${t('Gescand')} ${ago(v.scanned_at)}</div>`}
    </div>
  </div>
  <div class="hv-actions">
    ${d.next.map((n, i) => html`<div class="li hv-next" key=${i}>
      <span class="lead"><${Icon} name=${n.icon} size=${17} /></span>
      <span class="grow">${n.text}</span>
      ${n.cta && n.cta.route && html`<${Btn} sm kind=${i === ctaFirst ? 'primary' : 'ghost'} onClick=${() => go(n.cta.route)}>${n.cta.label}<//>`}
    </div>`)}
    ${connected && html`<div class="li hv-next hv-scan"><${ScanButtons} /></div>`}
    ${empty && html`<div class="hv-can">
      <div class="small muted" style="font-weight:600">${t('Wat kan AutoCAN?')}</div>
      ${CAN_DO().map(([ic, t]) => html`<div class="row small" key=${ic}><span class="faint"><${Icon} name=${ic} size=${16} /></span><span class="grow muted">${t}</span></div>`)}
      <div class="tiny faint">${t('AutoCAN leest alleen. Het verandert niets aan je auto.')}</div>
    </div>`}
  </div></section>`;
}

// ---------------------------------------------------------------- the car: the hero of Thuis
const LEGEND = () => ([['ok', t('In orde')], ['warn', t('Let op')], ['crit', t('Aandacht nodig')], ['none', t('Nog onbekend')]]);
const RANK = { none: 0, ok: 1, info: 2, warn: 3, crit: 4 };

/** The zones that need a look (Let op / Aandacht nodig), worst first: a way to jump to them without hunting on the drawing. */
function attentionZones(zones) {
  return ZONE_ORDER.filter((id) => zones[id] && (zones[id].state === 'warn' || zones[id].state === 'crit'))
    .sort((a, b) => RANK[zones[b].state] - RANK[zones[a].state] || ZONE_ORDER.indexOf(a) - ZONE_ORDER.indexOf(b));
}

function CarCard({ zs, selected, onSelect, hint, d3 }) {
  const attention = attentionZones(zs.zones);
  return html`<section class="card hm-car" aria-label=${t('Je auto')}>
    <div class="hm-car-h">
      <h2>${t('Je auto')}</h2>
      <ul class="hm-legend" aria-label=${t('Wat de kleuren betekenen')}>${LEGEND().map(([s, w]) => html`<li key=${s}><${StatusMark} kind=${MARK_OF[s]} label=${w} />${w}</li>`)}</ul>
    </div>
    ${hint && html`<p class="hm-hint" id="car-hint"><${Icon} name="search" size=${15} />${d3 ? t('Sleep om te draaien, tik op een onderdeel om te zien wat er speelt en wat je ermee kunt.') : t('Tik op een onderdeel om te zien wat er speelt en wat je ermee kunt.')}</p>`}
    <${CarAuto} zones=${zs.zones} selected=${selected} onSelect=${onSelect} live=${zs.live} size="full" />
    ${attention.length > 0 && html`<div class="hm-attn"><span class="small muted">${t('Dit valt op')}</span>
      <div class="hm-chips">${attention.map((id) => {
        const z = zs.zones[id];
        return html`<button type="button" key=${id} class=${`hm-chip s-${z.state}`} onClick=${() => onSelect(id)} aria-pressed=${selected === id ? 'true' : 'false'}>
          <${StatusMark} kind=${MARK_OF[z.state] || 'unknown'} />${zoneName(id)}${z.count > 0 ? html`<b>${z.count}</b>` : ''}</button>`;
      })}</div></div>`}
  </section>`;
}
function Tiles({ v, dtcs, codes }) {
  const b = useBattery();
  const expert = useExpert();
  const mil = v && v.mil;
  const ecus = v && v.ecus ? v.ecus.length : null;
  const milKnown = !!v && mil != null;
  // The modules list for a car owner is in "Details van de scan" (plain words); the Modules screen itself is for Expert.
  const modulesHref = expert ? '#ecus' : '#home?tab=details';
  const link = 'color:inherit;text-decoration:none';
  return html`<div class="tiles tiles-sm">
    <div class="tile"><span class="lbl"><${Icon} name="battery" size=${16} />${t('Accu')} <${Help} term="accu" icon /></span>
      <span class="big">${b.v != null ? html`${num(b.v, 1)}<small>V</small>` : DASH}</span>
      <span class="foot">${b.v != null ? html`<${Status} level=${b.level}>${b.text}<//>` : html`<span class="faint">${t('Nog onbekend')}</span>`}</span></div>
    ${milKnown && mil
      ? html`<a class="tile tile-mil" href="#dtc" style=${link}><span class="lbl"><${Icon} name="engine" size=${16} />${t('Motorlampje')} <${Help} term="motorlampje" icon /></span>
          <span class="big c-warn row" style="gap:8px;font-size:26px;font-weight:500"><${Icon} name="alert" size=${22} />${t('Brandt')}</span>
          <span class="foot"><span class="c-acc">${t('Bekijk de foutcodes ›')}</span></span></a>`
      : html`<div class="tile"><span class="lbl"><${Icon} name="engine" size=${16} />${t('Motorlampje')} <${Help} term="motorlampje" icon /></span>
          <span class="big" style="font-size:26px;font-weight:400">${milKnown ? t('Uit') : DASH}</span>
          <span class="foot">${milKnown ? html`<${Status} level="ok">${t('Brandt niet')}<//>` : html`<span class="faint">${t('Nog onbekend')}</span>`}</span></div>`}
    <a class="tile" href="#dtc" style=${link}><span class="lbl"><${Icon} name="alert" size=${16} />${t('Foutcodes')}</span>
      <span class=${`big ${dtcs != null && codes.length ? 'c-warn' : ''}`}>${dtcs == null ? DASH : countNum(codes.length)}</span>
      <span class="foot">${dtcs == null ? html`<span class="faint">${t('Nog onbekend')}</span>` : codes.length ? html`<span class="c-acc">${t('Bekijk ›')}</span>` : html`<${Status} level="ok">${t('Geen')}<//>`}</span></a>
    <a class="tile" href=${modulesHref} style=${link}><span class="lbl"><${Icon} name="chip" size=${16} />${t('Modules')}</span>
      <span class="big">${ecus == null ? DASH : countNum(ecus)}</span>
      <span class="foot">${ecus == null ? html`<span class="faint">${t('Nog onbekend')}</span>` : html`<span class="c-acc">${t('Bekijk ›')}</span>`}</span></a>
  </div>`;
}

export function HomeScreen({ go }) {
  const s = useStore(appState);
  const expert = useExpert();
  const job = useLatestJob(['scan']);
  const { d, v, dtcs, codes, connected } = useVerdict();
  const running = job && job.state === 'running';
  const profile = useProfile(connected);
  const carName = profile && [profile.make, profile.model, profile.year].filter(Boolean).join(' ');
  const b = useBattery();
  const zs = useZoneStates();
  const wide = useWide();
  const d3 = useWant3d();

  // The part of the car that is open. #home?zone=remmen opens it straight away (a link to a part). The first-time hint goes away after the first tap.
  const askedZone = useHashParam('zone');
  const [sel, setSel] = useState(() => (ZONE_ORDER.includes(askedZone) ? askedZone : null));
  useEffect(() => { if (ZONE_ORDER.includes(askedZone)) setSel(askedZone); }, [askedZone]);
  const [hint, setHint] = useState(() => !loadPref('carHintSeen', false));
  const pick = (id) => { setSel(id); if (hint) { setHint(false); savePref('carHintSeen', true); } };
  const close = () => setSel(null);
  const panel = sel && html`<${ZonePanel} zoneId=${sel} details=${zs.details[sel]} state=${zs.zones[sel] && zs.zones[sel].state} count=${zs.zones[sel] && zs.zones[sel].count} onClose=${close} peek=${d3} />`;
  useRevealCar(sel, d3 && !wide, '.hm-car .c3-stage');

  // "Details van de scan": closed for a car owner, open in Expert, and open when the address says so (#overview / #home?tab=details).
  const asked = useHashParam('tab') === 'details';
  const [open, setOpen] = useState(expert || asked);
  const detailsRef = useRef(null);
  useEffect(() => { if (asked) { setOpen(true); if (detailsRef.current && detailsRef.current.scrollIntoView) detailsRef.current.scrollIntoView({ block: 'start' }); } }, [asked]);
  useEffect(() => { if (expert) setOpen(true); }, [expert]);

  const rows = () => [{ onderdeel: t('Oordeel'), waarde: d.title }, { onderdeel: t('Kan ik rijden'), waarde: d.drive.answer, uitleg: d.drive.why },
    { onderdeel: t('Accu'), waarde: b.v != null ? `${num(b.v, 1)} V` : DASH }, { onderdeel: t('Motorlampje'), waarde: v && v.mil != null ? (v.mil ? 'aan' : 'uit') : DASH },
    ...(dtcs || []).map((x) => ({ onderdeel: t('Foutcode'), waarde: x.code, uitleg: x.title_nl || '' }))];

  // Nothing read yet and no adapter: only the verdict with the one way forward. Empty tiles saying "Nog onbekend" four times help nobody.
  const empty = !connected && !v && dtcs == null;

  return html`<div class="page home">
    <div class="ph"><div><h1>${t('Thuis')}</h1>
      <p>${carName ? `${carName} · ` : ''}${t('Hoe gaat het met mijn auto?')}</p></div>
      ${!empty && html`<div class="actions"><${ExportButton} rows=${rows} filename="autocan-thuis" /></div>`}
    </div>
    <${DemoNote} />
    <${DueBanner} />
    ${s && (s.set_aside || []).length > 0 && html`<${Note} level="warn" title=${t('Een bestand met je gegevens was beschadigd')}>${t('AutoCAN zette het apart en begon met een leeg bestand: {namen}. Heb je een reservekopie, zet die dan terug bij Exporteren.', { namen: s.set_aside.join(', ') })}<//>`}
    ${s && (s.unread || []).length > 0 && html`<${Note} level="warn" title=${t('Een bestand met je gegevens kon niet gelezen worden')}>${t('{namen}. Het staat er nog en AutoCAN verandert er niets aan. Sluit AutoCAN en start opnieuw.', { namen: s.unread.join(', ') })}<//>`}
    ${s && s.polling && s.polling.silent && html`<${Note} level="warn" title=${t('Je auto antwoordt niet')}>${t('De adapter is er wel. Zet het contact aan en kijk of hij goed in de OBD-poort steekt. Helpt dat niet, trek hem er tien seconden uit.')} <a href="#connect?tab=test">${t('Adapter testen ›')}</a><//>`}
    ${s && s.lan && s.lan.enabled && s.lan.code && html`<${Note} level="ok" title=${t('Telefoon koppelen')}>${t('Open')} <b class="mono">${s.lan.url || t('het adres van deze computer')}</b> ${t('op je telefoon en typ koppelcode')} <b class="mono">${s.lan.code}</b>.<//>`}

    <div class=${`hm-grid${sel ? ' has-sel' : ''}${d3 ? ' hm-grid--3d' : ''}`}>
      <div class="hm-verdict">
        <${Verdict} d=${d} v=${v} go=${go} connected=${connected} empty=${empty} />
        ${job && (running || job.state === 'error' || (job.finished && Date.now() / 1000 - job.finished < 20)) && html`<${Card} title=${t('Scan')} icon="clock"><${JobCard} job=${job} /><//>`}
      </div>
      <div class="hm-carcol"><${CarCard} zs=${zs} selected=${sel} onSelect=${pick} hint=${hint && !sel} d3=${d3} /></div>
      <div class="hm-rest">
        ${wide && panel}
        ${!empty && html`<${DriveVerdictCard} variant="kort" />

        <${Tiles} v=${v} dtcs=${dtcs} codes=${codes} />`}
      </div>
    </div>
    ${!empty && html`<section class="card home-details" id="scan-details" ref=${detailsRef}><div class="disc">
      <button type="button" class="disc-b" aria-expanded=${open} onClick=${() => setOpen(!open)}>
        <span class=${`chev ${open ? 'open' : ''}`}><${Icon} name="chevRight" size=${15} /></span><b>${t('Details van de scan')}</b>
        <span class="small muted disc-sub">${t('Chassisnummer, accu, keuringstests, slijtage, modules en geschiedenis')}</span>
      </button>
      ${open && html`<div class="disc-c" style="margin-top:12px"><${ScanDetails} go=${go} /></div>`}
    </div></section>`}
    ${!wide && panel}

    ${v && v.scanned_at && html`<${HelpAsk} />`}
    <p class="tiny faint" style="margin:0 2px">${t('Dit is een inschatting op basis van wat de auto zelf meldt. AutoCAN is nog nooit op een echte auto getest. Waarschuwingslampjes op je dashboard en je eigen gevoel gaan altijd voor.')}</p>
  </div>`;
}
