// Navigation tables and hash handling (docs/research/samenvoegplan.md, Stap 0.B). Pure: no screens and no stores imported, so the
// redirect rules can be unit-tested in node.
//
// A page address looks like  #route?tab=x&other=y . Fourteen routes remain; the other old route ids are only REDIRECTS now.
import { useState, useEffect } from './lib.js';
import { t } from './i18n.js';

/** Tabs per route, in order; the first visible one is the default. `expert` tabs are hidden in Eenvoudig, also when typed in the address. */
export const TABS = {
  home: [{ id: 'thuis', label: 'Thuis' }, { id: 'details', label: 'Details van de scan' }],
  dash: [{ id: 'scherm', label: 'Mijn scherm' }, { id: 'waarden', label: 'Alle waarden' }],
  drive: [{ id: 'cockpit', label: 'Cockpit' }, { id: 'ritten', label: 'Ritten' }, { id: 'meten', label: 'Meten' }],   // open for Eenvoudig: screens/performance.js shows only Optrekken there; Vermogen and Rondetijden are Expert parts
  dtc: [{ id: 'codes', label: 'Foutcodes' }, { id: 'zelftests', label: 'Zelftests motor', expert: true }],
  scripts: [{ id: 'meldingen', label: 'Meldingen' }, { id: 'bibliotheek', label: 'Bibliotheek' }, { id: 'eigen', label: 'Eigen scripts' }, { id: 'uitgevoerd', label: 'Uitgevoerd' }],
  functions: [{ id: 'merk', label: 'Voor jouw merk' }, { id: 'coderen', label: 'Coderen', expert: true }],
  discover: [{ id: 'ontdekken', label: 'Ontdekken' }, { id: 'monitor', label: 'CAN-monitor', expert: true }, { id: 'opnames', label: 'Opnames', expert: true }],
  connect: [{ id: 'verbinden', label: 'Verbinden' }, { id: 'test', label: 'Adapter testen' }],
  tune: [{ id: 'overzicht', label: 'Overzicht' }, { id: 'kaarten', label: 'Kaarten' }, { id: 'profielen', label: 'Profielen' }, { id: 'logs', label: 'Logs' }, { id: 'signalen', label: 'Signalen' }, { id: 'werkplaats', label: 'Werkplaats' }, { id: 'ai', label: 'AI' }, { id: 'schrijven', label: 'Schrijven', expert: true }],
  settings: [{ id: 'instellingen', label: 'Instellingen' }, { id: 'agents', label: 'Agents' }],
  // v6 workbench: the tabs of one module (#module?key=K&tab=...); Coderen only in Expert
  module: [{ id: 'ident', label: 'Identificatie' }, { id: 'dtc', label: 'Foutcodes' }, { id: 'live', label: 'Live' }, { id: 'actuatoren', label: 'Actuatoren' }, { id: 'service', label: 'Service' }, { id: 'coderen', label: 'Coderen', expert: true }],
};
/** Entries of TABS that are a folded SECTION of the first tab, not a tab of their own: they keep their address (#home?tab=details, #dtc?tab=zelftests),
 *  their label and their Expert flag (search, redirects), but the screen shows no tab bar for them. */
export const SECTIONS = { home: ['details'], dtc: ['zelftests'] };
const localized = (x) => ({ ...x, label: t(x.label) });   // TABS keeps the Dutch source; what screens get is read through t() at render time
export const tabMeta = (route, tab) => { const x = (TABS[route] || []).find((tb) => tb.id === tab); return x ? localized(x) : null; };
/** `raw`: the Dutch source labels (for comparing with route labels, e.g. the location line). */
export const visibleTabs = (route, expert, raw = false) => (TABS[route] || []).filter((tb) => (!tb.expert || expert) && !(SECTIONS[route] || []).includes(tb.id)).map((x) => (raw ? x : localized(x)));

/** Old route id -> where it lives now. Every id that used to be a screen keeps working. */
export const REDIRECTS = {
  overview: { route: 'home', tab: 'details' },
  live: { route: 'dash', tab: 'waarden' },
  trips: { route: 'drive', tab: 'ritten' },
  perf: { route: 'drive', tab: 'meten' },
  selftests: { route: 'dtc', tab: 'zelftests' },
  scripts: { route: 'scripts', tab: 'eigen' },        // a bare #scripts used to be the editor; the menu opens #scripts?tab=meldingen
  library: { route: 'scripts', tab: 'bibliotheek' },
  alerts: { route: 'scripts', tab: 'meldingen' },
  coding: { route: 'functions', tab: 'coderen' },
  can: { route: 'discover', tab: 'monitor' },
  rec: { route: 'discover', tab: 'opnames' },
  doctor: { route: 'connect', tab: 'test' },
  agents: { route: 'settings', tab: 'agents' },
};

/** Split an address hash ("#route?a=b") into its route id and query parameters. */
export function parseHash(hash) {
  const raw = String(hash || '').replace(/^#\/?/, '');
  const q = raw.indexOf('?');
  const id = q < 0 ? raw : raw.slice(0, q);
  return { id, params: new URLSearchParams(q < 0 ? '' : raw.slice(q + 1)) };
}
export function buildHash(route, params) {
  const s = params && typeof params.toString === 'function' ? params.toString() : '';
  return s ? `${route}?${s}` : route;
}

/**
 * Decide where an address points. Returns {route, canonical}: `route` is a live route id (or null for an unknown/empty address) and
 * `canonical` the hash (without #) the address should be replaced by, or null when it is fine as typed.
 * - an old id is redirected to its new route and tab; other parameters (for instance leer=...) are kept;
 * - a redirect never overrides a tab that is already in the address (so #scripts?tab=bibliotheek stays);
 * - a redirect to an Expert tab keeps that tab in the address, but in Eenvoudig the screen shows the route's first tab instead (screens/tabs.js).
 */
export function resolveHash(hash, { routeIds = Object.keys(TABS) } = {}) {
  const { id, params } = parseHash(hash);
  const red = REDIRECTS[id];
  if (red && !(red.route === id && params.has('tab'))) {
    const next = new URLSearchParams(params);
    if (!next.has('tab')) next.set('tab', red.tab);   // an Expert tab stays in the address (switching to Expert later opens it); Tabbed keeps it closed in Eenvoudig
    return { route: red.route, canonical: buildHash(red.route, next) };
  }
  if (routeIds.includes(id)) return { route: id, canonical: null };
  return { route: null, canonical: null };
}

/** One parameter of the current page address (#route?name=value), or null. */
export function hashParam(name) {
  return parseHash(location.hash).params.get(name);
}
/** Same, re-read when the address changes. */
export function useHashParam(name) {
  const [v, setV] = useState(() => hashParam(name));
  useEffect(() => {
    const on = () => setV(hashParam(name));
    window.addEventListener('hashchange', on);
    on();
    return () => window.removeEventListener('hashchange', on);
  }, [name]);
  return v;
}
/** Set (or, with null/'', remove) one parameter of the current page address; the route and the other parameters stay. A real address change, so Back works. */
export function setHashParam(name, value) {
  const { id, params } = parseHash(location.hash);
  if (value == null || value === '') params.delete(name); else params.set(name, value);
  const h = buildHash(id, params);
  if (location.hash !== `#${h}`) location.hash = h;
}
/** Open a tab of a route (a real address change, so Back works). */
export function openTab(route, tab) {
  const h = `${route}?tab=${tab}`;
  if (location.hash !== `#${h}`) location.hash = h;
}
