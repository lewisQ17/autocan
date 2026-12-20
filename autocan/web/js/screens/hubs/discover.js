// Route "discover": Ontdekken (+ Monitor and Opnames, Expert).
import { html } from '../../lib.js';
import { Tabbed, lazyScreen } from '../tabs.js';
import { MonitorScreen } from '../monitor.js';
import { RecordScreen } from '../recordings.js';

const DiscoverScreen = lazyScreen(() => import('../discover.js'), 'DiscoverScreen', 'Ontdekken');
const PARTS = { ontdekken: DiscoverScreen, monitor: MonitorScreen, opnames: RecordScreen };
export function DiscoverHub({ go }) { return html`<${Tabbed} route="discover" parts=${PARTS} go=${go} />`; }
