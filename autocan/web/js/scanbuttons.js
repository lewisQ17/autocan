// ONE scan control for the whole app (samenvoegplan M1/M11): "Scan" and "Diepe scan". Thuis, Details van de scan, Aankoopcontrole and the
// empty states all use this; nothing else starts a scan with its own button or its own name ("Volledige scan", "Start scan" are gone).
import { html, useState } from './lib.js';
import { useStore } from './store.js';
import { appState, post, jobs, attempt } from './api.js';
import { Btn, useLatestJob } from './ui.js';
import { useExpert } from './widgets.js';
import { NAMES } from './names.js';
import { t } from './i18n.js';

/** Starts a scan job. deep:false reads the engine computer, deep:true also asks every module (UDS). */
export async function startScan(deep) {
  const job = await attempt(() => post('/api/scan', { deep: !!deep }, { timeout: 20000 }));
  if (job && job.id) jobs.set((j) => ({ ...j, [job.id]: job }));
  return job;
}

/**
 * Props: deepOnly - only the "Diepe scan" button (Aankoopcontrole needs the modules for ABS and airbag);
 *        compact  - no explanation line under the buttons.
 * "Diepe scan" shows in Expert, or after "Meer scanopties" (or when deepOnly).
 */
export function ScanButtons({ deepOnly = false, compact = false }) {
  const expert = useExpert();
  const connected = useStore(appState, (s) => !!(s && s.conn && s.conn.state === 'connected'));
  const job = useLatestJob(['scan']);
  const running = !!(job && job.state === 'running');
  const [more, setMore] = useState(false);
  const showDeep = deepOnly || expert || more;
  const off = !connected || running;
  return html`<div class="col scan-buttons" style="gap:6px">
    <div class="row wrap">
      ${!deepOnly && html`<${Btn} kind="primary" icon="search" disabled=${off} onClick=${() => startScan(false)}>${NAMES.scan}<//>`}
      ${showDeep && html`<${Btn} kind=${deepOnly ? 'primary' : ''} icon="layers" disabled=${off} onClick=${() => startScan(true)}
        title=${t('Leest ook alle modules (duurt langer)')}>${NAMES.diepeScan}<//>`}
      ${!deepOnly && !showDeep && html`<${Btn} sm kind="ghost" onClick=${() => setMore(true)}>${t('Meer scanopties')}<//>`}
    </div>
    ${showDeep && !compact && html`<span class="tiny faint">${deepOnly ? t('Een diepe scan vraagt ook alle modules, zoals ABS en airbag. Dat duurt langer en verandert niets aan de auto.') : t('Scan leest de motorcomputer. Diepe scan vraagt ook alle andere modules en duurt langer.')}</span>`}
  </div>`;
}
