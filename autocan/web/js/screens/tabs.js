// Tabbed screens: one route, several tabs (docs/research/samenvoegplan.md, Stap 0.B).
// The tab list (ids, labels, Expert) lives in nav.js (TABS); a hub file only says which component fills which tab:
//   <${Tabbed} route="dtc" parts=${{ codes: DtcScreen, zelftests: SelftestsScreen }} go=${go} />
// The active tab is the `tab` parameter of the page address (#dtc?tab=zelftests). A missing, unknown or Expert-only tab (in Eenvoudig)
// falls back to the route's first tab, so a typed address can never open an Expert part in Eenvoudig.
import { html, useState, useEffect, useRef, Fragment } from '../lib.js';
import { Icon } from '../icons.js';
import { useExpert } from '../widgets.js';
import { TABS, visibleTabs, useHashParam, openTab } from '../nav.js';
import { t } from '../i18n.js';

/** Screens loaded on demand, so one that fails to load can never take the whole app (and the noodstop) down with it. */
export function lazyScreen(load, exportName, title) {
  let cached = null;
  return function LazyScreen(props) {
    const [state, setState] = useState(() => cached);
    useEffect(() => {
      if (cached) return undefined;
      let alive = true;
      load().then((m) => { cached = m[exportName] ? { C: m[exportName] } : { error: t('Onderdeel {exportName} ontbreekt.', { exportName }) }; if (alive) setState(cached); })
        .catch((e) => { console.error(`scherm ${title} kon niet laden`, e); cached = { error: t('Dit onderdeel kon niet geladen worden.') }; if (alive) setState(cached); });
      return () => { alive = false; };
    }, []);
    if (state && state.C) return html`<${state.C} ...${props} />`;
    if (state && state.error) return html`<div class="page"><div class="ph"><div><h1>${t(title)}</h1></div></div>
      <div class="empty"><div class="em-ic"><${Icon} name="alert" /></div><h3>${t('Dit scherm is niet beschikbaar')}</h3><p>${state.error} ${t('De rest van AutoCAN blijft werken. Herlaad de pagina of start AutoCAN opnieuw')}.</p></div></div>`;
    return html`<div class="page"><div class="prog ind"><i></i></div></div>`;
  };
}

/** The tab that is active for this route right now (same rule the component uses). */
export function activeTab(route, param, expert) {
  const tabs = visibleTabs(route, expert);
  return tabs.find((t) => t.id === param) || tabs[0] || null;
}

/** `only`: show just this tab and no tab bar, whatever the address says (full-screen cockpit: the menu is hidden, so no other tab may be open). */
export function Tabbed({ route, parts, go, label, only }) {
  const expert = useExpert();
  const param = useHashParam('tab');
  const barRef = useRef(null);
  const tabs = visibleTabs(route, expert);
  const active = (only && tabs.find((t) => t.id === only)) || activeTab(route, param, expert);
  const activeId = active ? active.id : null;
  // On a narrow screen the bar can scroll: keep the active tab in view.
  useEffect(() => {
    const el = barRef.current && barRef.current.querySelector('[aria-selected="true"]');
    if (el && el.scrollIntoView) el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [activeId, route]);
  if (!active || !TABS[route]) return null;
  const Part = parts[active.id];
  // A fragment, not a wrapper: the screen's own .page stays a direct child of <main> (layout, tests and focus mode rely on that).
  return html`<${Fragment}>
    ${tabs.length > 1 && !only && html`<div class="tabsbar" role="tablist" ref=${barRef} aria-label=${label || t('Onderdelen van dit scherm')} data-route=${route}>
      ${tabs.map((t) => html`<button key=${t.id} type="button" role="tab" id=${`tab-${route}-${t.id}`} aria-selected=${String(t.id === active.id)}
        class="tabsbtn" onClick=${() => openTab(route, t.id)}>${t.label}</button>`)}
    </div>`}
    ${Part ? html`<${Part} key=${active.id} go=${go} tab=${active.id} />` : html`<div class="page"><div class="empty"><h3>${t('Dit onderdeel ontbreekt')}</h3></div></div>`}
  <//>`;
}
