// node tests/v9_knowledge/render.mjs : the screens of this area show what they should, without a browser.
import assert from 'node:assert/strict';
import { register } from 'node:module';

register(new URL('./stubs.mjs', import.meta.url).href);
globalThis.states = [];
globalThis.window = { location: { hash: '#dtc' } };
const load = (f) => import(new URL(`../../autocan/web/js/screens/v9/${f}`, import.meta.url).href);
function text(n) {                                                // every text in the tree, with labels for who cannot see
  if (n == null || typeof n === 'boolean') return '';
  if (Array.isArray(n)) return n.map(text).join(' ');
  if (typeof n !== 'object') return String(n);
  if (typeof n.type === 'function') return text(n.type(n.props));
  return [n.props['aria-label'], text(n.props.children)].filter(Boolean).join(' ');
}
const show = (C, props, states = []) => { globalThis.states = states; return text(C(props)); };

const help = await load('knowledge_help.js');
const wires = show(help.WiringHelp, {});
for (const x of ['Pin 16: Plus van de accu, altijd aan', 'Pin 6: CAN hoog', 'Pin 7: K-lijn', '60 ohm', 'pin 6 en pin 14']) assert.ok(wires.includes(x), x);
assert.equal((wires.match(/Pin \d+:/g) || []).length, 16);
assert.ok(show(help.WiringHelp, {}, [16, 'truck']).includes('J1939'));
assert.ok(show(help.WiringHelp, {}, [16, 'draad']).includes('4,8 tot 5,2 volt'));
const job = { make: 'Fiat', models: ['500'], years: [2015, 2024], title_nl: 'Banden opslaan', steps_nl: ['Druk op MENU'], sources: [{ name: 'Handleiding', url: 'https://x' }] };
const jobs = show(help.Procedures, {}, [{ items: [job, { ...job, make: 'Opel', title_nl: 'Olie' }] }, 'Fiat']);
assert.ok(jobs.includes('Banden opslaan') && jobs.includes('Handleiding') && !jobs.includes('Olie'));
const sys = { id: 'camera', title_nl: 'Camera', when_nl: ['Ruit vervangen'], static_nl: 'Bord', dynamic_nl: 'Rit', codes: ['U0235'], tasks: [{ id: 'a', group: 'before', text_nl: 'Banden juist' }, { id: 'b', group: 'after', text_nl: 'Geen code' }] };
const cal = show(help.CalibrationList, {}, [{ systems: [sys], done: [], intro_nl: 'Dat kan AutoCAN niet.', source_nl: 'x' }, 'camera']);
for (const x of ['Ruit vervangen', 'Banden juist', 'Geen code', 'U0235', 'Dat kan AutoCAN niet.']) assert.ok(cal.includes(x), x);

const car = await load('knowledge_car.js');
const hit = { total: 1, errors: ['NHTSA'], items: [{ source: 'rdw', id: 'NL1', date: '2020-01-15', text: 'Airbag', lang: 'nl', risk: '', url: 'https://x' }] };
const rec = show(car.RecallLookup, { make: 'Opel', model: 'Astra', year: 2014 }, [{ make: 'Opel', model: 'Astra', year: 2014 }, hit, null]);
for (const x of ['chassisnummer en nummerplaat worden nooit verstuurd', 'alleen de dealer', 'Airbag', 'Niet bereikbaar: NHTSA']) assert.ok(rec.includes(x), x);
const d = { car: { make: 'Opel' }, fields: [{ id: 'oil', label_nl: 'Motorolie', example: '' }], notes: { oil: '0W-20' }, do: [], issues: [{ id: 'b', title_nl: 'Piept', what_nl: 'Bij regen', check_nl: '', sources: [], typed: true }],
  specs: [{ id: 'a', label_nl: 'Banden', value_nl: '16 duim', sources: [{ name: 'mijn boekje', url: '' }], typed: true }], intervals: [{ title_nl: 'Olie', km: 30000, months: 12, sources: [], engine_nl: '1.4' }] };
const book = show(car.CarBook, { car: { id: 'x' } }, [d]);
for (const x of ['Neem over', 'om de 30000 km', '0W-20', 'Terugroepacties opzoeken', '16 duim', 'mijn boekje', 'Piept', 'Iets toevoegen dat je weet', 'Deel wat jij toevoegde']) assert.ok(book.includes(x), x);

const flow = await load('knowledge_flow.js');
const v = { run: 'r', flow: { title_nl: 'De motor mist' }, kind: 'ask', text_nl: 'Knippert het lampje?', options: [{ id: 'yes', text_nl: 'Ja' }], trail: [{ text_nl: 'Spanning', answer_nl: 'Gemeten', values: [{ label_nl: 'Accu', text: '12,4 V' }] }] };
assert.match(show(flow.FlowRunner, { id: 'misfire' }, [v, null]), /Accu.*12,4 V.*Knippert het lampje\?.*Ja.*Vorige stap/s);
const end = show(flow.FlowRunner, { id: 'misfire' }, [{ ...v, kind: 'end', end: 'waarschijnlijk', next_nl: ['Vervang de bobine.'], links: [] }, null]);
assert.ok(end.includes('Waarschijnlijke oorzaak') && end.includes('Vervang de bobine.'));
const forCode = show(flow.FlowForCode, { code: 'P0301' }, [{ items: [{ id: 'misfire', title_nl: 'De motor mist', intro_nl: 'x', for_codes: ['P0301'] }], notice: [{ label_nl: 'Trillen' }, { label_nl: 'Trillen' }] }]);
assert.ok(forCode.match(/Trillen/g).length === 1 && forCode.includes('Begin: De motor mist'));

const keur = await load('knowledge_keuring.js');
const live = { open: 1, items: [{ name_nl: 'Katalysator', done: false, possible_now: true, how_nl: 'Rij rustig', conditions: [{ text_nl: 'motor warm', ok: true }] }] };
const mon = show(keur.MonitorHelp, { connected: true }, [true, live, null, [{ name_nl: 'EGR', done: 1, possible: 9 }]]);
for (const x of ['Nog 1 test niet klaar', 'Kan nu lopen', 'Rij rustig', 'motor warm', 'EGR']) assert.ok(mon.includes(x), x);
console.log('kennis render ok');
