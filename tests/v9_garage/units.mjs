// Arithmetic of the garage screens; the Python test compares it with the server. Input on stdin, answer on stdout.
import { register } from 'node:module';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
import fs from 'node:fs';

const here = path.dirname(new URL(import.meta.url).pathname);
register(pathToFileURL(path.join(here, 'hooks.mjs')).href);
const load = (f) => import(pathToFileURL(path.join(here, '../../autocan/web/js/screens', f)).href);
const inp = JSON.parse(fs.readFileSync(0, 'utf8'));
const lib = await load('v9/garage-lib.js'), calc = await load('v9/garage-tyrecalc.js'), drag = await load('v9/garage-drag.js');
for (const f of ['work', 'fleet', 'costs', 'tyres', 'battery']) await load(`v9/garage-${f}.js`);       // every import they name must exist
const a = calc.parseTyre('205/55 R16 91V'), b = calc.parseTyre('225/50ZR17 94H');
console.log(JSON.stringify({
  units: ['12,5', '12.50', '1 250', '0', '', '1,234', '-1', 'x', '1e3'].map((s) => lib.toUnits(s, 2)), back: [lib.fromUnits(1250, 2), lib.fromUnits(5, 2), lib.fromUnits(0, 2), lib.fromUnits(1500, 3)],
  nets: inp.lines.map(lib.lineNet), ranges: inp.ranges.map(([x, y]) => drag.goodRange(x, y)), standing: ['0-60', '60-140', 'kwartmijl', 'achtste', '100-0'].map(drag.standing),
  tyre: a, cmp: calc.compareTyres(a, b), flot: calc.parseTyre('31x10.50 R15').diameter, nonsense: ['hallo', '205/55', '999/55 R16', ''].map(calc.parseTyre),
  kg: [calc.loadKg(91), calc.loadKg(126), calc.loadKg(59)], kmh: [calc.speedKmh('V'), calc.speedKmh('?')],
  dot: [calc.tyreAge('DOT 4B8J 2319', new Date('2027-01-01')), calc.tyreAge('239'), calc.tyreAge('9919'), calc.tyreAge('4099', new Date('2027-01-01'))],
}));
