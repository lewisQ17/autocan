// Route "drive": Cockpit, Ritten, Meten. A running trip has ONE slim strip right under the tabs (trips.js TripBanner), on every tab.
import { html, Fragment } from '../../lib.js';
import { useStore } from '../../store.js';
import { Tabbed, lazyScreen } from '../tabs.js';
import { DriveScreen, focusMode } from '../drive.js';
import { TripsScreen, TripBanner, TripGpsKeeper } from '../trips.js';

const PerformanceScreen = lazyScreen(() => import('../performance.js'), 'PerformanceScreen', 'Meten');
// Each tab draws the strip first, so it sits between the tab bar and the screen (tabs.js renders the bar and the part side by side).
const withTrip = (Screen) => function WithTrip(props) { return html`<${Fragment}><${TripBanner} /><${Screen} ...${props} /><//>`; };
const PARTS = { cockpit: withTrip(DriveScreen), ritten: withTrip(TripsScreen), meten: withTrip(PerformanceScreen) };
export function DriveHub({ go }) {
  const focus = useStore(focusMode);       // full screen = the cockpit alone (the menu is hidden, so no other tab may stay open)
  return html`<${Fragment}><${TripGpsKeeper} /><${Tabbed} route="drive" parts=${PARTS} go=${go} only=${focus ? 'cockpit' : undefined} /><//>`;
}
