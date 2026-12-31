// The real CAN screen (Preact, api.js) against a running AutoCAN with the simulator, in node with a tiny page (mini_dom.mjs).
// usage: node can_screen.mjs <base url> <ui token>; prints one JSON object {steps: [[name, ok, detail]]}.
import { document, makeRoot } from './mini_dom.mjs';
const [, , base, token] = process.argv;
const store = new Map();
document.querySelector = () => ({ content: token });
Object.assign(globalThis, { document, location: { search: '', hash: '#discover?tab=monitor', protocol: 'http:', host: new URL(base).host }, requestAnimationFrame: (f) => setTimeout(f, 0), cancelAnimationFrame: clearTimeout,
  localStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) },
  devicePixelRatio: 1, dispatchEvent() {}, addEventListener() {}, removeEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }) });
globalThis.window = globalThis;
const errors = [];
console.error = (...a) => errors.push(a.map(String).join(' ').slice(0, 300));
const realFetch = globalThis.fetch;
globalThis.fetch = (p, o = {}) => realFetch(base + p, { ...o, headers: { ...o.headers, Origin: base } });
const WEB = new URL('../../autocan/web/js/', import.meta.url);
const { html, render } = await import(new URL('lib.js', WEB));
const api = await import(new URL('api.js', WEB));
const { MonitorScreen } = await import(new URL('screens/monitor.js', WEB));

const root = makeRoot();
const wait = (ms) => new Promise((r) => { setTimeout(r, ms); });
const steps = [];
const crash = (e) => { console.log(JSON.stringify({ steps: [...steps, ['crash', false, String(e && e.stack).slice(0, 1200)]], errors })); process.exit(0); };
process.on('uncaughtException', crash);
process.on('unhandledRejection', crash);
const until = async (fn, ms = 6000) => { const end = Date.now() + ms; for (;;) { let v; try { v = fn(); } catch { v = null; } if (v) return v; if (Date.now() > end) return null; await wait(30); } };
const ok = async (name, fn, ms) => { const v = await until(fn, ms); steps.push([name, !!v, v ? '' : root.text.slice(0, 1500)]); return v; };
const btn = (label, from = root) => from.all((n) => n.localName === 'button' && !n.disabled && (n.text.trim() === label || n.attrs['aria-label'] === label))[0];
const field = (label) => { const l = root.all((n) => n.localName === 'label' && n.text.startsWith(label))[0]; return l && l.all((n) => ['input', 'select'].includes(n.localName))[0]; };
const byLabel = (label) => root.all((n) => n.attrs['aria-label'] === label && ['input', 'select'].includes(n.localName))[0];
const type = (el, v) => { el.value = v; el.fire('input'); el.fire('change'); };
const id = (x) => root.all((n) => n.id === x || n.attrs.id === x)[0];
const rowsNow = () => root.all((n) => n.class === 'can-row');

await api.refreshState();
let feed = true;
(async () => { while (feed) { const r = await api.get('/api/monitor/table'); api.mergeRows(r.rows); api.monitorStats.t = Date.now() / 1000; api.monitorTick.set((n) => n + 1); await wait(150); } })();
const states = (async () => { while (feed) { await api.refreshState(); await wait(400); } })();
render(html`<${MonitorScreen} />`, root);

// table
await ok('rows', () => rowsNow().length > 20);
await ok('load', () => /OBD 3\/11\s*\d+ %/.test(id('can-load').text));
const mirror = await ok('mirror row', () => rowsNow().find((n) => n.text.includes('3C0')));
mirror.fire('click');
await ok('interval', () => /gemiddeld/.test(id('can-interval').text));
btn('Toon alleen dit ID').fire('click');
await ok('only this', () => rowsNow().length === 1 && byLabel('ID-filter').value === '3C0');
btn('Bewaar filter').fire('click');
type(await until(() => byLabel('Naam van het filter')), 'Spiegel');
await wait(50);
root.all((n) => n.localName === 'form')[0].fire('submit');
await ok('saved filter', () => byLabel('Bewaard filter').all((n) => n.text === 'Spiegel').length === 1);
btn('Toon alles').fire('click');
await ok('all again', () => rowsNow().length > 20);
btn('Negeer wat nu beweegt').fire('click');
await ok('listening', () => /Even luisteren/.test(root.text));
await ok('notch', () => /bits tellen niet meer mee/.test(root.text), 8000);
btn('Maak ongedaan').fire('click');
await ok('notch undone', () => !/niet meer mee/.test(root.text));

// stream
btn('Stroom').fire('click');
await ok('stream', () => root.all((n) => 'data-n' in n.attrs).length > 50);
type(byLabel('ID-filter'), '3C0');
await ok('stream filter', () => { const l = root.all((n) => 'data-n' in n.attrs); return l.length > 5 && l.every((n) => n.text.includes('3C0')); });
btn('Bevries').fire('click');
await ok('frozen', () => btn('Weer live'));
await wait(300);
const lines = root.all((n) => 'data-n' in n.attrs);
lines[1].fire('click'); await wait(60); lines[4].fire('click');
(await ok('selection', () => btn('Bewaar selectie als opname'))).fire('click');
await ok('saved piece', () => api.toasts.get().some((x) => /4 berichten bewaard als rit-/.test(x.msg)));
btn('Weer live').fire('click');

// other tabs of other builders and DBC
btn('DBC').fire('click');
await ok('dbc', () => /Geladen/.test(root.text) && /Zelf een DBC maken/.test(root.text));
btn('Gesprekken').fire('click');
await wait(300);

// send list
btn('Zenden').fire('click');
(await ok('send tab', () => btn('Bericht toevoegen'))).fire('click');
await ok('editor', () => field('ID (hex)'));
type(field('Bus'), '1'); type(field('ID (hex)'), '3C0'); await wait(30); type(field('Data (hex)'), '05 00 00 00');
await ok('preview', () => /Dit wordt verstuurd:3C0\s+05 00 00 00/.test(root.text));
btn('Teller toevoegen').fire('click');
await ok('preview counts', () => /De eerste drie berichten/.test(root.text));
type(field('Wanneer'), 'count'); await wait(50);
type(field('Aantal keer'), '3'); type(field('Tijd ertussen (ms)'), '20');
await wait(50);
btn('Start').fire('click');
await ok('sent', () => /Klaar · 3 verstuurd/.test(root.text));
btn('Kies uit DBC').fire('click');
type(await until(() => byLabel('Zoek op naam, ID of signaal')), 'mirror_switch');
(await ok('dbc hit', () => root.all((n) => n.localName === 'button' && n.text.includes('MIRROR_SWITCH_SIM'))[0])).fire('click');
const sig = await ok('signals', () => field('SW_SELECT'));
type(sig, '1');
await ok('encoded', () => /3C0\s+01 00 00 00/.test(root.text));
btn('Bewaar lijst').fire('click');
type(await until(() => byLabel('Naam van de lijst')), 'Proef'); await wait(50);
root.all((n) => n.localName === 'form')[0].fire('submit');
await ok('list saved', () => byLabel('Bewaarde lijst') && byLabel('Bewaarde lijst').all((n) => n.text === 'Proef').length === 1);

// play the piece that was saved, then narrow down
btn('Opname').fire('click');
const pick = await until(() => { const f = field('Opname'); return f && f.all((n) => n.localName === 'option').length > 1 ? f : null; });
type(pick, pick.all((n) => n.localName === 'option')[1].value); await wait(50);
btn('Kijk na').fire('click');
await ok('dry run', () => /Worden verstuurd4/.test(root.text));
btn('Speel af').fire('click');
await ok('played', () => /4 \/ 4/.test(id('can-play').text));
await wait(500);
btn('Zoek welk bericht het doet').fire('click');
for (const [i, a] of ['Ja', 'Nee', 'Ja'].entries()) { (await ok(`question ${i + 1}`, () => (id('can-bisect') && /Gebeurde het/.test(id('can-bisect').text) ? btn(a, id('can-bisect')) : null))).fire('click'); await wait(700); }
await ok('found', () => /Gevonden: dit bericht doet het/.test(root.text));

// random messages
btn('Willekeurig').fire('click');
type(await until(() => field('Aantal')), '20'); type(field('Berichten per seconde'), '100'); await wait(50);
btn('Start', id('can-fuzz')).fire('click');
await ok('fuzz', () => /20 \/ 20/.test(id('can-fuzz').text) && root.all((n) => n.attrs['aria-label'] === 'Verstuurde berichten')[0].childNodes.length === 20);

// door
btn('Tabel').fire('click');
(await until(() => btn('Andere programma’s laten meekijken'))).fire('click');
await ok('door', () => /127\.0\.0\.1 en poort 2323/.test(id('can-door').text));
feed = false;
await states;
render(null, root);
console.log(JSON.stringify({ steps, errors }));
process.exit(0);
