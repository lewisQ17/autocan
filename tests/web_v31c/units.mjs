// Pure browser logic of role C, evaluated in node: capability map, graph helpers, dashboard layouts per car. Prints one JSON object.
const store = new Map();
globalThis.localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
const WEB = new URL('../../autocan/web/js/', import.meta.url);
const ecus = await import(new URL('screens/ecus.js', WEB));
const disc = await import(new URL('screens/discover.js', WEB));
const dash = await import(new URL('screens/dashboards.js', WEB));
const w = await import(new URL('widgets.js', WEB));

const ecm = { name: 'Motor (ECM)', identification: [{ did: 1 }], supported_pids: [1, 5], dtcs: { stored: [{}], pending: [], permanent: [], uds: [] } };
const abs = { name: 'ABS / ESC', identification: [], supported_pids: [], dtcs: { stored: [], pending: [], permanent: [], uds: [] } };
const bcm = { name: 'Carrosserie (BCM)', identification: [{ did: 1 }], supported_pids: [] };
const cap = (e, ctx) => Object.fromEntries(ecus.moduleCapabilities(e, ctx).map((r) => [r.id, r.state]));
const why = (e, ctx, id) => ecus.moduleCapabilities(e, ctx).find((r) => r.id === id).why;

const lin = Array.from({ length: 20 }, (_, i) => [i, 2 * i + 1]);
const res = {
  kinds: ['Motor (ECM)', 'Automatische versnellingsbak (TCM)', 'ABS / ESC', 'Airbag (ORC)', 'Carrosserie (BCM)', 'Instrumentenpaneel (IPC)', 'Security Gateway (SGW)', 'Radio', 'Iets anders'].map(ecus.moduleKind),
  cap: {
    ecmNoSgw: cap(ecm, { sgw: 'afwezig', allowWrite: false }),
    ecmSgw: cap(ecm, { sgw: 'aanwezig', allowWrite: false }),
    absSgw: cap(abs, { sgw: 'waarschijnlijk' }),
    bcmWriteOff: cap(bcm, { sgw: 'afwezig', allowWrite: false }),
    bcmWriteOn: cap(bcm, { sgw: 'afwezig', allowWrite: true }),
    bcmSgw: cap(bcm, { sgw: 'aanwezig', allowWrite: true }),
    fcaUnknown: cap(ecm, { sgw: 'onbekend', make: 'Alfa Romeo', year: 2019 }),
    nonFcaUnknown: cap(ecm, { sgw: 'onbekend', make: 'Toyota', year: 2019 }),
    noDtcRead: cap({ name: 'Radio' }, {}),
  },
  absIdWhy: why(abs, { sgw: 'aanwezig' }, 'naam'),
  absWriteWhy: why(abs, { sgw: 'afwezig', allowWrite: true }, 'coderen'),
  adapters: { none: ecus.adapterSummary(null).second.state, one: ecus.adapterSummary({ name: 'ELM', buses: [{ index: 0 }] }).second.state, two: ecus.adapterSummary({ name: 'GVRET', buses: [{ index: 0 }, { index: 1 }] }).second.state, unk: ecus.adapterSummary({ name: 'x' }).second.state },
  pearson: { lin: disc.pearson(lin.map(([a, b]) => [a, b])), flat: disc.pearson(lin.map(([a]) => [a, 3])), few: disc.pearson([[1, 2], [2, 3]]), neg: disc.pearson(lin.map(([a]) => [a, -a])) },
  possible: { u16: disc.possibleRange({ len: 16, scale: 0.25, offset: -10 }), s8: disc.possibleRange({ len: 8, signed: true, scale: 1, offset: 0 }), bad: disc.possibleRange({ len: 8 }), tooLong: disc.possibleRange({ len: 40, scale: 1 }), neg: disc.possibleRange({ len: 8, scale: -1, offset: 0 }) },
  sanitize: dash.sanitize({ pages: [{ name: 'x', tiles: [
    { key: 'rpm', kind: 'multi', keys: ['rpm', 'speed', 'rpm', 'a', 'b', 'c'] }, { kind: 'multi', keys: [] }, { key: 'speed', kind: 'multi' },
    { key: 'oil', kind: 'getal', keys: ['x'] }, { key: 5, kind: 'multi', keys: [5, null] }] }] }).pages[0].tiles.map(({ id, ...t }) => t),
  carOf: [dash.carOf(null), dash.carOf({ vin: 'short' }), dash.carOf({ vin: 'ZARFAEBN6K7612345', vin_info: { manufacturer: 'Alfa Romeo' } })],
  fuel: [w.fuelFromProfile({ fuel: 'diesel' }), w.fuelFromProfile({ engine: '2.2 JTDm' }), w.fuelFromProfile({ engine: 'benzine (type onbekend)' }), w.fuelFromProfile({ engine: '2.0 (demo)' }), w.fuelFromProfile(null)],
};
// per-car layouts: legacy single layout becomes 'algemeen'; a new car starts as a copy of what is on screen; its own layout is kept per car
const legacy = { pages: [{ id: 'p1', name: 'Mijn', tiles: [{ id: 't1', key: 'rpm', kind: 'getal' }] }], active: 'p1' };
const cars = dash.readCars(legacy);
res.legacy = { last: cars.last, keys: Object.keys(cars.cars), tiles: cars.cars.algemeen.pages[0].tiles.length };
res.garbage = [dash.readCars('rommel'), dash.readCars({ v: 2, last: 'weg', cars: { a: { pages: [{ tiles: [{ key: 'rpm' }] }] }, b: 5 } })].map((c) => ({ last: c.last, keys: Object.keys(c.cars) }));
dash.switchCar('VIN-A-1234567890', 'Auto A');
dash.switchCar('VIN-B-1234567890', 'Auto B');
const raw = JSON.parse(store.get('autocan.dashboards'));
res.switch = { v: raw.v, last: raw.last, keys: Object.keys(raw.cars).sort(), names: Object.values(raw.cars).map((c) => c.name) };
console.log(JSON.stringify(res));
