// The browser side of a third language: found through the server, falls back per text, its own plural and number rules. argv: folder "i18n"
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const root = new URL(`file://${process.argv[2]}/`);
const mem = new Map([['autocan.lang', 'pl']]);
globalThis.localStorage = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v), removeItem: (k) => mem.delete(k) };
const J = '../../autocan/web/js/';
const I = await import(new URL(`${J}i18n.js`, import.meta.url));
const D = await import(new URL(`${J}i18n-data.js`, import.meta.url));
const S = await import(new URL(`${J}i18n-server.js`, import.meta.url));
const LIST = { languages: [{ code: 'nl' }, { code: 'en' }, { code: 'pl', name: 'Polski', locale: 'pl-PL', machine: true, coverage: 0 }, { code: '../x', name: 'bad' }] };
const fetchFn = async (u) => ({ json: async () => (u.startsWith('/api/') ? LIST : JSON.parse(readFileSync(fileURLToPath(u), 'utf8'))) });
const base = new URL('en/', root).href;
const out = {};
const snap = () => ({ lang: I.getLang(), own: I.t('Noodstop'), english: I.t('Foutcodes'), dutch: I.t('Staat nergens'), plural: [1, 2, 5, 22].map((n) => I.tn('{n} proef', '{n} proeven', n)),
  english_plural: I.tn('{n} bestand', '{n} bestanden', 1), sep: D.decSep(), tag: D.localeTag(),
  data: S.trData({ title_nl: 'Noodstop', title_en: 'Hand made', text_nl: 'Welkom terug Jan', a_nl: 'Iets', a_en: 'Something' }) });
await I.initI18n({ fetchFn, base }); out.pl = snap();
await I.setLang('en', { fetchFn, base }); out.en = snap();
await I.setLang('nl', { fetchFn, base }); out.nl = snap();
out.list = [I.LANGS, I.LANG_LABEL, I.langInfo('pl')];
const rules = {};
for (const l of ['fr', 'pt', 'pl', 'cs', 'sk', 'ru', 'uk', 'ro', 'tr', 'ja', 'de', 'it', 'es']) { const r = new Intl.PluralRules(l); rules[l] = Array.from({ length: 200 }, (_, n) => r.select(n)); }
out.rules = rules;
console.log(JSON.stringify(out));
