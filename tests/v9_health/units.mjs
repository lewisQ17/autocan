// node tests/v9_health/units.mjs : the calculations behind the charts.
import assert from 'node:assert/strict';
const p = await import(new URL('../../autocan/web/js/screens/v9/health-pure.js', import.meta.url).href);
assert.equal(p.middle([3, 1, 2]), 2);
assert.equal(p.middle([1, 2, 3, 4]), 2.5);
const a = p.around({ 1: 3.8, 2: 3.8, 3: 3.7, 4: 3.8 }, 0.02);
assert.ok(Math.abs(a.rows[2].size + 1) < 1e-9 && a.rows[0].size === 0 && Math.abs(a.far - 0.1) < 1e-9);
assert.equal(p.around({ 1: 3.8, 2: 3.801, 3: 3.8 }, 0.02).far, 0.02);          // tiny differences stay tiny
assert.deepEqual(p.fromZero({ 1: 0, 2: 10, 3: 5 }).map((r) => r.size), [0, 1, 0.5]);
assert.deepEqual(p.fromZero({ 1: 0, 2: 0 }).map((r) => r.size), [0, 0]);
const trace = { step: 0.1, values: Array.from({ length: 100 }, (_, i) => Math.sin(i / 3)), tops: Array.from({ length: 9 }, (_, i) => [1 + i, (i % 3) + 1]) };
const f = p.firstPart(trace, 4);
assert.equal(f.tops.length, 4);
assert.ok(f.values.length < 60 && Math.abs(f.values[Math.round(f.tops[1][0] / 0.1)] - trace.values[20]) < 1e-9);
const d = p.tracePath(f, 340, 120);
assert.ok(d.d.startsWith('M0.0 ') && !d.d.includes('NaN') && d.tops.every((t) => t.x >= 0 && t.x <= 340 && t.y >= 0 && t.y <= 120));
console.log('gezondheid rekenen ok');
