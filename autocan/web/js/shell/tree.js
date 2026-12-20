// The tree on the left (a drawer on a narrow screen). Data comes from GET /api/v6/topology and GET /api/v6/recipes; an older
// server without them (404) or an empty answer simply gives a tree without modules or functions. ARIA tree with arrow keys.
import { html, useState, useEffect, useMemo, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore, createStore } from '../store.js';
import { get, vehicle as vehicleStore } from '../api.js';
import { buildTree, visibleNodes } from './tree-model.js';
import { StatusMark } from './marks.js';
import { t } from '../i18n.js';

/** What the tree shows; screens may call refreshTree() after a scan or a learned recipe. */
export const treeData = createStore({ topology: null, recipes: [] }, 'treeData');

async function soft(path) {
  try { return await get(path, { timeout: 8000 }); } catch (e) {
    if (!e || e.status !== 404) console.debug('boom: niet geladen', path, e && e.message);
    return null;
  }
}
export async function refreshTree() {
  const [topology, rec] = await Promise.all([soft('/api/v6/topology'), soft('/api/v6/recipes')]);
  treeData.set({ topology: topology && Array.isArray(topology.modules) ? topology : null, recipes: rec && Array.isArray(rec.items) ? rec.items : [] });
}

export function moduleNameOf(key) {
  const topo = treeData.get().topology;
  const m = topo && topo.modules.find((x) => String(x.key) === String(key));
  return m ? m.name || m.short || null : null;
}

/** `count(route)` may return a small trailing number for an item (e.g. open AI requests next to Tunen); null shows nothing. */
export function Tree({ routes, groups, hash, expert, go, onAction, count }) {
  const veh = useStore(vehicleStore);
  const data = useStore(treeData);
  useEffect(() => { refreshTree(); }, [veh && veh.scanned_at]);
  useEffect(() => {
    const on = () => refreshTree();
    window.addEventListener('autocan:v6-refresh', on);
    return () => window.removeEventListener('autocan:v6-refresh', on);
  }, []);
  const tree = useMemo(() => buildTree({ vehicle: veh, topology: data.topology, recipes: data.recipes, routes, groups, hash, expert }), [veh, data, routes, groups, hash, expert]);
  // the groups are always open; Topologie and Servicefuncties open by themselves on the way to the active node
  const [expanded, setExpanded] = useState(() => new Set());
  // open the way to the active node whenever the address changes
  useEffect(() => {
    const add = [];
    const walk = (nodes) => { for (const n of nodes) { if (n.open) add.push(n.id); walk(n.children); } };
    walk(tree);
    if (add.some((id) => !expanded.has(id))) setExpanded((s) => new Set([...s, ...add]));
  }, [tree]);
  const flat = useMemo(() => visibleNodes(tree, expanded), [tree, expanded]);
  const activeId = (flat.find((x) => x.node.active) || flat[0] || { node: {} }).node.id;
  const [focusId, setFocusId] = useState(null);
  const cur = flat.some((x) => x.node.id === focusId) ? focusId : activeId;
  const ref = useRef(null);

  const toggle = (id, open) => setExpanded((s) => { const n = new Set(s); if (open ?? !n.has(id)) n.add(id); else n.delete(id); return n; });
  const activate = (n) => {
    if (n.action) { onAction && onAction(n.action); return; }
    if (n.hash) go(n.hash);
    else if (n.children.length) toggle(n.id);
  };
  const focusNode = (id) => {
    setFocusId(id);
    requestAnimationFrame(() => { const el = ref.current && ref.current.querySelector(`[data-id="${CSS.escape(id)}"]`); if (el) el.focus(); });
  };
  const onKey = (e) => {
    const i = flat.findIndex((x) => x.node.id === cur);
    if (i < 0) return;
    const { node, parent } = flat[i];
    const has = node.children.length > 0;
    const open = node.group || expanded.has(node.id);
    let handled = true;
    switch (e.key) {
      case 'ArrowDown': if (flat[i + 1]) focusNode(flat[i + 1].node.id); break;
      case 'ArrowUp': if (flat[i - 1]) focusNode(flat[i - 1].node.id); break;
      case 'ArrowRight': if (has && !open) toggle(node.id, true); else if (has) focusNode(node.children[0].id); break;
      case 'ArrowLeft': if (node.group) break; if (has && open) toggle(node.id, false); else if (parent) focusNode(parent.id); break;
      case 'Home': focusNode(flat[0].node.id); break;
      case 'End': focusNode(flat[flat.length - 1].node.id); break;
      case 'Enter': case ' ': if (!node.group) activate(node); break;
      default: handled = false;
    }
    if (handled) e.preventDefault();
  };

  const item = (n, level, pos, size) => {
    const kids = n.children.length > 0 && html`<ul role="group">${n.children.map((c, j) => item(c, level + 1, j + 1, n.children.length))}</ul>`;
    const common = { role: 'treeitem', 'data-id': n.id, 'aria-level': level, 'aria-posinset': pos, 'aria-setsize': size, tabindex: n.id === cur ? 0 : -1 };
    if (n.group) {   // a quiet section heading: always open, not selectable
      return html`<li key=${n.id} ...${common} aria-expanded="true" class="b-tgi" onFocus=${(e) => { if (e.target === e.currentTarget) setFocusId(n.id); }}>
        <div class=${`b-tg${n.id === 'voertuig' ? ' car' : ''}`}>${t(n.label)}</div>${kids}</li>`;
    }
    const has = n.children.length > 0;
    const open = expanded.has(n.id);
    return html`<li key=${n.id} ...${common} aria-expanded=${has ? String(open) : undefined} aria-selected=${n.active ? 'true' : 'false'}
        onFocus=${(e) => { if (e.target === e.currentTarget) setFocusId(n.id); }}>
      <div class=${`b-ti${n.active ? ' on' : ''}`} style=${`padding-left:${12 + (level - 2) * 16}px`}
        onClick=${(e) => { e.stopPropagation(); setFocusId(n.id); if (has && (!n.hash || e.target.closest('.tw'))) toggle(n.id); else activate(n); }}>
        <span class="tw" aria-hidden="true">${has ? (open ? '▾' : '▸') : ''}</span>
        ${n.mark ? html`<${StatusMark} kind=${n.mark} size=${12} />` : html`<${Icon} name=${n.icon} />`}
        <span class="lb">${t(n.label)}</span>
        ${count && n.rid && count({ id: n.rid })}
        ${expert && n.critical && html`<span class="crit" title=${t('Rijkritische module: alleen lezen, behalve goedgekeurde servicefuncties')}>${t('rk')}</span>`}
        ${n.addr && html`<span class="b-ad">${n.addr}</span>`}
      </div>
      ${has && open && kids}
    </li>`;
  };

  return html`<div ref=${ref}>
    <ul role="tree" aria-label=${t('Voertuig en functies')} onKeyDown=${onKey}>${tree.map((n, j) => item(n, 1, j + 1, tree.length))}</ul>
  </div>`;
}
