// Route "functions": Functies voor jouw merk (+ Coderen, Expert).
import { html } from '../../lib.js';
import { Tabbed, lazyScreen } from '../tabs.js';
import { CodingScreen } from '../coding.js';

const FunctionsScreen = lazyScreen(() => import('../functions.js'), 'FunctionsScreen', 'Functies');
const PARTS = { merk: FunctionsScreen, coderen: CodingScreen };
export function FunctionsHub({ go }) { return html`<${Tabbed} route="functions" parts=${PARTS} go=${go} />`; }
