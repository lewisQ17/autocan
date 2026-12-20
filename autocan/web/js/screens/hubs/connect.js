// Route "connect": Verbinden (+ Adapter testen).
import { html } from '../../lib.js';
import { Tabbed, lazyScreen } from '../tabs.js';
import { ConnectScreen } from '../connect.js';

const DoctorScreen = lazyScreen(() => import('../doctor.js'), 'DoctorScreen', 'Adapter testen');
const PARTS = { verbinden: ConnectScreen, test: DoctorScreen };
export function ConnectHub({ go }) { return html`<${Tabbed} route="connect" parts=${PARTS} go=${go} />`; }
