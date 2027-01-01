// Module workspace: one module with tabs Identificatie / Foutcodes / Live / Actuatoren / Service / Coderen (#module?key=K&tab=...).
import { html } from '../../lib.js';
import { t } from '../../i18n.js';
import * as NAV from '../../nav.js';
import { useProps } from '../../shell/props.js';
import { useExpert } from '../../widgets.js';
import { MODULE_STATUS_NL, tm } from './model.js';
import { useGet, Sec, PageHead, StatusMark, ErrorLine, addr, enc, go } from './common.js';
import { IdentTab } from './module-ident.js';
import { DtcTab } from './module-dtc.js';
import { LiveTab } from './module-live.js';
import { ActuatorsTab } from './module-actuators.js';
import { ServiceTab } from './module-service.js';
import { CodingTab } from './module-coding.js';
import { ModuleDescription } from '../v9/files-desc.js';

const fallbackTabs = () => [
  { id: 'ident', label: t('Identificatie') }, { id: 'dtc', label: t('Foutcodes') }, { id: 'live', label: t('Live') },
  { id: 'actuatoren', label: t('Actuatoren') }, { id: 'service', label: t('Service') }, { id: 'coderen', label: t('Coderen (expert)'), expert: true },
];
const TABS_OF = { ident: IdentTab, dtc: DtcTab, live: LiveTab, actuatoren: ActuatorsTab, service: ServiceTab, coderen: CodingTab };

export function ModuleScreen() {
  const key = NAV.useHashParam('key');
  const tabParam = NAV.useHashParam('tab');
  const expert = useExpert();
  const res = useGet(key ? `/api/v6/modules/${enc(key)}` : null);
  const tabs = ((NAV.TABS && NAV.TABS.module) || fallbackTabs()).filter((tb) => !tb.expert || expert);
  const tab = tabs.some((tb) => tb.id === tabParam) ? tabParam : tabs[0].id;
  const mod = res.data;

  if (!key) {
    return html`<${NoModule} />`;
  }
  const Tab = TABS_OF[tab] || IdentTab;
  const setTab = (id) => (NAV.setHashParam ? NAV.setHashParam('tab', id) : go(`module?key=${enc(key)}&tab=${id}`));
  return html`<section class="v6 v6-module">
    <${PageHead} title=${mod ? mod.name : key} sub=${t('Wat deze module is, haar foutcodes, live waarden en wat je ermee kunt doen.')} />
    <${Sec} right=${mod && mod.critical ? html`<span>${t('Rijkritisch: schrijven vraagt een extra bevestiging')}</span>` : null}>
      ${mod ? html`<span><${StatusMark} kind=${mod.status} label=${tm(MODULE_STATUS_NL, mod.status, t('Onbekend'))} size=${12} /> ${mod.short}</span><span class="mono">${addr(mod)}</span>` : null}
    </${Sec}>
    <div class="b-tabs v6-modtabs" role="tablist" aria-label=${t('Onderdelen van de module')}>
      ${tabs.map((tb) => html`<button key=${tb.id} role="tab" aria-selected=${tb.id === tab} onClick=${() => setTab(tb.id)}>${t(tb.label)}</button>`)}
    </div>
    <${ErrorLine} err=${res.err} />
    ${mod ? html`<div class="v6-tabbody" role="tabpanel"><${Tab} key=${mod.key} mod=${mod} reload=${res.reload} />
        ${tab === 'live' || tab === 'dtc' ? html`<${ModuleDescription} mod=${mod} tab=${tab} />` : null}</div>`
      : (res.loading ? html`<div class="b-empty">${t('Module laden…')}</div>` : null)}
  </section>`;
}

function NoModule() {
  useProps({ title: t('Module'), explain_nl: t('Een module is een kleine computer in de auto, bv. voor de motor, de remmen of het dashboard. Kies er een op de topologie om ze te bekijken.') }, []);
  return html`<section class="v6"><${PageHead} title=${t('Module')} sub=${t('Kies een module op de topologie om ze te bekijken.')} /><div class="b-empty"><p>${t('Er is geen module gekozen.')}</p>
    <p><a href="#topologie">${t('Kies een module op de topologie.')}</a></p></div></section>`;
}
