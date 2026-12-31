// Pure helpers of the scripts screens: node tests/web/units_scripts.mjs
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const dir = mkdtempSync(join(tmpdir(), 'units-scripts-'));
const file = join(dir, 'logic.mjs');
writeFileSync(file, readFileSync(new URL('../../autocan/web/js/screens/script/logic.js', import.meta.url)));
const { scriptKey, highlight, parseLines, toggleLine, reportText } = await import(pathToFileURL(file));

const press = (key, extra = {}) => ({ key, target: { tagName: 'BODY' }, ...extra });
assert.equal(scriptKey(press('M'), ['m']), 'm');
assert.equal(scriptKey(press('x'), ['m']), null);
assert.equal(scriptKey(press('m', { metaKey: true }), ['m']), null);
assert.equal(scriptKey(press('m', { repeat: true }), ['m']), null);
assert.equal(scriptKey(press('m', { target: { tagName: 'TEXTAREA' } }), ['m']), null);
assert.equal(scriptKey(press('Enter'), ['m']), null);
assert.equal(scriptKey(press('m'), undefined), null);

const words = new Set(['als', 'melding', 'stuur']);
for (const line of ['als snelheid > 120  # te snel', '  melding alarm "Nu {toerental} \\"hoog\\""', 'stuur bericht 0x123 [1, 2]', '  wacht 2s', '"open', '€ é']) {
  assert.equal(highlight(line, words).map((p) => p[1]).join(''), line, line);
}
assert.deepEqual(highlight('als x > 5s # als', words).filter((p) => p[0]), [['kw', 'als'], ['num', '5s'], ['com', '# als']]);
assert.deepEqual(highlight('melding "als # 1"', words).filter((p) => p[0]), [['kw', 'melding'], ['str', '"als # 1"']]);

assert.deepEqual(parseLines('7, 3 3; x 0'), [3, 7]);
assert.deepEqual(toggleLine([3], 2), [2, 3]);
assert.deepEqual(toggleLine([2, 3], 3), [2]);

const text = reportText({ script: 'S', test: 'T', passed: false, problems: ['geen waarde'], results: [{ ok: false, what: 'toeren', after_s: 2, within_s: 2, line: 3 }] },
  { pass: 'GOED', fail: 'FOUT', passed: 'Geslaagd', failed: 'Niet geslaagd', line: 'regel', note: 'Opmerking' }, 'nu');
assert.equal(text, 'S - T\nnu\nNiet geslaagd\n\nFOUT\ttoeren\t2 s / 2 s\tregel 3\nOpmerking: geen waarde\n');
console.log('units_scripts ok');
