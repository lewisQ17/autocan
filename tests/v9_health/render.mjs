// node tests/v9_health/render.mjs : the health cards show what was measured, and only what applies to the car; the text size works.
import assert from 'node:assert/strict';
import { register } from 'node:module';

register(new URL('./stubs.mjs', import.meta.url).href);
globalThis.states = [];
globalThis.document = { documentElement: { dataset: {} } };
const load = (f) => import(new URL(`../../autocan/web/js/screens/v9/${f}`, import.meta.url).href);
function text(n) {
  if (n == null || typeof n === 'boolean') return '';
  if (Array.isArray(n)) return n.map(text).join(' ');
  if (typeof n !== 'object') return String(n);
  if (typeof n.type === 'function') return text(n.type(n.props));
  return [n.props['aria-label'], text(n.props.children)].filter(Boolean).join(' ');
}
const show = (C, props, states = []) => { globalThis.states = states; return text(C(props)); };
const h = await load('health.js');

const cells = Object.fromEntries(Array.from({ length: 96 }, (_, i) => [String(i + 1), i === 36 ? 3.7 : 3.8]));
const rest = { cells, block: false, soh: 71, soc: 60, volt: 365, amp: 1, sure: false };
const none = { verdict: 'onbekend', parts: [], missing: [], history: [] };
const view = { fuel: 'ev', gas: false, applies: { ev: true, dpf: false, cyl: false }, crank: { last: null, history: [] }, cyl: { ...none, last: null, idle: null, weak: null }, dpf: { ...none, last: null, seen: { km: 0, burns: [] } },
  ev: { verdict: 'slecht', parts: [{ id: 'rest', verdict: 'slecht', text: 'Nummer 37 blijft achter.' }], missing: ['Nog geen meting onder belasting.'], rest, load: null, history: [{ t: 1, phase: 'rest', soh: 71, spread: 0.1, simulated: true }] } };
const ev = show(h.HealthCards, {}, [view]);
for (const x of ['Aandrijfaccu', 'Slecht', 'Nummer 37 blijft achter.', 'Nog nodig voor een beter oordeel', 'Laagste: nummer 37, -100 mV', 'Spanning (V)', '100 mV', 'niet bevestigd', 'simulator', 'Meet onder belasting']) assert.ok(ev.includes(x), x);
assert.ok(!ev.includes('Cilinders') && !ev.includes('Roetfilter'));                     // an electric car has neither
assert.equal(show(h.HealthCards, {}, [null]), '');

const crank = { verdict: 'slecht', why: null, text: 'Cilinder 2 haalt 54 % van de sterkste.', missing: [], know: 'Vergelijkt onderling.', rpm: 240, cycles: 9, rate: 500, count: 3, kind: 'stroom', t: 1,
  cylinders: [{ slot: 2, cylinder: 1, percent: 100 }, { slot: 1, cylinder: 2, percent: 54 }, { slot: 3, cylinder: 3, percent: 99 }], trace: { step: 0.01, values: [0, 1, 0, 2, 0, 2, 0, 1], tops: [[0.01, 1], [0.03, 2], [0.05, 3]] } };
const petrol = { ...view, fuel: 'petrol', gas: true, applies: { ev: false, dpf: false, cyl: true }, crank: { last: crank, history: [{ t: 1, kind: 'stroom', low: 54, verdict: 'slecht' }] },
  cyl: { ...none, verdict: 'let op', weak: '2', parts: [{ id: 'm', verdict: 'let op', text: 'Cilinder 2.' }], idle: null, history: [{ t: 1, misfires: { 1: 0, 2: 184 } }],
    last: { misfires: { 1: { avg: 0, now: 0 }, 2: { avg: 184, now: 3 } }, lists: [{ kind: 'correction', name: 'fuel balance correction', unit: '', values: { 1: 0.01, 2: 0.09, 3: 0 } }] } } };
const cyl = show(h.HealthCards, {}, [petrol]);
for (const x of ['Cilinders', 'Gemiste verbrandingen', '184', 'Bijsturing per cilinder', 'Compressie vergelijken', '54 %', 'Vergelijkt onderling.', 'stroomtang']) assert.ok(cyl.includes(x), x);
assert.ok(!cyl.includes('Aandrijfaccu'));

const diesel = { ...view, fuel: 'diesel', applies: { ev: false, dpf: true, cyl: false }, dpf: { ...none, verdict: 'let op', can_watch: true, watching: false, last: { values: {} }, seen: { km: 200, burns: [{ t: 5, done: false }] }, history: [{ t: 5, soot: 98, percent: true, since: 140 }] } };
const dpf = show(h.HealthCards, {}, [diesel]);
for (const x of ['Roetfilter en AdBlue', 'Kijk mee tijdens het rijden', 'onderbroken', '98 %', '140 km', 'Het start geen schoonmaakbeurt']) assert.ok(dpf.includes(x), x);

const size = await load('health-text.js');
assert.equal(size.applyTextSize(), '100');
assert.equal(size.applyTextSize('130'), '130');
assert.equal(document.documentElement.dataset.text, '130');
assert.equal(size.applyTextSize('huge'), '100');                                        // an unknown value is the ordinary size
assert.ok(!('text' in document.documentElement.dataset));
assert.ok(show(size.TextSizeField, {}).includes('Grootst'));
console.log('gezondheid schermen ok');
