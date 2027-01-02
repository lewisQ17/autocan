// Menubar (28 px) and toolbar (38 px) of the workbench. The menus only navigate or change the view; nothing here writes to the car.
// Foutcodes wissen opens the module's Foutcodes tab with the clear step (the screen asks the human to confirm, the server checks it).
import { html, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { appState, vehicle as vehicleStore, post, toast, errText } from '../api.js';
import { tripEstop } from '../estop.js';
import { setMode } from '../widgets.js';
import { useTheme, THEME_LABEL } from './theme.js';
import { docsStore, closeAllDocs } from './workspace.js';
import { maskVin } from './status-model.js';
import { MODULE_TABS } from './tree-model.js';
import { t, switchLang, LANGS, LANG_LABEL } from '../i18n.js';
import { useLang } from '../i18n-hook.js';

function Menu({ label, items, cls = '' }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null);
  const btn = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const out = (e) => { if (box.current && !box.current.contains(e.target)) setOpen(false); };
    document.addEventListener('pointerdown', out);
    requestAnimationFrame(() => { const f = box.current && box.current.querySelector('[role^="menuitem"]:not(:disabled)'); if (f) f.focus(); });
    return () => document.removeEventListener('pointerdown', out);
  }, [open]);
  const close = (refocus = true) => { setOpen(false); if (refocus && btn.current) btn.current.focus(); };
  const onKey = (e) => {
    const list = [...box.current.querySelectorAll('[role^="menuitem"]:not(:disabled)')];
    const i = list.indexOf(document.activeElement);
    if (e.key === 'Escape') { e.preventDefault(); close(); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); (list[i + 1] || list[0]).focus(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); (list[i - 1] || list[list.length - 1]).focus(); }
    else if (e.key === 'Tab') setOpen(false);
  };
  return html`<div class=${`b-mi ${cls}`} ref=${box} onKeyDown=${open ? onKey : undefined}>
    <button ref=${btn} aria-haspopup="menu" aria-expanded=${open ? 'true' : 'false'} onClick=${() => setOpen(!open)}
      onKeyDown=${(e) => { if (e.key === 'ArrowDown' && !open) { e.preventDefault(); setOpen(true); } }}>${label}</button>
    ${open && html`<div class="b-drop" role="menu" aria-label=${label}>
      ${items.filter(Boolean).map((it, i) => (it === '-' ? html`<hr key=${i} />` : html`<button key=${i} role=${it.checked != null ? 'menuitemradio' : 'menuitem'}
        aria-checked=${it.checked != null ? String(!!it.checked) : undefined} disabled=${it.disabled}
        onClick=${() => { close(false); it.run(); }}>
        ${it.checked != null && html`<span class="chk" aria-hidden="true">${it.checked ? '✓' : ''}</span>`}${it.label}${it.key && html`<span class="k">${it.key}</span>`}</button>`))}
    </div>`}
  </div>`;
}

/** The module the workspace is about now (#module?key=K or #service?ecu=K), or null. */
export function moduleContext(route, params) {
  if (route === 'module' && params.get('key')) return params.get('key');
  if (route === 'service' && params.get('ecu')) return params.get('ecu');
  return null;
}

export function MenuBar({ ctx }) {
  const { go, expert, modKey, setSearch, setTour, logOpen, setLogOpen, propsOpen, setPropsOpen, toggleDrawer } = ctx;
  const [theme, setTheme] = useTheme();
  const lang = useLang();
  const veh = useStore(vehicleStore);
  const docs = useStore(docsStore);
  const s = useStore(appState);
  const m = (tab) => (modKey ? () => go(`module?key=${encodeURIComponent(modKey)}&tab=${tab}`) : () => {});
  const vin = veh && veh.vin ? maskVin(veh.vin) : null;
  const ecu = veh && veh.ecus && veh.ecus.find((e) => e && /motor|engine|ecm/i.test(`${e.name || ''} ${e.role || ''}`));
  return html`<div class="b-menu">
    <button class="b-drawer-btn" onClick=${toggleDrawer} aria-label=${t('Boom openen of sluiten')}><${Icon} name="list" size=${15} /></button>
    <span class="b-brand"><${Icon} name="can" size=${14} />AutoCAN</span>
    <${Menu} label=${t('Bestand')} cls="keep" items=${[
      { label: t('Nieuw rapport'), run: () => go('rapport') },
      { label: t('Exporteren'), run: () => go('export') },
      { label: t('Opnames'), run: () => go('discover?tab=opnames'), disabled: !expert },
      '-', { label: t('Alle tabs sluiten'), run: () => { closeAllDocs(); } },
    ]} />
    <${Menu} label=${t('Bewerken')} items=${[
      { label: t('Zoeken'), key: 'Ctrl K', run: () => setSearch(true) },
      { label: t('Instellingen'), run: () => go('settings') },
    ]} />
    <${Menu} label=${t('Beeld')} cls="keep" items=${[
      ...['dark', 'light', 'auto'].map((th) => ({ label: t('Thema: {naam}', { naam: t(THEME_LABEL[th]) }), checked: theme === th, run: () => setTheme(th) })),
      '-',
      ...LANGS.map((l) => ({ label: LANG_LABEL[l], checked: lang === l, run: () => switchLang(l) })),   // language names stay in their own language
      '-',
      { label: t('Uitleg tonen'), checked: propsOpen, run: () => setPropsOpen(!propsOpen) },
      expert && { label: t('UDS-log tonen'), checked: logOpen, run: () => setLogOpen(!logOpen) },
    ]} />
    <${Menu} label=${t('Voertuig')} items=${[
      { label: t('Verbinden'), run: () => go('connect') },
      { label: t('Topologie'), run: () => go('topologie') },
      { label: t('Foutcodes van alle modules'), run: () => go('dtc') },
      { label: t('Garage'), run: () => go('garage') },
    ]} />
    <${Menu} label=${t('Module')} items=${MODULE_TABS.filter((mt) => expert || !mt.expert).map((mt) => ({ label: t(mt.label), run: m(mt.id), disabled: !modKey }))} />
    <${Menu} label=${t('Service')} items=${[
      { label: t('Servicefuncties'), run: () => go('service') },
      { label: t('Actuatortests'), run: () => go('service?kind=actuator') },
      { label: t('Eigen displays'), run: () => go('displays') },
      { label: t('Meekijken en leren'), run: () => go('leren') },
      { label: t('Module vervangen'), run: () => go('vervangen') },
      { label: t('Rapport'), run: () => go('rapport') },
    ]} />
    <${Menu} label=${t('Venster')} cls="wide" items=${docs.docs.length ? docs.docs.map((d) => ({ label: t(d.title), checked: d.id === docs.active, run: () => go(d.hash) })) : [{ label: t('Geen open tabs'), run: () => {}, disabled: true }]} />
    <${Menu} label=${t('Help')} cls="keep" items=${[
      { label: t('Hulp bij dit scherm'), run: () => window.dispatchEvent(new CustomEvent('autocan:help')) },
      { label: t('Handleiding (op internet)'), run: () => window.open(`https://github.com/lewisQ17/autocan/blob/main/docs/${lang === 'nl' ? '' : 'en/'}START.md`, '_blank', 'noopener') },
      { label: t('Woordenlijst'), run: () => go('woorden') },
      { label: t('Rondleiding'), run: () => setTour(true) },
      { label: t('Probleem melden'), run: () => go('bijdragen?soort=idea') },
      { label: `AutoCAN ${s && s.version ? s.version : ''}`, run: () => {}, disabled: true },
    ]} />
    <button class="b-msearch" onClick=${() => setSearch(true)} aria-label=${t('Zoeken')}><${Icon} name="search" size=${16} /></button>
    <span class="b-mright">
      ${s && s.demo && html`<span title=${t('Simulator of demo: geen echte auto')}>${t('Simulatie')}</span>`}
      ${vin && html`<span class="mono" title=${t('Chassisnummer, deels verborgen')}>${vin}</span>`}
      ${ecu && html`<span class="hide-phone">${ecu.name}</span>`}
    </span>
  </div>`;
}

export function ToolBar({ ctx }) {
  const { go, modKey, expert, propsOpen, setPropsOpen } = ctx;
  const [busy, setBusy] = useState('');
  const run = async (id, fn) => { setBusy(id); try { await fn(); } finally { setBusy(''); } };
  const scan = () => run('scan', async () => {
    try { await post('/api/v6/topology/scan', {}, { timeout: 8000 }); toast('info', t('Scan gestart: alle modules worden gelezen.')); }
    catch (e) { if (e && e.status === 404) toast('warn', t('Deze AutoCAN-server kent de diepe scan nog niet. Gebruik Thuis > Scan.')); else toast('error', errText(e)); }
    go('topologie');
  });
  const readDtcs = () => run('dtc', async () => {
    if (!modKey) { go('dtc'); return; }
    try { await post(`/api/v6/modules/${encodeURIComponent(modKey)}/dtcs/read`, {}, { timeout: 15000 }); } catch (e) { toast('error', errText(e)); }
    go(`module?key=${encodeURIComponent(modKey)}&tab=dtc`);
  });
  const stop = () => run('stop', async () => {
    try { await post('/api/v6/runs/stop-all', { reason_nl: 'Noodstop in de werkbalk' }, { timeout: 4000 }); } catch (e) { if (!e || e.status !== 404) console.warn('functies stoppen', e); }
    await tripEstop();
  });
  return html`<div class="b-tool" role="toolbar" aria-label=${t('Werkbalk')}>
    <button onClick=${() => go('connect')}><${Icon} name="plug" />${t('Verbinden')}</button>
    <button onClick=${scan} disabled=${busy === 'scan'}><${Icon} name="search" />${t('Scan')}</button>
    <i aria-hidden="true"></i>
    <button onClick=${readDtcs} disabled=${busy === 'dtc'} title=${modKey ? t('Foutcodes van deze module lezen') : t('Foutcodes van de auto bekijken')}><${Icon} name="doc" />${t('Foutcodes lezen')}</button>
    <button disabled=${!modKey} onClick=${() => go(`module?key=${encodeURIComponent(modKey)}&tab=dtc&wissen=1`)}
      title=${modKey ? t('Foutcodes van deze module wissen (je bevestigt eerst)') : t('Kies eerst een module in de boom')}><${Icon} name="trash" />${t('Foutcodes wissen')}</button>
    <i aria-hidden="true"></i>
    <button onClick=${() => go('discover?tab=opnames')}><${Icon} name="record" />${t('Opnemen')}</button>
    <span class="b-sp"></span>
    ${modKey && html`<span class="b-ctx">${t('Module')} <b class="mono">${modKey}</b></span>`}
    <span class="b-modes" role="group" aria-label=${t('Weergave')}>
      <button aria-pressed=${expert ? 'false' : 'true'} onClick=${() => setMode('eenvoudig')}>${t('Eenvoudig')}</button>
      <button aria-pressed=${expert ? 'true' : 'false'} onClick=${() => setMode('expert')}>${t('Expert')}</button>
    </span>
    <button class="b-uitleg" aria-pressed=${propsOpen ? 'true' : 'false'} onClick=${() => setPropsOpen(!propsOpen)}
      title=${propsOpen ? t('Uitleg rechts verbergen') : t('Uitleg rechts tonen')}><${Icon} name="info" />${t('Uitleg')}</button>
    <button class="b-estop" onClick=${stop} disabled=${busy === 'stop'} aria-label=${t('Noodstop: stopt meteen alle scripts, acties en servicefuncties')}><${Icon} name="octagon" />${t('Noodstop')}</button>
  </div>`;
}
