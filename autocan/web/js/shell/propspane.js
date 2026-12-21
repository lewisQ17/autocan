// The properties pane: "Wat betekent dit?" first (plain Dutch), then the groups of what is selected, then actions.
// < 1280 px it is a panel at the bottom that folds open and shut.
import { html } from '../lib.js';
import { useStore } from '../store.js';
import { propsStore } from './props.js';
import { t } from '../i18n.js';
import { decSep } from '../i18n-data.js';

const fmt = (v) => (v == null || v === '' ? '–' : typeof v === 'number' ? String(v).replace('.', decSep()) : v);

export function PropsPane({ fallback, open, setOpen, onClose }) {
  const own = useStore(propsStore);   // props of a selection on the screen; the fallback is the route, whose name is already in the location line and the h1
  const p = own || fallback;
  return html`<aside class=${`b-pane b-props${open ? '' : ' shut'}`} aria-label=${t('Uitleg')}>
    <button class="b-props-toggle" aria-expanded=${open ? 'true' : 'false'} onClick=${() => setOpen(!open)}>
      <span class="tw" aria-hidden="true">${open ? '▾' : '▸'}</span>${t('Wat betekent dit?')}</button>
    <div class="b-ph">${t('Uitleg')}<span class="b-sp"></span>${onClose && html`<button class="b-pclose" onClick=${onClose} aria-label=${t('Uitleg verbergen')} title=${t('Uitleg verbergen (terug via Uitleg in de werkbalk)')}>×</button>`}</div>
    ${own && p.title && html`<div class="b-ptitle">${t(p.title)}</div>`}
    ${own && p.subtitle && html`<div class="b-psub">${t(p.subtitle)}</div>`}
    ${p.explain_nl && html`<div class="b-explain"><p>${t(p.explain_nl)}</p></div>`}
    ${(p.groups || []).map((g, i) => html`<div class="b-grp" key=${i}>${g.h && html`<h5>${t(g.h)}</h5>`}
      <table class="b-kv"><tbody>${g.rows.map((r, j) => html`<tr key=${j}><td>${t(r[0])}</td><td class=${r[2] && r[2].mono ? 'mono' : ''}>${fmt(r[1])}</td></tr>`)}</tbody></table></div>`)}
    ${p.actions && p.actions.length > 0 && html`<div class="b-pact">${p.actions.map((a, i) => html`<button key=${i} class=${`b-btn ${a.kind === 'pri' ? 'pri' : a.kind === 'danger' ? 'danger' : ''}`}
      disabled=${a.disabled} onClick=${a.onClick}>${t(a.label)}</button>`)}</div>`}
  </aside>`;
}
