// Mock backend for demos and UI tests (enabled with ?mock=1). Intercepts fetch('/api/...') and the
// /api/ws WebSocket and serves fake but realistic data: an Alfa Romeo Giulia 2.0 (Type 952) on a Flipper CAN3.
// Extra query flags: conn=0 (start disconnected), conn=err (start with a failed connection), live=0, mon=0, rec=0.
// The real app never imports this file.
import { needsWrite } from './js/format.js';
import { installV2 } from './mock_v2.js';
import { installV3Shell } from './mock_v3_shell.js';

const Q = new URLSearchParams(location.search);
const T0 = Date.now() / 1000 - (Q.get('moving') === '1' ? 30 : 0);   // moving=1: start while the demo car is driving
const now = () => Date.now() / 1000;
let seed = 7;
const rnd = () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const r1 = (v, d = 1) => Math.round(v * 10 ** d) / 10 ** d;
const nl = (v, d = 0) => v.toLocaleString('nl-BE', { minimumFractionDigits: d, maximumFractionDigits: d });
const hex = (bytes) => bytes.map((b) => (b & 255).toString(16).padStart(2, '0')).join('');

// ------------------------------------------------------------------ drive simulation
function car(t) {
  const p = (t - T0) % 120;
  let speed, rpm, load, thr;
  if (p < 15) { speed = 0; rpm = 790 + 25 * Math.sin(t * 3); load = 21; thr = 0; }
  else if (p < 40) { const f = (p - 15) / 25; speed = 90 * f; rpm = 1500 + 1900 * ((f * 4) % 1); load = 55 + 20 * Math.sin(f * 9); thr = 35 + 15 * Math.sin(f * 7); }
  else if (p < 85) { speed = 90 + 6 * Math.sin(t / 4); rpm = 1950 + 120 * Math.sin(t / 3); load = 34 + 6 * Math.sin(t / 2); thr = 14 + 3 * Math.sin(t / 2); }
  else if (p < 105) { const f = (p - 85) / 20; speed = 90 * (1 - f); rpm = 1900 - 1000 * f; load = 12; thr = 0; }
  else { speed = 0; rpm = 800 + 20 * Math.sin(t * 3); load = 22; thr = 0; }
  const warm = clamp((t - T0) / 240, 0, 1);
  return {
    speed: Math.max(0, speed), rpm: Math.max(0, rpm + (rnd() - 0.5) * 30), load: clamp(load + (rnd() - 0.5) * 3, 0, 100),
    thr: clamp(thr + 4, 0, 100), coolant: 62 + 29 * warm + Math.sin(t / 20), iat: 24 + 6 * warm, oil: 55 + 37 * warm,
    map: 32 + load * 0.9, maf: 2.6 + rpm * load / 9000, volt: 14.25 + 0.08 * Math.sin(t / 5) + (rnd() - 0.5) * 0.04,
    stft: 1.6 * Math.sin(t * 1.3) + (rnd() - 0.5) * 2, ltft: 4.7, timing: 8 + load / 6 + 2 * Math.sin(t), fuel: 62 - (t - T0) / 600,
    o2: 0.45 + 0.4 * Math.sin(t * 6), baro: 101, ambient: 11, pedal: clamp(thr * 0.9 + 14, 14, 100), runtime: t - T0 + 412,
  };
}

// [pid, key, name_nl, name_en, unit, min, max, category, explain, normal, supported, value(c) | values(c)]
const PIDS = [
  [0x01, 'monitor_status', 'Status sinds wissen', 'Monitor status since DTCs cleared', '', null, null, 'Status', 'Motorlampje, aantal foutcodes en welke keuringstests klaar zijn.', '—', true, null],
  [0x04, 'engine_load', 'Motorbelasting', 'Calculated engine load', '%', 0, 100, 'Motor', 'Hoeveel van het maximale vermogen de motor nu levert.', 'Stationair 15–30 %, constant rijden 20–50 %.', true, (c) => c.load],
  [0x05, 'coolant_temp', 'Koelvloeistoftemperatuur', 'Engine coolant temperature', '°C', -40, 215, 'Temperatuur', 'Temperatuur van de koelvloeistof: hoe warm de motor is.', 'Warm: 85–105 °C. Wordt de motor niet warm na 10 min rijden, kijk de thermostaat na.', true, (c) => c.coolant],
  [0x06, 'stft_b1', 'Korte brandstofcorrectie bank 1', 'Short term fuel trim — Bank 1', '%', -100, 99.2, 'Brandstof', 'Hoeveel de motorcomputer nu extra (plus) of minder (min) brandstof inspuit dan gepland.', 'Schommelt rond 0; tussen −10 en +10 % is normaal.', true, (c) => c.stft],
  [0x07, 'ltft_b1', 'Lange brandstofcorrectie bank 1', 'Long term fuel trim — Bank 1', '%', -100, 99.2, 'Brandstof', 'De aangeleerde correctie over langere tijd.', 'Tussen −10 en +10 %. Hoger dan +10 % wijst op een luchtlek of zwakke brandstofdruk.', true, (c) => c.ltft],
  [0x0b, 'map', 'Inlaatdruk (MAP)', 'Intake manifold absolute pressure', 'kPa', 0, 255, 'Lucht & inlaat', 'Absolute druk in het inlaatspruitstuk. Bij een turbo hoger dan de buitenlucht.', 'Stationair 30–40 kPa; met turbo bij vol gas tot ±250 kPa.', true, (c) => c.map],
  [0x0c, 'rpm', 'Toerental', 'Engine speed', 'tpm', 0, 16383.75, 'Motor', 'Hoe snel de krukas draait, in toeren per minuut.', 'Stationair warm: 700–900 tpm.', true, (c) => c.rpm],
  [0x0d, 'speed', 'Snelheid', 'Vehicle speed', 'km/u', 0, 255, 'Rijden', 'Snelheid volgens de auto zelf.', '—', true, (c) => c.speed],
  [0x0e, 'timing_advance', 'Ontstekingsvervroeging', 'Timing advance', '°', -64, 63.5, 'Motor', 'Hoeveel graden vóór het bovenste dode punt de bougie vonkt.', 'Stationair 5–15°; daalt bij zware belasting of klopping.', true, (c) => c.timing],
  [0x0f, 'iat', 'Inlaatluchttemperatuur', 'Intake air temperature', '°C', -40, 215, 'Temperatuur', 'Temperatuur van de aangezogen lucht (na de intercooler).', 'Iets boven de buitentemperatuur.', true, (c) => c.iat],
  [0x10, 'maf', 'Luchtmassa (MAF)', 'Mass air flow rate', 'g/s', 0, 655.35, 'Lucht & inlaat', 'Hoeveel lucht de motor per seconde aanzuigt.', 'Stationair 2–5 g/s bij een 2.0-motor.', true, (c) => c.maf],
  [0x11, 'throttle', 'Gasklepstand', 'Throttle position', '%', 0, 100, 'Motor', 'Hoe ver de gasklep openstaat.', 'Dicht: 3–10 %.', true, (c) => c.thr],
  [0x14, 'o2_b1s1', 'Lambdasonde bank 1 sensor 1', 'O2 sensor B1S1', 'V', 0, 1.275, 'Uitlaat & lambda', 'Spanning van de zuurstofsensor vóór de katalysator.', 'Schommelt snel tussen 0,1 en 0,9 V.', true, (c) => c.o2],
  [0x1f, 'runtime', 'Tijd sinds start', 'Run time since engine start', 's', 0, 65535, 'Status', 'Hoe lang de motor al draait.', '—', true, (c) => Math.round(c.runtime)],
  [0x21, 'dist_mil', 'Afstand met motorlampje aan', 'Distance traveled with MIL on', 'km', 0, 65535, 'Status', 'Hoeveel km er gereden is terwijl het motorlampje brandde.', '0 als het lampje uit is.', true, () => 0],
  [0x2f, 'fuel_level', 'Brandstofniveau', 'Fuel tank level input', '%', 0, 100, 'Brandstof', 'Hoe vol de tank is.', '—', true, (c) => c.fuel],
  [0x31, 'dist_clear', 'Afstand sinds wissen codes', 'Distance since codes cleared', 'km', 0, 65535, 'Status', 'Kilometers sinds de foutcodes het laatst gewist werden.', '—', true, () => 1843],
  [0x33, 'baro', 'Luchtdruk', 'Absolute barometric pressure', 'kPa', 0, 255, 'Lucht & inlaat', 'Druk van de buitenlucht.', 'Rond 101 kPa op zeeniveau.', true, (c) => c.baro],
  [0x42, 'module_voltage', 'Accu', 'Control module voltage', 'V', 0, 65.535, 'Elektrisch', 'Spanning die de motorcomputer meet.', 'Motor aan: 13,5–14,7 V. Motor uit: 12,2–12,8 V.', true, (c) => c.volt],
  [0x45, 'rel_throttle', 'Relatieve gasklepstand', 'Relative throttle position', '%', 0, 100, 'Motor', 'Gasklepstand ten opzichte van de geleerde dichte stand.', '—', true, (c) => clamp(c.thr - 4, 0, 100)],
  [0x46, 'ambient', 'Buitentemperatuur', 'Ambient air temperature', '°C', -40, 215, 'Temperatuur', 'Temperatuur buiten de auto.', '—', true, (c) => c.ambient],
  [0x49, 'pedal_d', 'Gaspedaal', 'Accelerator pedal position D', '%', 0, 100, 'Rijden', 'Hoe ver het gaspedaal ingedrukt is.', 'Los: ±14 %.', true, (c) => c.pedal],
  [0x5c, 'oil_temp', 'Olietemperatuur', 'Engine oil temperature', '°C', -40, 210, 'Temperatuur', 'Temperatuur van de motorolie. Warmt trager op dan de koelvloeistof.', '90–110 °C. Rij pas stevig als de olie boven 80 °C is.', true, (c) => c.oil],
  [0x0a, 'fuel_pressure', 'Brandstofdruk', 'Fuel pressure (gauge)', 'kPa', 0, 765, 'Brandstof', 'Druk van de lagedrukbrandstofpomp.', '—', false, null],
  [0x22, 'fuel_rail_p', 'Railbrandstofdruk', 'Fuel rail pressure', 'kPa', 0, 5177, 'Brandstof', 'Druk in de brandstofrail.', '—', false, null],
  [0x5e, 'fuel_rate', 'Brandstofverbruik', 'Engine fuel rate', 'L/u', 0, 3212, 'Brandstof', 'Hoeveel brandstof de motor per uur verbruikt.', 'Stationair ±0,8 L/u.', false, null],
];
const PID_META = PIDS.map(([pid, key, name_nl, name_en, unit, min, max, category, explain_nl, normal_nl, supported]) =>
  ({ pid, key, name_nl, name_en, unit, min, max, category, explain_nl, normal_nl, bytes: 2, multi: false, supported }));
const PID_BY = new Map(PIDS.map((p) => [p[0], p]));

function valuesFor(pids, t) {
  const c = car(t);
  const out = [];
  for (const pid of pids) {
    const p = PID_BY.get(pid);
    if (!p || !p[11]) continue;
    const v = p[11](c);
    const d = Math.abs(v) >= 100 || p[4] === 'tpm' ? 0 : Math.abs(v) >= 10 ? 1 : 2;
    out.push({ pid, key: p[1], label_nl: p[2], value: r1(v, d), unit: p[4], text: `${nl(v, d)} ${p[4]}`.trim(), ok: true });
  }
  return out;
}

// ------------------------------------------------------------------ vehicle, DTCs
const VIN = 'ZARFAEBN6K7612345';
const UDS_STATUS = (bits) => ['Test mislukt', 'Mislukt deze rijcyclus', 'In afwachting', 'Bevestigd', 'Test niet voltooid sinds wissen', 'Mislukt sinds wissen', 'Test niet voltooid deze rijcyclus', 'Waarschuwingslampje gevraagd']
  .map((t, i) => [t, !!(bits & (1 << i))]);
const KB = {
  P0420: { title_nl: 'Rendement katalysator onder drempel (bank 1)', title_en: 'Catalyst System Efficiency Below Threshold (Bank 1)', system: 'Aandrijving', generic: true, severity: 'let op',
    explain_nl: 'De motorcomputer vergelijkt de lambdasonde vóór en na de katalysator. Na de katalysator hoort het signaal rustig te zijn; hier schommelt het bijna even sterk als ervoor. De katalysator zuivert de uitlaatgassen dus minder goed.',
    causes_nl: ['Verouderde of beschadigde katalysator', 'Lambdasonde na de katalysator traag of defect', 'Lek in de uitlaat vóór de achterste sonde', 'Motor die hapert of te rijk loopt (los eerst andere codes op)'] },
  P0128: { title_nl: 'Koelvloeistof blijft onder de thermostaattemperatuur', title_en: 'Coolant Thermostat (Coolant Temperature Below Thermostat Regulating Temperature)', system: 'Aandrijving', generic: true, severity: 'let op',
    explain_nl: 'De motor wordt niet snel genoeg warm. Meestal blijft de thermostaat (deels) open staan, waardoor de koelvloeistof te vroeg door de radiator stroomt.',
    causes_nl: ['Thermostaat blijft open hangen', 'Temperatuursensor koelvloeistof geeft een te lage waarde', 'Te weinig koelvloeistof'] },
  C0040: { title_nl: 'Wielsnelheidssensor rechtsvoor — circuit', title_en: 'Right Front Wheel Speed Sensor Circuit', system: 'Chassis', generic: true, severity: 'ernstig', ftb: 0x31, ftb_text: 'Geen signaal',
    explain_nl: 'De ABS-module krijgt geen bruikbaar signaal van de wielsnelheidssensor rechtsvoor. ABS en stabiliteitscontrole (ESC) kunnen daardoor uitgeschakeld zijn; het ABS-lampje brandt meestal.',
    causes_nl: ['Sensor vuil (remstof) of defect', 'Beschadigde kabel of stekker bij het wiel', 'Beschadigde sensorring in de wiellager'] },
  U0101: { title_nl: 'Geen communicatie met de versnellingsbak (TCM)', title_en: 'Lost Communication with TCM', system: 'Netwerk', generic: true, severity: 'let op',
    explain_nl: 'De carrosseriemodule kreeg een tijd geen berichten van de versnellingsbakmodule. Vaak eenmalig, bijvoorbeeld door een lage spanning van de accu bij het starten.',
    causes_nl: ['Lage spanning van de accu (na lang stilstaan of een zwakke accu)', 'Slecht contact in een CAN-stekker', 'Versnellingsbakmodule even uitgevallen'] },
  P0300: { title_nl: 'Willekeurige of meervoudige ontstekingsfout', title_en: 'Random/Multiple Cylinder Misfire Detected', system: 'Aandrijving', generic: true, severity: 'ernstig',
    explain_nl: 'De motor slaat op meerdere cilinders over. Dat kan de katalysator beschadigen.', causes_nl: ['Versleten bougies', 'Defecte bobine', 'Luchtlek', 'Lage brandstofdruk'] },
  P0301: { title_nl: 'Ontstekingsfout cilinder 1', title_en: 'Cylinder 1 Misfire Detected', system: 'Aandrijving', generic: true, severity: 'ernstig',
    explain_nl: 'Cilinder 1 verbrandt het mengsel niet goed. Blijft dit duren, dan kan de katalysator oververhitten.', causes_nl: ['Bougie cilinder 1', 'Bobine cilinder 1', 'Injector cilinder 1', 'Lage compressie'] },
  P0171: { title_nl: 'Mengsel te arm (bank 1)', title_en: 'System Too Lean (Bank 1)', system: 'Aandrijving', generic: true, severity: 'let op',
    explain_nl: 'De motor krijgt verhoudingsgewijs te veel lucht of te weinig brandstof; de motorcomputer kan het niet meer bijsturen.', causes_nl: ['Luchtlek na de luchtmassameter', 'Vuile luchtmassameter', 'Zwakke brandstofpomp of verstopte filter'] },
  P0101: { title_nl: 'Luchtmassameter — bereik/prestatie', title_en: 'Mass Air Flow Circuit Range/Performance', system: 'Aandrijving', generic: true, severity: 'let op',
    explain_nl: 'De luchtmassameter geeft een waarde die niet past bij toerental en gasklepstand.', causes_nl: ['Vuile luchtmassameter', 'Luchtlek', 'Verstopte luchtfilter'] },
};
function dtc(code, ecu, kind, extra = {}) {
  const k = KB[code] || {};
  return { code, ftb: k.ftb ?? null, status: null, title_nl: k.title_nl || null, title_en: k.title_en || null, explain_nl: k.explain_nl || null,
    causes_nl: k.causes_nl || [], severity: k.severity || 'info', system: k.system || 'Aandrijving', generic: k.generic ?? true,
    ftb_text: k.ftb_text || null, ecu, kind, source: 'mock', ...extra };
}
function kbEntry(code) { const d = dtc(code, null, null); delete d.ecu; delete d.kind; return d; }

const ECM = 'Motor (ECM)';
function makeEcus() {
  const ident = (vin, pn, sw, sn, extra = []) => [
    { did: 0xf190, name: 'Chassisnummer (VIN)', value: vin }, { did: 0xf187, name: 'Onderdeelnummer', value: pn },
    { did: 0xf195, name: 'Softwareversie', value: sw }, { did: 0xf18c, name: 'Serienummer', value: sn }, ...extra];
  const none = { stored: [], pending: [], permanent: [], uds: [] };
  return [
    { key: '7e0', tx_id: 0x7e0, rx_id: 0x7e8, extended: false, bus: 0, name: ECM, source: 'obd', supported_pids: PID_META.filter((p) => p.supported).map((p) => p.pid),
      identification: ident(VIN, '50548965', '1037 5A1 B', 'MM1203457', [{ did: 0xf191, name: 'Hardwareversie', value: 'H03' }]),
      dtcs: { stored: [dtc('P0301', ECM, 'stored'), dtc('P0420', ECM, 'stored')], pending: [dtc('P0128', ECM, 'pending')], permanent: [dtc('P0420', ECM, 'permanent')], uds: [] } },
    { key: '7e1', tx_id: 0x7e1, rx_id: 0x7e9, extended: false, bus: 0, name: 'Automatische versnellingsbak (TCM)', source: 'obd', supported_pids: [0x01, 0x05],
      identification: ident(VIN, '50540433', 'ZF8HP 1102', 'ZF8817221'), dtcs: none },
    { key: '18da28f1', tx_id: 0x18da28f1, rx_id: 0x18daf128, extended: true, bus: 0, name: 'ABS / ESC', source: 'uds', supported_pids: [],
      identification: ident(VIN, '50540921', 'ESC 9.3 04', 'BO551927'),
      dtcs: { ...none, uds: [dtc('C0040', 'ABS / ESC', 'uds', { status: UDS_STATUS(0b10101011), ftb: 0x31, ftb_text: 'Geen signaal' })] } },
    { key: '18da40f1', tx_id: 0x18da40f1, rx_id: 0x18daf140, extended: true, bus: 0, name: 'Carrosserie (BCM)', source: 'uds', supported_pids: [],
      identification: ident(VIN, '50557130', 'BCM 08.21', 'CF1188402'),
      dtcs: { ...none, uds: [dtc('U0101', 'Carrosserie (BCM)', 'uds', { status: UDS_STATUS(0b00101000), ftb: 0x00 })] } },
    { key: '18da58f1', tx_id: 0x18da58f1, rx_id: 0x18daf158, extended: true, bus: 0, name: 'Airbag (ORC)', source: 'uds', supported_pids: [],
      identification: ident(VIN, '50551020', 'ORC 3.2', 'AU7710045'), dtcs: none },
    { key: '18da60f1', tx_id: 0x18da60f1, rx_id: 0x18daf160, extended: true, bus: 0, name: 'Instrumentenpaneel (IPC)', source: 'uds', supported_pids: [],
      identification: ident(VIN, '50553388', 'IPC 7.02', 'VC0391122'), dtcs: none },
    { key: '18dac0f1', tx_id: 0x18dac0f1, rx_id: 0x18daf1c0, extended: true, bus: 0, name: 'Security Gateway (SGW)', source: 'uds', supported_pids: [],
      identification: [{ did: 0xf187, name: 'Onderdeelnummer', value: '50550291' }], dtcs: none },
  ];
}
function allDtcs(v) {
  const out = [];
  for (const e of (v && v.ecus) || []) for (const k of ['stored', 'pending', 'permanent', 'uds']) out.push(...(e.dtcs[k] || []));
  return out;
}
const READINESS = [
  ['Ontstekingsfouten', true, true], ['Brandstofsysteem', true, true], ['Overige componenten', true, true], ['Katalysator', true, true],
  ['Verwarmde katalysator', false, false], ['Verdamping (EVAP)', true, false], ['Secundaire lucht', false, false], ['Airco-koelmiddel', false, false],
  ['Lambdasonde', true, true], ['Verwarming lambdasonde', true, true], ['EGR / VVT', true, true],
].map(([name, available, complete]) => ({ name, available, complete }));
function makeVehicle(full = true) {
  const ecus = full ? makeEcus() : makeEcus().slice(0, 2);
  const v = {
    vin: VIN, protocol: 'ISO 15765-4 CAN (11 bit ID, 500 kbaud)', battery_v: 14.3, mil: true, readiness: READINESS, ecus, scanned_at: now(),
    vin_info: { wmi: 'ZAR', manufacturer: 'Alfa Romeo', country: 'Italië', model_year: 2019, plant: 'Cassino (7)', serial: '612345', check_digit_ok: true,
      notes_nl: ['Type 952 (Giulia), Giorgio-platform. Positie 4–8 is fabrieksspecifiek: motor en uitvoering.'] },
  };
  const d = allDtcs(v);
  v.dtc_count = d.length;
  const crit = d.some((x) => x.severity === 'ernstig');
  v.summary = crit
    ? { level: 'ernstig', title: 'Laat de ABS-sensor rechtsvoor snel nakijken', lines: ['ABS en ESC werken mogelijk niet (C0040, wielsensor rechtsvoor).', 'De katalysator zuivert minder goed (P0420) — niet dringend.', 'De motor wordt traag warm (P0128, in afwachting): thermostaat?', 'Accu 14,3 V: de dynamo laadt goed.', '7 van 8 keuringstests klaar.'] }
    : { level: 'let op', title: 'Let op — 2 dingen om na te kijken', lines: ['De katalysator zuivert minder goed (P0420).', 'De motor wordt traag warm (P0128, in afwachting).', '7 van 8 keuringstests klaar.'] };
  return v;
}

// ------------------------------------------------------------------ CAN traffic
// [id, bus, period_ms, name, gen(c, n) -> bytes, signals(c, n)]
const MSGS = [
  [0x0fc, 0, 10, 'ENGINE_1', (c, n) => [c.rpm >> 8, c.rpm & 255, Math.round(c.thr * 2.5), 0, Math.round(c.load * 2.5), 0x10, n & 15, 0], (c) => [['ENGINE_RPM', c.rpm, 'tpm'], ['THROTTLE_POS', c.thr, '%'], ['ENGINE_LOAD', c.load, '%']]],
  [0x0ee, 0, 10, 'ABS_1', (c, n) => { const s = Math.round(c.speed * 64); return [s >> 8, s & 255, s >> 8, s & 255, s >> 8, s & 255, s >> 8, (s & 255) ^ (n & 1)]; }, (c) => [['WHEEL_SPEED_FL', c.speed, 'km/u'], ['WHEEL_SPEED_FR', c.speed, 'km/u'], ['WHEEL_SPEED_RL', c.speed, 'km/u'], ['WHEEL_SPEED_RR', c.speed, 'km/u']]],
  [0x0fe, 0, 20, 'ABS_2', (c, n) => [0, Math.round(c.speed), 0x40, 0, 0, 0, n & 15, (n * 7) & 255], (c) => [['VEHICLE_SPEED', c.speed, 'km/u'], ['BRAKE_PRESSED', 0, '']]],
  [0x0de, 0, 10, 'EPS_1', (c, n) => { const a = Math.round(400 + 300 * Math.sin(now() / 3)); return [a >> 8, a & 255, 0, 0x22, 0, 0, n & 15, 0]; }, () => [['STEER_ANGLE', r1(180 * Math.sin(now() / 3) / 4, 1), '°'], ['STEER_RATE', r1(30 * Math.cos(now() / 3), 1), '°/s']]],
  [0x101, 0, 20, 'GEAR', (c, n) => [c.speed < 1 ? 0x50 : 0x44, c.speed < 1 ? 0 : clamp(Math.round(c.speed / 18), 1, 8), 0, 0, 0, 0, 0, n & 15], (c) => [['GEAR_LEVER', c.speed < 1 ? 'P' : 'D', ''], ['CURRENT_GEAR', c.speed < 1 ? 0 : clamp(Math.round(c.speed / 18), 1, 8), '']]],
  [0x1f6, 0, 20, 'ACC_1', (c, n) => [0, 0, 0, 0, 0, 0, n & 15, 0], () => [['ACC_STATE', 'uit', ''], ['ACC_SET_SPEED', 0, 'km/u']]],
  [0x2e5, 0, 50, 'BRAKE_2', (c, n) => [0, c.speed < 1 ? 0x12 : 0, 0, 0, 0, 0, 0, n & 15], (c) => [['BRAKE_PRESSURE', c.speed < 1 ? 18 : 0, 'bar']]],
  [0x2fa, 0, 100, 'ENGINE_2', (c) => [Math.round(c.coolant + 40), Math.round(c.oil + 40), Math.round(c.iat + 40), 0, 0, 0, 0, 0], (c) => [['COOLANT_TEMP', r1(c.coolant, 0), '°C'], ['OIL_TEMP', r1(c.oil, 0), '°C'], ['INTAKE_TEMP', r1(c.iat, 0), '°C']]],
  [0x384, 0, 100, 'BCM_1', (c, n) => [0x02, 0, 0, (n >> 3) & 1 ? 0x80 : 0, 0, 0, 0, 0], (c, n) => [['DOOR_DRIVER_OPEN', 0, ''], ['TURN_LEFT', (n >> 3) & 1, '']]],
  [0x3a2, 0, 100, 'LIGHTS', () => [0x11, 0, 0x02, 0, 0, 0, 0, 0], () => [['LOW_BEAM', 1, ''], ['DRL', 1, '']]],
  [0x4b1, 0, 200, 'BATTERY', (c) => { const v = Math.round(c.volt * 100); return [v >> 8, v & 255, 0x55, 0, 0, 0, 0, 0]; }, (c) => [['BATTERY_VOLTAGE', r1(c.volt, 2), 'V'], ['BATTERY_SOC', 85, '%']]],
  [0x5a0, 0, 500, 'ODOMETER', () => [0x01, 0xd4, 0xc0, 0, 0, 0, 0, 0], () => [['ODOMETER', 120000, 'km']]],
  [0x5e0, 0, 1000, 'CLIMATE', (c) => [Math.round(c.ambient * 2 + 80), 0x2c, 0, 0, 0, 0, 0, 0], (c) => [['AMBIENT_TEMP', c.ambient, '°C'], ['CABIN_SET_TEMP', 21, '°C']]],
  [0x6a5, 0, 1000, null, (c, n) => [0x10, 0x22, n & 255, 0x07, 0xa1, 0, 0, 0], null],
  [0x090, 0, 10, null, (c, n) => [n & 255, (n * 3) & 255, 0x7f, 0, 0x12, 0x34, 0, (n * 13) & 255], null],
  [0x1ae, 0, 40, null, (c, n) => [0, 0, 0, 0, 0x80, 0, 0, n & 15], null],
  [0x2b0, 0, 50, null, (c) => [Math.round(c.pedal * 2.5), 0, 0, 0, 0, 0, 0, 0], null],
  [0x18ff0a28, 0, 100, 'ESC_STATUS', (c, n) => [0x01, 0, 0, 0, n & 255, 0, 0, 0], () => [['ESC_ACTIVE', 0, ''], ['ABS_FAULT', 1, '']]],
  [0x320, 1, 20, null, (c, n) => [n & 255, 0, 0x44, 0x10, 0, 0, 0, 0], null],
  [0x3e0, 1, 100, null, () => [0x00, 0x13, 0x88, 0, 0, 0, 0, 0], null],
  [0x410, 1, 200, null, (c, n) => [0xa0, (n >> 2) & 255, 0, 0, 0, 0, 0, 0], null],
];
function msgRow(m, st, t) {
  const [id, bus, period, name, , sig] = m;
  const c = car(t);
  return {
    bus, id, x: id > 0x7ff, count: st.count, hz: r1(1000 / period, 1), d: st.d, changed: st.changed, first: st.first, last: t, dlc: st.d.length / 2,
    msg: name, signals: name && sig ? sig(c, st.count).map(([n, v, u]) => ({ name: n, value: typeof v === 'number' ? r1(v, 2) : v, unit: u, text: typeof v === 'number' ? `${nl(v, Number.isInteger(r1(v, 2)) ? 0 : 1)} ${u}`.trim() : String(v) })) : null,
  };
}

// ------------------------------------------------------------------ server state
const ADAPTER = {
  kind: 'gvret', name: 'Flipper CAN3 — GVRET 3.4', transport: 'serial', address: '/dev/cu.usbmodemflip_Anel1', firmware: 'GVRET 3.4 (rev6)',
  protocol: 'ISO 15765-4 CAN (11 bit ID, 500 kbaud)', capabilities: ['battery', 'diag', 'multi_bus', 'send', 'set_bitrate', 'sniff'],
  buses: [{ index: 0, name: 'OBD 6/14 (C-CAN)', bitrate: 500000, fd: false, data_bitrate: null, listen_only: true },
    { index: 1, name: 'CAN 2 (B-CAN)', bitrate: 125000, fd: false, data_bitrate: null, listen_only: true }],
  extra: { serial: 'F1-CAN3-00417' },
};
const startDisconnected = Q.get('conn') === '0' || Q.get('conn') === 'err';
const S = {
  dev_tools: Q.get('dev') !== '0',   // the demo backend is a developer tool; ?dev=0 shows the app as a normal user sees it (no simulated car)
  conn: startDisconnected
    ? { state: Q.get('conn') === 'err' ? 'error' : 'disconnected', detail: Q.get('conn') === 'err' ? 'Geen antwoord van de auto (NO DATA). Staat het contact aan?' : null, adapter: null, since: now() }
    : { state: 'connected', detail: 'Verbonden met de auto.', adapter: ADAPTER, since: now() - 300 },
  vehicle: startDisconnected ? null : makeVehicle(true),
  jobs: [],
  live: { running: !startDisconnected && Q.get('live') !== '0', pids: [0x0c, 0x0d, 0x05, 0x42, 0x04, 0x11, 0x0f, 0x10, 0x0b, 0x06, 0x07, 0x2f, 0x5c, 0x0e], interval_ms: 250 },
  monitor: { running: !startDisconnected && Q.get('mon') !== '0', bus: 0, fps: 0, dropped: 0 },
  recording: { running: !startDisconnected && Q.get('rec') !== '0', name: 'rit-2026-11-08-0912.jsonl', frames: 182340, bytes: 9120044, started: Date.now() / 1000 - 754 },
  settings: { auto_reconnect: true, live_interval_ms: 250, allow_send: false, allow_write: false, units: 'metric', default_bus_bitrate: 500000, theme: ['light', 'auto'].includes(Q.get('theme')) ? Q.get('theme') : 'dark' },   // ?theme=light for the light look
  version: '0.1.0',
};
let dtcRead = S.vehicle ? { dtcs: allDtcs(S.vehicle), read_at: now() - 60 } : { dtcs: [], read_at: null };
const DBC = { loaded: [{ name: 'alfa_giulia_952', messages: 42, source: 'bundled' }], available: [
  { name: 'alfa_giulia_952', description: 'Alfa Romeo Giulia/Stelvio (Giorgio) — C-CAN, gedeeltelijk' },
  { name: 'obd2_generic', description: 'OBD-II verzoeken en antwoorden (7DF, 7E0–7EF)' },
  { name: 'fca_bcan_common', description: 'FCA comfort-CAN (B-CAN): deuren, licht, klimaat' }] };
let RECS = [
  { name: 'rit-2026-11-07-1744.jsonl', size: 18320440, frames: 361022, started: now() - 86400 * 1 - 3600, duration_s: 1312, format: 'jsonl' },
  { name: 'raam-open-dicht.jsonl', size: 402112, frames: 7921, started: now() - 86400 * 2, duration_s: 31, format: 'jsonl' },
  { name: 'koude-start.asc', size: 2650112, frames: 51204, started: now() - 86400 * 5, duration_s: 188, format: 'asc' },
];
const LOG = [];
const sockets = new Set();
const jobsById = new Map();

function state() { return { ...S, jobs: [...jobsById.values()] }; }
function emit(type, data) { const msg = JSON.stringify({ type, data }); for (const s of sockets) s._recv(msg); }
let stateTimer = null;
function pushState() { if (stateTimer) return; stateTimer = setTimeout(() => { stateTimer = null; emit('state', state()); }, 60); }
function log(level, msg) { const l = { t: now(), level, msg }; LOG.push(l); if (LOG.length > 400) LOG.shift(); emit('log', l); }
[['INFO', 'AutoCAN 0.1.0 gestart op http://127.0.0.1:8742'], ['INFO', 'GVRET: Flipper CAN3 gevonden op /dev/cu.usbmodemflip_Anel1 (rev6)'],
  ['INFO', 'Bus 0: 500 kbit/s, alleen luisteren'], ['INFO', 'Protocol: ISO 15765-4 CAN (11 bit ID, 500 kbaud)'], ['WARNING', '0x18DAC0F1 (SGW): verzoek 0x2E geweigerd — beveiligde toegang vereist (NRC 0x33)'],
  ['INFO', 'Scan klaar: 7 modules, 5 foutcodes'], ['INFO', 'Opname gestart: rit-2026-11-08-0912.jsonl']].forEach(([lv, m], i) => LOG.push({ t: now() - 300 + i * 20, level: lv, msg: m }));

// CAN state per message
const CAN = new Map();
function canTick(t) {
  const rows = [], raw = [];
  let frames = 0;
  for (const m of MSGS) {
    const [id, bus, period, , gen] = m;
    if (S.monitor.bus != null && bus !== S.monitor.bus) continue;
    let st = CAN.get(id);
    if (!st) { st = { count: Math.floor(rnd() * 5000), first: t - 30, d: '', hist: [], changed: '' }; CAN.set(id, st); }
    const n = Math.max(1, Math.round(150 / period));
    st.count += n;
    frames += n;
    const d = hex(gen(car(t), st.count));
    if (st.d) {
      const x = []; for (let i = 0; i < d.length; i += 2) x.push(parseInt(d.slice(i, i + 2), 16) ^ parseInt(st.d.slice(i, i + 2), 16));
      if (x.some((b) => b)) st.hist.push([t, x]);
    }
    st.hist = st.hist.filter(([ht]) => t - ht < 2);
    const acc = new Array(d.length / 2).fill(0);
    for (const [, x] of st.hist) x.forEach((b, i) => { acc[i] |= b; });
    st.changed = hex(acc);
    st.d = d;
    rows.push(msgRow(m, st, t));
    for (let k = 0; k < Math.min(n, 3); k++) raw.push({ t: t - (k * period) / 1000, id, x: id > 0x7ff, b: bus, d, fd: false, tx: false, err: false });
  }
  raw.sort((a, b) => a.t - b.t);
  return { rows, raw: raw.slice(-200), fps: frames / 0.15 };
}

// timers
setInterval(() => {
  if (S.live.running && S.conn.state === 'connected') emit('live', { t: now(), values: valuesFor(S.live.pids, now()) });
}, 250);
setInterval(() => {
  if (!S.monitor.running || S.conn.state !== 'connected') return;
  const r = canTick(now());
  S.monitor.fps = r1(r.fps, 0);
  emit('monitor', { t: now(), fps: S.monitor.fps, dropped: S.monitor.dropped, rows: r.rows, raw: r.raw });
}, 150);
setInterval(() => {
  if (S.recording.running) { S.recording.frames += 3100; S.recording.bytes += 155000; pushState(); }
  if (S.monitor.running) pushState();
}, 1000);
setInterval(() => {
  if (S.conn.state !== 'connected') return;
  const msgs = [['DEBUG', 'TesterPresent → 0x7E0'], ['INFO', `Live: ${S.live.pids.length} PID's in 1 verzoek (${S.live.interval_ms} ms)`], ['DEBUG', 'ISO-TP: flow control 30 00 00 naar 0x7E0']];
  const m = msgs[Math.floor(rnd() * msgs.length)];
  log(m[0], m[1]);
}, 6000);

function runJob(kind, steps, done) {
  const id = `job-${Math.floor(rnd() * 1e9).toString(36)}`;
  const job = { id, kind, state: 'running', progress: 0, step: steps[0], log: [], error: null, started: now(), finished: null };
  jobsById.set(id, job);
  let i = 0;
  const tick = () => {
    if (job.state !== 'running') return;
    job.log.push(steps[i]);
    i++;
    job.progress = r1(i / steps.length, 2);
    if (i >= steps.length) {
      job.state = 'done'; job.step = 'Klaar'; job.finished = now();
      done();
      emit('job', { ...job }); pushState();
      return;
    }
    job.step = steps[i];
    emit('job', { ...job, log: [...job.log] });
    setTimeout(tick, 550);
  };
  setTimeout(tick, 400);
  return { ...job };
}

// ------------------------------------------------------------------ HTTP routes
class HttpErr extends Error { constructor(status, code, msg) { super(msg); this.status = status; this.code = code; } }
const need = () => { if (S.conn.state !== 'connected') throw new HttpErr(409, 'not_connected', 'Geen adapter verbonden.'); };

const UDS_RESP = {
  '22f190': () => ['62f190' + hex([...VIN].map((c) => c.charCodeAt(0))), `VIN: ${VIN}`],
  '22f187': () => ['62f187' + hex([...'50548965'].map((c) => c.charCodeAt(0))), 'Onderdeelnummer: 50548965'],
  '22f195': () => ['62f195' + hex([...'1037 5A1 B'].map((c) => c.charCodeAt(0))), 'Softwareversie: 1037 5A1 B'],
  '22f191': () => ['62f191' + hex([...'H03'].map((c) => c.charCodeAt(0))), 'Hardwareversie: H03'],
  '22f18c': () => ['62f18c' + hex([...'MM1203457'].map((c) => c.charCodeAt(0))), 'Serienummer: MM1203457'],
  '1003': () => ['500300320 1f4'.replace(' ', ''), 'Uitgebreide sessie actief (P2 = 50 ms, P2* = 5000 ms)'],
  '1001': () => ['500100320 1f4'.replace(' ', ''), 'Standaardsessie actief'],
  '3e00': () => ['7e00', 'TesterPresent bevestigd'],
  '1902ff': () => ['5902ff0420002f', '1 foutcode: P0420 (status 0x2F)'],
};
const SERVICE = { 0x10: 'DiagnosticSessionControl (0x10)', 0x19: 'ReadDTCInformation (0x19)', 0x22: 'ReadDataByIdentifier (0x22)', 0x3e: 'TesterPresent (0x3E)', 0x2e: 'WriteDataByIdentifier (0x2E)', 0x31: 'RoutineControl (0x31)', 0x11: 'ECUReset (0x11)', 0x27: 'SecurityAccess (0x27)', 0x14: 'ClearDiagnosticInformation (0x14)' };

let routeV2 = async () => undefined;   // set once S and the helpers below exist
let routeV3Features = async () => undefined;
let routeV3Shell = async () => undefined;
const routesV31 = [];   // v3.1 demo routes, one file per role (mock_v31_a/b/c.js), consulted before everything else
async function route(method, path, query, body) {
  const seg = path.split('/').filter(Boolean).slice(1); // after 'api'
  const p = '/' + seg.join('/');
  for (const r of routesV31) {
    const v = await r(method, p, seg, body, query);
    if (v !== undefined) return v;
  }
  // V3 routes first: the features' demo backend, then the shell's (profile, values, advice...), then the v2/base demo.
  const f = await routeV3Features(method, p, seg, body, query);
  if (f !== undefined) return f;
  const sh = await routeV3Shell(method, p, seg, body, query);
  if (sh !== undefined) return sh;
  const v2 = await routeV2(method, p, seg, body, query);
  if (v2 !== undefined) return v2;
  if (method === 'GET' && p === '/state') return state();
  if (method === 'GET' && p === '/discover') {
    await wait(query.get('ble') === '1' ? 1800 : 500);
    return {
      serial: [
        { path: '/dev/cu.usbmodemflip_Anel1', description: 'Flipper CAN3', vid: 0x0483, pid: 0x5740, manufacturer: 'STMicroelectronics', hint: 'STM32 virtuele COM-poort: GVRET-adapter', kind_guess: 'gvret' },
        { path: '/dev/cu.usbserial-A50285BI', description: 'FT232R USB UART', vid: 0x0403, pid: 0x6001, manufacturer: 'FTDI', hint: 'FTDI-chip: typische ELM327-kabel', kind_guess: 'elm327' },
        { path: '/dev/cu.OBDII-SPPDev', description: 'Bluetooth SPP', vid: null, pid: null, manufacturer: null, hint: 'Gekoppeld Bluetooth-apparaat (klassiek)', kind_guess: 'elm327' },
        { path: '/dev/cu.Bluetooth-Incoming-Port', description: 'n/a', vid: null, pid: null, manufacturer: null, hint: null, kind_guess: null },
      ],
      ble: query.get('ble') === '1' ? [
        { address: '6A1C2F0B-77E1-4D2B-9C1D-5B0A8E4D2F11', name: 'vLinker MC-IOS', rssi: -58, hint: 'vLinker MC+ (BLE)', kind_guess: 'elm327' },
        { address: 'C1D2E3F4-0A0B-4C0D-8E0F-112233445566', name: 'OBDII', rssi: -79, hint: 'ELM327-kloon (BLE)', kind_guess: 'elm327' },
      ] : [],
      python_can: [
        { interface: 'slcan', channel: '/dev/cu.usbmodem14301', available: true, note: 'CANable (slcan-firmware)' },
        { interface: 'pcan', channel: 'PCAN_USBBUS1', available: false, note: 'PCAN-stuurprogramma niet gevonden' },
      ],
      presets: [
        { id: 'wifi-elm', label: 'WiFi-ELM327 (192.168.0.10:35000)', kind: 'elm327', transport: 'tcp', address: '192.168.0.10:35000', options: {} },
        ...(S.dev_tools ? [{ id: 'sim', label: 'Demo-auto: Alfa Romeo Giulia', kind: 'simulator', transport: 'virtual', address: 'giulia', options: {} }] : []),
        { id: 'gvret-tcp', label: 'GVRET via netwerk (ESP32RET)', kind: 'gvret', transport: 'tcp', address: '192.168.4.1:23', options: {} },
      ],
    };
  }
  if (method === 'POST' && p === '/connect') {
    if (S.conn.state === 'connected') throw new HttpErr(409, 'busy', 'Er is al een adapter verbonden. Verbreek eerst.');
    const fails = /OBDII|fout|10\.0\.0/.test(body.address || '') || (body.address || '').startsWith('C1D2');
    S.conn = { state: 'connecting', detail: 'Poort openen…', adapter: null, since: now() };
    pushState();
    await wait(700);
    if (fails) {
      S.conn = { state: 'error', detail: 'De adapter antwoordt, maar de auto niet (NO DATA).', adapter: null, since: now() };
      pushState();
      throw new HttpErr(504, 'no_data', 'De adapter antwoordt, maar de auto niet (NO DATA). Staat het contact aan?');
    }
    S.conn = { state: 'connecting', detail: 'Adapter herkend, protocol zoeken…', adapter: { ...ADAPTER, protocol: null }, since: now() };
    pushState();
    await wait(800);
    const ad = body.kind === 'replay' ? { ...ADAPTER, kind: 'replay', name: `Opname: ${body.address}`, transport: 'virtual', address: body.address, capabilities: ['sniff', 'multi_bus'] }
      : body.kind === 'simulator' ? { ...ADAPTER, kind: 'simulator', name: 'Demo-auto: Alfa Romeo Giulia', transport: 'virtual', address: 'giulia', firmware: null } : ADAPTER;
    S.conn = { state: 'connected', detail: 'Verbonden met de auto.', adapter: ad, since: now() };
    log('INFO', `Verbonden: ${ad.name}`);
    if (body.kind === 'replay') S.monitor = { running: true, bus: null, fps: 0, dropped: 0 };
    return state();
  }
  if (method === 'POST' && p === '/disconnect') {
    S.conn = { state: 'disconnected', detail: null, adapter: null, since: now() };
    S.live.running = false; S.monitor.running = false; S.recording.running = false;
    log('INFO', 'Verbinding verbroken');
    return state();
  }
  if (method === 'POST' && p === '/scan') {
    need();
    const deep = !!body.deep;
    const steps = ['Protocol controleren', 'Ondersteunde PID\'s lezen', 'Chassisnummer (VIN) lezen', 'Keuringstests lezen', 'Foutcodes lezen (03/07/0A)', 'Freeze frame lezen', 'Accu meten',
      ...(deep ? ['Modules zoeken 0x700–0x7F7', 'Modules zoeken 29-bit 0x18DA..F1', 'Identificatie lezen (F190/F187/F195)', 'UDS-foutcodes lezen (19 02 FF)'] : []), 'Samenvatting maken'];
    return runJob('scan', steps, () => { S.vehicle = makeVehicle(true); dtcRead = { dtcs: allDtcs(S.vehicle), read_at: now() }; emit('vehicle', S.vehicle); });
  }
  if (method === 'GET' && p === '/vehicle') return S.vehicle;
  if (seg[0] === 'jobs' && seg[1]) {
    const j = jobsById.get(decodeURIComponent(seg[1]));
    if (!j) throw new HttpErr(404, 'bad_request', 'Deze taak bestaat niet (meer).');
    if (method === 'POST' && seg[2] === 'cancel' && j.state === 'running') { j.state = 'cancelled'; j.finished = now(); j.step = 'Geannuleerd'; emit('job', { ...j }); }
    return { ...j };
  }
  if (method === 'GET' && p === '/dtc') return dtcRead;
  if (method === 'POST' && p === '/dtc/read') { need(); await wait(900); dtcRead = { dtcs: allDtcs(S.vehicle), read_at: now() }; return dtcRead; }
  if (method === 'POST' && p === '/dtc/clear') {
    need();
    if (body.confirm !== true) throw new HttpErr(400, 'blocked', 'Bevestiging ontbreekt.');
    await wait(1200);
    for (const e of S.vehicle.ecus) { e.dtcs.stored = []; e.dtcs.pending = []; }
    S.vehicle.mil = false;
    S.vehicle.readiness = READINESS.map((r) => ({ ...r, complete: r.available ? false : r.complete }));
    dtcRead = { dtcs: allDtcs(S.vehicle), read_at: now() };
    S.vehicle.dtc_count = dtcRead.dtcs.length;
    emit('vehicle', S.vehicle);
    return { ok: true, per_ecu: { [ECM]: true, 'Automatische versnellingsbak (TCM)': true }, dtcs_after: dtcRead.dtcs };
  }
  if (method === 'GET' && p === '/freeze') {
    const fv = [
      { pid: 0x0c, key: 'rpm', label_nl: 'Toerental', value: 2140, unit: 'tpm', text: '2.140 tpm', ok: true },
      { pid: 0x0d, key: 'speed', label_nl: 'Snelheid', value: 86, unit: 'km/u', text: '86 km/u', ok: true },
      { pid: 0x05, key: 'coolant_temp', label_nl: 'Koelvloeistof', value: 91, unit: '°C', text: '91 °C', ok: true },
      { pid: 0x04, key: 'engine_load', label_nl: 'Motorbelasting', value: 38, unit: '%', text: '38 %', ok: true },
      { pid: 0x06, key: 'stft_b1', label_nl: 'Korte brandstofcorrectie', value: 2.3, unit: '%', text: '+2,3 %', ok: true },
      { pid: 0x07, key: 'ltft_b1', label_nl: 'Lange brandstofcorrectie', value: 4.7, unit: '%', text: '+4,7 %', ok: true }];
    return { frames: S.vehicle ? ['P0301', 'P0420'].map((dtc) => ({ ecu: ECM, dtc, values: fv })) : [] };
  }
  if (method === 'GET' && p === '/pids') return { pids: PID_META.map((m) => ({ ...m, supported: S.vehicle ? m.supported : false })) };
  if (method === 'POST' && p === '/live') { need(); S.live = { running: true, pids: body.pids || [], interval_ms: body.interval_ms || S.settings.live_interval_ms }; pushState(); return { running: true, pids: S.live.pids, interval_ms: S.live.interval_ms }; }
  if (method === 'DELETE' && p === '/live') { S.live.running = false; pushState(); return { running: false }; }
  if (method === 'POST' && p === '/ecus/scan') {
    need();
    return runJob('ecu_scan', ['11-bit 0x7E0–0x7E7', '11-bit 0x700–0x7F7', ...(body.include_29bit !== false ? ['29-bit 0x18DA00F1–0x18DA7FF1', '29-bit 0x18DA80F1–0x18DAFFF1'] : []), 'Identificatie lezen', 'Namen opzoeken'],
      () => { S.vehicle = S.vehicle || makeVehicle(true); S.vehicle.ecus = makeEcus(); emit('vehicle', S.vehicle); });
  }
  if (seg[0] === 'ecus' && seg[2] === 'dtcs' && method === 'POST') {
    need(); await wait(700);
    const e = (S.vehicle && S.vehicle.ecus || []).find((x) => x.key === decodeURIComponent(seg[1]));
    if (!e) throw new HttpErr(404, 'bad_request', 'Deze module is niet gevonden.');
    if (e.key === '18dac0f1') throw new HttpErr(403, 'blocked', 'De Security Gateway weigert dit verzoek (beveiligde toegang vereist).');
    return { dtcs: [...e.dtcs.stored, ...e.dtcs.uds].map((d) => ({ ...d, kind: 'uds', status: d.status || UDS_STATUS(0b00101001) })) };
  }
  if (method === 'POST' && p === '/uds') {
    need();
    const data = String(body.data || '').toLowerCase();
    const sid = parseInt(data.slice(0, 2), 16);
    if (needsWrite(data) && !S.settings.allow_write) throw new HttpErr(403, 'blocked', 'Wijzigen in de auto staat uit (Instellingen › Wijzigen in de auto toestaan).');
    await wait(160);
    if (body.tx_id === 0x18dac0f1 && sid !== 0x3e) return { ok: false, rx_id: 0x18daf1c0, data: `7f${data.slice(0, 2)}33`, nrc: 0x33, nrc_text: 'Beveiligde toegang geweigerd (securityAccessDenied)', service: SERVICE[sid] || null, decoded: null };
    const r = UDS_RESP[data];
    const rx = body.rx_id ?? (body.extended ? ((body.tx_id & 0xffff0000) | ((body.tx_id & 0xff) << 8) | ((body.tx_id >> 8) & 0xff)) : body.tx_id + 8);
    if (r) { const [d, dec] = r(); return { ok: true, rx_id: rx, data: d, nrc: null, nrc_text: null, service: SERVICE[sid] || null, decoded: dec }; }
    if (needsWrite(data)) return { ok: false, rx_id: rx, data: `7f${data.slice(0, 2)}22`, nrc: 0x22, nrc_text: 'Voorwaarden niet vervuld (conditionsNotCorrect)', service: SERVICE[sid] || null, decoded: null };
    return { ok: false, rx_id: rx, data: `7f${data.slice(0, 2)}31`, nrc: 0x31, nrc_text: 'Waarde buiten bereik (requestOutOfRange): deze module kent dit nummer niet.', service: SERVICE[sid] || null, decoded: null };
  }
  if (method === 'POST' && p === '/monitor/start') { need(); S.monitor = { running: true, bus: body.bus ?? null, fps: 0, dropped: 0 }; pushState(); return { running: true }; }
  if (method === 'POST' && p === '/monitor/stop') { S.monitor.running = false; pushState(); return { running: false }; }
  if (method === 'GET' && p === '/monitor/table') { const t = now(); return { rows: [...CAN.entries()].map(([id, st]) => msgRow(MSGS.find((m) => m[0] === id), st, t)) }; }
  if (method === 'POST' && p === '/monitor/clear') { CAN.clear(); return { ok: true }; }
  if (method === 'POST' && p === '/send') {
    if (!S.settings.allow_send) throw new HttpErr(403, 'blocked', 'Zenden staat uit (Instellingen › CAN-berichten zenden).');
    need(); log('WARNING', `Verzonden op bus ${body.bus}: ${body.id.toString(16)} ${body.data}`); return { ok: true };
  }
  if (method === 'GET' && p === '/dbc') return DBC;
  if (method === 'POST' && p === '/dbc/load') {
    const name = body instanceof FormData ? (body.get('file') && body.get('file').name || 'eigen.dbc').replace(/\.dbc$/i, '') : body.name;
    if (!DBC.loaded.some((x) => x.name === name)) DBC.loaded.push({ name, messages: body instanceof FormData ? 17 : 28, source: body instanceof FormData ? 'upload' : 'bundled' });
    return { loaded: DBC.loaded };
  }
  if (method === 'DELETE' && seg[0] === 'dbc' && seg[1]) { DBC.loaded = DBC.loaded.filter((x) => x.name !== decodeURIComponent(seg[1])); return { loaded: DBC.loaded }; }
  if (method === 'POST' && p === '/record/start') { need(); const name = `rit-${new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '')}.${body.format || 'jsonl'}`; S.recording = { running: true, name, frames: 0, bytes: 0, started: now() }; pushState(); return { running: true, name }; }
  if (method === 'POST' && p === '/record/stop') {
    const r = S.recording; S.recording = { running: false, name: null, frames: 0, bytes: 0, started: null };
    if (r.name) RECS.unshift({ name: r.name, size: r.bytes, frames: r.frames, started: now() - 60, duration_s: 60, format: r.name.split('.').pop() });
    pushState(); return { running: false, name: r.name, frames: r.frames };
  }
  if (method === 'POST' && p === '/record/mark') { log('INFO', `Markering: ${body.note || '—'}`); return { ok: true }; }
  if (method === 'GET' && p === '/recordings') return { items: RECS };
  if (seg[0] === 'recordings' && seg[1]) {
    const name = decodeURIComponent(seg[1]);
    if (method === 'DELETE') { RECS = RECS.filter((r) => r.name !== name); return { ok: true }; }
    return new Response('{"t": 1762589520.0, "id": 252, "x": false, "b": 0, "d": "031e3c00560010"}\n', { headers: { 'Content-Type': 'application/octet-stream' } });
  }
  if (seg[0] === 'kb' && seg[1] === 'dtc') {
    if (seg[2]) { const c = decodeURIComponent(seg[2]).toUpperCase(); if (!KB[c]) throw new HttpErr(404, 'no_data', `Geen uitleg gevonden voor ${c}.`); return kbEntry(c); }
    const q = (query.get('q') || '').toLowerCase();
    return { items: Object.keys(KB).map(kbEntry).filter((d) => `${d.code} ${d.title_nl} ${d.title_en} ${d.explain_nl}`.toLowerCase().includes(q)) };
  }
  if (seg[0] === 'kb' && seg[1] === 'pid' && seg[2]) { const m = PID_META.find((x) => x.pid === Number(seg[2])); if (!m) throw new HttpErr(404, 'no_data', 'Onbekende PID.'); return m; }
  if (seg[0] === 'kb' && seg[1] === 'vin' && seg[2]) return makeVehicle().vin_info;
  if (p === '/settings') { if (method === 'PUT') { Object.assign(S.settings, body); if ('sgw' in body) S.sgw = { state: body.sgw }; pushState(); } return S.settings; }
  if (method === 'GET' && p === '/log') return { lines: LOG.slice(-(Number(query.get('n')) || 200)) };
  throw new HttpErr(404, 'bad_request', 'Onbekend API-pad.');
}
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const mockCtx = { S, now, r1, car, emit, pushState, runJob, wait, HttpErr, need, Q };
routeV2 = installV2(mockCtx);
routeV3Shell = installV3Shell({ ...mockCtx, routeV2: (...a) => routeV2(...a) });
// Optional demo backend of the UI-FEATURES screens; a missing file must not stop the demo (dynamic import, no static dependency).
try {
  const m = await import('./mock_v3_features.js');
  const install = m.installV3Features || m.installFeatures || m.install || m.default;
  if (install) routeV3Features = install({ ...mockCtx, routeV2: (...a) => routeV2(...a) }) || routeV3Features;
} catch (e) { console.debug('geen mock_v3_features', e && e.message); }
// v3.1: demo routes per role. A missing or broken file only loses its own demo routes (dynamic import, no static dependency).
for (const role of ['a', 'b', 'c']) {
  try {
    const m = await import(`./mock_v31_${role}.js`);
    const install = m.install || m.default;
    const fn = install && install({ ...mockCtx, routeV2: (...a) => routeV2(...a) });
    if (typeof fn === 'function') routesV31.push(fn);
  } catch (e) { console.debug(`geen mock_v31_${role}`, e && e.message); }
}

// v3.2: demo routes for the track screens (route drawing, MoTeC file). Consulted FIRST: they answer only their own paths.
for (const role of ['t', 'v', 'c', 's']) {
  try {
    const m = await import(`./mock_v32_${role}.js`);
    const install = m.install || m.default;
    const fn = install && install({ ...mockCtx, routeV2: (...a) => routeV2(...a) });
    if (typeof fn === 'function') routesV31.unshift(fn);
  } catch (e) { console.debug(`geen mock_v32_${role}`, e && e.message); }
}

// v6: the workbench (docs/V6.md): status bar + UDS log (shell), topology/modules/recipes/runs (screens), learn/replace/report/displays
// (tools). Each answers only its own /api/v6/* paths and is consulted before the older demo routes; a missing file loses only its demo.
for (const area of ['shell', '', 'tools']) {
  const file = `./mock_v6${area ? `_${area}` : ''}.js`;
  try {
    const m = await import(file);
    const install = m.install || m.default;
    const fn = install && install({ ...mockCtx, routeV2: (...a) => routeV2(...a) });
    if (typeof fn === 'function') {
      routesV31.unshift((method, p, seg, body, query) => (p.startsWith('/v6/') || p === '/v6' ? fn(method, p, seg, body, query) : undefined));
    }
  } catch (e) { console.debug(`geen ${file}`, e && e.message); }
}

// v4: Tunen (docs/V4.md): a simulated ECU with tables, logs and a flash. Answers only /api/tune/*; a missing file loses only this screen's demo.
try {
  const m = await import('./mock_tune.js');
  const fn = m.install({ ...mockCtx, routeV2: (...a) => routeV2(...a) });
  if (typeof fn === 'function') routesV31.unshift(fn);
} catch (e) { console.debug('geen mock_tune', e && e.message); }

// v5: the pro parts of Tunen (docs/V5.md), one demo file per area. Consulted BEFORE mock_tune (that one answers 404 on an unknown
// /tune/* path). Their routes read the query as an object (q.customer) or with q.get(): both work. A missing file loses only its demo.
for (const area of ['firsttest', 'mapfind', 'editor', 'formats', 'checksums', 'sensors', 'discover', 'workshop', 'extwrite', 'ownread']) {
  try {
    const m = await import(`./mock_pro_${area}.js`);
    const fn = m.install({ ...mockCtx, routeV2: (...a) => routeV2(...a) });
    if (typeof fn === 'function') {
      routesV31.unshift((method, p, seg, body, query) => {
        const q = query instanceof URLSearchParams ? Object.assign(Object.fromEntries(query), { get: (k) => query.get(k) }) : (query || {});
        return fn(method, p, seg, body, q);
      });
    }
  } catch (e) { console.debug(`geen mock_pro_${area}`, e && e.message); }
}

// v7: kilometerstand-check, bandenspanning, recepten delen, eigen methode, rijkritisch coderen, checksum zoeken, PDF. Consulted before the older routes.
try {
  const m = await import('./mock_v7.js');
  const fn = m.install({ ...mockCtx, routeV2: (...a) => routeV2(...a) });
  if (typeof fn === 'function') routesV31.unshift((method, p, seg, body, query) => fn(method, p, seg, body, query));
} catch (e) { console.debug('geen mock_v7', e && e.message); }

// Deel wat werkt (testrapport, recept insturen, recepten van de gemeenschap). Consulted before the older routes.
try {
  const m = await import('./mock_v7_community.js');
  const fn = m.install({ ...mockCtx });
  if (typeof fn === 'function') routesV31.unshift((method, p, seg, body, query) => fn(method, p, seg, body, query));
} catch (e) { console.debug('geen mock_v7_community', e && e.message); }

// v8 and v9: recorded answers of the real program on the simulated car. Last in the row: a demo file of an area itself may answer first.
try {
  const m = await import('./mock_v8.js');
  const fn = m.install({ ...mockCtx });
  routesV31.push((method, p, seg) => fn(method, p, seg));
} catch (e) { console.debug('geen mock_v8', e && e.message); }

const realFetch = window.fetch.bind(window);
window.fetch = async (input, init = {}) => {
  const url = new URL(typeof input === 'string' ? input : input.url, location.href);
  if (url.origin !== location.origin || !url.pathname.startsWith('/api/')) return realFetch(input, init);
  const method = (init.method || 'GET').toUpperCase();
  let body = {};
  if (init.body instanceof FormData) body = init.body;
  else if (typeof init.body === 'string' && init.body) { try { body = JSON.parse(init.body); } catch { body = {}; } }
  await wait(60 + rnd() * 140);
  if (init.signal && init.signal.aborted) throw new DOMException('Aborted', 'AbortError');
  try {
    const out = await route(method, url.pathname, url.searchParams, body);
    if (out instanceof Response) return out;
    return new Response(JSON.stringify(out ?? null), { status: 200, headers: { 'Content-Type': 'application/json' } });
  } catch (e) {
    if (!(e instanceof HttpErr)) { console.error('mock route fout', e); return new Response(JSON.stringify({ error: 'Interne fout in de demo-server.', code: 'internal' }), { status: 500 }); }
    return new Response(JSON.stringify({ error: e.message, code: e.code, ...(e.extra || {}) }), { status: e.status, headers: { 'Content-Type': 'application/json' } });
  }
};

class MockSocket {
  constructor(url) {
    this.url = url; this.readyState = 0; this._l = { open: [], message: [], close: [], error: [] };
    this.onopen = this.onmessage = this.onclose = this.onerror = null;
    setTimeout(() => {
      this.readyState = 1; sockets.add(this);
      this._fire('open', {});
      this._recv(JSON.stringify({ type: 'state', data: state() }));
      if (S.live.running) { const t = now(); for (let k = 40; k >= 1; k--) this._recv(JSON.stringify({ type: 'live', data: { t: t - k * 0.25, values: valuesFor(S.live.pids, t - k * 0.25) } })); }
    }, 80);
  }
  _fire(type, ev) { const h = this['on' + type]; if (h) h(ev); for (const f of this._l[type]) f(ev); }
  _recv(data) { if (this.readyState === 1) this._fire('message', { data }); }
  addEventListener(t, f) { (this._l[t] || (this._l[t] = [])).push(f); }
  removeEventListener(t, f) { this._l[t] = (this._l[t] || []).filter((x) => x !== f); }
  send(str) { try { const m = JSON.parse(str); if (m.type === 'ping') setTimeout(() => this._recv('{"type":"pong"}'), 10); } catch (e) { console.warn('mock ws', e); } }
  close() { if (this.readyState === 3) return; this.readyState = 3; sockets.delete(this); setTimeout(() => this._fire('close', { code: 1000 }), 0); }
}
const RealWS = window.WebSocket;
window.WebSocket = function (url, proto) {
  if (String(url).includes('/api/ws')) return new MockSocket(url);
  return new RealWS(url, proto);
};
window.WebSocket.CONNECTING = 0; window.WebSocket.OPEN = 1; window.WebSocket.CLOSING = 2; window.WebSocket.CLOSED = 3;

// Pre-fill a few seconds of CAN and live history so screenshots look alive immediately.
if (S.monitor.running) for (let i = 0; i < 12; i++) canTick(now() - (12 - i) * 0.15);
console.info('AutoCAN demo-modus: nepgegevens, geen echte auto.');
