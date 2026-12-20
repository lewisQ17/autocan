// Route "dtc": Foutcodes. Zelftests motor (mode 06) is an Expert section at the bottom of the screen, not a second screen.
import { html } from '../../lib.js';
import { Tabbed } from '../tabs.js';
import { DtcScreen } from '../dtc.js';

const PARTS = { codes: DtcScreen };
export function DtcHub({ go }) { return html`<${Tabbed} route="dtc" parts=${PARTS} go=${go} />`; }
