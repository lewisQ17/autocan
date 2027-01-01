// The Giulia parts of the Modules screen and of a car card against a running AutoCAN with the simulator, in node with a tiny page.
// usage: node screens.mjs <base url> <ui token>; prints one JSON object {steps: [[name, ok, detail]], errors}.
import { document, makeRoot } from '../v8_can/mini_dom.mjs';
const [, , base, token] = process.argv;
const store = new Map();
document.querySelector = () => ({ content: token });
Object.assign(globalThis, { document, location: { search: '', hash: '#ecus', protocol: 'http:', host: new URL(base).host }, requestAnimationFrame: (f) => setTimeout(f, 0), cancelAnimationFrame: clearTimeout,
  localStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) },
  devicePixelRatio: 1, dispatchEvent() {}, addEventListener() {}, removeEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }) });
globalThis.window = globalThis;
const errors = []; const steps = [];
console.error = (...a) => errors.push(a.map(String).join(' ').slice(0, 300));
const realFetch = globalThis.fetch;
globalThis.fetch = (p, o = {}) => realFetch(base + p, { ...o, headers: { ...o.headers, Origin: base } });
const crash = (e) => { console.log(JSON.stringify({ steps: [...steps, ['crash', false, String(e && e.stack).slice(0, 1200)]], errors })); process.exit(0); };
process.on('uncaughtException', crash); process.on('unhandledRejection', crash);
const WEB = new URL('../../autocan/web/js/', import.meta.url);
const { html, render } = await import(new URL('lib.js', WEB));
const api = await import(new URL('api.js', WEB));
const { EcuScreen } = await import(new URL('screens/ecus.js', WEB));
const { visitRows } = await import(new URL('screens/v9/giulia.js', WEB));
const { ModelFacts } = await import(new URL('screens/v9/modelfacts.js', WEB));
const wait = (ms) => new Promise((r) => { setTimeout(r, ms); });
const until = async (fn, ms = 6000) => { const end = Date.now() + ms; for (;;) { let v; try { v = fn(); } catch { v = null; } if (v) return v; if (Date.now() > end) return null; await wait(30); } };

// short rows of a round, also when the adapter could not listen or nothing was found
const empty = { block: { found: false, copies: [] }, bus: null, codes: {}, values: { asked: 0, answered: 0 }, battery_v: null };
const say = Object.fromEntries(visitRows(empty, null));
steps.push(['empty round', say.Meeluisteren === 'Dat kan deze adapter niet' && say.Instellingen === 'Niet gevonden' && say.Foutcodes === 'Geen' && !('Accu' in say), JSON.stringify(say)]);
const behind = Object.fromEntries(visitRows({ ...empty, bus: { filtered: true, ids: [], seconds: 60, checksum: null, vin_same: null } }, null));
steps.push(['gateway', /poort/.test(behind.Meeluisteren), JSON.stringify(behind)]);

const root = makeRoot();
const ok = async (name, fn, ms, r = root) => { const v = await until(fn, ms); steps.push([name, !!v, v ? '' : r.text.slice(0, 1500)]); return v; };
const btn = (label, r = root) => r.all((n) => n.localName === 'button' && !n.disabled && n.text.trim() === label)[0];
await api.refreshState();
api.vehicle.set(await api.get('/api/vehicle'));
render(html`<${EcuScreen} />`, root);
await ok('card', () => /Leer je Giulia kennen/.test(root.text));
await ok('no cable advice', () => !/bypass/i.test(root.text));
const start = await ok('start button', () => btn('Begin de ronde'));
start.fire('click');
let feed = true;
(async () => { while (feed) { for (const j of Object.values(api.jobs.get())) { if (j.state === 'running') { const n = await api.get(`/api/jobs/${j.id}`); api.jobs.set((x) => ({ ...x, [n.id]: n })); } } await wait(200); } })();
await ok('report', () => /van de \d+ gevraagde waarden antwoordden/.test(root.text) && /Klopt dit met je dashboard/.test(root.text), 60000);
await ok('settings block', () => /bytes, in Bodycomputer/.test(root.text));
btn('Klopt').fire('click');
await ok('answer kept', () => root.all((n) => n.localName === 'button' && n.text.trim() === 'Klopt' && n.attrs['aria-pressed'] === 'true').length === 1);
feed = false;

console.log(JSON.stringify({ steps, errors }));
process.exit(0);
