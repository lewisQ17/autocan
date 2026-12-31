// Pure logic of the analyse screens, and one render of every screen module with its outside imports stubbed.
import { register } from 'node:module';
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const here = path.dirname(new URL(import.meta.url).pathname);
register(pathToFileURL(path.join(here, 'hooks.mjs')).href);
const js = path.resolve(here, '../../autocan/web/js');
const load = (f) => import(pathToFileURL(path.join(js, f)).href);
const p = await load('screens/analyse/pure.js');

let h = p.remember([], { a: 1 });
h = p.remember(h, { a: 2 });
const u = p.undo(h);
const out = {
  big: p.cellsOf(7, 16, 'big', 2), little: p.cellsOf(4, 8, 'little', 2), outside: p.cellsOf(60, 8, 'little', 8),
  drag_big: p.rangeOf(7, 8, 'big'), drag_little: p.rangeOf(12, 2, 'little'),
  value_big: p.valueOf({ start: 7, length: 16, order: 'big', factor: 0.25, offset: 0 }, [0x0f, 0xa0]).value,
  value_signed: p.valueOf({ start: 0, length: 8, order: 'little', signed: true, factor: 1, offset: -40 }, [0xff]).value,
  hex: p.hexToBytes('0A ff'), bad_hex: p.hexToBytes('0g'),
  undone: u.state, left: u.history.length, empty: p.undo([]),
  nearest: p.nearest([0, 1, 5], 3.5), spark: p.sparkPath([0, 1], 10, 10),
};
const screens = { 'screens/analyse/viewer.js': ['Viewer', { name: 'a.jsonl', onClose() {} }], 'screens/analyse/compare.js': ['Compare', { items: [], onClose() {} }],
  'screens/analyse/replaybar.js': ['ReplayBar', { duration: () => 1 }], 'screens/can/talks.js': ['Talks', {}], 'screens/can/dbcedit.js': ['DbcEditor', {}] };
out.screens = [];
for (const [f, [name, props]] of Object.entries(screens)) {
  const m = await load(f);
  m[name](props);
  out.screens.push(name);
}
console.log(JSON.stringify(out));
