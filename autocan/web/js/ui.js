// Shared UI components.
import { html, useState, useEffect, useRef } from './lib.js';
import { Icon } from './icons.js';
import { LEVEL_ICON, levelClass, tipsFor } from './format.js';
import { toasts, dismissToast, post, attempt, jobs, appState } from './api.js';
import { useStore } from './store.js';
import { t } from './i18n.js';

export function Card({ title, icon, sub, actions, children, cls = '', flush = false, id }) {
  return html`<section id=${id} class=${`card ${flush ? 'flush' : ''} ${cls}`}>
    ${(title || actions) && html`<div class="ch">
      ${icon && html`<span class="ic-wrap"><${Icon} name=${icon} /></span>`}
      <div class="col" style="gap:0;min-width:0">
        ${title && html`<h2>${title}</h2>`}
        ${sub && html`<span class="sub">${sub}</span>`}
      </div>
      ${actions && html`<div class="act">${actions}</div>`}
    </div>`}
    ${children}
  </section>`;
}

/** Keeps Tab inside an open dialog (WCAG 2.4.3): past the last control comes the first, and the other way round. */
function keepInside(e, box) {
  if (e.key !== 'Tab' || !box) return;
  const all = [...box.querySelectorAll('button:not(:disabled),a[href],input:not(:disabled),select:not(:disabled),textarea:not(:disabled),[tabindex="0"]')].filter((x) => x.offsetParent !== null);
  if (!all.length) return;
  const first = all[0], last = all[all.length - 1], at = document.activeElement;
  if (!box.contains(at) || (e.shiftKey ? at === first : at === last)) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
}

let whyId = 0;
/**
 * Button. `why`: one short line that says why a disabled button cannot be used yet ("Verbind eerst met de auto"); it is shown
 * next to the button (and read out with it) only while the button is disabled. Text or html (a link) both work.
 * `role` + `selected` make it a tab (aria-selected, styled by .btn[aria-selected="true"]); `pressed` a toggle (aria-pressed).
 */
export function Btn({ kind = '', icon, children, onClick, disabled, busy, sm, title, type = 'button', cls = '', label, why, role, selected, pressed, id, controls }) {
  const iconOnly = !children;
  const idRef = useRef(null);
  const showWhy = !!why && !!disabled && !busy;
  if (showWhy && !idRef.current) idRef.current = `why-${++whyId}`;
  const btn = html`<button type=${type} class=${`btn ${kind} ${sm ? 'sm' : ''} ${iconOnly ? 'icon' : ''} ${cls}`}
    onClick=${onClick} disabled=${disabled || busy} title=${title || (showWhy && typeof why === 'string' ? why : undefined)} aria-label=${label || title}
    role=${role} id=${id} aria-controls=${controls} aria-selected=${selected == null ? undefined : String(!!selected)} aria-pressed=${pressed == null ? undefined : String(!!pressed)}
    aria-describedby=${showWhy ? idRef.current : undefined}>
    ${busy ? html`<span class="spin"></span>` : icon && html`<${Icon} name=${icon} />`}
    ${children}
  </button>`;
  if (!showWhy) return btn;
  return html`<span class="btn-why">${btn}<span class="why" id=${idRef.current}>${why}</span></span>`;
}

/** Busy-aware button: runs an async onClick and shows a spinner until it settles. */
export function AsyncBtn(props) {
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  const run = async (ev) => {
    if (busy) return;
    setBusy(true);
    try { await props.onClick(ev); } finally { if (alive.current) setBusy(false); }
  };
  return html`<${Btn} ...${props} busy=${busy || props.busy} onClick=${run} />`;
}

export function Seg({ options, value, onChange, label }) {
  return html`<div class="seg" role="group" aria-label=${label}>
    ${options.map((o) => html`<button type="button" aria-pressed=${String(o.value === value)} onClick=${() => onChange(o.value)}>
      ${o.icon && html`<${Icon} name=${o.icon} size=${15} />`}${o.label}${o.n != null && html`<span class="n">${o.n}</span>`}
    </button>`)}
  </div>`;
}

/** Status as plain coloured text + icon (never a badge). */
export function Status({ level, children, icon }) {
  const c = levelClass(level);
  return html`<span class=${`st ${c}`}><${Icon} name=${icon || LEVEL_ICON[c]} size=${16} />${children}</span>`;
}

/** Labels demo data so nobody mistakes it for a car: the mock backend sets State.demo. */
export function DemoNote() {
  const demo = useStore(appState, (s) => !!(s && s.demo));
  const dev = useStore(appState, (s) => !!(s && s.dev_tools));      // the word "simulator" is for developers only
  if (!demo) return null;
  return html`<div class="demo-note"><${Icon} name="flask" size=${15} /><span>${dev ? t('Demo: voorbeeldgegevens van de simulator, geen echte auto.') : t('Demo: voorbeeldgegevens, geen echte auto.')}</span></div>`;
}

/** Collapsed-by-default section; a real button, so keyboard and screen readers work. */
export function Disclosure({ summary, children, defaultOpen = false }) {
  const [open, setOpen] = useState(defaultOpen);
  return html`<div class="disc">
    <button type="button" class="disc-b" aria-expanded=${open} onClick=${() => setOpen(!open)}>
      <span class=${`chev ${open ? 'open' : ''}`}><${Icon} name="chevRight" size=${15} /></span>${summary}
    </button>
    ${open && html`<div class="disc-c">${children}</div>`}
  </div>`;
}

export function Empty({ icon = 'info', title, children, action }) {
  return html`<div class="empty">
    <div class="em-ic"><${Icon} name=${icon} /></div>
    <h3>${title}</h3>
    ${children && html`<p>${children}</p>`}
    ${action}
  </div>`;
}

export function Note({ level = 'info', title, children, icon }) {
  const c = levelClass(level);
  return html`<div class=${`note ${c}`} role=${c === 'crit' ? 'alert' : undefined}>
    <${Icon} name=${icon || LEVEL_ICON[c]} />
    <div class="grow">${title && html`<div class="nt">${title}</div>`}${children}</div>
  </div>`;
}

/** Error with Dutch troubleshooting tips. */
export function ErrorNote({ error, code, detail, transport, title = t('Dat lukte niet'), onRetry }) {
  const msg = typeof error === 'string' ? error : error && error.message;
  const tips = tipsFor(code || (error && error.code), `${msg || ''} ${detail || ''}`, transport);
  return html`<${Note} level="crit" title=${title}>
    ${msg && html`<div>${msg}</div>`}
    ${tips.length > 0 && html`<div class="small" style="margin-top:8px;color:var(--text-2)"><b>${t('Probeer dit:')}</b><ul>${tips.map((tip) => html`<li>${tip}</li>`)}</ul></div>`}
    ${onRetry && html`<div style="margin-top:8px"><${Btn} sm icon="refresh" onClick=${onRetry}>${t('Opnieuw proberen')}<//></div>`}
  <//>`;
}

export function Progress({ value, indeterminate }) {
  const pct = Math.max(0, Math.min(1, value || 0)) * 100;
  return html`<div class=${`prog ${indeterminate ? 'ind' : ''}`} role="progressbar" aria-label=${t('Voortgang')} aria-valuemin="0" aria-valuemax="100" aria-valuenow=${Math.round(pct)}><i style=${`width:${pct}%`}></i></div>`;
}

export function Toggle({ checked, onChange, title, sub, danger, disabled }) {
  return html`<label class=${`switch ${danger ? 'danger' : ''}`} style=${disabled ? 'opacity:.5;cursor:not-allowed' : ''}>
    <input type="checkbox" checked=${!!checked} disabled=${disabled} onChange=${(e) => onChange(e.currentTarget.checked)} />
    <span class="tr"></span>
    <span class="txt"><span>${title}</span>${sub && html`<span class="s">${sub}</span>`}</span>
  </label>`;
}

export function Field({ label, help, children, cls = '' }) {
  return html`<label class=${`field ${cls}`}><span class="lab">${label}</span>${children}${help && html`<span class="help">${help}</span>`}</label>`;
}

export function SearchInput({ value, onInput, placeholder, label }) {
  return html`<div class="inp-wrap grow"><${Icon} name="search" />
    <input class="inp" type="search" value=${value} placeholder=${placeholder} aria-label=${label || placeholder}
      onInput=${(e) => onInput(e.currentTarget.value)} /></div>`;
}

// ---------------------------------------------------------------- dialog
export function Dialog({ open, title, icon, level = 'warn', children, confirmText = t('Doorgaan'), cancelText = t('Annuleren'), danger, onConfirm, onCancel, busy, confirmDisabled }) {
  const ref = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const prev = document.activeElement;
    const onKey = (e) => { if (e.key === 'Escape') onCancel && onCancel(); else keepInside(e, ref.current); };
    document.addEventListener('keydown', onKey);
    setTimeout(() => { const b = ref.current && ref.current.querySelector('.btns .btn'); if (b) b.focus(); }, 30);
    return () => { document.removeEventListener('keydown', onKey); if (prev && prev.focus) prev.focus(); };
  }, [open]);
  if (!open) return null;
  const c = levelClass(level);
  return html`<div class="dlg-bg" onClick=${(e) => { if (e.target === e.currentTarget && !busy) onCancel && onCancel(); }}>
    <div class="dlg" role="alertdialog" aria-modal="true" aria-label=${title} ref=${ref}>
      <h2><span class=${`c-${c}`}><${Icon} name=${icon || LEVEL_ICON[c]} size=${22} /></span>${title}</h2>
      <div class="body">${children}</div>
      <div class="btns">
        <${Btn} kind="ghost" onClick=${onCancel} disabled=${busy}>${cancelText}<//>
        ${onConfirm && html`<${Btn} kind=${danger ? 'danger solid' : 'primary'} busy=${busy} disabled=${confirmDisabled} onClick=${onConfirm}>${confirmText}<//>`}
      </div>
    </div>
  </div>`;
}

/** Hook: a confirm dialog that resolves to true/false. */
export function useConfirm() {
  const [cfg, setCfg] = useState(null);
  const ask = (c) => new Promise((resolve) => setCfg({ ...c, resolve }));
  const close = (v) => { if (cfg) cfg.resolve(v); setCfg(null); };
  const node = cfg && html`<${Dialog} open title=${cfg.title} level=${cfg.level || 'warn'} icon=${cfg.icon} danger=${cfg.danger}
    confirmText=${cfg.confirmText} onConfirm=${() => close(true)} onCancel=${() => close(false)}>${cfg.body}<//>`;
  return [ask, node];
}

export function Sheet({ open, onClose, children, label }) {
  const ref = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const prev = document.activeElement;
    const onKey = (e) => { if (e.key === 'Escape') onClose(); else keepInside(e, ref.current); };
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('keydown', onKey); if (prev && prev.focus) prev.focus(); };
  }, [open]);
  if (!open) return null;
  return html`<div class="sheet-bg" onClick=${(e) => { if (e.target === e.currentTarget) onClose(); }}>
    <div class="sheet" role="dialog" aria-modal="true" aria-label=${label} ref=${ref}><div class="grab"></div>${children}</div>
  </div>`;
}

const QUIET_TOAST_MS = 5000;                      // ok/info close by themselves; errors and warnings stay until read (api.js timing)
const routeOf = (h) => String(h || '').replace(/^#/, '').split('?')[0];

export function Toasts() {
  const list = useStore(toasts);
  // A message about the screen you just left must not cover the next one: going to another screen clears ok/info toasts.
  useEffect(() => {
    let route = routeOf(location.hash);
    const on = () => {
      const next = routeOf(location.hash);
      if (next === route) return;                   // another tab of the same screen keeps its message
      route = next;
      for (const ts of toasts.get()) if (ts.level === 'ok' || ts.level === 'info') dismissToast(ts.id);
    };
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  // Even when a caller asked for longer, a calm message closes after 5 seconds.
  const timers = useRef(new Map());
  useEffect(() => {
    const live = new Set(list.map((ts) => ts.id));
    for (const [id, tm] of timers.current) if (!live.has(id)) { clearTimeout(tm); timers.current.delete(id); }
    for (const ts of list) {
      if ((ts.level === 'ok' || ts.level === 'info') && !timers.current.has(ts.id)) {
        timers.current.set(ts.id, setTimeout(() => { timers.current.delete(ts.id); dismissToast(ts.id); }, QUIET_TOAST_MS));
      }
    }
  }, [list]);
  useEffect(() => () => { for (const tm of timers.current.values()) clearTimeout(tm); }, []);
  return html`<div class="toasts" aria-live="polite">
    ${list.map((ts) => {
      const c = levelClass(ts.level === 'warn' ? 'warn' : ts.level);
      return html`<div class="toast" key=${ts.id} role=${c === 'crit' ? 'alert' : 'status'}>
        <span class=${`c-${c}`}><${Icon} name=${LEVEL_ICON[c]} /></span>
        <span class="grow">${ts.msg}</span>
        <button class="x" aria-label=${t('Sluiten')} onClick=${() => dismissToast(ts.id)}><${Icon} name="x" size=${16} /></button>
      </div>`;
    })}
  </div>`;
}

// ---------------------------------------------------------------- jobs
export function useJob(id) {
  return useStore(jobs, (j) => (id ? j[id] || null : null));
}
/** The most recent job of the given kinds (running first). */
export function useLatestJob(kinds) {
  return useStore(jobs, (all) => {
    const list = Object.values(all).filter((j) => kinds.includes(j.kind));
    if (!list.length) return null;
    list.sort((a, b) => (a.state === 'running') - (b.state === 'running') || (a.started || 0) - (b.started || 0));
    return list[list.length - 1];
  });
}

const JOB_STATE = { running: ['Bezig', 'info'], done: ['Klaar', 'ok'], error: ['Mislukt', 'crit'], cancelled: ['Geannuleerd', 'off'] };
export function JobCard({ job, title, percent = true }) {
  const [showLog, setShowLog] = useState(false);
  if (!job) return null;
  const [txt0, lvl] = JOB_STATE[job.state] || ['—', 'off'];
  const txt = t(txt0);
  const cancel = async () => {
    await attempt(() => post(`/api/jobs/${encodeURIComponent(job.id)}/cancel`));
  };
  return html`<div class="col" style="gap:8px">
    <div class="row">
      <${Status} level=${lvl}>${title ? `${title}: ` : ''}${txt}<//>
      <span class="spacer"></span>
      ${percent && html`<span class="faint small num">${Math.round((job.progress || 0) * 100)}%</span>`}
      ${job.state === 'running' && html`<${Btn} sm kind="ghost" icon="x" onClick=${cancel}>${t('Stop')}<//>`}
    </div>
    <${Progress} value=${job.state === 'done' ? 1 : job.progress} />
    <div class="row small"><span class="muted ellipsis grow">${job.error || job.step || ''}</span>
      ${job.log && job.log.length > 0 && html`<button class="btn ghost sm" onClick=${() => setShowLog(!showLog)}>${showLog ? t('Verberg details') : t('Details')}</button>`}
    </div>
    ${showLog && html`<div class="log" style="height:auto;max-height:200px;padding:6px 0">${job.log.slice(-60).map((l, i) => html`<div key=${i} style="display:block" class="m">${l}</div>`)}</div>`}
  </div>`;
}

export function Kv({ items }) {
  return html`<dl class="kv">${items.filter(Boolean).map(([k, v]) => html`<dt>${k}</dt><dd>${v == null || v === '' ? '—' : v}</dd>`)}</dl>`;
}
