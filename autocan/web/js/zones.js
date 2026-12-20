// The data layer of the car picture (carviz.js) and its side panel: which part of the car is which zone, which fault code belongs where,
// what we know about each zone right now, and where the buttons of the panel lead.
//
// Pure functions first (zoneOfCode, zoneOfModule, buildZoneStates, liveFrom, linksFor: no browser, testable in node), the hook
// useZoneStates() last. Unknown stays unknown: a zone is only 'ok' when something we really read says so, never because nothing is known.
//
// Sources for the code ranges (comments below name the range they follow):
//  * SAE J2012 / ISO 15031-6 "DTC definition": letter P/C/B/U (powertrain, chassis, body, network), 2nd digit 0 = standard (SAE), 1 = maker,
//    2 = standard (P2: SAE; C2/B2: maker), 3 = P3 maker/SAE mix; P00-P09 sub-systems as listed on Wikipedia "OBD-II trouble codes"
//    (https://en.wikipedia.org/wiki/OBD-II_PIDs#Mode_03 and https://en.wikipedia.org/wiki/On-board_diagnostics#EOBD_fault_codes) and
//    the code tables in the repository's own KB (autocan/kb/dtc.py, SAE generic list).
//  * Chassis C0xxx (wheel speed, steering position, TPMS): the SAE J2012 generic chassis list (C0031-C0050 wheel speed, C0450-C0499
//    steering, C0710-C0719 steering position, C0750-C0775 tyre pressure).
//  * Zones are generic for every make; a make-specific code only follows its range as a best guess, which the text of the panel says.
import { useState, useEffect } from './lib.js';
import { useStore } from './store.js';
import * as API from './api.js';
import { appState, vehicle, dtcStore, signalsTick, liveTick, liveSeries, freshSignal, signals, refreshDtcs } from './api.js';
import { useBattery } from './battery.js';
import { useAssessor, situationFrom } from './widgets.js';
import { NAMES } from './names.js';
import { t, tn } from './i18n.js';
import { tx } from './i18n-data.js';

// ---------------------------------------------------------------- the zones
const SAFE_NOTE = 'Alleen om te bekijken: AutoCAN wijzigt of codeert hier niets.';

/**
 * safety: view-only zone (docs/V3.md: never writing or coding for brakes, steering, engine, gearbox, airbags, driver assist; the exhaust
 * is view-only too, because changing it touches emissions and the car inspection).
 * fnWords / scriptWords / valueWords: search words for Functies, the script Bibliotheek and Alle waarden. Only words that find something
 * there; an empty list means that place has nothing for this zone.
 */
export const ZONES = tx([
  { id: 'motor', name: 'Motor', safety: true,
    explain: 'De motor en de computer die hem aanstuurt. Foutcodes over ontsteking, luchtaanvoer en de temperatuur van de motor horen hier.',
    fnWords: [], scriptWords: ['motor'], valueWords: ['motor'] },
  { id: 'versnellingsbak', name: 'Versnellingsbak', safety: true,
    explain: 'Brengt het vermogen van de motor naar de wielen. Een automaat heeft een eigen computer die de schakelmomenten bepaalt.',
    fnWords: [], scriptWords: [], valueWords: ['versnelling'] },
  { id: 'uitlaat', name: 'Uitlaat', safety: true,
    explain: 'Voert de uitlaatgassen af en maakt ze schoner met onder meer de katalysator en lambdasondes. Alleen bekijken: wijzigen raakt de uitstoot en de keuring.',
    fnWords: [], scriptWords: ['katalysator'], valueWords: ['uitlaat'] },
  { id: 'brandstof', name: 'Brandstof', safety: false,
    explain: 'De tank, de pomp en de leidingen die brandstof naar de motor brengen. Hier hoort ook het systeem dat tankdampen opvangt.',
    fnWords: ['brandstof'], scriptWords: ['brandstof'], valueWords: ['brandstof'] },
  { id: 'accu', name: NAMES.accu, safety: false,
    explain: 'De 12 volt accu geeft stroom aan alles in de auto. De dynamo laadt hem op terwijl de motor draait.',
    fnWords: ['accu'], scriptWords: ['accu'], valueWords: ['accu'] },
  { id: 'wielen', name: 'Wielen', safety: false,
    explain: 'De vier wielen met banden. Hier horen de bandenspanning en de snelheid van de wielen bij.',
    fnWords: ['banden'], scriptWords: ['banden'], valueWords: ['snelheid'] },
  { id: 'remmen', name: 'Remmen', safety: true,
    explain: 'De remschijven en remklauwen in de wielen, met de computer voor ABS en stabiliteitscontrole. Alleen bekijken.',
    fnWords: [], scriptWords: [], valueWords: ['rem'] },
  { id: 'stuur', name: 'Stuur', safety: true,
    explain: 'Het stuurwiel en de stuurbekrachtiging die het sturen lichter maakt. Alleen bekijken.',
    fnWords: [], scriptWords: [], valueWords: ['stuur'] },
  { id: 'verlichting', name: 'Verlichting', safety: false,
    explain: 'De koplampen, achterlichten en knipperlichten. Het zijn ook de lampen die tonen dat je achteruit rijdt of remt.',
    fnWords: ['licht'], scriptWords: ['licht'], valueWords: ['licht'] },
  { id: 'spiegels', name: 'Spiegels', safety: false,
    explain: 'De twee buitenspiegels. Veel auto’s klappen ze elektrisch in of kantelen ze omlaag bij achteruit rijden.',
    fnWords: ['spiegel'], scriptWords: ['spiegels'], valueWords: [] },
  { id: 'deuren', name: 'Deuren', safety: false,
    explain: 'De vier deuren en de kofferklep, met sloten en ruiten. De carrosseriecomputer (BCM) stuurt dit aan.',
    fnWords: ['deur'], scriptWords: [], valueWords: ['deur'] },
  { id: 'interieur', name: 'Interieur', safety: false,
    explain: 'Het dashboard met het instrumentenpaneel, de schermen en de meldingen die je als bestuurder ziet.',
    fnWords: ['paneel'], scriptWords: [], valueWords: ['kilometerstand'] },
  { id: 'klimaat', name: 'Klimaat', safety: false,
    explain: 'De airco en de verwarming met de ventilatie onder het dashboard. Ze houden de temperatuur in de auto aangenaam.',
    fnWords: ['klimaat'], scriptWords: ['airco'], valueWords: ['buitentemperatuur'] },
  { id: 'rijhulp', name: 'Rijhulp', safety: true,
    explain: 'De camera achter de voorruit en de radar in de bumper helpen bij cruise control, rijstrookhulp en noodremmen. Alleen bekijken.',
    fnWords: [], scriptWords: [], valueWords: [] },
  { id: 'airbags', name: 'Airbags', safety: true,
    explain: 'De airbags en gordelspanners beschermen je bij een botsing. Alleen bekijken: hier verandert AutoCAN nooit iets.',
    fnWords: [], scriptWords: [], valueWords: [] },
  { id: 'netwerk', name: 'Netwerk', safety: false,
    explain: 'De computers in je auto praten met elkaar over een gedeelde datalijn (CAN). Een fout hier betekent vaak dat een module niet meer antwoordt.',
    fnWords: [], scriptWords: [], valueWords: [] },
  { id: 'obd', name: 'OBD-poort', safety: false,
    explain: 'De diagnosepoort onder het dashboard aan de bestuurderskant. Hier steek je de adapter in waarmee AutoCAN je auto leest.',
    fnWords: [], scriptWords: [], valueWords: [] },
], ['fnWords', 'scriptWords', 'valueWords']);
export const ZONE_ORDER = ZONES.map((z) => z.id);
export const zoneById = (id) => ZONES.find((z) => z.id === id) || null;
export const zoneName = (id) => (zoneById(id) || {}).name || '';
export const isSafetyZone = (id) => !!(zoneById(id) || {}).safety;

// ---------------------------------------------------------------- code -> zone
// Words in a code's description (Dutch or English) or in a module name. Order matters: the first group that matches wins.
const KEYWORDS = [
  ['airbags', /airbag|\bsrs\b|restraint|gordel|seat ?belt|pretension|\borc\b/i],
  ['spiegels', /spiegel|mirror/i],
  ['wielen', /\btpms\b|\btire\b|\btyre\b|\bbanden?\b|bandenspanning|tyre pressure/i],
  ['stuur', /steering|\bstuur|stuurhoek|\beps\b|power steer/i],
  ['remmen', /\bbrake|\brem(men|pedaal|schijf)?\b|\babs\b|\besc\b|\besp\b|wheel speed|wielsnelheid|traction|\bebcm\b/i],
  ['rijhulp', /radar|camera|lidar|lane (keep|assist|departure)|rijstrook|\badas\b|cruise|collision|parkeerhulp|park(ing)? (aid|assist)|blind spot|front assist|\bpdc\b/i],
  ['versnellingsbak', /transmission|gearbox|versnelling|\bclutch|koppeling|shift|\btcm\b|\btcu\b|\bdsg\b/i],
  ['klimaat', /hvac|climate|klimaat|air ?con|\bairco|\ba\/c\b|blower|heater|verwarming|ventilat/i],
  ['deuren', /\bdoors?\b|\bdeur|tailgate|trunk|\bboot\b|kofferklep|central lock|centrale vergrendeling|\block|\bslot|window|\bruit|\braam|sunroof|schuifdak|\bhood\b|motorkap|\bbcm\b|carrosserie|\bbody\b/i],
  ['verlichting', /head ?lamp|head ?light|tail ?light|brake light|\blamp|\blicht|\blight\b|\bbulb|\bbeam|koplamp|dimlicht|achterlicht|knipper|turn signal|\bled\b/i],
  ['interieur', /instrument|cluster|dashboard|\bdisplay|gauge|odometer|buzzer|chime|\bseat\b|\bstoel|\bipc\b|paneel/i],
  ['accu', /battery|\baccu|alternator|dynamo|generator|charging|system voltage|\bbms\b|dc.?dc/i],
  ['brandstof', /\bfuel|brandstof|\btank|evap|injection pump|inspuitpomp/i],
  ['uitlaat', /exhaust|catalyst|katalysator|lambda|o2 sensor|oxygen|zuurstof|\begr\b|\bdpf\b|particulate|roetfilter|\bnox\b|adblue/i],
  ['motor', /engine|\bmotor|ignition|misfire|cylinder|injector|throttle|\bcoolant|koelvloeistof|\becm\b|\bpcm\b|\bdme\b/i],
  ['netwerk', /\bcan\b|network|netwerk|\bbus\b|communication|communicatie|gateway|\bsgw\b|\bu-?code\b/i],
];
const textZone = (text) => {
  const t = String(text || '');
  if (!t) return null;
  for (const [zone, re] of KEYWORDS) if (re.test(t)) return zone;
  return null;
};

// Module names: what the module is, not what it reports. 'BCM' / 'Body' / 'Carrosserie' is the door and body computer.
const MODULES = [
  ['airbags', /airbag|\bsrs\b|restraint|\borc\b/i],
  ['remmen', /\babs\b|\besc\b|\besp\b|\bvdc\b|\bebcm\b|brake|\brem(men)?\b/i],
  ['stuur', /\beps\b|steering|\bstuur/i],
  ['versnellingsbak', /\btcm\b|\btcu\b|transmission|gearbox|versnellingsbak|\bdsg\b/i],
  ['rijhulp', /radar|camera|\badas\b|lidar|lane|\bacc\b|cruise|rijhulp|park(ing)? (aid|assist)|parkeerhulp|\bpdc\b|front assist/i],
  ['klimaat', /hvac|climate|klimaat|air ?con|\bairco|\bac\b|heater|blower/i],
  ['interieur', /\bipc\b|cluster|instrument|dashboard|paneel|kombi/i],
  ['spiegels', /mirror|spiegel/i],
  ['verlichting', /\blcm\b|light|lamp|verlichting/i],
  ['wielen', /\btpms\b|\btire\b|\btyre\b|\bbanden/i],
  ['brandstof', /fuel|brandstof|\bfpcm\b/i],
  ['accu', /\bbms\b|battery|\baccu|alternator|dc.?dc/i],
  ['motor', /\becm\b|\bpcm\b|\bdme\b|\bede\b|engine|\bmotor/i],
  ['netwerk', /gateway|\bsgw\b|network|netwerk|\bgw\b/i],
  ['deuren', /\bbcm\b|\bbody\b|carrosserie|\bdoor|\bdeur|\bdcm\b|\bzone\b|central lock/i],
];
/** The zone a module (ECU name such as "ABS / ESC", "Carrosserie (BCM)", "Airbag (ORC)") belongs to, or null. */
export function zoneOfModule(name) {
  const t = String(name || '');
  if (!t) return null;
  for (const [zone, re] of MODULES) if (re.test(t)) return zone;
  return null;
}

const inRange = (n, lo, hi) => n >= lo && n <= hi;

/** P0xxx / P2xxx (standard) -> zone by sub-system (SAE J2012 ranges, see the top of this file). */
function powertrainZone(n) {
  // P00xx-P02xx: fuel and air metering and auxiliary emission controls
  if (inRange(n, 0x0087, 0x0093)) return 'brandstof';      // fuel system pressure
  if (inRange(n, 0x0130, 0x0167)) return 'uitlaat';        // oxygen (lambda) sensors and their heaters
  if (inRange(n, 0x0168, 0x0169) || inRange(n, 0x0176, 0x0194) || inRange(n, 0x01a0, 0x01ff)) return 'brandstof';   // fuel composition, fuel temperature, fuel rail pressure
  if (n === 0x0218) return 'versnellingsbak';              // transmission over temperature
  if (inRange(n, 0x0230, 0x0233) || inRange(n, 0x0251, 0x0253)) return 'brandstof';   // fuel pump circuit, injection pump
  if (n <= 0x02ff) return 'motor';                         // MAF/MAP/IAT, throttle, injectors, mixture, turbo
  if (n <= 0x03ff) return 'motor';                         // P03xx ignition system and misfire
  // P04xx: auxiliary emission controls
  if (inRange(n, 0x0480, 0x0485)) return 'motor';          // cooling fan
  if (inRange(n, 0x0440, 0x046f)) return 'brandstof';      // EVAP (P044x-P045x) and fuel level sensor (P046x)
  if (n <= 0x04ff) return 'uitlaat';                       // EGR, secondary air, catalyst, exhaust pressure
  // P05xx: vehicle speed, idle control and auxiliary inputs
  if (inRange(n, 0x0530, 0x0539)) return 'klimaat';        // A/C refrigerant pressure
  if (inRange(n, 0x0550, 0x0553)) return 'stuur';          // power steering pressure
  if (inRange(n, 0x0560, 0x0563)) return 'accu';           // system voltage
  if (inRange(n, 0x0571, 0x0573)) return 'remmen';         // brake switch
  if (inRange(n, 0x0564, 0x0599)) return 'rijhulp';        // cruise control
  if (n <= 0x05ff) return 'motor';
  // P06xx: computer and output circuits
  if (inRange(n, 0x0620, 0x0626) || inRange(n, 0x0685, 0x0689)) return 'accu';   // generator, ECM power relay
  if (inRange(n, 0x0627, 0x0629)) return 'brandstof';      // fuel pump control
  if (inRange(n, 0x0645, 0x0649)) return 'klimaat';        // A/C clutch relay
  if (inRange(n, 0x0650, 0x0654)) return 'interieur';      // warning lamp and rev counter output
  if (inRange(n, 0x0660, 0x067f)) return 'motor';          // manifold tuning valve, glow plugs
  if (n <= 0x06ff) return 'netwerk';
  // P07xx-P09xx: transmission
  if (n <= 0x09ff) return 'versnellingsbak';
  // P0Axx-P0Fxx: hybrid / EV propulsion
  if (n <= 0x0fff) return 'motor';
  // P20xx-P2xxx (standard)
  if (inRange(n, 0x2000, 0x2003) || inRange(n, 0x2030, 0x2037) || inRange(n, 0x2080, 0x20ff)) return 'uitlaat';   // NOx trap, particulate filter, exhaust temperature
  if (inRange(n, 0x2195, 0x2198) || inRange(n, 0x2200, 0x2209) || inRange(n, 0x2237, 0x22ff)) return 'uitlaat';   // oxygen and NOx sensors
  if (inRange(n, 0x2400, 0x242f) || inRange(n, 0x2450, 0x2454)) return 'brandstof';   // EVAP leak detection
  if (inRange(n, 0x2430, 0x24ff)) return 'uitlaat';        // secondary air, DPF, regeneration
  if (inRange(n, 0x2500, 0x2503)) return 'accu';           // charging system
  if (inRange(n, 0x2700, 0x28ff)) return 'versnellingsbak';   // transmission friction elements and range sensors
  return 'motor';
}

/** C0xxx (standard chassis) -> zone, or null when the code is not in a known range. */
function chassisZone(n) {
  if (inRange(n, 0x0450, 0x0499)) return 'stuur';           // steering
  if (inRange(n, 0x0710, 0x0719)) return 'stuur';           // steering position signal
  if (inRange(n, 0x0750, 0x077f)) return 'wielen';          // tyre pressure monitoring
  if (n <= 0x07ff) return 'remmen';                         // C00xx wheel speed, ABS pump and valves, traction control
  return null;
}

const CODE_RE = /^([PCBU])([0-3])([0-9A-F]{3})$/i;

/**
 * Which zone a fault code belongs to. `moduleName` (the ECU that reported it) and `text` (the description) only help where the code itself
 * does not say: make-specific codes (P1, P3, B1-B3, C1-C3) and the undefined body/chassis codes. A U code is always the network.
 * Returns null for something that is not a fault code and has no module hint either.
 */
export function zoneOfCode(code, moduleName = null, text = null) {
  const modZone = zoneOfModule(moduleName);
  const m = CODE_RE.exec(String(code || '').trim());
  if (!m) return modZone;
  const letter = m[1].toUpperCase();
  const n = parseInt(`${m[2]}${m[3]}`, 16);
  const maker = m[2] === '1' || (m[2] === '3' && letter === 'P') || ((m[2] === '2' || m[2] === '3') && letter !== 'P');
  if (letter === 'U') return 'netwerk';                     // U: network and vehicle integration
  if (letter === 'P') {
    if (maker) return modZone || textZone(text) || 'motor'; // P1xxx, P30xx-P3xxx: make specific, from the reporting module if known
    return powertrainZone(n);
  }
  if (letter === 'B') {
    if (m[2] === '0' && n <= 0x00ff) return 'airbags';      // B00xx: restraints (airbags, belt pretensioners)
    return textZone(text) || modZone || 'interieur';        // other body codes: by words, then module, else the cabin
  }
  // C: chassis
  if (!maker) {
    const z = chassisZone(n);
    if (z) return z;
  }
  return textZone(text) || modZone || 'remmen';             // an undefined chassis code is most often ABS / ESC
}

// ---------------------------------------------------------------- state helpers
const RANK = { none: 0, ok: 1, info: 2, warn: 3, crit: 4 };
const worse = (a, b) => (RANK[b] > RANK[a] ? b : a);
/** The state of one fault code from the severity the app gives it ('info' | 'let op' | 'ernstig'). An unknown severity counts as 'warn': there IS a code. */
export function stateOfSeverity(sev) {
  switch (sev) {
    case 'ernstig': case 'crit': return 'crit';
    case 'info': return 'info';
    default: return 'warn';
  }
}
const stateOfVerdict = (v) => (v === 'kritiek' ? 'crit' : v === 'afwijkend' ? 'warn' : v === 'normaal' ? 'ok' : 'none');
const stateOfLevel = (l) => (l === 'ok' || l === 'warn' || l === 'crit' || l === 'info' ? l : 'none');

const asBool = (v) => {
  if (typeof v === 'boolean') return v;
  if (typeof v === 'number' && Number.isFinite(v)) return v >= 0.5;
  if (typeof v === 'string') {
    const t = v.trim().toLowerCase();
    if (['1', 'true', 'aan', 'open', 'ja', 'on'].includes(t)) return true;
    if (['0', 'false', 'uit', 'dicht', 'gesloten', 'nee', 'off'].includes(t)) return false;
  }
  return null;
};
const asNum = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null);

// ---------------------------------------------------------------- what the car shows right now (for CarView.live)
const DOOR_KEYS = {
  lv: /(^|[._])DOOR_(FL|LF|DRIVER)$/i,
  rv: /(^|[._])DOOR_(FR|RF|PASSENGER)$/i,
  la: /(^|[._])DOOR_(RL|LR)$/i,
  ra: /(^|[._])DOOR_(RR)$/i,
  boot: /(^|[._])(TRUNK|TAILGATE|BOOT|HATCH)(_OPEN)?$/i,
};
const BEAM_KEYS = /(^|[._])(LOW_BEAM|HIGH_BEAM|DIPPED_BEAM|HEADLIGHTS?)$/i;
const REVERSE_KEYS = ['afgeleid.achteruit', 'geleerd.achteruit', 'dbc.ENGINE_1.REVERSE'];
const REVERSE_LIGHT = /(^|[._])REVERSE_LIGHT$/i;

/**
 * The live object for CarView. `read(keys)` returns the freshest value among the signal keys (or null: absent or old), `find(regex)` the
 * known signal keys that match. Anything that is not known stays null; a car that is not connected reads nothing.
 */
export function liveFrom({ connected, read, find }) {
  const live = { connected: !!connected, moving: false, speed: null, rpm: null, gear: null, doors: null, lights: null, reverse: null };
  if (!connected) return live;
  live.speed = asNum(read(['speed']));
  live.rpm = asNum(read(['rpm']));
  live.moving = live.speed != null && live.speed > 1;
  const reverseKnown = [...REVERSE_KEYS, ...find(REVERSE_LIGHT)].map((k) => asBool(read([k]))).find((b) => b != null);
  live.reverse = reverseKnown == null ? null : reverseKnown;
  const gear = read(['afgeleid.versnelling']);
  if (live.reverse === true) live.gear = 'R';
  else if (typeof gear === 'number' && Number.isFinite(gear)) live.gear = String(Math.round(gear));
  else if (typeof gear === 'string' && gear.trim()) live.gear = gear.trim();
  const doors = {};
  let anyDoor = false;
  for (const [id, re] of Object.entries(DOOR_KEYS)) {
    const b = find(re).map((k) => asBool(read([k]))).find((x) => x != null);
    doors[id] = b == null ? null : b;
    if (b != null) anyDoor = true;
  }
  live.doors = anyDoor ? doors : null;
  const beams = find(BEAM_KEYS).map((k) => asBool(read([k]))).filter((x) => x != null);
  live.lights = beams.length ? beams.some(Boolean) : null;
  return live;
}

// ---------------------------------------------------------------- the states and details per zone
/**
 * Pure: turn what is known into {zones, details, live}.
 *  dtcs      list of {code, title_nl, title_en, severity, ecu} or null (not read yet)
 *  ecus      names of the modules the scan found (strings)
 *  readings  [{zone, label, value, unit, state: 'ok'|'warn'|'crit'|'info'|'none', decisive?, note?}]; only a decisive 'ok' makes a zone 'ok'
 *  mil       the motorlampje is on (true / false / null = unknown)
 *  conn      {state, adapter} from appState
 *  live      liveFrom() result
 */
export function buildZoneStates({ dtcs = null, ecus = [], readings = [], mil = null, conn = null, live = null, scanned = false } = {}) {
  const details = {}, zones = {}, codeLevel = {}, readLevel = {};
  for (const id of ZONE_ORDER) { details[id] = { codes: [], values: [], notes: [] }; codeLevel[id] = 'none'; readLevel[id] = 'none'; }
  const connected = !!(conn && conn.state === 'connected');
  const unplaced = [];

  // fault codes: one entry per code and zone, the worst severity wins
  const read = Array.isArray(dtcs);
  if (read) {
    const seen = new Map();
    for (const d of dtcs) {
      if (!d || !d.code) continue;
      const z = zoneOfCode(d.code, d.ecu, d.title_nl || d.title_en);
      if (!z) { unplaced.push(d.code); continue; }
      const key = `${z}|${d.code}`;
      const level = stateOfSeverity(d.severity);
      const prev = seen.get(key);
      if (prev) { if (RANK[level] > RANK[prev.level]) { prev.level = level; prev.severity = d.severity; } continue; }
      const item = { code: d.code, text: d.title_nl || d.title_en || 'Geen omschrijving bekend', severity: d.severity || null, level, module: d.ecu || null };
      seen.set(key, item);
      details[z].codes.push(item);
    }
    for (const id of ZONE_ORDER) {
      details[id].codes.sort((a, b) => RANK[b.level] - RANK[a.level] || a.code.localeCompare(b.code));
      for (const c of details[id].codes) codeLevel[id] = worse(codeLevel[id], c.level);
    }
  }

  // readings (live values, the battery)
  const decisiveOk = new Set();
  for (const r of readings) {
    if (!r || !details[r.zone]) continue;
    details[r.zone].values.push({ label: r.label, value: r.value, unit: r.unit || '', state: r.state || 'none' });
    if (r.note) details[r.zone].notes.push(r.note);
    const st = r.state || 'none';
    if (st === 'warn' || st === 'crit' || st === 'info') readLevel[r.zone] = worse(readLevel[r.zone], st);
    else if (st === 'ok' && r.decisive) decisiveOk.add(r.zone);
  }

  // which zones the last scan really covered: the standard OBD-II read covers the engine, exhaust and fuel system; every module found covers its zone
  const covered = new Set();
  if (read && (scanned || connected)) {
    ['motor', 'uitlaat', 'brandstof'].forEach((z) => covered.add(z));
    for (const name of ecus) { const z = zoneOfModule(name); if (z) covered.add(z); }
    if (ecus.length) covered.add('netwerk');
  }

  for (const id of ZONE_ORDER) {
    let state = worse(codeLevel[id], readLevel[id]);
    if (state === 'none' || state === 'ok') state = covered.has(id) || decisiveOk.has(id) ? 'ok' : 'none';
    zones[id] = { state, count: details[id].codes.length };
  }

  // the motorlampje: a fact of the car, also without a readable code
  if (mil === true) {
    zones.motor.state = worse(zones.motor.state, 'warn');
    details.motor.notes.push(details.motor.codes.length ? t('Het motorlampje brandt.') : t('Het motorlampje brandt, maar er is geen foutcode die zegt waarom.'));
  }

  // doors, lights, reverse (only what the car really reports)
  if (live && live.doors) {
    const names = { lv: t('Deur links voor'), rv: t('Deur rechts voor'), la: t('Deur links achter'), ra: t('Deur rechts achter'), boot: t('Kofferklep') };
    let open = false;
    for (const [k, label] of Object.entries(names)) {
      if (live.doors[k] == null) continue;
      details.deuren.values.push({ label, value: live.doors[k] ? t('open') : t('dicht'), unit: '', state: live.doors[k] ? (live.moving ? 'warn' : 'info') : 'ok' });
      if (live.doors[k]) open = true;
    }
    if (open) {
      zones.deuren.state = worse(zones.deuren.state, live.moving ? 'warn' : 'info');
      details.deuren.notes.push(live.moving ? t('Een deur of de kofferklep staat open terwijl de auto rijdt.') : t('Een deur of de kofferklep staat open.'));
    }
  }
  if (live && live.lights != null) details.verlichting.values.push({ label: t('Koplampen'), value: live.lights ? t('aan') : t('uit'), unit: '', state: 'none' });
  if (live && live.reverse != null) details.verlichting.values.push({ label: t('Achteruit'), value: live.reverse ? t('ja') : t('nee'), unit: '', state: 'none' });

  // network and OBD port
  if (ecus.length) details.netwerk.values.push({ label: t('Modules gevonden'), value: ecus.length, unit: '', state: 'none' });
  const cs = conn && conn.state;
  const adapterName = conn && conn.adapter && (conn.adapter.name || conn.adapter.label || conn.adapter.id);
  details.obd.values.push({ label: t('Verbinding'), value: cs === 'connected' ? t('verbonden') : cs === 'connecting' ? t('bezig met verbinden') : cs === 'error' ? t('mislukt') : t('niet verbonden'), unit: '', state: 'none' });
  if (adapterName) details.obd.values.push({ label: t('Adapter'), value: String(adapterName), unit: '', state: 'none' });
  zones.obd = { state: cs === 'connected' ? 'ok' : cs === 'connecting' ? 'info' : cs === 'error' ? 'warn' : 'none', count: 0 };
  if (unplaced.length) details.obd.notes.push(t('Deze foutcodes konden niet bij een onderdeel gezet worden: {codes}.', { codes: [...new Set(unplaced)].join(', ') }));

  // plain notes, per zone
  for (const id of ZONE_ORDER) {
    const z = zoneById(id), d = details[id], s = zones[id];
    const first = [];
    if (id === 'obd') {
      first.push(cs === 'connected' ? t('De adapter is verbonden met je auto.') : t('Er is geen adapter verbonden. Steek de adapter in de OBD-poort en ga naar Verbinden.'));
    } else if (s.count > 0) {
      first.push(tn('{n} foutcode gevonden in dit onderdeel.', '{n} foutcodes gevonden in dit onderdeel.', s.count));
    } else if (s.state === 'ok') {
      first.push(['motor', 'uitlaat', 'brandstof'].includes(id) && !ecus.length ? t('De standaard motorcodes (OBD-II) zijn gelezen en er staat niets in.') : id === 'accu' ? t('De spanning van de accu is goed.') : t('Geen foutcodes gevonden in de laatste scan.'));
    } else if (s.state === 'none') {
      first.push(connected ? t('Hier weten we nog niets van. Doe een scan om dit onderdeel te controleren.') : t('Nog onbekend: er is geen verbonden auto. AutoCAN verzint niets.'));
    }
    if (z.safety) first.push(t(SAFE_NOTE));
    d.notes = [...first, ...d.notes];
  }
  return { zones, details, live: live || liveFrom({ connected: false, read: () => null, find: () => [] }) };
}

// ---------------------------------------------------------------- the links of the panel
const enc = encodeURIComponent;
/**
 * Where the buttons of the panel lead. Only links that make sense: no Functies for a view-only zone, never Coderen,
 * only values when the zone has any. `ctx`: {details} (one entry of useZoneStates().details) or {codeCount, valueCount}.
 */
export function linksFor(zoneId, ctx = {}) {
  const z = zoneById(zoneId);
  if (!z) return [];
  const det = ctx.details || null;
  const codeCount = ctx.codeCount != null ? ctx.codeCount : det ? det.codes.length : null;
  const valueCount = ctx.valueCount != null ? ctx.valueCount : det ? det.values.length : null;
  const out = [];
  if (z.id === 'obd') {
    out.push({ label: t(NAMES.verbinden), href: '#connect?tab=verbinden' });
    out.push({ label: t(NAMES.adapterTesten), href: '#connect?tab=test' });
    return out;
  }
  out.push({ label: t('Foutcodes van dit onderdeel{n}', { n: codeCount ? ` (${codeCount})` : '' }), href: `#dtc?zone=${enc(z.id)}` });
  if (!z.safety && z.fnWords.length) out.push({ label: t('Functies voor dit onderdeel'), href: `#functions?q=${enc(z.fnWords[0])}` });
  if (z.scriptWords.length) out.push({ label: t('Scripts voor dit onderdeel'), href: `#scripts?tab=bibliotheek&q=${enc(z.scriptWords[0])}` });
  if (z.valueWords.length && valueCount !== 0) out.push({ label: t('Waarden van dit onderdeel'), href: `#dash?tab=waarden&q=${enc(z.valueWords[0])}` });
  return out;
}

// ---------------------------------------------------------------- the browser side: read the stores
// What to read per zone. `assess`: let the app's one judgement (widgets.js assessor) decide the state. Values that are not known are left out.
const READ_SPECS = [
  { zone: 'motor', label: 'Koelvloeistof', keys: ['coolant_temp'], pid: 0x05, unit: '°C', assess: true },
  { zone: 'motor', label: 'Olietemperatuur', keys: ['oil_temp'], pid: 0x5c, unit: '°C', assess: true },
  { zone: 'motor', label: 'Toerental', keys: ['rpm'], pid: 0x0c, unit: 'tpm' },
  { zone: 'motor', label: 'Motorbelasting', keys: ['engine_load'], pid: 0x04, unit: '%' },
  { zone: 'versnellingsbak', label: 'Versnelling', keys: ['afgeleid.versnelling'], unit: '' },
  { zone: 'uitlaat', label: 'Lambda', keys: ['afgeleid.lambda'], unit: '' },
  { zone: 'uitlaat', label: 'Uitlaattemperatuur', keys: ['egt_b1'], pid: 0x78, unit: '°C' },
  { zone: 'brandstof', label: 'Brandstofpeil', keys: ['fuel_level'], pid: 0x2f, unit: '%', assess: true },
  { zone: 'brandstof', label: 'Verbruik', keys: ['afgeleid.verbruik_l100'], unit: 'L/100 km' },
  { zone: 'wielen', label: 'Snelheid', keys: ['speed'], pid: 0x0d, unit: 'km/u' },
  { zone: 'klimaat', label: 'Buitentemperatuur', keys: ['ambient_temp'], pid: 0x46, unit: '°C' },
  { zone: 'interieur', label: 'Kilometerstand', keys: ['odometer'], pid: 0xa6, unit: 'km' },
  { zone: 'stuur', label: 'Stuurhoek', keys: ['dbc.EPS_1.STEERING_ANGLE'], unit: '°' },
  { zone: 'remmen', label: 'Rempedaal', keys: ['dbc.ABS_3.BRAKE_PEDAL_SWITCH'], bool: ['ingetrapt', 'los'] },
];
const LIVE_FRESH_S = 5;

/** The freshest value among `keys`: the signal bus first (freshSignal), then the live series. null = unknown (absent or old). */
function readNow(keys) {
  const s = freshSignal(keys, LIVE_FRESH_S);
  if (s && s.v != null) return { v: s.v, unit: s.u || '' };
  if (API.liveLastRx && Date.now() / 1000 - API.liveLastRx <= LIVE_FRESH_S) {
    for (const k of keys) {
      const x = liveSeries.get(k);
      if (x && x.last && x.last.ok !== false && x.last.value != null && typeof x.last.value === 'number') return { v: x.last.value, unit: x.last.unit || '', pid: x.last.pid };
    }
  }
  return null;
}
const readValue = (keys) => { const r = readNow(keys); return r ? r.v : null; };
const findKeys = (re) => [...signals.keys()].filter((k) => re.test(k));

/** Hook: {zones, details, live} for the car picture and its panel, from the shared stores. Re-renders about twice a second at most. */
export function useZoneStates() {
  const s = useStore(appState);
  const v = useStore(vehicle);
  const st = useStore(dtcStore);
  useStore(signalsTick, () => Math.floor(Date.now() / 500));
  useStore(liveTick, () => Math.floor(Date.now() / 500));
  const batt = useBattery();
  const assessor = useAssessor();
  const connected = !!(s && s.conn && s.conn.state === 'connected');
  const [, tick] = useState(0);
  useEffect(() => {   // a value that stops arriving must fall back to unknown even when no message comes in
    if (!connected) return undefined;
    const id = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(id);
  }, [connected]);
  useEffect(() => { if (connected && st.dtcs == null && !st.loading) refreshDtcs(); }, [connected]);

  const live = liveFrom({ connected, read: readValue, find: findKeys });
  const situation = situationFrom((pid) => readValue({ 0x0c: ['rpm'], 0x0d: ['speed'], 0x05: ['coolant_temp'], 0x1f: ['run_time'] }[pid] || []));
  const readings = [];
  for (const spec of READ_SPECS) {
    const r = readNow(spec.keys);
    if (!r) continue;
    let value = r.v, state = 'none';
    if (spec.bool) { const b = asBool(r.v); if (b == null) continue; value = t(b ? spec.bool[0] : spec.bool[1]); }
    else if (typeof r.v === 'number') value = Math.round(r.v * 100) / 100;
    if (spec.assess && typeof r.v === 'number') {
      try { state = stateOfVerdict(assessor.assess(spec.keys[0], spec.pid != null ? spec.pid : r.pid, r.v, situation).verdict); }
      catch (e) { console.debug('waarde beoordelen', spec.keys[0], e.message); }
    }
    readings.push({ zone: spec.zone, label: t(spec.label), value, unit: r.unit || spec.unit || '', state });
  }
  if (batt && batt.v != null) {
    readings.push({ zone: 'accu', label: t(NAMES.accu), value: Math.round(batt.v * 10) / 10, unit: 'V', state: stateOfLevel(batt.level), decisive: true,
      note: batt.source === 'scan' ? t('De spanning komt van de laatste scan.') : null });
  }
  return buildZoneStates({ dtcs: st.dtcs, ecus: ((v && v.ecus) || []).map((e) => e && e.name).filter(Boolean), readings,
    mil: v && v.mil != null ? !!v.mil : null, conn: s && s.conn, live, scanned: !!v });
}
