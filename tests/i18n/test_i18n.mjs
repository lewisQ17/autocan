// Unit test of autocan/web/js/i18n.js (t, tn, fallback, language switch, catalog loading). usage: node tests/i18n/test_i18n.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const web = join(here, '..', '..', 'autocan', 'web');
globalThis.localStorage = (() => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) }; })();
const i18n = await import('../../autocan/web/js/i18n.js');
const { t, tn, setLang, getLang, addCatalog, resetCatalog, loadCatalogs, detectLang, subscribe } = i18n;
const T = [];
const test = async (name, fn) => { try { await fn(); console.log('PASS', name); } catch (e) { console.log('FAIL', name, '-', e.message); T.push(name); } };

// fetch stand-in that serves the real files from disk
const diskFetch = async (url) => {
  const p = url.startsWith('file:') ? fileURLToPath(url) : url;
  return { json: async () => JSON.parse(readFileSync(p, 'utf8')) };
};
const base = new URL('file://' + join(web, 'i18n', 'en') + '/').href;

await test('Dutch default: text returned, placeholders filled', () => {
  assert.equal(getLang(), 'nl');
  assert.equal(t('Nieuw rapport'), 'Nieuw rapport');
  assert.equal(t('Hallo {naam}, {n} keer', { naam: 'Jan', n: 3 }), 'Hallo Jan, 3 keer');
  assert.equal(t('Blijft {onbekend}', { x: 1 }), 'Blijft {onbekend}');
});
await test('English: catalog entry + placeholders', async () => {
  resetCatalog(); addCatalog({ 'Hallo {naam}': 'Hello {naam}' });
  await setLang('en', { save: false, fetchFn: diskFetch, base });
  assert.equal(getLang(), 'en');
  assert.equal(t('Hallo {naam}', { naam: 'Jan' }), 'Hello Jan');
});
await test('English: missing entry falls back to Dutch (with placeholders)', () => {
  assert.equal(t('Niet vertaald {x}', { x: 2 }), 'Niet vertaald 2');
});
await test('tn: Dutch and English plural', async () => {
  assert.equal(tn('{n} proefstuk', '{n} proefstukken', 1), '1 proefstuk');
  assert.equal(tn('{n} proefstuk', '{n} proefstukken', 3), '3 proefstukken');   // no entry yet -> Dutch even in English
  addCatalog({ '{n} proefstuk': ['{n} test piece', '{n} test pieces'] });
  assert.equal(tn('{n} proefstuk', '{n} proefstukken', 1), '1 test piece');
  assert.equal(tn('{n} proefstuk', '{n} proefstukken', 0), '0 test pieces');
  await setLang('nl', { save: false });
  assert.equal(tn('{n} proefstuk', '{n} proefstukken', 2), '2 proefstukken');
});
await test('setLang saves the choice, notifies listeners, detectLang reads it', async () => {
  let got = null; const off = subscribe((l) => { got = l; });
  await setLang('en', { fetchFn: diskFetch, base });
  assert.equal(got, 'en'); assert.equal(localStorage.getItem('autocan.lang'), 'en'); assert.equal(detectLang(), 'en');
  await setLang('nl'); assert.equal(got, 'nl'); assert.equal(detectLang(), 'nl'); off();
});
await test('detectLang: browser language when nothing saved', () => {
  localStorage.removeItem('autocan.lang');
  Object.defineProperty(globalThis, 'navigator', { value: { language: 'en-GB' }, configurable: true });
  assert.equal(detectLang(), 'en');
  Object.defineProperty(globalThis, 'navigator', { value: { language: 'fr-BE' }, configurable: true });
  assert.equal(detectLang(), 'nl');
});
await test('loadCatalogs reads index.json + glossary + areas from the real files', async () => {
  resetCatalog();
  assert.equal(await loadCatalogs({ fetchFn: diskFetch, base }), true);
  await setLang('en', { save: false, fetchFn: diskFetch, base });
  assert.equal(t('Nieuw rapport'), 'New report');
  assert.equal(t('Noodstop'), 'Emergency stop');
  assert.equal(t('Thema: {naam}', { naam: 'Dark' }), 'Theme: Dark');
  await setLang('nl', { save: false });
});
await test('broken catalog source leaves Dutch', async () => {
  resetCatalog();
  const ok = await loadCatalogs({ fetchFn: async () => { throw new Error('offline'); }, base });
  assert.equal(ok, false); assert.equal(t('Noodstop'), 'Noodstop');
});
process.exit(T.length ? 1 : 0);
