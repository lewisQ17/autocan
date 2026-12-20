// Route "settings": Instellingen (+ Agents; + Logboek when nav.js lists that tab).
import { html } from '../../lib.js';
import { Tabbed, lazyScreen } from '../tabs.js';
import { SettingsScreen, LogScreen } from '../settings.js';

const AgentsScreen = lazyScreen(() => import('../agents.js'), 'AgentsScreen', 'Agents');
const PARTS = { instellingen: SettingsScreen, agents: AgentsScreen, logboek: LogScreen };
export function SettingsHub({ go }) { return html`<${Tabbed} route="settings" parts=${PARTS} go=${go} />`; }
