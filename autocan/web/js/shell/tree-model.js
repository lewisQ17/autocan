// The tree on the left, as data (pure, tested in node: tests/v6_shell). Nodes: {id, label, icon, hash|null, mark|null, addr|null,
// children, active?, open?, group?, critical?, expert?, action?}. The six top nodes are the groups of NAV_GROUPS (app.js), always open:
// the car (Thuis, Verbinden, Topologie -> buses -> modules, Garage, Aankoopcontrole), Diagnose, Service en tests (service categories,
// actuator tests, report), Coderen en leren, Gegevens, Hulp en instellingen. One navigation source for the tree, the Meer sheet and
// the location line (crumbFor). A module is a leaf: its tabs live on the module screen only, so you edit in one place.
import { parseHash, TABS, visibleTabs } from '../nav.js';

export const CATEGORY_NL = {
  olie: 'Olie en onderhoud', remmen: 'Remmen', stuur: 'Stuur', motor: 'Motor', uitlaat: 'Uitlaat en roetfilter', banden: 'Banden',
  adas: 'Rijhulp (camera en radar)', bak: 'Versnellingsbak', accu: 'Accu', verlichting: 'Verlichting', comfort: 'Comfort', module: 'Modules',
};
const CATEGORY_ORDER = Object.keys(CATEGORY_NL);

export const MODULE_TABS = TABS.module;   // one list for the module screen and the Module menu (nav.js)
const MARKS = new Set(['ok', 'warn', 'err', 'lock', 'unknown']);
/** Node ids that other code (and tests) rely on; every other screen is `route:<id>`. */
const NODE_ID = { service: 'fn:service', actuator: 'fn:actuator', rapport: 'fn:rapport', leren: 'fn:leren', vervangen: 'fn:vervangen', udslog: 'fn:udslog' };

/** Short address for the tree: 7E0 for an 11-bit id, …10F1 (last four hex digits) for a 29-bit id. */
export function addrText(id, extended) {
  if (id == null || !Number.isFinite(Number(id))) return null;
  const h = Number(id).toString(16).toUpperCase();
  return extended || Number(id) > 0x7ff ? `…${h.slice(-4).padStart(4, '0')}` : h.padStart(3, '0');
}

export function vehicleLabel(v) {
  if (!v) return 'Mijn auto';
  const vi = v.vin_info || {};
  const parts = [vi.manufacturer || v.make, v.model, vi.model_year || v.year].filter(Boolean);
  return parts.length ? parts.join(' · ') : 'Mijn auto';
}

/** One entry of a NAV_GROUPS group as {id, label, icon, hash, action, expert, sub}: a route id (string) or a pseudo item (object). Null when unknown. */
export function resolveNavItem(item, routes) {
  if (item && typeof item === 'object') {
    return { id: item.id, label: item.label, icon: item.icon || 'doc', hash: item.hash || null, action: item.action || null, expert: !!item.expert, sub: item.sub || '', pseudo: true };
  }
  const r = (Array.isArray(routes) ? routes : []).find((x) => x && x.id === item);
  if (!r) return null;
  return { id: r.id, label: r.label, icon: r.icon || 'doc', hash: r.navHash || r.id, action: null, expert: !!r.expert, sub: r.sub || '' };
}

/** The items of a group that are shown in this mode. */
export function groupItems(group, routes, expert) {
  return (group.items || []).map((it) => resolveNavItem(it, routes)).filter((it) => it && (expert || !it.expert));
}

function moduleNode(m) {
  const key = String(m.key);
  return {
    id: `mod:${key}`, label: m.name || m.short || key, icon: 'chip', hash: `module?key=${encodeURIComponent(key)}`,
    mark: MARKS.has(m.status) ? m.status : 'unknown', addr: addrText(m.tx_id, m.extended), critical: !!m.critical, children: [],
  };
}

function topologyNode(topology, label) {
  const mods = topology && Array.isArray(topology.modules) ? topology.modules : [];
  const node = { id: 'topologie', label, icon: 'can', hash: 'topologie', mark: null, addr: mods.length ? String(mods.length) : null, children: [] };
  if (!mods.length) {
    node.children.push({ id: 'topologie:leeg', label: topology && topology.scanned_at ? 'Geen modules gevonden' : 'Nog niet gescand', icon: 'info', hash: 'topologie', mark: 'unknown', addr: null, children: [] });
    return node;
  }
  const buses = topology && Array.isArray(topology.buses) ? topology.buses : [];
  const usedBuses = [...new Set(mods.map((m) => m.bus))];
  if (buses.length > 1 && usedBuses.length > 1) {
    for (const b of buses) {
      const inBus = mods.filter((m) => m.bus === b.index);
      if (!inBus.length) continue;
      node.children.push({ id: `bus:${b.index}`, label: b.name || `Bus ${b.index}`, icon: 'can', hash: null, mark: null, addr: b.bitrate ? `${Math.round(b.bitrate / 1000)}k` : null,
        children: inBus.map(moduleNode) });
    }
    for (const m of mods.filter((x) => !buses.some((b) => b.index === x.bus))) node.children.push(moduleNode(m));
  } else {
    for (const m of mods) node.children.push(moduleNode(m));
  }
  return node;
}

function itemNode(it, { topology, recipes }) {
  if (it.id === 'topologie') return topologyNode(topology, it.label);
  const list = Array.isArray(recipes) ? recipes : [];
  const node = { id: NODE_ID[it.id] || (it.pseudo ? `fn:${it.id}` : `route:${it.id}`),
    label: it.label, icon: it.icon, hash: it.hash, mark: null, addr: null, children: [], expert: it.expert, rid: it.id };
  if (it.action) node.action = it.action;
  if (it.id === 'service') {
    const service = list.filter((r) => r && r.kind === 'service');
    const cats = [...new Set(service.map((r) => r.category).filter(Boolean))]
      .sort((a, b) => (CATEGORY_ORDER.indexOf(a) + 1 || 99) - (CATEGORY_ORDER.indexOf(b) + 1 || 99));
    node.addr = service.length ? String(service.length) : null;
    node.children = cats.map((c) => ({ id: `cat:${c}`, label: CATEGORY_NL[c] || c, icon: 'layers', hash: `service?cat=${encodeURIComponent(c)}`, mark: null,
      addr: String(service.filter((r) => r.category === c).length), children: [] }));
  } else if (it.id === 'actuator') {
    const n = list.filter((r) => r && r.kind === 'actuator').length;
    node.addr = n ? String(n) : null;
  }
  return node;
}

/** How well a node's address matches the page address: -1 = not at all, else the number of matching parameters (+1 for the route). */
export function hashScore(nodeHash, hash) {
  if (!nodeHash) return -1;
  const n = parseHash(nodeHash);
  const h = parseHash(hash);
  if (!h.id || n.id !== h.id) return -1;
  let score = 1;
  for (const [k, v] of n.params) {
    if (h.params.get(k) !== v) return -1;
    score += 1;
  }
  return score;
}

function walk(nodes, fn, parents = []) {
  for (const n of nodes) { fn(n, parents); walk(n.children, fn, [...parents, n]); }
}

export function buildTree({ vehicle = null, topology = null, recipes = [], routes = [], groups = [], hash = '', expert = false } = {}) {
  const tree = (Array.isArray(groups) ? groups : []).map((g) => ({
    id: g.id, label: g.id === 'voertuig' ? vehicleLabel(vehicle) : g.title, icon: null, hash: null, mark: null, addr: null, group: true, open: true,
    children: groupItems(g, routes, expert).map((it) => itemNode(it, { topology, recipes })),
  }));
  let best = null; let bestScore = 0; let bestParents = [];
  walk(tree, (n, parents) => {
    n.active = false;
    let s = hashScore(n.hash, hash);
    // a screen stays marked on any of its tabs (#scripts?tab=bibliotheek still shows Scripts as the open one)
    if (s < 0 && n.id.startsWith('route:') && n.hash && parseHash(n.hash).id === parseHash(hash).id) s = 0.5;
    if (s > bestScore) { best = n; bestScore = s; bestParents = parents; }
  });
  if (best) { best.active = true; for (const p of bestParents) p.open = true; }
  return tree;
}

/** The nodes in the order they are on screen, given which ones are expanded (for arrow keys). Groups are always open. */
export function visibleNodes(tree, expanded) {
  const out = [];
  const go = (nodes, level, parent) => {
    for (const n of nodes) {
      out.push({ node: n, level, parent });
      if (n.children.length && (n.group || expanded.has(n.id))) go(n.children, level + 1, n);
    }
  };
  go(tree, 1, null);
  return out;
}

/**
 * The location line ("Groep › Scherm › (module) › tab") for an address, as [{label, hash|null}]. Pure.
 * The group is found through NAV_GROUPS (the best matching item, like the tree); the tab only when the address names one that is
 * visible in this mode, is not a folded SECTION and does not just repeat the screen's name.
 */
export function crumbFor(hash, { groups = [], routes = [], moduleName = () => null, tabsOf = null, expert = false, vehicle = null } = {}) {
  const { id, params } = parseHash(hash);
  if (!id) return [];
  const tabs = tabsOf || ((route) => visibleTabs(route, expert));
  const routeOf = (rid) => (Array.isArray(routes) ? routes : []).find((r) => r && r.id === rid) || null;
  const groupTitle = (g) => (g.id === 'voertuig' ? vehicleLabel(vehicle) : g.title);
  const tabSeg = (route, consumed) => {
    const t = params.get('tab');
    if (!t || consumed) return [];
    const meta = tabs(route).find((x) => x.id === t);
    const r = routeOf(route);
    return meta && (!r || meta.label !== r.label) ? [{ label: meta.label, hash: null }] : [];
  };
  if (id === 'module') {
    const key = params.get('key');
    const g = groups.find((x) => x.id === 'voertuig') || { id: 'voertuig' };
    const out = [{ label: groupTitle(g), hash: null }, { label: (routeOf('topologie') || { label: 'Topologie' }).label, hash: 'topologie' }];
    if (key) out.push({ label: moduleName(key) || `Module ${key}`, hash: `module?key=${encodeURIComponent(key)}` });
    return [...out, ...tabSeg('module', false)];
  }
  let best = null; let bestScore = 0;
  for (const g of groups) {
    for (const it of groupItems(g, routes, expert)) {
      let s = hashScore(it.hash, hash);
      if (s < 0 && it.hash && parseHash(it.hash).id === id) s = 0.5;
      if (s > bestScore) { best = { g, it }; bestScore = s; }
    }
  }
  if (!best) { const r = routeOf(id); return r ? [{ label: r.label, hash: r.navHash || r.id }] : []; }
  const out = [{ label: groupTitle(best.g), hash: null }, { label: best.it.label, hash: best.it.hash }];
  if (id === 'service' && params.get('cat') && best.it.id === 'service') {
    const c = params.get('cat');
    out.push({ label: CATEGORY_NL[c] || c, hash: `service?cat=${encodeURIComponent(c)}` });
  }
  const consumed = !!best.it.pseudo && bestScore >= 2;   // a pseudo item such as Opnames is itself the tab
  return [...out, ...tabSeg(id, consumed)];
}
