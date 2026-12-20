// Pure browser logic of "not Alfa-centred" (v3.2), evaluated in node: which values fit which car, presets built from what a car answers,
// the make test for the Security Gateway, and the sentences of the verdict rules. Prints one JSON object.
const store = new Map();
globalThis.localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
const WEB = new URL('../../autocan/web/js/', import.meta.url);
const car = await import(new URL('car.js', WEB));
const dash = await import(new URL('screens/dashboards.js', WEB));
const fmt = await import(new URL('format.js', WEB));
const w = await import(new URL('widgets.js', WEB));

const petrol = { scanned: true, powertrain: 'ice', fuel: 'benzine', likely_ev: false, has: { rpm: true, coolant: true, oil: true, intake: true, fuel_level: true, map: true, timing: true, load: true, throttle: true, voltage: true, hv_battery: false, gear: false } };
const diesel = { ...petrol, fuel: 'diesel', has: { ...petrol.has, timing: false } };
const ev = { scanned: true, powertrain: null, fuel: null, likely_ev: true, has: { rpm: false, coolant: false, oil: false, intake: false, fuel_level: false, map: false, timing: false, load: false, throttle: false, voltage: true, hv_battery: true, gear: false } };
const hybrid = { ...petrol, powertrain: 'hybrid' };
const old = { ...petrol, has: { ...petrol.has, oil: false, timing: false, map: false, fuel_level: false } };
const keysOf = (c, preset) => dash.PRESETS[preset].build(c).tiles.map((t) => t.key);

const res = {
  fits: {
    unscanned: ['rpm', 'coolant_temp', 'afgeleid.klop_indicatie'].map((k) => car.keyFits(car.NO_CAR, k)),
    ev: ['speed', 'rpm', 'coolant_temp', 'oil_temp', 'fuel_level', 'afgeleid.verbruik_l100', 'afgeleid.accu'].map((k) => car.keyFits(ev, k)),
    diesel: ['rpm', 'coolant_temp', 'afgeleid.klop_indicatie', 'afgeleid.ontsteking_terugname'].map((k) => car.keyFits(diesel, k)),
    hybrid: ['rpm', 'afgeleid.klop_indicatie'].map((k) => car.keyFits(hybrid, k)),
    old: ['rpm', 'oil_temp', 'map', 'coolant_temp'].map((k) => car.keyFits(old, k)),
  },
  beginner: { petrol: keysOf(petrol, 'beginner'), ev: keysOf(ev, 'beginner'), old: keysOf(old, 'beginner'), none: keysOf(undefined, 'beginner'), noCarObj: keysOf(car.NO_CAR, 'beginner') },
  others: { evTrack: keysOf(ev, 'track'), dieselTrack: keysOf(diesel, 'track'), evTurbo: keysOf(ev, 'turbo'), evEco: keysOf(ev, 'eco') },
  kinds: { petrol: car.kindOf(petrol), diesel: car.kindOf(diesel), hybrid: car.kindOf(hybrid), ev: car.kindOf(ev), none: car.kindOf(car.NO_CAR) },
  has: { yes: car.carHas(petrol, 'rpm'), no: car.carHas(ev, 'rpm'), unknown: car.carHas(car.NO_CAR, 'rpm') },
  missing: car.missingNames(old, ['rpm', 'oil', 'coolant', 'map']),
  sgw: ['Volkswagen', 'Toyota', 'Ford', 'BYD', 'Opel', 'Alfa Romeo', 'Fiat', 'Jeep', 'Chrysler', 'RAM', 'Dodge', null, ''].map(fmt.sgwMake),
  makeOf: [fmt.makeOf(null), fmt.makeOf({ vin_info: { manufacturer: 'Volkswagen' } }), fmt.makeOf({ vin_info: {} })],
  why: w.PETROL_ONLY_WHY,
  verdict: ['diesel', 'hybride', 'elektrisch', null, 'benzine'].map((f) => w.assessValue({ unit: '%', petrol_only: true, source_nl: 'x', rules: [{ when: [], lo: 1, hi: 9, inside: 'normaal' }] }, 5, {}, f).verdict),
};
// a new car whose layout was never touched gets a Beginner page built for what it answers; a customised layout is copied as before
const base = dash.readCars(null);
res.defaultLayout = dash.sanitize(null).pages[0].tiles.length;
dash.switchCar('VIN-EV-0000000000001', 'Elektrische auto', () => dash.PRESETS.beginner.build(ev));
res.evPage = dash.layoutStore.get().pages[0].tiles.map((t) => t.key);
// a layout the person changed is copied to the next car, not replaced
dash.layoutStore.set({ pages: [{ id: 'p1', name: 'Mijn', tiles: [{ id: 't1', key: 'oil_temp', kind: 'getal' }] }], active: 'p1' });
dash.switchCar('VIN-OTHER-000000000002', 'Andere auto', () => dash.PRESETS.beginner.build(petrol));
res.copied = dash.layoutStore.get().pages[0].tiles.map((t) => t.key);
console.log(JSON.stringify(res));
