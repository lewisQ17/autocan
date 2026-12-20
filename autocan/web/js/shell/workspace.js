// Document tabs of the workspace: every opened screen (or module, or service function) is a tab; × closes it. The page address
// stays the truth (Back works): opening a tab is a hash change, the shell calls openDoc() for every address it shows.
import { createStore } from '../store.js';
import { parseHash, buildHash } from '../nav.js';

export const MAX_DOCS = 10;
export const docsStore = createStore({ docs: [], active: null }, 'docs');

/** Which document an address is: one per screen, one per module, one per service function. Pure. */
export function docFromHash(hash, { labelOf = () => null, moduleName = () => null } = {}) {
  const { id, params } = parseHash(hash);
  if (!id) return null;
  const route = id;
  const base = labelOf(route) || route;
  if (route === 'module' && params.get('key')) {
    const key = params.get('key');
    return { id: `module:${key}`, title: moduleName(key) || `Module ${key}`, hash: buildHash(route, params) };
  }
  if (route === 'service' && params.get('kind') === 'actuator' && !params.get('recipe')) {
    return { id: 'service:actuator', title: 'Actuatortests', hash: buildHash(route, params) };
  }
  if (route === 'service' && params.get('recipe')) {
    const r = params.get('recipe');
    return { id: `service:${r}:${params.get('ecu') || ''}`, title: `${base}: ${r}`, hash: buildHash(route, params) };
  }
  for (const k of ['id', 'trace', 'key']) {
    if (['displays', 'rapport', 'leren', 'vervangen'].includes(route) && params.get(k)) {
      return { id: `${route}:${params.get(k)}`, title: `${base} ${params.get(k)}`, hash: buildHash(route, params) };
    }
  }
  return { id: route, title: base, hash: buildHash(route, params) };
}

/** Open (or bring forward) a document; an existing one keeps its place and gets the newest address. */
export function openDoc(doc) {
  if (!doc || !doc.id) return;
  docsStore.set((s) => {
    const i = s.docs.findIndex((d) => d.id === doc.id);
    let docs;
    if (i >= 0) { docs = s.docs.slice(); docs[i] = { ...docs[i], ...doc }; }
    else {
      docs = [...s.docs, doc];
      while (docs.length > MAX_DOCS) {
        const drop = docs.findIndex((d) => d.id !== doc.id && d.id !== s.active);
        if (drop < 0) break;
        docs.splice(drop, 1);
      }
    }
    return { docs, active: doc.id };
  });
}

/** Close a document. Returns the document that should be shown next (the neighbour) when the active one was closed, else null. */
export function closeDoc(id) {
  const s = docsStore.get();
  const i = s.docs.findIndex((d) => d.id === id);
  if (i < 0) return null;
  const docs = s.docs.filter((d) => d.id !== id);
  const next = s.active === id ? docs[Math.min(i, docs.length - 1)] || null : null;
  docsStore.set({ docs, active: s.active === id ? (next ? next.id : null) : s.active });
  return next;
}

export function closeAllDocs() { docsStore.set({ docs: [], active: null }); }
