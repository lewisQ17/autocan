// Unit checks of autocan/web/js/zones.js in node (the data layer of the car picture): zoneOfCode / zoneOfModule, the zone list, linksFor
// against nav.js, buildZoneStates and liveFrom. usage: node zones_unit.mjs   exit 0 = all pass
import { pathToFileURL } from 'url';
import { existsSync } from 'fs';
import { resolve, dirname } from 'path';
import { fileURLToPath } from 'url';

// zones.js pulls in the stores, which read a preference from localStorage (guarded): give node a quiet one.
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
const here = dirname(fileURLToPath(import.meta.url));
const js = resolve(here, '../../autocan/web/js');
const z = await import(pathToFileURL(resolve(js, 'zones.js')).href);
const nav = await import(pathToFileURL(resolve(js, 'nav.js')).href);

let failed = 0, passed = 0;
const ok = (name, cond, extra = '') => { if (cond) passed++; else { failed++; console.log(`FAIL ${name}${extra ? ' - ' + extra : ''}`); } };
const eq = (name, got, want) => ok(name, JSON.stringify(got) === JSON.stringify(want), `got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`);

// ---- the contract list of zone ids (docs of the car picture), in this order
const CONTRACT = ['motor', 'versnellingsbak', 'uitlaat', 'brandstof', 'accu', 'wielen', 'remmen', 'stuur', 'verlichting', 'spiegels', 'deuren',
  'interieur', 'klimaat', 'rijhulp', 'airbags', 'netwerk', 'obd'];
eq('ZONES ids are the contract ids in order', z.ZONES.map((x) => x.id), CONTRACT);
ok('ZONES ids are unique', new Set(z.ZONES.map((x) => x.id)).size === z.ZONES.length);
for (const zone of z.ZONES) {
  ok(`${zone.id}: name and explain are Dutch text`, typeof zone.name === 'string' && zone.name.length > 1 && typeof zone.explain === 'string' && zone.explain.length > 30);
  ok(`${zone.id}: safety is a boolean and the word lists are arrays`, typeof zone.safety === 'boolean' && [zone.fnWords, zone.scriptWords, zone.valueWords].every((a) => Array.isArray(a) && a.every((w) => typeof w === 'string' && w.trim())));
  ok(`${zone.id}: no emoji and no 'simulator' in the texts`, !/\p{Extended_Pictographic}|simulat|\bsim\b/iu.test(`${zone.name} ${zone.explain}`));
}
// carviz.js (the drawing) exports the same list when it exists
const carviz = resolve(js, 'carviz.js');
if (existsSync(carviz)) {
  try { const c = await import(pathToFileURL(carviz).href); if (c.ZONE_IDS) eq('carviz ZONE_IDS equals the zone list', c.ZONE_IDS, CONTRACT); }
  catch (e) { console.log(`note: carviz.js not importable in node (${e.message}); skipped`); }
}
// view-only zones (docs/V3.md: brakes, steering, engine, gearbox, airbags, driver assist)
const SAFETY = ['motor', 'versnellingsbak', 'remmen', 'stuur', 'rijhulp', 'airbags'];
for (const id of SAFETY) ok(`${id} is a view-only zone`, z.isSafetyZone(id));

// ---- zoneOfCode: codes (P/C/B/U) and module hints
const CODES = [
  // P0: standard powertrain (SAE J2012)
  ['P0010', null, 'motor'], ['P0087', null, 'brandstof'], ['P0101', null, 'motor'], ['P0113', null, 'motor'], ['P0128', null, 'motor'],
  ['P0130', null, 'uitlaat'], ['P0171', null, 'motor'], ['P0190', null, 'brandstof'], ['P0195', null, 'motor'], ['P0230', null, 'brandstof'],
  ['P0300', null, 'motor'], ['P0301', null, 'motor'], ['P0335', null, 'motor'], ['P0400', null, 'uitlaat'], ['P0420', null, 'uitlaat'],
  ['P0442', null, 'brandstof'], ['P0455', null, 'brandstof'], ['P0463', null, 'brandstof'], ['P0480', null, 'motor'], ['P0500', null, 'motor'],
  ['P0530', null, 'klimaat'], ['P0562', null, 'accu'], ['P0563', null, 'accu'], ['P0571', null, 'remmen'], ['P0601', null, 'netwerk'],
  ['P0606', null, 'netwerk'], ['P0620', null, 'accu'], ['P0700', null, 'versnellingsbak'], ['P0731', null, 'versnellingsbak'],
  ['P0A80', null, 'motor'], ['P2002', null, 'uitlaat'], ['P2400', null, 'brandstof'], ['P2700', null, 'versnellingsbak'],
  // P1 / P3: make specific -> the reporting module, else the engine
  ['P1000', null, 'motor'], ['P1234', 'Automatische versnellingsbak (TCM)', 'versnellingsbak'], ['P1234', 'ABS / ESC', 'remmen'],
  // the code beats the module for standard codes
  ['P0420', 'ABS / ESC', 'uitlaat'], ['P0601', 'Motor (ECM)', 'netwerk'],
  // C: chassis
  ['C0035', null, 'remmen'], ['C0040', null, 'remmen'], ['C0110', null, 'remmen'], ['C0460', null, 'stuur'], ['C0499', null, 'stuur'],
  ['C0710', null, 'stuur'], ['C0750', null, 'wielen'], ['C0775', null, 'wielen'], ['C1234', null, 'remmen'], ['C1234', 'EPS', 'stuur'],
  // B: body
  ['B0001', null, 'airbags'], ['B0099', null, 'airbags'], ['B0100', null, 'interieur'], ['B1000', null, 'interieur'],
  ['B1234', 'Carrosserie (BCM)', 'deuren'], ['B1234', 'Airbag (ORC)', 'airbags'], ['B1000', 'IPC', 'interieur'],
  // U: network, always
  ['U0001', null, 'netwerk'], ['U0100', null, 'netwerk'], ['U0101', 'Carrosserie (BCM)', 'netwerk'], ['U1000', null, 'netwerk'], ['U3000', 'ABS / ESC', 'netwerk'],
  // lower case and spaces
  ['p0420', null, 'uitlaat'], [' c0040 ', null, 'remmen'],
];
for (const [code, mod, want] of CODES) eq(`zoneOfCode(${code}, ${mod})`, z.zoneOfCode(code, mod), want);
eq('zoneOfCode: words of the description place a body code (door)', z.zoneOfCode('B1234', null, 'Driver door ajar switch'), 'deuren');
eq('zoneOfCode: words of the description place a body code (mirror)', z.zoneOfCode('B2100', null, 'Linker spiegel motor'), 'spiegels');
eq('zoneOfCode: words of the description place a body code (lamp)', z.zoneOfCode('B1500', null, 'Headlamp low beam circuit'), 'verlichting');
eq('zoneOfCode: words of the description place a body code (a/c)', z.zoneOfCode('B1600', null, 'A/C compressor request'), 'klimaat');
eq('zoneOfCode: words place a make-specific chassis code (tyre)', z.zoneOfCode('C1500', null, 'Tyre pressure sensor'), 'wielen');
eq('zoneOfCode: not a code and no module -> null', z.zoneOfCode('XYZ'), null);
eq('zoneOfCode: nothing -> null', z.zoneOfCode(null), null);
const MODULES = [
  ['ABS / ESC', 'remmen'], ['ESP', 'remmen'], ['Airbag (ORC)', 'airbags'], ['SRS', 'airbags'], ['Carrosserie (BCM)', 'deuren'], ['Body control', 'deuren'],
  ['EPS', 'stuur'], ['Stuurbekrachtiging', 'stuur'], ['Automatische versnellingsbak (TCM)', 'versnellingsbak'], ['TCU', 'versnellingsbak'],
  ['Motor (ECM)', 'motor'], ['PCM', 'motor'], ['Radar voor', 'rijhulp'], ['Front camera', 'rijhulp'], ['ADAS', 'rijhulp'], ['HVAC', 'klimaat'],
  ['Klimaat', 'klimaat'], ['Instrumentenpaneel (IPC)', 'interieur'], ['Cluster', 'interieur'], ['Security Gateway (SGW)', 'netwerk'],
];
for (const [name, want] of MODULES) { eq(`zoneOfModule(${name})`, z.zoneOfModule(name), want); eq(`zoneOfCode('', ${name})`, z.zoneOfCode('', name), want); }
eq('zoneOfModule: unknown name -> null', z.zoneOfModule('Gewoon een naam'), null);

// ---- linksFor: hrefs parse with nav.js, safety zones get no Functies, Coderen never
const ROUTES = Object.keys(nav.TABS);
for (const zone of z.ZONES) {
  const links = z.linksFor(zone.id, {});
  ok(`${zone.id}: has at least one link`, links.length > 0);
  for (const l of links) {
    const r = nav.resolveHash(l.href, { routeIds: ROUTES });
    const { id, params } = nav.parseHash(l.href);
    ok(`${zone.id}: ${l.href} opens a real route without a redirect`, !!r.route && r.canonical === null && ROUTES.includes(id), JSON.stringify(r));
    ok(`${zone.id}: ${l.href} has a valid tab`, !params.has('tab') || nav.tabMeta(id, params.get('tab')) != null);
    ok(`${zone.id}: ${l.href} never opens Coderen`, !/coderen/i.test(l.href) && !/coderen/i.test(l.label));
    ok(`${zone.id}: label is plain Dutch text`, typeof l.label === 'string' && l.label.length > 3);
    if (params.has('q')) ok(`${zone.id}: ${l.href} q is one of the zone's words`, [...zone.fnWords, ...zone.scriptWords, ...zone.valueWords].includes(params.get('q')));
  }
  const hasFn = links.some((l) => nav.parseHash(l.href).id === 'functions');
  if (zone.safety) ok(`${zone.id}: view-only zone has no Functies link`, !hasFn);
  else ok(`${zone.id}: Functies link iff the zone has function words`, hasFn === (zone.fnWords.length > 0));
  if (zone.id !== 'obd') ok(`${zone.id}: has the Foutcodes link #dtc?zone=${zone.id}`, links.some((l) => l.href === `#dtc?zone=${zone.id}`));
}
for (const id of SAFETY) ok(`${id}: no link at all to Functies or Coderen`, !z.linksFor(id, {}).some((l) => /functions|coderen/.test(l.href)));
ok('spiegels: Functies link filters on "spiegel"', z.linksFor('spiegels', {}).some((l) => l.href === '#functions?q=spiegel'));
ok('values link is left out when the zone has no values', !z.linksFor('motor', { codeCount: 0, valueCount: 0 }).some((l) => l.href.startsWith('#dash')));
ok('values link is there when the zone has values', z.linksFor('motor', { codeCount: 0, valueCount: 2 }).some((l) => l.href === '#dash?tab=waarden&q=motor'));
ok('Foutcodes label carries the count', z.linksFor('remmen', { codeCount: 3 })[0].label.includes('(3)'));
eq('unknown zone has no links', z.linksFor('bestaat-niet', {}), []);

// ---- buildZoneStates
const none = z.buildZoneStates({});
for (const id of CONTRACT) if (id !== 'obd') eq(`nothing known: ${id} is none`, none.zones[id], { state: 'none', count: 0 });
eq('nothing known: the OBD port is none', none.zones.obd.state, 'none');
ok('nothing known: no codes and no values invented', CONTRACT.every((id) => none.details[id].codes.length === 0) && CONTRACT.filter((id) => id !== 'obd').every((id) => none.details[id].values.length === 0));
ok('nothing known: every zone still has a plain note', CONTRACT.every((id) => none.details[id].notes.length > 0));
ok('safety zones say they are view-only', SAFETY.every((id) => none.details[id].notes.some((n) => /Alleen om te bekijken/.test(n))));

const conn = { state: 'connected', adapter: { name: 'Demo-adapter' } };
const dtcs = [
  { code: 'C0040', title_nl: 'Wielsensor', severity: 'ernstig', ecu: 'ABS / ESC' },
  { code: 'P0420', title_nl: 'Katalysator', severity: 'let op', ecu: 'Motor (ECM)' }, { code: 'P0420', title_nl: 'Katalysator', severity: 'let op', ecu: 'Motor (ECM)' },
  { code: 'P0128', title_nl: 'Thermostaat', severity: 'info', ecu: 'Motor (ECM)' },
  { code: 'U0101', title_nl: 'Geen communicatie met TCM', severity: 'let op', ecu: 'Carrosserie (BCM)' },
  { code: 'P0300', title_nl: 'Ontstekingsfout', severity: 'let op', ecu: 'Motor (ECM)' }, { code: 'P0300', title_nl: 'Ontstekingsfout', severity: 'ernstig', ecu: 'Motor (ECM)' },
];
const s1 = z.buildZoneStates({ dtcs, ecus: ['Motor (ECM)', 'ABS / ESC', 'Carrosserie (BCM)', 'Airbag (ORC)'], conn, mil: true, scanned: true });
eq('worst severity wins: remmen is crit', s1.zones.remmen, { state: 'crit', count: 1 });
eq('uitlaat: one code once (de-duplicated), warn', s1.zones.uitlaat, { state: 'warn', count: 1 });
eq('motor: the worst of its codes (crit), counted once each', s1.zones.motor, { state: 'crit', count: 2 });
eq('netwerk: U code makes it warn', s1.zones.netwerk, { state: 'warn', count: 1 });
eq('airbags: module found without codes is ok', s1.zones.airbags, { state: 'ok', count: 0 });
eq('wielen: not covered by anything we read stays none', s1.zones.wielen, { state: 'none', count: 0 });
eq('klimaat stays none (no HVAC module found)', s1.zones.klimaat.state, 'none');
eq('details.motor.codes is sorted worst first', s1.details.motor.codes.map((c) => c.code), ['P0300', 'P0128']);
ok('details codes carry code, text and severity', s1.details.remmen.codes[0].code === 'C0040' && s1.details.remmen.codes[0].text === 'Wielsensor' && s1.details.remmen.codes[0].severity === 'ernstig');
ok('the motorlampje shows as a note', s1.details.motor.notes.some((n) => /motorlampje/.test(n)));
eq('the OBD port is ok when connected', s1.zones.obd.state, 'ok');
ok('the adapter name is a value of the OBD port', s1.details.obd.values.some((v) => v.label === 'Adapter' && v.value === 'Demo-adapter'));
ok('Dutch counts: "1 foutcode gevonden"', s1.details.remmen.notes[0] === '1 foutcode gevonden in dit onderdeel.' && /2 foutcodes/.test(s1.details.motor.notes[0]));

const s2 = z.buildZoneStates({ dtcs: [], ecus: [], conn, scanned: true });
eq('codes read, none found: motor is ok', s2.zones.motor.state, 'ok');
eq('codes read, none found: wielen stays none', s2.zones.wielen.state, 'none');
const s3 = z.buildZoneStates({ dtcs: null, conn, scanned: true, readings: [{ zone: 'motor', label: 'Koelvloeistof', value: 90, unit: '°C', state: 'ok' }] });
eq('a fine value alone does not make a zone ok when codes are unread', s3.zones.motor.state, 'none');
const s4 = z.buildZoneStates({ dtcs: null, conn, readings: [{ zone: 'motor', label: 'Koelvloeistof', value: 121, unit: '°C', state: 'crit' }] });
eq('a critical value makes its zone crit', s4.zones.motor.state, 'crit');
const s5 = z.buildZoneStates({ dtcs: null, conn, readings: [{ zone: 'accu', label: 'Accu', value: 12.6, unit: 'V', state: 'ok', decisive: true, note: 'De spanning komt van de laatste scan.' }] });
eq('the battery value alone makes accu ok', s5.zones.accu.state, 'ok');
ok('the battery note is kept', s5.details.accu.notes.includes('De spanning komt van de laatste scan.'));
const s6 = z.buildZoneStates({ dtcs: [{ code: 'P0562', severity: 'let op' }], conn, readings: [{ zone: 'accu', label: 'Accu', value: 12.6, unit: 'V', state: 'ok', decisive: true }] });
eq('a code beats a fine battery value', s6.zones.accu.state, 'warn');
const s7 = z.buildZoneStates({ dtcs: [{ code: 'ZZZ', severity: 'let op' }], conn });
ok('a code that fits nowhere is mentioned, not lost', s7.details.obd.notes.some((n) => /ZZZ/.test(n)));
eq('connecting shows as info on the OBD port', z.buildZoneStates({ conn: { state: 'connecting' } }).zones.obd.state, 'info');
eq('not connected: OBD port is none', z.buildZoneStates({ conn: { state: 'disconnected' } }).zones.obd.state, 'none');

// ---- liveFrom: only what is really reported
const fake = (vals) => ({ read: (keys) => { for (const k of keys) if (k in vals) return vals[k]; return null; }, find: (re) => Object.keys(vals).filter((k) => re.test(k)) });
const off = z.liveFrom({ connected: false, ...fake({ speed: 50 }) });
eq('not connected: nothing is read', off, { connected: false, moving: false, speed: null, rpm: null, gear: null, doors: null, lights: null, reverse: null });
const idle = z.liveFrom({ connected: true, ...fake({}) });
eq('connected but silent: everything unknown', idle, { connected: true, moving: false, speed: null, rpm: null, gear: null, doors: null, lights: null, reverse: null });
const drive = z.liveFrom({ connected: true, ...fake({ speed: 62, rpm: 2100, 'afgeleid.versnelling': 4, 'afgeleid.achteruit': false, 'dbc.BODY_DOORS_SIM.DOOR_FL': 0, 'dbc.BODY_DOORS_SIM.DOOR_RR': 1, 'dbc.BODY_LIGHTS_SIM.LOW_BEAM': 1 }) });
ok('driving: speed, rpm, gear, moving', drive.speed === 62 && drive.rpm === 2100 && drive.gear === '4' && drive.moving === true && drive.reverse === false);
eq('doors: known ones are booleans, unknown ones null', drive.doors, { lv: false, rv: null, la: null, ra: true, boot: null });
eq('lights: a low beam signal that is on', drive.lights, true);
const rev = z.liveFrom({ connected: true, ...fake({ speed: 3, 'afgeleid.achteruit': true }) });
ok('reverse shows as gear R', rev.reverse === true && rev.gear === 'R');
const dd = z.buildZoneStates({ conn, dtcs: [], live: drive });
eq('an open door on a moving car is a warning', dd.zones.deuren.state, 'warn');
ok('open door is listed with its name', dd.details.deuren.values.some((v) => v.label === 'Deur rechts achter' && v.value === 'open'));
const dp = z.buildZoneStates({ conn, dtcs: [], live: { ...drive, moving: false, speed: 0 } });
eq('an open door on a parked car is info', dp.zones.deuren.state, 'info');

console.log(`${failed ? 'FAIL' : 'PASS'} zones_unit: ${passed} checks passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
