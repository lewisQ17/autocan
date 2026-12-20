// Route "tune": Tunen. Tabs Overzicht, Kaarten, Profielen, Logs, Signalen, Werkplaats, AI, Schrijven [Expert]; every part loads on demand.
// The pro parts (docs/V5.md) sit inside Overzicht, Kaarten and Logs (tune/pro/slots.js) and fill the Signalen and Werkplaats tabs.
// The backend (autocan/tune) decides what is allowed; nothing here is a safety rule (docs/V4.md T1-T8).
import { html } from '../lib.js';
import { Tabbed, lazyScreen } from './tabs.js';
import { t } from '../i18n.js';

const Overview = lazyScreen(() => import('./tune/overview.js'), 'TuneOverview', 'Tunen');
const Maps = lazyScreen(() => import('./tune/maps.js'), 'TuneMaps', 'Kaarten');
const Profiles = lazyScreen(() => import('./tune/profiles.js'), 'TuneProfiles', 'Profielen');
const Logs = lazyScreen(() => import('./tune/logs.js'), 'TuneLogs', 'Logs');
const Ai = lazyScreen(() => import('./tune/ai.js'), 'TuneAi', 'AI');
const Write = lazyScreen(() => import('./tune/write.js'), 'TuneWrite', 'Schrijven');
const Signals = lazyScreen(() => import('./tune/pro/slots.js'), 'TuneSignals', 'Signalen');
const Workshop = lazyScreen(() => import('./tune/pro/slots.js'), 'TuneWorkshop', 'Werkplaats');
const PARTS = { overzicht: Overview, kaarten: Maps, profielen: Profiles, logs: Logs, signalen: Signals, werkplaats: Workshop, ai: Ai, schrijven: Write };
export function TuneScreen({ go }) { return html`<${Tabbed} route="tune" parts=${PARTS} go=${go} label=${t('Onderdelen van Tunen')} />`; }
