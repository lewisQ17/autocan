// App shell, design direction B "Ingenieurswerkbank" (docs/V6.md section 7): menubar / toolbar / [tree | workspace with document tabs |
// properties] / UDS log dock / status bar. Phone (< 700 px) keeps the bottom tab bar and the Meer sheet; < 1024 px the tree is a drawer
// and the properties a panel at the bottom. Also routing, modes, tour, search, PWA.
import { html, useState, useEffect, useRef, useMemo } from './lib.js';
import { Icon } from './icons.js';
import { useStore, loadPref, savePref } from './store.js';
import { appState, wsStatus, vehicle as vehicleStore } from './api.js';
import { Toasts, Sheet, Btn } from './ui.js';
import { EcuScreen } from './screens/ecus.js';
import { focusMode } from './screens/drive.js';
import { dashFocus } from './screens/dashboards.js';
import { HomeHub } from './screens/hubs/home.js';
import { DtcHub } from './screens/hubs/dtc.js';
import { DriveHub } from './screens/hubs/drive.js';
import { DashHub } from './screens/hubs/dash.js';
import { ScriptsHub } from './screens/hubs/scripts.js';
import { FunctionsHub } from './screens/hubs/functions.js';
import { DiscoverHub } from './screens/hubs/discover.js';
import { ConnectHub } from './screens/hubs/connect.js';
import { SettingsHub } from './screens/hubs/settings.js';
import { lazyScreen } from './screens/tabs.js';
import { REDIRECTS, resolveHash, hashParam, parseHash, visibleTabs } from './nav.js';
import { EstopFab, EstopBanner, actionsCanRun } from './estop.js';
import { useExpert, ModeToggle, isExpert } from './widgets.js';
import { HelpHost, GlossaryScreen } from './help.js';
import { SearchOverlay } from './search.js';
import { installAlertTap } from './screens/alerttap.js';
import { useTuneRequestsOpen, openText } from './tunereq.js';
import { MenuBar, ToolBar, moduleContext } from './shell/menubar.js';
import { Tree, moduleNameOf, treeData } from './shell/tree.js';
import { crumbFor, groupItems, vehicleLabel } from './shell/tree-model.js';
import { StatusBar, useV6Status } from './shell/statusbar.js';
import { UdsLogDock } from './shell/udslog.js';
import { PropsPane } from './shell/propspane.js';
import { DocTabs } from './shell/doctabs.js';
import { docFromHash, openDoc } from './shell/workspace.js';
import { explainFor } from './shell/explain.js';
import { HelpButton } from './screens/v9/program-help.js';
import { useLang } from './i18n-hook.js';
import { t } from './i18n.js';

// Own alerts (sound on this device) and lap events arrive on the app's one WebSocket: tap it before the client opens it.
try { installAlertTap(); } catch (e) { console.warn('meldingen op dit toestel niet beschikbaar', e); }

const GarageScreen = lazyScreen(() => import('./screens/garage.js'), 'GarageScreen', 'Garage');
const ExportScreen = lazyScreen(() => import('./screens/export.js'), 'ExportScreen', 'Exporteren');
const BuyingScreen = lazyScreen(() => import('./screens/buying.js'), 'BuyingScreen', 'Aankoopcontrole');
const TuneScreen = lazyScreen(() => import('./screens/tune.js'), 'TuneScreen', 'Tunen');
// v6 workbench screens (packages d and e of docs/V6.md); a missing file only loses its own screen.
const TopologyScreen = lazyScreen(() => import('./screens/v6/topology.js'), 'TopologyScreen', 'Topologie');
const ModuleScreen = lazyScreen(() => import('./screens/v6/module.js'), 'ModuleScreen', 'Module');
const ServiceScreen = lazyScreen(() => import('./screens/v6/service.js'), 'ServiceScreen', 'Servicefuncties');
const DisplaysScreen = lazyScreen(() => import('./screens/v6tools/displays.js'), 'DisplaysScreen', 'Eigen displays');
const ReportScreen = lazyScreen(() => import('./screens/v6tools/report.js'), 'ReportScreen', 'Rapport');
const LearnTapScreen = lazyScreen(() => import('./screens/v6tools/learntap.js'), 'LearnTapScreen', 'Meekijken en leren');
const ReplaceScreen = lazyScreen(() => import('./screens/v6tools/replace.js'), 'ReplaceScreen', 'Module vervangen');
// v7 (docs/V7.md): read-only checks, recipe sharing, the owner's own method / key file.
const OdoScreen = lazyScreen(() => import('./screens/v7/odo.js'), 'OdoScreen', 'Kilometerstand-check');
const TpmsScreen = lazyScreen(() => import('./screens/v7/tpms.js'), 'TpmsScreen', 'Bandenspanning');
const ContributeScreen = lazyScreen(() => import('./screens/v7/contribute.js'), 'ContributeScreen', 'Deel wat werkt');
const ShareScreen = lazyScreen(() => import('./screens/v7/share.js'), 'ShareScreen', 'Recepten delen');
const OwnerScreen = lazyScreen(() => import('./screens/v7/owner.js'), 'OwnerScreen', 'Eigen methode en sleutel');

// Fifteen screens. `keywords` feed global search (the words of the screens that were merged into a tab stay here, so old search
// terms still find the new place); `expert` routes stay reachable by URL but are only listed in Expert mode. Tabs: nav.js TABS.
// `navHash` is what the menu opens when that differs from the bare id.
export const ROUTES = [
  { id: 'home', label: 'Thuis', icon: 'home', sub: 'Hoe gaat het met mijn auto?', C: HomeHub, keywords: 'start overzicht verdict gezondheid scan chassisnummer vin keuring keuringstests readiness details accutest' },
  { id: 'dtc', label: 'Foutcodes', icon: 'alert', sub: 'Uitleg en oorzaken', C: DtcHub, keywords: 'dtc storing fout motorlampje zelftests mode 06 mode6 katalysator slijtage' },
  { id: 'drive', label: 'Rijden', icon: 'route', sub: 'Cockpit, ritten en metingen', C: DriveHub, keywords: 'cockpit rit ritten snelheid verbruik gps gpx score prestaties dyno vermogen koppel pk 0-100 optrekken rondetijd circuit' },
  { id: 'dash', label: 'Mijn scherm', icon: 'gauge', sub: 'Je meters en alle waarden', C: DashHub, keywords: 'dashboard meters gauge hud live waarden pid sensoren grafieken' },
  { id: 'connect', label: 'Verbinden', icon: 'plug', sub: 'Adapter kiezen, verbinden en testen', C: ConnectHub, keywords: 'adapter obd bluetooth wifi usb test dokter kloon snelheid speedtest' },
  { id: 'garage', label: 'Garage', icon: 'car', sub: 'Je auto\'s en onderhoud', C: GarageScreen, keywords: 'onderhoud herinnering kilometerstand' },
  { id: 'buying', label: 'Aankoopcontrole', icon: 'shield', sub: 'Tweedehandsauto bekijken', C: BuyingScreen, keywords: 'kopen tweedehands gewist foutcodes kilometerstand teruggedraaid verkoper keuring controle occasion' },
  { id: 'tune', label: 'Tunen', icon: 'engine', sub: 'Kaarten van de motorcomputer bekijken en controleren', C: TuneScreen, keywords: 'ecu kalibratie remap chiptuning vermogen koppel pk zuiniger boost ontsteking kaarten tabellen profiel datalog log flash schrijven beeld stock xdf a2l kaartzoeker checksum hex s19 srecord breedband lambda egt dyno rollenbank signalen did werkplaats klant eerste test' },
  { id: 'export', label: 'Exporteren', icon: 'download', sub: 'Alles meenemen in één bestand', C: ExportScreen, keywords: 'download csv gpx zip' },
  { id: 'scripts', label: 'Scripts', icon: 'code', sub: 'Meldingen, bibliotheek en eigen scripts', navHash: 'scripts?tab=meldingen', C: ScriptsHub, keywords: 'automatisering regels meldingen alarm waarschuwing geluid piep drempel te heet grens bibliotheek voorbeelden uitgevoerd logboek' },
  { id: 'functions', label: 'Functies', icon: 'wrench', sub: 'Wat je auto kan en wat aan staat', C: FunctionsHub, keywords: 'opties aanzetten coderen uds schrijven' },
  { id: 'discover', label: 'Ontdekken', icon: 'sparkle', sub: 'Wat je auto allemaal doorgeeft', C: DiscoverHub, keywords: 'decoderen automatisch signalen zoeken can-monitor canbus berichten sniffer opname opnames replay log' },
  { id: 'settings', label: 'Instellingen', icon: 'settings', sub: 'Voorkeuren, agents en logboek', C: SettingsHub, keywords: 'opties logboek agents mcp toegang token koppelen' },
  { id: 'woorden', label: 'Woordenlijst', icon: 'info', sub: 'Moeilijke woorden in gewone taal', C: GlossaryScreen, keywords: 'uitleg help betekent' },
  { id: 'ecus', label: 'Modules', icon: 'layers', sub: 'Alle modules en UDS', C: EcuScreen, expert: true, keywords: 'ecu uds regeleenheden' },
  // v6 workbench (docs/V6.md). `hidden`: reachable by address and the tree, not listed in search or the Meer sheet (needs a module).
  { id: 'topologie', label: 'Topologie', icon: 'can', sub: 'Alle modules van je auto en hoe ze verbonden zijn', C: TopologyScreen, keywords: 'netwerk modules volledige scan systeemscan gateway sgw bus wiTECH' },
  { id: 'module', label: 'Module', icon: 'chip', sub: 'Eén module: identificatie, foutcodes, live, actuatoren, service', C: ModuleScreen, hidden: true, keywords: 'identificatie softwareversie freeze frame' },
  { id: 'service', label: 'Servicefuncties', icon: 'wrench', sub: 'Garagewerk stap voor stap, met jouw akkoord', C: ServiceScreen, keywords: 'onderhoud olie service reset handrem epb stuurhoek kalibratie gasklep accu registreren roetfilter dpf regeneratie injector ontluchten bandenspanning tpms adas camera radar actuator test' },
  { id: 'displays', label: 'Eigen displays', icon: 'activity', sub: 'Waarden van meerdere modules samen, met grafiek en opname', C: DisplaysScreen, keywords: 'did grafiek opnemen afspelen kanalen' },
  { id: 'rapport', label: 'Rapport', icon: 'doc', sub: 'Voor en na het werk, om af te drukken', C: ReportScreen, keywords: 'werkplaatsrapport afdrukken pdf voor na' },
  { id: 'leren', label: 'Meekijken en leren', icon: 'record', sub: 'Meeluisteren terwijl een garage iets doet', C: LearnTapScreen, keywords: 'alfaobd multiecuscan mes meekijkkabel opnemen recept' },
  { id: 'vervangen', label: 'Module vervangen', icon: 'refresh', sub: 'Instellingen van de oude module overnemen', C: ReplaceScreen, keywords: 'tweedehands module coderen proxi variantcodering' },
  { id: 'kilometer', label: 'Kilometerstand-check', icon: 'gauge', sub: 'Klopt de kilometerstand overal in de auto?', C: OdoScreen, keywords: 'km teller teruggedraaid odometer car-pass carpass tweedehands vergelijken' },
  { id: 'banden', label: 'Bandenspanning', icon: 'activity', sub: 'Druk en temperatuur per band', C: TpmsScreen, keywords: 'tpms banden druk bar sensor wiel lekke band' },
  { id: 'delen', label: 'Recepten delen', icon: 'download', sub: 'Eigen recepten bewaren of een bestand ophalen', C: ShareScreen, keywords: 'exporteren importeren recept bestand vriend uitwisselen' },
  { id: 'bijdragen', label: 'Deel wat werkt', icon: 'download', sub: 'Help mee, deel op GitHub, haal recepten van anderen', C: ContributeScreen, keywords: 'delen rapport github issue bijdragen community gemeenschap testrapport recept insturen pull request help mee slot sleutel bouwsteen module idee wissen' },
  { id: 'eigen', label: 'Eigen methode en sleutel', icon: 'shield', sub: 'Jouw eigen plug-in en sleutelbestand beheren', C: OwnerScreen, keywords: 'plug-in methode sleutelbestand sha256 flash 0x27 beveiligde toegang eigen checksum rijkritisch' },
];
const routeById = (id) => ROUTES.find((r) => r.id === id);
const ROUTE_IDS = ROUTES.map((r) => r.id);
export { REDIRECTS, hashParam };
// Navigation per docs/V3.md and samenvoegplan M13: four primary tabs + Meer on a phone.
export const PRIMARY = ['home', 'dtc', 'drive', 'dash'];
// The one navigation source: the tree, the Meer sheet and the location line ("Groep › Scherm › tab") all read these six groups.
// An item is a route id, or a pseudo item {id, label, icon, hash | action, expert} for a place that is not a screen of its own.
// The car group has no fixed title: it shows the car's name (tree-model.js vehicleLabel). Plain literals only (tests evaluate this block).
export const NAV_GROUPS = [
  { id: 'voertuig', title: null, items: ['home', 'connect', 'topologie', 'garage', 'buying', 'kilometer'] },
  { id: 'diagnose', title: 'Diagnose', items: ['dtc', 'dash', 'displays', 'drive', 'discover', 'banden'] },
  { id: 'service', title: 'Service en tests', items: ['service', { id: 'actuator', label: 'Actuatortests', icon: 'play', hash: 'service?kind=actuator', sub: 'Een onderdeel even laten werken om het te testen' }, 'rapport'] },
  { id: 'coderen', title: 'Coderen en leren', items: ['functions', 'leren', 'vervangen', 'tune', 'delen', 'eigen'] },
  { id: 'gegevens', title: 'Gegevens', items: ['scripts', 'export', { id: 'opnames', label: 'Opnames', icon: 'record', hash: 'discover?tab=opnames', expert: true, sub: 'Opgenomen CAN-verkeer bekijken en afspelen' }] },
  { id: 'hulp', title: 'Hulp en instellingen', items: ['settings', 'bijdragen', 'woorden', { id: 'tour', label: 'Rondleiding', icon: 'bulb', action: 'tour', sub: 'Nog eens de uitleg bekijken' }, 'ecus', { id: 'udslog', label: 'UDS-log', icon: 'list', action: 'udslog', expert: true, sub: 'Elk bericht naar en van de modules' }] },
];

/** Which screen the page address points at. Old screen ids are redirected (address replaced, query kept) to their tab. */
function routeFromUrl() {
  const r = resolveHash(location.hash, { expert: isExpert(), routeIds: ROUTE_IDS });
  if (r.canonical) location.replace(`#${r.canonical}`);
  if (r.route) return r.route;
  const q = new URLSearchParams(location.search).get('tab');
  if (q && (ROUTE_IDS.includes(q) || REDIRECTS[q])) {
    const rq = resolveHash(`#${q}`, { expert: isExpert(), routeIds: ROUTE_IDS });
    if (rq.canonical) location.replace(`#${rq.canonical}`);
    return rq.route;
  }
  return null;
}
export function go(id) {
  if (location.hash !== `#${id}`) location.hash = id;
}

function OfflineBanner() {
  const ws = useStore(wsStatus);
  const [show, setShow] = useState(false);
  useEffect(() => {
    if (ws === 'open') { setShow(false); return undefined; }
    const tm = setTimeout(() => setShow(true), 2500); // avoid flashing on short reconnects
    return () => clearTimeout(tm);
  }, [ws]);
  if (!show) return null;
  return html`<div class="offline" role="status"><${Icon} name="alert" />
    <span>${t('Geen verbinding met de AutoCAN-server. Opnieuw proberen…')}</span></div>`;
}

// ---------------------------------------------------------------- first-run tour
const TOUR = [
  { icon: 'home', title: 'Welkom bij AutoCAN', text: 'Op Thuis zie je in gewone taal hoe het met je auto gaat, wat je nu best doet en of je kan rijden.' },
  { icon: 'plug', title: 'Eerst verbinden', text: 'Steek de adapter in de OBD-poort van je auto, zet het contact aan en kies je adapter bij Verbinden. Daar staat in stappen hoe dat gaat, ook als je dit nog nooit deed. Werkt het niet? Dan kan je bij Verbinden, tab Adapter testen, je adapter testen.' },
  { icon: 'alert', title: 'Foutcodes in gewone taal', text: 'Foutcodes krijgen uitleg: wat het betekent, wat je best nakijkt en of je kan rijden.' },
  { icon: 'gauge', title: 'Mijn scherm', text: 'Stel je eigen meters samen, per pagina. Kies wat je wil zien, of begin met een kant-en-klaar scherm. Op het tabblad Alle waarden zie je elke waarde die je auto geeft.' },
  { icon: 'search', title: 'Zoeken en uitleg', text: 'Met het vergrootglas vind je alles terug. Bij moeilijke woorden staat een tik op "wat betekent dit?".' },
  { icon: 'settings', title: 'Eenvoudig of Expert', text: 'AutoCAN start in Eenvoudig. Bovenaan rechts (op je telefoon bij Meer) zet je Expert aan voor technische zaken zoals CAN en modules.' },
];

function Tour({ open, onDone }) {
  const [step, setStep] = useState(0);
  if (!open) return null;
  const s = TOUR[step];
  const last = step === TOUR.length - 1;
  return html`<${Sheet} open onClose=${onDone} label=${t('Rondleiding')}>
    <div class="tour">
      <div class="tour-ic"><${Icon} name=${s.icon} /></div>
      <h2>${t(s.title)}</h2>
      <p class="muted">${t(s.text)}</p>
      <div class="tour-dots" aria-hidden="true">${TOUR.map((_, i) => html`<i key=${i} class=${i === step ? 'on' : ''}></i>`)}</div>
      <div class="row">
        <${Btn} kind="ghost" onClick=${onDone}>${t('Overslaan')}<//>
        <span class="grow"></span>
        ${step > 0 && html`<${Btn} onClick=${() => setStep(step - 1)}>${t('Terug')}<//>`}
        <${Btn} kind="primary" onClick=${() => (last ? onDone() : setStep(step + 1))}>${last ? t('Klaar') : t('Volgende')}<//>
      </div>
    </div>
  <//>`;
}

// ---------------------------------------------------------------- PWA
function registerServiceWorker() {
  if (new URLSearchParams(location.search).get('mock') === '1') return;   // demo mode: nothing to keep offline, and no stale demo shell
  if (!('serviceWorker' in navigator)) return;                             // plain http on the LAN is not a secure context: no worker there, the app simply works without it
  const list = () => [...new Set(performance.getEntriesByType('resource').map((e) => e.name).filter((u) => u.startsWith(location.origin) && !u.includes('/api/')))];
  navigator.serviceWorker.register('sw.js', { scope: './' }).then(async () => {
    const reg = await navigator.serviceWorker.ready;
    if (reg.active) reg.active.postMessage({ type: 'cache-shell', urls: list() });
  }).catch((e) => console.debug('service worker niet beschikbaar', e.message));
}

const WIDE = '(min-width: 1280px)';
const useWide = () => {
  const [w, setW] = useState(() => typeof matchMedia !== 'function' || matchMedia(WIDE).matches);
  useEffect(() => {
    if (typeof matchMedia !== 'function') return undefined;
    const mq = matchMedia(WIDE);
    const on = () => setW(mq.matches);
    mq.addEventListener('change', on);
    return () => mq.removeEventListener('change', on);
  }, []);
  return w;
};

export function App() {
  useLang();   // re-render the whole tree when the language changes (i18n.js)
  const s = useStore(appState);
  const veh = useStore(vehicleStore);
  const expert = useExpert();
  const wide = useWide();
  const [route, setRoute] = useState(routeFromUrl());
  const [hash, setHash] = useState(() => location.hash);
  const [more, setMore] = useState(false);
  const [search, setSearch] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const [tour, setTour] = useState(() => shouldAutoTour());
  const [logPref, setLogPref] = useState(() => loadPref('udslogOpen', false));
  const [propsPref, setPropsPref] = useState(() => loadPref('propsOpen', true));
  const [propsFold, setPropsFold] = useState(false);   // narrow screen: the explanation panel starts shut (it took half a phone screen)
  const ws = useStore(wsStatus);
  const content = useRef(null);
  useEffect(() => {
    const on = () => {
      setRoute(routeFromUrl()); setHash(location.hash); setMore(false); setDrawer(false);
      if (content.current) content.current.scrollTop = 0;
    };
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  useEffect(() => {
    const on = (e) => {
      if ((e.key === 'k' || e.key === 'K') && (e.metaKey || e.ctrlKey)) { e.preventDefault(); setSearch((v) => !v); }
      else if (e.key === 'Escape') setDrawer(false);
    };
    document.addEventListener('keydown', on);
    return () => document.removeEventListener('keydown', on);
  }, []);
  useEffect(() => {
    registerServiceWorker();
  }, []);
  useEffect(() => {   // page was opened from the offline shell (no valid UI token): reload for a fresh one as soon as the server answers
    if (ws === 'open' && document.querySelector('meta[name="autocan-offline-shell"]')) location.reload();
  }, [ws]);
  const finishTour = () => { setTour(false); savePref('tourDone', true); };

  // without an address: the network view once the car was scanned, else Thuis
  const fallback = veh && veh.scanned_at ? 'topologie' : 'home';
  const active = route || fallback;
  const R = routeById(active) || routeById('home');
  const curHash = route ? hash : `#${active}`;
  const { params } = parseHash(curHash);
  const modKey = moduleContext(active, params);
  const tdata = useStore(treeData);   // module names arrive later than the address: retitle the tab then
  useEffect(() => {
    openDoc(docFromHash(curHash, { labelOf: (id) => (routeById(id) || {}).label, moduleName: moduleNameOf }));
  }, [curHash, tdata]);

  const inMore = !PRIMARY.includes(active);
  const focus = (useStore(focusMode) && active === 'drive') || (useStore(dashFocus) && active === 'dash');
  const estopVisible = useStore(appState, actionsCanRun);   // the phone's floating Noodstop: the Meer sheet keeps room for it (has-estop)
  const openReq = useTuneRequestsOpen();
  const status = useV6Status();
  // the number of open requests of an outside AI next to Tunen (docs/V4.md "v4.2"); plain number, no pill
  const reqCount = (id) => (id === 'tune' && openReq > 0 ? html`<span class="nav-n" title=${openText(openReq)}><span aria-hidden="true">${openReq}</span><span class="sr">${openText(openReq)}</span></span>` : null);
  const listed = useMemo(() => ROUTES.filter((r) => !r.hidden), []);
  const crumb = crumbFor(curHash, { groups: NAV_GROUPS, routes: ROUTES, moduleName: moduleNameOf, tabsOf: (rid) => visibleTabs(rid, expert, true), expert, vehicle: veh });
  const logOpen = expert && logPref;
  const setLogOpen = (v) => { setLogPref(v); savePref('udslogOpen', v); };
  const setPropsOpen = (v) => { setPropsPref(v); savePref('propsOpen', v); };
  const propsHidden = wide && !propsPref;                            // owner request 2026-12-19: weg te doen in beide modi, keuze onthouden
  const propsOpen = wide ? true : propsFold;
  const fallbackProps = { title: R.label, subtitle: R.sub, explain_nl: explainFor(R.id), groups: [], actions: [] };
  const ctx = {
    go, expert, modKey, setSearch, setTour, logOpen, setLogOpen, propsOpen: !propsHidden, setPropsOpen,
    toggleDrawer: () => setDrawer((d) => !d),
  };
  const treeAction = (a) => { if (a === 'udslog') setLogOpen(!logPref); else if (a === 'tour') setTour(true); };
  return html`<div class=${`b-app shell ${focus ? 'focus' : ''} ${drawer ? 'drawer' : ''} ${estopVisible ? 'has-estop' : ''}`}>
    <${MenuBar} ctx=${ctx} />
    <${ToolBar} ctx=${ctx} />
    <${OfflineBanner} />
    <${EstopBanner} />
    <div class=${`b-body ${propsHidden ? 'no-props' : ''}`}>
      <nav class="b-pane b-tree" aria-label=${t('Voertuig en functies')}>
        <${Tree} routes=${ROUTES} groups=${NAV_GROUPS} hash=${curHash} expert=${expert} go=${go} onAction=${treeAction} count=${(r) => reqCount(r.id)} />
      </nav>
      <div class="b-scrim" onClick=${() => setDrawer(false)} aria-hidden="true"></div>
      <section class="b-ws">
        <${DocTabs} go=${go} onEmpty=${() => { go(fallback); openDoc(docFromHash(`#${fallback}`, { labelOf: (id) => (routeById(id) || {}).label })); }} />
        <${Crumb} items=${crumb} go=${go} help=${html`<${HelpButton} route=${active} tab=${params.get('tab') || (visibleTabs(active, expert, true)[0] || {}).id} go=${go} />`} />
        <div class="b-c" ref=${content} id="b-workspace" role="tabpanel">
          <main key=${active}><${R.C} go=${go} /></main>
        </div>
        ${logOpen && html`<${UdsLogDock} onClose=${() => setLogOpen(false)} />`}
      </section>
      ${!propsHidden && html`<${PropsPane} fallback=${fallbackProps} open=${propsOpen} setOpen=${setPropsFold} onClose=${wide ? () => setPropsOpen(false) : null} />`}
    </div>
    <${StatusBar} status=${status} />
    <nav class="tabbar" aria-label=${t('Hoofdmenu')}>
      ${PRIMARY.map((id) => { const r = routeById(id); return html`<button key=${id} aria-current=${id === active ? 'page' : undefined} onClick=${() => go(id)}><${Icon} name=${r.icon} />${t(r.label)}</button>`; })}
      <button aria-current=${inMore ? 'page' : undefined} onClick=${() => setMore(true)}><${Icon} name="more" /><span class="tb-l">${t('Meer')}${PRIMARY.includes('tune') ? null : reqCount('tune')}</span></button>
    </nav>
    <${Sheet} open=${more} onClose=${() => setMore(false)} label=${t('Meer')}>
      <div class="more-top"><span class="more-h" style="margin:0">${t('Weergave')}</span><${ModeToggle} /></div>
      ${NAV_GROUPS.map((g) => {
        const items = groupItems(g, ROUTES, expert).filter((it) => !PRIMARY.includes(it.id));
        if (!items.length) return null;
        const open = (it) => { setMore(false); if (it.action) treeAction(it.action); else go(it.hash); };
        return html`<div key=${g.id}><div class="more-h">${t(g.id === 'voertuig' ? vehicleLabel(veh) : g.title)}</div><div class="more-grid">
          ${items.map((it) => html`<button key=${it.id} onClick=${() => open(it)}>
            <${Icon} name=${it.icon} /><span class="t">${t(it.label)}${reqCount(it.id)}</span><span class="s">${t(it.sub)}</span></button>`)}
        </div></div>`;
      })}
    <//>
    <${SearchOverlay} open=${search} onClose=${() => setSearch(false)} routes=${listed} go=${go} />
    <${HelpHost} />
    <${Tour} open=${tour} onDone=${finishTour} />
    <${EstopFab} />
    <${Toasts} />
  </div>`;
}

/** The location line under the document tabs: "Groep › Scherm › (module) › tab". Earlier parts that have an address are buttons. */
function Crumb({ items, go: goTo, help }) {
  if (!items || !items.length) return null;
  const last = items.length - 1;
  return html`<nav class="b-crumb" aria-label=${t('Je bent hier')}><ol>
    ${items.map((c, i) => html`<li key=${i} class="cs">${i > 0 && html`<span class="sep" aria-hidden="true">›</span>`}${i === last
      ? html`<span class="cur" aria-current="page" title=${t(c.label)}>${t(c.label)}</span>`
      : c.hash ? html`<button onClick=${() => goTo(c.hash)} title=${t(c.label)}>${t(c.label)}</button>` : html`<span title=${t(c.label)}>${t(c.label)}</span>`}</li>`)}
  </ol>${help}</nav>`;
}


// First run only. Demo mode (?mock=1) skips it unless &tour=1, so scripted demos and screen tests are not covered by it.
function shouldAutoTour() {
  if (loadPref('tourDone', false)) return false;
  const q = new URLSearchParams(location.search);
  return q.get('mock') !== '1' || q.get('tour') === '1';
}
