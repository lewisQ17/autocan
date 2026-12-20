// Pure logic of the v6 shell (package c), evaluated in node: buildTree, statusSegments, theme, nav TABS.module, workspace docs,
// default explanations. Prints one JSON object on the last line.
const store = new Map();
globalThis.localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
const meta = { attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } };
globalThis.document = { documentElement: { dataset: {} }, querySelector: (s) => (s === 'meta[name="theme-color"]' ? meta : null) };
const WEB = new URL('../../autocan/web/js/', import.meta.url);
const tm = await import(new URL('shell/tree-model.js', WEB));
const sm = await import(new URL('shell/status-model.js', WEB));
const nav = await import(new URL('nav.js', WEB));
const ws = await import(new URL('shell/workspace.js', WEB));
const ex = await import(new URL('shell/explain.js', WEB));
const fs = await import('node:fs');

const out = {};
const flat = (nodes) => nodes.flatMap((n) => [n, ...flat(n.children)]);
const find = (tree, id) => flat(tree).find((n) => n.id === id) || null;
// ROUTES and NAV_GROUPS straight from app.js (app.js imports screens, so it cannot be loaded in node): one line per route, groups are plain literals
const appText = fs.readFileSync(new URL('app.js', WEB), 'utf8');
const routesBlock = appText.slice(appText.indexOf('export const ROUTES = ['), appText.indexOf('];', appText.indexOf('export const ROUTES = [')));
const routes = [...routesBlock.matchAll(/^  \{ id: '([a-z0-9]+)', label: '([^']*)', icon: '([a-z0-9]+)'(.*)$/gm)].map((m) => {
  const nav = /navHash: '([^']+)'/.exec(m[4]);
  return { id: m[1], label: m[2], icon: m[3], expert: /expert: true/.test(m[4]), hidden: /hidden: true/.test(m[4]), navHash: nav ? nav[1] : undefined };
});
const groupsStart = appText.indexOf('export const NAV_GROUPS = ');
const groups = new Function(`return ${appText.slice(appText.indexOf('[', groupsStart), appText.indexOf('];', groupsStart) + 1)}`)();
out.groups = groups.map((g) => g.id);

// ---- tree: vehicle without a scan
{
  const t = tm.buildTree({ vehicle: null, topology: null, recipes: [], routes, groups, hash: '', expert: false });
  const topo = find(t, 'topologie');
  out.noScan = { top: t.map((n) => n.id), vehicleLabel: t[0].label, topoKids: topo.children.map((c) => [c.label, c.mark]),
    car: t[0].children.map((c) => c.id), allGroups: t.every((n) => n.group && n.open && !n.hash),
    anyActive: flat(t).some((n) => n.active) };
}
// ---- every listed route exactly once in the tree (module and hidden routes not), in both modes; Expert items only in Expert
for (const expert of [false, true]) {
  const t = tm.buildTree({ vehicle: null, topology: null, recipes: [], routes, groups, hash: '', expert });
  const ids = flat(t).filter((n) => !n.group).map((n) => n.id);
  const hashes = flat(t).map((n) => n.hash);
  const want = routes.filter((r) => !r.hidden && (expert || !r.expert)).map((r) => r.id);
  out[expert ? 'onceExpert' : 'onceEenvoudig'] = {
    counts: Object.fromEntries(want.map((id) => [id, ids.filter((x) => x === `route:${id}` || x === id || x === `fn:${id}`).length])),
    module: ids.filter((x) => x === 'route:module').length,
    expertItems: ['fn:opnames', 'route:ecus', 'fn:udslog'].map((x) => ids.includes(x)),
    labels: Object.fromEntries(flat(t).filter((n) => n.id.startsWith('route:') || n.id.startsWith('fn:') || n.id === 'topologie').map((n) => [n.id, n.label])),
    tour: (find(t, 'fn:tour') || {}).action || null, opnamesHash: hashes.includes('discover?tab=opnames'),
  };
}
// ---- location line
{
  const v = { vin_info: { manufacturer: 'Alfa Romeo', model_year: 2019 } };
  const c = (h, expert = false) => tm.crumbFor(h, { groups, routes, expert, vehicle: v, moduleName: (k) => (k === 'ecm' ? 'Motor' : null) }).map((x) => x.label);
  out.crumbs = {
    dtc: c('#dtc'), ritten: c('#drive?tab=ritten'), module: c('#module?key=ecm&tab=dtc'), remmen: c('#service?cat=remmen'),
    actuator: c('#service?kind=actuator'), opnames: c('#discover?tab=opnames', true), opnamesEenvoudig: c('#discover?tab=opnames', false),
    unknown: c('#nope'), zelftests: c('#dtc?tab=zelftests', true), coderenEenvoudig: c('#module?key=ecm&tab=coderen', false),
    scherm: c('#dash?tab=scherm'), bib: c('#scripts?tab=bibliotheek'), leren: c('#leren'), empty: c(''),
    hashes: tm.crumbFor('#module?key=ecm&tab=dtc', { groups, routes, vehicle: v }).map((x) => x.hash),
  };
}
// ---- tree: modules incl. critical, gateway lock, error; recipes grouped
const topology = { scanned_at: 1, buses: [{ index: 0, name: 'CAN-C', bitrate: 500000 }], gateway: { present: true },
  modules: [
    { key: 'ecm', name: 'Motor', short: 'ECM', role: 'ecm', tx_id: 0x7e0, extended: false, bus: 0, critical: true, status: 'err' },
    { key: 'sgw', name: 'Security Gateway', short: 'SGW', role: 'sgw', tx_id: 0x18dac0f1, extended: true, bus: 0, critical: false, status: 'lock' },
    { key: 'radio', name: 'Radio', short: 'RAD', role: 'radio', tx_id: null, extended: false, bus: 0, critical: false, status: 'weird' },
  ] };
const recipes = [
  { id: 'r1', kind: 'service', category: 'remmen' }, { id: 'r2', kind: 'service', category: 'olie' }, { id: 'r3', kind: 'service', category: 'remmen' },
  { id: 'a1', kind: 'actuator', category: 'motor' }, { id: 'r4', kind: 'service', category: 'adas' },
];
const vehicle = { vin: 'ZARPAHBN1N7C12345', scanned_at: 5, vin_info: { manufacturer: 'Alfa Romeo', model_year: 2023 } };
for (const [name, expert, hash] of [['eenvoudig', false, '#module?key=ecm&tab=dtc'], ['expert', true, '#service?cat=remmen']]) {
  const t = tm.buildTree({ vehicle, topology, recipes, routes, groups, hash, expert });
  const ecm = find(t, 'mod:ecm');
  out[name] = {
    vehicleLabel: t[0].label, top: t.map((n) => n.id),
    modules: find(t, 'topologie').children.map((m) => ({ id: m.id, mark: m.mark, addr: m.addr, critical: m.critical, hash: m.hash })),
    ecmKids: ecm.children.length,
    cats: find(t, 'fn:service').children.map((c) => [c.id, c.addr, c.hash]),
    serviceCount: find(t, 'fn:service').addr, actuatorCount: find(t, 'fn:actuator').addr,
    udslog: !!find(t, 'fn:udslog'),
    overige: !!find(t, 'overige') || !!find(t, 'functies'),
    active: flat(t).filter((n) => n.active).map((n) => n.id),
    open: flat(t).filter((n) => n.open).map((n) => n.id),
  };
}
out.addr = [tm.addrText(0x7e0, false), tm.addrText(0x18dac0f1, true), tm.addrText(null, false), tm.addrText(0x7df)];
{
  const t = tm.buildTree({ vehicle, topology, recipes, routes, groups, hash: '#module?key=ecm', expert: false });
  out.visible = tm.visibleNodes(t, new Set(['topologie'])).map((x) => [x.node.id, x.level]).slice(0, 6);
  out.visibleShut = tm.visibleNodes(t, new Set()).map((x) => x.node.id).slice(0, 6);
}

{
  const t = tm.buildTree({ vehicle, topology, recipes, routes, groups, hash: '#scripts?tab=bibliotheek', expert: false });
  out.weak = flat(t).filter((n) => n.active).map((n) => n.id);
  const act = (h, expert) => flat(tm.buildTree({ vehicle, topology, recipes, routes, groups, hash: h, expert })).filter((n) => n.active).map((n) => n.id);
  out.activeMore = [act('#service?kind=actuator', false), act('#discover?tab=opnames', true), act('#discover?tab=opnames', false), act('#leren', false)];
  const t2 = tm.buildTree({ vehicle, topology, recipes, routes, groups, hash: '#module?key=onbekend', expert: false });
  out.unknownModule = flat(t2).filter((n) => n.active).map((n) => n.id);
}
// ---- status segments
const byId = (segs) => Object.fromEntries(segs.map((s) => [s.id, [s.value, s.mark]]));
out.statusNone = byId(sm.statusSegments(null, null));
out.statusEmpty = byId(sm.statusSegments({}, null));
out.statusFull = byId(sm.statusSegments({
  session: { ecu_key: 'ecm', kind: 3, label_nl: 'Uitgebreid' }, bus: [{ index: 0, name: 'CAN-C', bitrate: 500000, load_pct: 23.4, fps: 707 }],
  sgw: { state: 'aanwezig', label_nl: 'vergrendeld' }, battery_v: 12.62, adapter: { name: 'Flipper CAN3', wired: true }, estop: false, mode: 'alleen-lezen', run: null }, null));
out.statusWireless = byId(sm.statusSegments({ adapter: { name: 'vLinker', wired: false }, battery_v: 11.8, estop: true, mode: 'schrijven aan', bus: [{ index: 0, name: 'CAN', bitrate: null }] }, null));
out.statusNoAdapter = byId(sm.statusSegments({ adapter: null, session: null }, null));
out.statusApp = byId(sm.statusSegments(null, { conn: { state: 'connected', adapter: { name: 'Flipper CAN3' } }, monitor: { running: true, fps: 512.4 }, settings: { allow_send: false }, scripts: { estop: true }, vehicle: { battery_v: 14.3 } }));
out.maskVin = [sm.maskVin('ZARPAHBN1N7C12345'), sm.maskVin(''), sm.maskVin(null)];

// ---- theme
const th = await import(new URL('shell/theme.js', WEB));
out.theme = { initial: th.getTheme(), own0: th.hasOwnTheme() };
th.applyServerTheme('light');
out.theme.afterServer = [document.documentElement.dataset.theme, meta.attrs.content, th.hasOwnTheme()];
th.setTheme('dark');
out.theme.afterSet = [th.getTheme(), document.documentElement.dataset.theme, meta.attrs.content, store.get('autocan.theme'), th.hasOwnTheme()];
th.applyServerTheme('light');
out.theme.serverIgnored = document.documentElement.dataset.theme;
th.setTheme('purple');
out.theme.bad = [th.getTheme(), document.documentElement.dataset.theme];
th.setTheme('auto');
out.theme.auto = [th.getTheme(), document.documentElement.dataset.theme, meta.attrs.content];

// ---- nav
out.navModule = nav.TABS.module.map((t) => [t.id, t.label, !!t.expert]);
out.navVisible = [nav.visibleTabs('module', false).map((t) => t.id), nav.visibleTabs('module', true).map((t) => t.id)];
out.redirects = ['#live', '#selftests', '#coding?x=1', '#scripts?tab=bibliotheek', '#module?key=ecm', '#nope'].map((h) => nav.resolveHash(h, { routeIds: ['home', 'dash', 'dtc', 'functions', 'scripts', 'module'] }));

// ---- workspace docs
const labelOf = (id) => ({ module: 'Module', service: 'Servicefuncties', home: 'Thuis', rapport: 'Rapport' }[id] || null);
out.docs = ['#home', '#module?key=ecm&tab=dtc', '#module?key=ecm&tab=ident', '#service?recipe=oil_reset&ecu=ipc', '#rapport?id=r7', '', '#service?kind=actuator', '#service?cat=remmen'].map((h) => ws.docFromHash(h, { labelOf, moduleName: (k) => (k === 'ecm' ? 'Motor' : null) }));
ws.openDoc({ id: 'a', title: 'A', hash: 'home' }); ws.openDoc({ id: 'b', title: 'B', hash: 'dtc' }); ws.openDoc({ id: 'c', title: 'C', hash: 'dash' });
ws.openDoc({ id: 'b', title: 'B2', hash: 'dtc?tab=codes' });
out.docState1 = ws.docsStore.get();
out.closeActive = ws.closeDoc('b');
out.docState2 = ws.docsStore.get();
out.closeOther = ws.closeDoc('a');
for (let i = 0; i < 14; i++) ws.openDoc({ id: `d${i}`, title: `D${i}`, hash: `x${i}` });
out.docMax = [ws.docsStore.get().docs.length, ws.MAX_DOCS, ws.docsStore.get().active];

// ---- default explanations for every route of app.js
const ids = [...routesBlock.matchAll(/\{ id: '([a-z0-9]+)'/g)].map((m) => m[1]);
out.routeIds = ids;
out.missingExplain = ids.filter((id) => !ex.ROUTE_EXPLAIN[id]);
out.explainLens = Object.values(ex.ROUTE_EXPLAIN).map((s) => s.split(/[.!?](\s|$)/).filter((x) => x && x.trim()).length);

console.log(JSON.stringify(out));
