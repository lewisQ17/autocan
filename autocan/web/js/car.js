// What kind of car is connected and which values it really answers (state.car, built by autocan/session/carinfo.py).
// No make is the default: before a scan everything is "not known" and the screens keep their general layout; after a scan a screen
// shows only what this car gives, and says so for what it does not give.
import { useStore } from './store.js';
import { appState } from './api.js';
import { t } from './i18n.js';

export const NO_CAR = Object.freeze({ scanned: false, make: null, model: null, year: null, powertrain: null, powertrain_nl: null, fuel: null, has: {}, answers: [] });

/** The car of the last scan, or NO_CAR. */
export function useCar() {
  return useStore(appState, (s) => (s && s.car) || NO_CAR);
}
/** true: the car answered it; false: the scan read the car and it did not (or an electric car cannot); null: not known yet. */
export function carHas(car, name) {
  const v = car && car.has ? car.has[name] : null;
  return v === true ? true : v === false ? false : null;
}
/** Show a thing that needs a value: hidden only when the car is known NOT to give it. */
export const shows = (car, name) => carHas(car, name) !== false;
export const isEv = (car) => !!car && (car.powertrain === 'ev' || !!car.likely_ev);     // certain, or: no engine value but a big battery
export const isHybrid = (car) => !!car && car.powertrain === 'hybrid';
export const isDiesel = (car) => !!car && car.fuel === 'diesel' && car.powertrain === 'ice';
/** "benzine" | "diesel" | "hybride" | "elektrisch" | null: the words the verdict rules (kb/ranges.py) use. */
export function kindOf(car) {
  if (!car) return null;
  if (car.powertrain === 'ev' || car.likely_ev) return 'elektrisch';
  if (car.powertrain === 'hybrid') return 'hybride';
  return car.fuel || null;
}
/** Plain Dutch list of what a scanned car does NOT give, for the line under a screen that left those things out. */
export function missingNames(car, wanted) {
  const NAMES = { rpm: 'toerental', coolant: 'koelvloeistoftemperatuur', oil: 'olietemperatuur', intake: 'temperatuur van de inlaatlucht', fuel_level: 'brandstofpeil',
    map: 'inlaatdruk', baro: 'luchtdruk buiten', timing: 'ontstekingstijdstip', voltage: 'accu', hv_battery: 'hoogspanningsaccu' };
  return wanted.filter((k) => carHas(car, k) === false).map((k) => t(NAMES[k] || k));
}

// ---------------------------------------------------------------- which values fit this car (tiles of Mijn scherm, Live defaults)
const NEEDS = {
  rpm: 'rpm', coolant_temp: 'coolant', oil_temp: 'oil', intake_temp: 'intake', fuel_level: 'fuel_level', map: 'map', 'afgeleid.boost_kpa': ['map', 'baro'],
  'afgeleid.klop_indicatie': 'timing', 'afgeleid.ontsteking_terugname': 'timing', engine_load: 'load', throttle: 'throttle', 'afgeleid.lambda': 'lambda',
};
const ENGINE_ONLY = new Set(['afgeleid.verbruik_l100', 'afgeleid.verbruik_lh', 'afgeleid.vermogen_kw', 'afgeleid.lambda', 'afgeleid.klop_indicatie', 'afgeleid.ontsteking_terugname', 'afgeleid.boost_kpa', 'afgeleid.versnelling']);
const PETROL_ONLY = new Set(['afgeleid.klop_indicatie', 'afgeleid.ontsteking_terugname']);
/** Does a tile for this signal make sense for this car? Unknown car (no scan) = yes: the general layout stays. */
export function keyFits(car, key) {
  if (!car || !car.scanned) return true;
  if (isEv(car) && ENGINE_ONLY.has(key)) return false;
  if ((isDiesel(car) || isHybrid(car)) && PETROL_ONLY.has(key)) return false;
  const need = NEEDS[key];
  return need ? [].concat(need).every((n) => carHas(car, n) !== false) : true;
}
/** Keep the keys that fit; a car that gives none of them still gets its speed. Electric and hybrid cars get the big-battery level when they answer it. */
export function fitKeys(car, keys) {
  const kept = keys.filter((k) => keyFits(car, k));
  if (car && car.scanned && (isEv(car) || isHybrid(car)) && carHas(car, 'hv_battery') === true && !kept.includes('hybrid_batt_life')) kept.push('hybrid_batt_life');
  return kept.length ? kept : ['speed'];
}
