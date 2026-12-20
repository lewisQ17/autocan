// Document tabs above the workspace: role tablist, arrow keys move between tabs, × (or Delete) closes one.
import { html, useRef } from '../lib.js';
import { useStore } from '../store.js';
import { docsStore, closeDoc } from './workspace.js';
import { t } from '../i18n.js';

export function DocTabs({ go, onEmpty }) {
  const { docs, active } = useStore(docsStore);
  const box = useRef(null);
  if (!docs.length) return null;
  const close = (id) => {
    const next = closeDoc(id);
    if (next) go(next.hash);
    else if (!docsStore.get().docs.length) onEmpty();
  };
  const onKey = (e, i) => {
    const tabs = [...box.current.querySelectorAll('[role="tab"]')];
    let j = null;
    if (e.key === 'ArrowRight') j = (i + 1) % tabs.length;
    else if (e.key === 'ArrowLeft') j = (i - 1 + tabs.length) % tabs.length;
    else if (e.key === 'Home') j = 0;
    else if (e.key === 'End') j = tabs.length - 1;
    else if (e.key === 'Delete') { e.preventDefault(); close(docs[i].id); return; }
    if (j != null) { e.preventDefault(); tabs[j].focus(); go(docs[j].hash); }
  };
  return html`<div class="b-doc" role="tablist" aria-label=${t('Open schermen')} ref=${box}>
    ${docs.map((d, i) => html`<div key=${d.id} class=${`b-dt${d.id === active ? ' on' : ''}`}>
      <button role="tab" id=${`doc-${i}`} aria-selected=${d.id === active ? 'true' : 'false'} aria-controls="b-workspace" tabindex=${d.id === active ? 0 : -1}
        onClick=${() => go(d.hash)} onKeyDown=${(e) => onKey(e, i)} title=${t(d.title)}>${t(d.title)}</button>
      <button class="x" onClick=${() => close(d.id)} aria-label=${t('{titel} sluiten', { titel: t(d.title) })} tabindex="-1">×</button>
    </div>`)}
  </div>`;
}
