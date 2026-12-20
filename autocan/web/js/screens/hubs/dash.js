// Route "dash": Mijn scherm (+ every value on the tab Alle waarden).
import { html } from '../../lib.js';
import { Tabbed } from '../tabs.js';
import { DashboardsScreen } from '../dashboards.js';
import { LiveScreen } from '../live.js';

const PARTS = { scherm: DashboardsScreen, waarden: LiveScreen };
export function DashHub({ go }) { return html`<${Tabbed} route="dash" parts=${PARTS} go=${go} />`; }
