// Small shared pieces of the v6 tools screens.
import { html, useState, useEffect, useCallback } from '../../lib.js';
import * as API from '../../api.js';
import { localeTag } from '../../i18n-data.js';

export const api = API;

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

/** Props for a table row that opens something: mouse, Tab + Enter and Space. */
export const rowProps = (fn) => ({ tabindex: 0, onClick: fn, onKeyDown: (e) => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); fn(); } } });
export const errMsg = (e) => (e ? API.errText(e) : '');

export function Sec({ title, children, right }) {
  return html`<div class="b-sec">${title ? html`<b>${title}</b>` : null}${children}<span class="sp"></span>${right}</div>`;
}

/** The screen header, the same on every screen: h1 = the route label, one sentence of purpose, the main action on the right. */
export function PageHead({ title, sub, children }) {
  return html`<header class="ph"><div><h1>${title}</h1>${sub ? html`<p>${sub}</p>` : null}</div>${children ? html`<div class="actions">${children}</div>` : null}</header>`;
}

export function Err({ e }) {
  return e ? html`<div class="b-note err" role="alert">${errMsg(e)}</div>` : null;
}

/** Run an async action with a busy flag; errors become a message, never silence. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const run = useCallback(async (fn) => {
    setBusy(true); setErr(null);
    try { return await fn(); } catch (e) { setErr(e); return undefined; } finally { setBusy(false); }
  }, []);
  return { busy, err, run, clear: () => setErr(null) };
}

export const when = (t) => (t ? new Date(t * 1000).toLocaleString(localeTag(), { dateStyle: 'short', timeStyle: 'short' }) : '\u2013');
/** Tell the module tree (shell/tree.js) to reload after a change to modules or recipes. */
export const refreshTree = () => { if (typeof window !== 'undefined') window.dispatchEvent(new Event('autocan:v6-refresh')); };
