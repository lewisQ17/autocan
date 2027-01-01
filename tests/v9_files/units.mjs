// Pure logic of the V9 file parts, and one render of every new component with its outside imports stubbed.
import { register } from 'node:module';
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const here = path.dirname(new URL(import.meta.url).pathname);
register(pathToFileURL(path.join(here, 'hooks.mjs')).href);
const js = path.resolve(here, '../../autocan/web/js');
const load = (f) => import(pathToFileURL(path.join(js, f)).href);
const p = await load('screens/v9/files-pure.js');
const a = await load('screens/analyse/pure.js');

const l = await load('screens/tune/tt/logic.js');
const A = { id: 1, start: 0 }, out = {};
let list = [];
for (let i = 0; i < 3; i += 1) list = a.addSpec(list, { ...A, id: i });
list = a.addSpec(list, { formula: 'a * B' });
out.keys = list.map((s) => s.key || s.formula);
out.dropped = a.dropSpec(list, 1).map((s) => s.key || s.formula);         // the calculated graph used B
out.kept = a.dropSpec(list, 2).map((s) => s.key || s.formula);
out.reused = a.addSpec(a.dropSpec(list, 2), A).map((s) => s.key || s.formula);
out.partner = [l.partner('speed', ['rpm', 'speed']), l.partner('speed', ['lat', 'gps_speed']), l.partner('rpm', ['gps_speed'])];
let full = [];
for (let i = 0; i < 10; i += 1) full = a.addSpec(full, { ...A, id: i });
out.full = full.map((s) => `${s.key}${s.id}`);
out.query = Object.fromEntries(new URLSearchParams(p.csvQuery({ what: 'graphs', layout: 'wide', step: '0,5', sheet: true }, [A], [1, 2])));
out.all = Object.fromEntries(new URLSearchParams(p.csvQuery({ what: 'all', layout: 'long', step: '0,5', sheet: false }, [A], null)));
out.crc = p.crcLines({ size: 1, name: 'CRC-8', poly: 0x2f, mirrored: false, covers: 'all', per_counter: false, extra: [0x5a], sure: true, tail: 0 });
out.crc2 = p.crcLines({ size: 2, name: 'CRC-16', poly: 0x1021, mirrored: true, order: 'little', covers: 'before', per_counter: true, extra: [1, 2], sure: false, tail: 2 });
const rows = [{ key: 'A', title: 'x' }, { key: 'B', title: 'y' }];
const parts = [['screens/v9/files-analyse.js', 'Formula', { specs: rows, onAdd() {} }], ['screens/v9/files-analyse.js', 'Against', { name: 'r', specs: rows, series: rows }],
  ['screens/v9/files-analyse.js', 'SaveSignals', { name: 'r.jsonl', specs: rows, zoom: [0, 1] }], ['screens/v9/files-analyse.js', 'CrcFind', { name: 'r', row: { id: 1 } }],
  ['screens/v9/files-laps.js', 'LapImport', {}], ['screens/v9/files-laps.js', 'RouteFiles', { id: 'x' }], ['screens/v9/files-dbc.js', 'SaveDbcAs', { name: 'x' }],
  ['screens/v9/files-desc.js', 'ModuleDescription', { mod: { key: 'm', tx_id: 1, rx_id: 2 }, tab: 'live' }]];
out.parts = [];
for (const [f, name, props] of parts) { const got = (await load(f))[name](props); out.parts.push(got !== undefined); }
console.log(JSON.stringify(out));
