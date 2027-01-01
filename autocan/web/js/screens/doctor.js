// Adapter testen (tab of Verbinden): step by step where the chain breaks (plug, adapter, car, speed), whether the adapter looks genuine,
// what that means for each feature, and what to try. Kloon-detectie: docs/research/wishes.md 2.3.
import { html, useState, useEffect } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { appState, get, post, jobs, attempt } from '../api.js';
import { Card, AsyncBtn, Status, Empty, Note, ErrorNote, useJob, JobCard, Disclosure, Kv } from '../ui.js';
import { useExpert } from './export.js';
import { makeOf, sgwMake } from '../format.js';
import { ConnectSteps } from './connect.js';
import { t } from '../i18n.js';

// Plain names per stage id; the backend's own label is the expert detail and the fallback for a stage we do not know.
const STAGE = () => ({
  link: t('Kan AutoCAN de adapter bereiken?'),
  adapter: t('Antwoordt de adapter?'),
  init: t('Kan de adapter klaargezet worden?'),
  car: t('Antwoordt de auto?'),
  auto: t('Antwoordt de auto?'),
  check: t('Is de adapter echt?'),
  speed: t('Hoe snel gaat het?'),
});
const STATE_LOOK = () => ({
  ok: ['ok', t('Goed'), 'checkCircle'],
  warn: ['warn', t('Let op'), 'alert'],
  fail: ['crit', t('Mislukt'), 'octagon'],
  skip: ['off', t('Niet getest'), 'minusCircle'],
  running: ['info', t('Bezig'), 'clock'],
  // the backend's own words for the same states
  waarschuwing: ['warn', t('Let op'), 'alert'],
  mislukt: ['crit', t('Mislukt'), 'octagon'],
  overgeslagen: ['off', t('Niet getest'), 'minusCircle'],
});
const lookOf = (s) => STATE_LOOK()[s] || STATE_LOOK().skip;
const VERDICT = () => ({
  echt: ['ok', t('Deze adapter gedraagt zich als een echte'), 'checkCircle'],
  kloon: ['warn', t('Dit lijkt een goedkope namaak-adapter'), 'alert'],
  onbekend: ['off', t('We konden niet vaststellen of deze adapter echt is'), 'minusCircle'],
  mogelijk_kloon: ['warn', t('Onzeker: dit type wordt vaak nagebouwd'), 'alert'],
  geen_kloon_tekens: ['ok', t('We zien geen tekenen van namaak'), 'checkCircle'],
  eigen_chip: ['ok', t('Een eigen chip van een bekend merk, geen nabouw'), 'checkCircle'],
});

function StageRow({ st, expert }) {
  const [lvl, txt, icon] = lookOf(st.state);
  const name = STAGE()[st.id] || st.title_nl || st.label_nl || st.label || t('Een controle');
  return html`<div class="li" style="padding-left:0;padding-right:0;align-items:flex-start">
    <span class=${`c-${lvl}`}><${Icon} name=${icon} /></span>
    <span class="grow col" style="gap:1px"><span class="t">${name}</span>
      ${st.detail_nl && html`<span class="s">${st.detail_nl}</span>`}
      ${expert && st.raw && html`<span class="tiny faint mono" style="overflow-wrap:anywhere">${st.raw}</span>`}</span>
    <span class=${`small st ${lvl} nowrap`}>${txt}</span>
  </div>`;
}

function Report({ r }) {
  const expert = useExpert();
  const stages = r.stages || [];
  const verdictKey = r.authenticity && (r.authenticity.verdict || r.authenticity);
  const hasVerdict = !!r.authenticity;   // the verdict card exists once there is a verdict; before that the step row says 'Niet getest'
  const [vLvl, vTxt, vIcon] = VERDICT()[verdictKey] || VERDICT().onbekend;
  const reasons = (r.authenticity && r.authenticity.reasons_nl) || [];
  const impact = r.impact || r.features || [];
  // the backend keeps the fix tips per step: collect those of steps that did not go fine
  const tips = r.tips_nl || r.tips || [...new Set(stages.filter((st) => ['warn', 'fail', 'waarschuwing', 'mislukt'].includes(st.state)).flatMap((st) => st.tips_nl || []))];
  return html`<div class="stack">
    <${Card} title=${t('Stap voor stap')} icon="list"><div class="list">${stages.filter((st) => !(st.id === 'check' && hasVerdict)).map((st) => html`<${StageRow} key=${st.id} st=${st} expert=${expert} />`)}</div><//>
    ${hasVerdict && html`<${Card} title=${t('Is de adapter echt?')} icon="shield">
      <div class="col" style="gap:8px">
        <${Status} level=${vLvl} icon=${vIcon}>${vTxt}<//>
        ${reasons.length > 0 && html`<ul class="small muted" style="margin:0;padding-left:18px">${reasons.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul>`}
      </div>
    <//>`}
    ${impact.length > 0 && html`<${Card} title=${t('Wat betekent dat voor jou?')} icon="info">
      <div class="list">${impact.map((f, i) => {
        const [lvl, txt, icon] = f.works === true || f.state === 'ok' || f.verdict === 'goed' ? ['ok', t('Werkt'), 'checkCircle'] : f.works === false || f.state === 'fail' || f.verdict === 'niet' ? ['crit', t('Werkt niet'), 'octagon'] : f.state === 'warn' || f.verdict === 'beperkt' ? ['warn', t('Beperkt'), 'alert'] : ['off', t('Onbekend'), 'minusCircle'];
        return html`<div class="li" key=${i} style="padding-left:0;padding-right:0;align-items:flex-start">
          <span class="grow col" style="gap:1px"><span class="t">${f.name_nl || f.name || f.feature}</span>${f.why_nl && html`<span class="s">${f.why_nl}</span>`}</span>
          <span class="nowrap"><${Status} level=${lvl} icon=${icon}>${txt}<//></span>
        </div>`;
      })}</div>
    <//>`}
    ${tips.length > 0 && html`<${Card} title=${t('Probeer dit')} icon="bulb"><ul class="small" style="margin:0;padding-left:18px">${tips.map((t, i) => html`<li key=${i} style="margin:5px 0">${t}</li>`)}</ul><//>`}
    ${expert && r.adapter && html`<${Card} title=${t('Technische gegevens')} icon="chip"><${Kv} items=${Object.entries(r.adapter).map(([k, v]) => [k, typeof v === 'object' ? JSON.stringify(v) : String(v)])} /><//>`}
  </div>`;
}

// Welke adapter past: wat makers en eigenaren melden, met bron. AutoCAN heeft geen van deze adapters op een echte auto getest.
const ADAPTER_ADVICE = () => ([
  [t('Alleen foutcodes en waarden'), false, t('Een echte ELM327, of een adapter met een STN-chip zoals OBDLink of vLinker. Staat er "v2.1" op een goedkope adapter, koop hem dan liever niet: die doen vaak maar de helft van wat ze beloven.')],
  [t('Snel meten voor grafieken'), false, t('Meestal is de adapter de rem. Eigenaren melden veel hogere meetsnelheden met OBDLink-adapters dan met goedkope. Bij het onderzoek hierboven zie je wat jouw adapter haalt.')],
  [t('Alfa Romeo, Fiat of Jeep: alle modules lezen'), 'alfa-fiat-jeep', t('Volgens de maker van een ander programma kan de vLinker MS als enige ELM327-achtige op elke CAN-bus van deze auto\'s, zonder gekleurde verloopkabel. Anders heb je voor Giulia en Stelvio de grijze verloopkabel nodig; voor Giulietta en MiTo de gele. Goedkope kabels zijn vaak slecht.')],
  [t('Instellingen wijzigen bij FCA vanaf 2018'), 'fca', t('Die auto\'s laten wijzigingen alleen toe na aanmelding bij de fabrikant. Geen enkele adapter lost dat op, en AutoCAN kan zich niet aanmelden. Lezen gaat met elke goede adapter.')],
  [t('Alfa Romeo Giulia: de adapter krijgt geen stroom'), 'alfa', t('Kijk eerst zekering F36 na (15 ampère, bij de voeten van de passagier): die voedt ook de diagnosestekker, de radio en de klimaatregeling. Werkt de radio wel, meet dan de spanning op pen 16 van de stekker. Eén eigenaar noemt zekering F53 (7,5 ampère) voor die pen, maar dat is niet bewezen.')],
  [t('Al het CAN-verkeer zien'), false, t('Neem een CAN-adapter met het GVRET-protocol (zoals ESP32RET of je eigen CAN-adapter). Een ELM327 is gemaakt om vragen te stellen, niet om alle verkeer mee te lezen.')],
  [t('Een iPhone-app gebruiken'), false, t('AutoCAN draait op je computer en de adapter verbindt met de computer: je telefoon kijkt mee. Wil je dezelfde adapter in een iPhone-app gebruiken, neem dan BLE: gewone Bluetooth werkt daar niet, op de OBDLink MX+ na. Koppel een BLE-adapter in de app, niet bij Instellingen van de iPhone.')],
]);
// The second column marks advice that exists only for some makes: 'alfa-fiat-jeep' (the cable colours of AlfaOBD), 'alfa' (a fuse of the Giulia) and 'fca' (the secure gateway, FCA group);
// it is shown for those makes only.
const NEUTRAL_BRAND_ADVICE = () => ([t('Hangt het van mijn merk af?'), t('Ja, soms. Sommige merken beveiligen de OBD-poort (Security Gateway) of hebben meer dan één bus. Lees eerst je auto (Thuis, Scan); dan zie je hier wat voor jouw merk geldt. AutoCAN meldt hier alleen iets over een merk als daar een bron voor is.')]);
function AdapterAdvice() {
  const s = useStore(appState);
  const make = makeOf(s && s.vehicle);
  const fca = sgwMake(make) === true;
  const rows = ADAPTER_ADVICE().filter(([, only]) => !only || (only === 'fca' ? fca : only === 'alfa' ? /alfa/i.test(make || '') : /alfa|fiat|jeep/i.test(make || ''))).map(([q, , a]) => [q, a]);
  if (!make) rows.splice(2, 0, NEUTRAL_BRAND_ADVICE());
  return html`<${Card} title=${t('Welke adapter past bij mij?')} icon="plug" sub=${t('Wat makers en eigenaren melden. Wij testten geen van deze adapters op een echte auto.')}>
    <div class="list" id="adapter-advice">${rows.map(([q, a]) => html`<div class="li" key=${q} style="padding-left:0;padding-right:0;align-items:flex-start"><span class="grow col" style="gap:2px;min-width:0"><span class="t">${q}</span><span class="s">${a}</span></span></div>`)}</div>
    <p class="tiny faint" style="margin:10px 0 0">${t('Bronnen')}: ${fca ? 'alfaobd.com, ' : ''}${t('de hulppagina van Car Scanner en eigenaren op fora. Prijzen en leveringen veranderen; kijk zelf na of een adapter bij jouw auto past')}.</p>
  <//>`;
}

export function DoctorScreen() {
  const s = useStore(appState);
  const [jobId, setJobId] = useState(null);
  const job = useJob(jobId);
  const [report, setReport] = useState(null);
  const [err, setErr] = useState(null);
  const connected = s && s.conn && s.conn.state === 'connected';
  const load = async () => { setErr(null); try { setReport(await get('/api/doctor/run')); } catch (e) { if (e.status !== 404) setErr(e); } };
  useEffect(() => { load(); }, []);
  useEffect(() => { if (job && job.state === 'done') { if (job.result) setReport(job.result); else load(); } }, [job && job.state]);
  const run = async () => {
    const r = await attempt(() => post('/api/doctor/run', {}, { timeout: 20000 }));
    if (r && r.id) { jobs.set((j) => ({ ...j, [r.id]: r })); setJobId(r.id); }
  };
  const has = report && (report.stages || []).length > 0;
  // A report where every step is still "Niet getest" is an empty form, not a result: the button then still says "Start onderzoek".
  const ran = has && (report.stages || []).some((st) => !['skip', 'overgeslagen'].includes(st.state));
  const running = job && job.state === 'running';
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Adapter testen')}</h1><p>${t('Lukt verbinden niet, of gaat het traag? AutoCAN zoekt uit waar het hapert en wat je kunt doen.')}</p></div></div>
    <${Card} title=${t('Onderzoek starten')} icon="search" sub=${t('Duurt ongeveer een halve minuut. Er wordt niets aan je auto veranderd.')}>
      <div class="col" style="gap:10px">
        <${ConnectSteps} />
        <p class="small muted" style="margin:0">${t('Je kunt het onderzoek ook starten zonder verbinding.')}</p>
        <div class="row wrap"><${AsyncBtn} kind="primary" icon="play" busy=${running} onClick=${run}>${ran ? t('Opnieuw onderzoeken') : t('Start onderzoek')}<//>
          ${!connected && html`<span class="small faint">${t('Niet verbonden: AutoCAN test wat het kan.')}</span>`}</div>
        ${job && html`<${JobCard} job=${job} title=${t('Onderzoek')} />`}
        ${job && job.state === 'error' && html`<${ErrorNote} title=${t('Het onderzoek stopte')} error=${job.error || t('Onbekende fout.')} onRetry=${run} />`}
      </div>
    <//>
    ${err && html`<${ErrorNote} title=${t('Vorige uitslag laden lukte niet')} error=${err} onRetry=${load} />`}
    ${has ? html`<${Report} r=${report} />` : !running && !err && html`<${Card}><${Empty} icon="search" title=${t('Nog geen onderzoek gedaan')}>${t('Start hierboven; de uitslag verschijnt hier.')}<//><//>`}
    <${AdapterAdvice} />
    <${Disclosure} summary=${html`<span class="small">${t('Waarom zijn er namaak-adapters?')}</span>`}>
      <p class="small muted" style="margin:0">${t('Goedkope adapters doen zich vaak voor als een bekend merk, maar kunnen niet alles. Ze bevriezen of laten commando\'s weg. Lezen lukt dan soms wel, instellen meestal niet.')}</p>
    <//>
  </div>`;
}
