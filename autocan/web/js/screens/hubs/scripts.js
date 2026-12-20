// Route "scripts": Meldingen, Bibliotheek, Eigen scripts, Uitgevoerd.
import { html } from '../../lib.js';
import { Tabbed, lazyScreen } from '../tabs.js';
import { ScriptsScreen, ScriptLogScreen } from '../scripts.js';

const AlertsScreen = lazyScreen(() => import('../alerts.js'), 'AlertsScreen', 'Meldingen');
const LibraryScreen = lazyScreen(() => import('../library.js'), 'LibraryScreen', 'Bibliotheek');
const PARTS = { meldingen: AlertsScreen, bibliotheek: LibraryScreen, eigen: ScriptsScreen, uitgevoerd: ScriptLogScreen };
export function ScriptsHub({ go }) { return html`<${Tabbed} route="scripts" parts=${PARTS} go=${go} />`; }
