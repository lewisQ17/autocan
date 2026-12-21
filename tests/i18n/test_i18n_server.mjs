// Unit test of autocan/web/js/i18n-server.js: server texts in English, codes that drive logic untouched. usage: node tests/i18n/test_i18n_server.mjs
import assert from 'node:assert/strict';
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
const { addCatalog, resetCatalog, setLang } = await import('../../autocan/web/js/i18n.js');
const { trText, trData } = await import('../../autocan/web/js/i18n-server.js');
const none = async () => ({ json: async () => ({ areas: [] }) });
let bad = 0;
const test = async (name, fn) => { try { await fn(); console.log('PASS', name); } catch (e) { bad++; console.log('FAIL', name, '-', e.message); } };
const CAT = { klaar: 'ready', 'De auto rijdt.': 'The car is driving.', 'Zet het contact aan.': 'Switch the ignition on.', '{n} modules gevonden in {naam}': '{n} modules found in {naam}', Motor: 'Engine' };

await test('Dutch: nothing changes', () => { const d = { text_nl: 'De auto rijdt.' }; assert.deepEqual(trData(d), { text_nl: 'De auto rijdt.' }); });
await setLang('en', { save: false, fetchFn: none, base: 'x/' });
resetCatalog(); addCatalog(CAT);
await test('whole text, sentences and placeholders', () => {
  assert.equal(trText('De auto rijdt. Zet het contact aan.'), 'The car is driving. Switch the ignition on.');
  assert.equal(trText('10 modules gevonden in Motor'), '10 modules found in Engine');
  assert.equal(trText('Onbekende tekst.'), 'Onbekende tekst.');
});
await test('codes stay codes', () => {
  const d = trData({ state: 'klaar', status: 'klaar', kind: 'klaar', id: 'klaar', key: 'klaar', category: 'klaar', severity: 'klaar', label: 'klaar', items: [{ state: 'klaar', name: 'Motor' }] });
  for (const k of ['state', 'status', 'kind', 'id', 'key', 'category', 'severity']) assert.equal(d[k], 'klaar', k);
  assert.equal(d.label, 'ready'); assert.equal(d.items[0].state, 'klaar'); assert.equal(d.items[0].name, 'Engine');
});
await test('a hand-made English sibling wins', () => assert.equal(trData({ title_nl: 'Motor', title_en: 'Power unit' }).title_nl, 'Power unit'));
process.exit(bad ? 1 : 0);
