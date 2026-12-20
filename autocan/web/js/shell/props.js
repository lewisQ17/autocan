// The properties pane (right, or a panel at the bottom on a narrow screen). A screen tells it what is selected:
//   useProps({title, explain_nl, groups:[{h, rows:[[label, value, {mono}]]}], actions:[{label, onClick, kind}]}, [deps])
// `explain_nl` is required: it is shown first, under "Wat betekent dit?", in plain Dutch. Without props the shell shows the
// default sentence of the screen (shell/explain.js).
import { useEffect } from '../lib.js';
import { createStore } from '../store.js';

export const propsStore = createStore(null, 'props');
let owner = 0;

function clean(p) {
  if (!p || typeof p !== 'object') return null;
  return {
    title: p.title || '',
    subtitle: p.subtitle || null,
    explain_nl: p.explain_nl || '',
    groups: Array.isArray(p.groups) ? p.groups.filter((g) => g && Array.isArray(g.rows)) : [],
    actions: Array.isArray(p.actions) ? p.actions.filter((a) => a && a.label) : [],
  };
}

export function setProps(p) {
  const c = clean(p);
  if (c && !c.explain_nl) console.warn('eigenschappen zonder uitleg (explain_nl)', c.title);
  propsStore.set(c);
}
export function clearProps() { propsStore.set(null); }

/** Set the properties while the calling component is shown (re-set when `deps` change), clear them when it goes away. */
export function useProps(p, deps = []) {
  useEffect(() => {
    const me = ++owner;
    setProps(p);
    return () => { if (owner === me) clearProps(); };
  }, deps);   // eslint-disable-line react-hooks/exhaustive-deps
}
