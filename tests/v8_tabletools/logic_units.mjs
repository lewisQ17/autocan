// Pure browser logic of the table tools, evaluated in node. Fails with a non-zero exit on the first wrong answer.
import assert from 'node:assert/strict';

const m = await import(new URL('../../autocan/web/js/screens/tune/tt/logic.js', import.meta.url));
const key = (k, extra = {}) => ({ key: k, ...extra });

assert.equal(m.toNumber('12,5'), 12.5);
assert.equal(m.toNumber('abc'), null);
assert.deepEqual(m.keyAction(key('+')), { type: 'step', sign: 1, coarse: false });
assert.deepEqual(m.keyAction(key('_', { shiftKey: true })), { type: 'step', sign: -1, coarse: true });
assert.equal(m.stepSize(1, false), 0.1);
assert.equal(m.stepSize(1, true), 1);
assert.deepEqual(m.keyAction(key('z', { metaKey: true })), { type: 'undo' });
assert.deepEqual(m.keyAction(key('Z', { ctrlKey: true, shiftKey: true })), { type: 'redo' });
assert.deepEqual(m.keyAction(key('4'), '1'), { type: 'type', text: '14' });
assert.deepEqual(m.keyAction(key('Enter'), '14'), { type: 'commit' });
assert.equal(m.keyAction(key('Enter'), ''), null);
assert.equal(m.keyAction(key('c', { metaKey: true })), null);

let h = m.history('a');
h = m.push(h, 'b'); h = m.push(h, 'c'); h = m.undo(h);
assert.equal(h.now, 'b');
assert.equal(m.redo(h).now, 'c');
assert.equal(m.push(h, 'd').future.length, 0);
assert.equal(m.undo(m.history('a')).now, 'a');

assert.deepEqual(m.parseBlock('1\t2\r\n3\t4\n'), [[1, 2], [3, 4]]);
assert.equal(m.parseBlock('1\t2\n3'), null);
const cur = [[10, 20], [30, 40]];
const rect = { r0: 0, c0: 0, r1: 1, c1: 1 };
assert.deepEqual(m.pasteCells(cur, rect, [[10]], 'percent').map((x) => x.value), [11, 22, 33, 44]);
assert.deepEqual(m.pasteCells(cur, { r0: 1, c0: 0, r1: 1, c1: 0 }, [[1, 2]], 'add').map((x) => x.value), [31, 42]);
assert.deepEqual(m.pasteCells(cur, rect, [[2, 3]], 'multiply').map((x) => x.value), [20, 60]);
assert.equal(m.pasteCells(cur, { r0: 1, c0: 1, r1: 1, c1: 1 }, [[1, 2]], 'replace'), null);

assert.deepEqual([400, 500, 1501, 3600].map((v) => m.nearest([1000, 2000, 3000], v)), [null, 0, 1, null]);
assert.equal(m.nearest([3000, 2000, 1000], 1000), 2);
assert.deepEqual(m.activeCell([1000, 2000], [20, 40], 1900, 22), { r: 0, c: 1 });
assert.equal(m.activeCell([1000, 2000], [20, 40], null, 22), null);
assert.equal(m.indexAt([0, 1, 2], 1.5), 1);
assert.equal(m.indexAt([0, 1, 2], -1), 0);

assert.deepEqual(m.shiftMerge([0, 1], [5, 6], [0, 1], [7, 8], 1), [[0, 1, 2], [5, 6, null], [null, 7, 8]]);
const s = m.scatterPoints([[1, 10, 0], [2, null, 1], [3, 30, 4]], 0, 1, 2);
assert.equal(s.pts.length, 2);
assert.deepEqual([s.pts[0].f, s.pts[1].f, s.x, s.y], [0, 1, [1, 3], [10, 30]]);
assert.equal(m.guessColumn({ name: 'Toerental', unit: 'rpm' }, ['rpm', 'load']), 'rpm');
assert.equal(m.guessColumn({ name: 'X', unit: '' }, ['rpm']), null);
assert.equal(m.parseAddress('0x1F'), 31);
assert.equal(m.parseAddress('12a'), null);
assert.equal(m.hexAddr(31), '0x001F');
console.log('ok');
