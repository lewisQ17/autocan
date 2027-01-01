// Small shared pieces of the v6 screens: data loading hook, recipe badge, section header, plain messages.
import { html, useState, useEffect, useCallback } from '../../lib.js';
import * as API from '../../api.js';
import { StatusMark } from '../../shell/marks.js';
import { recipeBadge, hexId } from './model.js';
import { localeTag } from '../../i18n-data.js';

export { StatusMark };
export const api = API;

/** GET a path; returns {data, err, loading, reload}. A null path loads nothing. */
export function useGet(path, deps = []) {
  const [st, setSt] = useState({ data: null, err: null, loading: !!path });
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!path) { setSt({ data: null, err: null, loading: false }); return undefined; }
    let alive = true;
    setSt((s) => ({ ...s, loading: true }));
    API.get(path).then((data) => { if (alive) setSt({ data, err: null, loading: false }); },
      (err) => { if (alive) setSt((s) => ({ data: s.data, err, loading: false })); });
    return () => { alive = false; };
  }, [path, n, ...deps]);
  const reload = useCallback(() => setN((x) => x + 1), []);
  return { ...st, reload };
}

export const errMsg = (e) => (e ? API.errText(e) : '');

export function Sec({ title, children, right }) {
  return html`<div class="b-sec">${title ? html`<b>${title}</b>` : null}${children}<span class="sp"></span>${right}</div>`;
}

/** The screen header, the same on every screen: h1 = the route label, one sentence of purpose, the main action on the right. */
export function PageHead({ title, sub, children }) {
  return html`<header class="ph"><div><h1>${title}</h1>${sub ? html`<p>${sub}</p>` : null}</div>${children ? html`<div class="actions">${children}</div>` : null}</header>`;
}

export function Badge({ recipe }) {
  const b = recipeBadge(recipe);
  return html`<span class=${`v6-badge k-${b.kind}`}><${StatusMark} kind=${b.mark} label=${b.text_nl} size=${11} /><span>${b.text_nl}</span></span>`;
}

export function ErrorLine({ err }) {
  if (!err) return null;
  return html`<div class="b-note err" role="alert">${errMsg(err)}</div>`;
}

export function addr(m) {
  if (!m || !Number.isInteger(m.tx_id)) return '';
  if (m.address && (m.address.includes(':') || m.rx_id === m.tx_id)) return m.address;
  return Number.isInteger(m.rx_id) ? `${hexId(m.tx_id)} → ${hexId(m.rx_id)}` : hexId(m.tx_id);
}

export const fmtTime = (t) => {
  if (!Number.isFinite(t)) return '';
  const d = new Date(t * 1000);
  return d.toLocaleTimeString(localeTag(), { hour: '2-digit', minute: '2-digit', second: '2-digit' });
};

export function go(hash) { const h = hash.startsWith('#') ? hash : `#${hash}`; if (location.hash !== h) location.hash = h; }

export const enc = encodeURIComponent;
/** Tell the module tree (shell/tree.js) to reload after a change to modules or recipes. */
export const refreshTree = () => { if (typeof window !== 'undefined') window.dispatchEvent(new Event('autocan:v6-refresh')); };
