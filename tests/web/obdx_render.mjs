// node tests/web/obdx_render.mjs : every obdx screen part and the screens that hold them load and render once with stubs.
import { register } from 'node:module';
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const here = path.dirname(new URL(import.meta.url).pathname);
register(pathToFileURL(path.join(here, 'obdx_stubs.mjs')).href);
const load = (f) => import(pathToFileURL(path.join(here, '../../autocan/web/js/screens', f)).href);
for (const [f, name, props] of [['obdx/workshop.js', 'WorkshopCard', {}], ['obdx/truck.js', 'TruckCard', {}], ['obdx/kwp.js', 'KwpCard', {}],
  ['obdx/fuel.js', 'FuelCard', {}], ['obdx/record.js', 'RecordBar', { connected: true }], ['obdx/graph.js', 'ValueGraph', { series: [] }],
  ['obdx/tiles.js', 'CustomTile', { opt: { red: 5 }, kind: 'meter', label: 'x', value: 7 }]]) {
  (await load(f))[name](props);
}
console.log('obdx render ok');
