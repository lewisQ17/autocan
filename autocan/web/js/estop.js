// Noodstop: instantly disables all scripts and learned actions (docs/V2.md rule 7). Rendered once by the app shell, so it is
// on every screen while something can run. Stopping takes one tap, releasing needs a human confirmation.
import { html, useState } from './lib.js';
import { Icon } from './icons.js';
import { useStore } from './store.js';
import { appState, post, applyState, refreshState, toast, errText } from './api.js';
import { Btn, useConfirm } from './ui.js';
import { t } from './i18n.js';

const count = (x) => (Array.isArray(x) ? x.length : typeof x === 'number' ? x : x ? 1 : 0);

/**
 * True while something can act on the car: an enabled script with a `doe` step, a script run in progress, or learned actions
 * that may be sent (allow_send). Scripts that only warn, beep or log cannot act, so they do not raise the red button:
 * a beginner who loads the warnings-only pack must not see an alarm on every screen.
 * The server lists the enabled scripts that can act in `scripts.enabled_actions`. An older server without that field
 * gets the careful answer: every enabled script counts.
 */
export function actionsCanRun(s) {
  if (!s) return false;
  const sc = s.scripts || {};
  if (sc.estop) return false;                       // nothing can run; the banner offers release instead
  const acting = sc.enabled_actions !== undefined ? count(sc.enabled_actions) : count(sc.enabled);
  // `running` is the engine loop being alive (a bool), not a script running; `active_runs` says what counts.
  return acting > 0 || count(sc.active_runs) > 0 || (typeof sc.running === 'number' && sc.running > 0) || !!(s.settings && s.settings.allow_send);
}

export function setEstopLocal(on) {
  const cur = appState.get();
  if (cur) applyState({ ...cur, scripts: { ...(cur.scripts || {}), estop: on } });
}

export async function tripEstop() {
  try {
    await post('/api/scripts/estop', {}, { timeout: 5000 });
    setEstopLocal(true);
    toast('warn', t('Noodstop actief: alle scripts en acties staan uit.'));
    return true;
  } catch (e) {
    toast('error', t('Noodstop niet bevestigd: {fout}', { fout: errText(e) }));
    refreshState();
    return false;
  }
}

/** The always-visible button. Position comes from CSS (phone: above the tab bar, desktop: in the top strip). */
export function EstopFab() {
  const visible = useStore(appState, actionsCanRun);
  const [busy, setBusy] = useState(false);
  if (!visible) return null;
  const press = async () => { setBusy(true); try { await tripEstop(); } finally { setBusy(false); } };
  return html`<button type="button" class="estop-fab" onClick=${press} disabled=${busy} aria-label=${t('Noodstop: zet alle scripts en acties meteen uit')}>
    <${Icon} name="octagon" size=${22} /><span>${t('Noodstop')}</span>
  </button>`;
}

export function EstopBanner() {
  const on = useStore(appState, (s) => !!(s && s.scripts && s.scripts.estop));
  const [ask, dlg] = useConfirm();
  if (!on) return null;
  const release = async () => {
    const ok = await ask({
      title: t('Noodstop opheffen?'), level: 'warn', confirmText: t('Ja, opheffen'),
      body: html`<p style="margin:0">${t('Scripts die aan staan mogen daarna weer lopen, en geleerde acties mogen weer verstuurd worden. Doe dit pas als de auto veilig staat.')}</p>`,
    });
    if (!ok) return;
    try {
      await post('/api/scripts/estop/release', { confirm: true }, { timeout: 8000 });
      setEstopLocal(false);
      toast('ok', t('Noodstop opgeheven.'));
    } catch (e) { toast('error', errText(e)); }
  };
  return html`<div class="estop-banner" role="alert">
    <${Icon} name="octagon" size=${20} />
    <span class="grow"><b>${t('Noodstop actief.')}</b> ${t('Alle scripts en acties staan uit, ook na opnieuw starten.')}</span>
    <${Btn} sm onClick=${release}>${t('Opheffen')}<//>
    ${dlg}
  </div>`;
}
