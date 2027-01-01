// The pure parts of the v9 buses screens and the parts that only show what they get.
import { register } from 'node:module';
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const here = path.dirname(new URL(import.meta.url).pathname);
register(pathToFileURL(path.join(here, 'hooks.mjs')).href);
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.document = { documentElement: {} };
const load = (f) => import(pathToFileURL(path.join(here, '../../autocan/web/js/screens/v9', f)).href);
const text = (x) => (x == null || x === false || x === true ? '' : Array.isArray(x) ? x.map(text).join(' ') : typeof x === 'object' ? text(x.children) : String(x)).replace(/\s+/g, ' ').trim();
const buses = await load('buses.js'), measure = await load('buses-measure.js'), other = await load('buses-other.js');
const form = { tx: '3E1', rx: '3E2', protocol: 'xcp', mode: 'list', bus: '0', station: '39', event: '1', extended: false };
console.log(JSON.stringify({
  objects: ['1018.02', '0x1018 2', '1008', 'xyz', '10180', ''].map(other.parseObject),
  bits: buses.shownBits('0180'), many: buses.shownBits('ff').endsWith('…'),
  body: measure.startBody(form, ['nEng']).body, no_address: !!measure.startBody({ ...form, tx: 'zz' }, ['nEng']).error, nothing: !!measure.startBody(form, []).error,
  long_id: measure.startBody({ ...form, rx: '18DA10F1' }, ['a']).body.extended,
  kind: [buses.kindText({ kind: 'lin' }), buses.kindText({})],
  truck: text(other.TruckModules({ d: { vin: null, count: 3, bad: 1, modules: [{ mid: 128, name_nl: 'Motor', faults: [{ active: true, kind: 'PID', id: 110, fmi: 0, label_nl: 'Koelvloeistoftemperatuur', fmi_nl: 'waarde veel te hoog' }],
    values: [{ pid: 84, label_nl: 'Snelheid', value: 80.47, unit: 'km/h' }, { pid: 300, value: null, text: 'AA BB' }] }] } })),
  toggle: [text(buses.FileChoice({ x: { name: 'a', j1939: false, source: 'upload' } })), text(buses.FileChoice({ x: { name: 'a', j1939: false, source: 'meegeleverd' } }))],
}));
