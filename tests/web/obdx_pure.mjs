// node tests/web/obdx_pure.mjs : pure logic of the obdx screens.
import assert from 'node:assert/strict';
import { extend, viewOf, sampleAt, pathOf, cleanOpt, HISTORY_S } from '../../autocan/web/js/screens/obdx/pure.js';

const buf = extend([], [[1, 10], [2, 20]]);
extend(buf, [[2, 99], [3, 30], [4, 'x']]);
assert.deepEqual(buf, [[1, 10], [2, 20], [3, 30]]);
extend(buf, [[3 + HISTORY_S, 1]]);
assert.equal(buf[0][0], 3);
assert.deepEqual(viewOf(100, 60, 10), [30, 90]);
assert.deepEqual(sampleAt([[1, 10], [3, 30]], 2), [1, 10]);
assert.equal(sampleAt([[1, 10]], 0.5), null);
assert.equal(pathOf([[0, 5], [10, 15]], 0, 10, 100, 20).d, 'M0.0 18.0L100.0 2.0');
assert.equal(pathOf([[0, 5]], 1, 2, 10, 10).d, '');
assert.deepEqual(cleanOpt({ min: 5, max: 1, red: 3, colour: 'url(x)', wide: 'ja' }), { red: 3 });
assert.equal(cleanOpt({ colour: 'javascript:' }), undefined);
console.log('obdx pure ok');
