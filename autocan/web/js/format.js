// Formatting helpers and Dutch (nl-BE) texts shared by all screens.
import { t } from './i18n.js';
import { tx, localeTag } from './i18n-data.js';

export const DASH = '—';

export function num(v, digits = 0) {
  if (v == null || typeof v !== 'number' || !Number.isFinite(v)) return DASH;
  return v.toLocaleString(localeTag(), { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
/** Pick a sensible number of decimals for a live value. */
export function autoNum(v) {
  if (typeof v !== 'number' || !Number.isFinite(v)) return v == null ? DASH : String(v);
  const a = Math.abs(v);
  return num(v, a >= 100 || Number.isInteger(v) ? 0 : a >= 10 ? 1 : 2);
}
export function hexId(id, extended) {
  if (id == null || typeof id !== 'number') return DASH;
  return id.toString(16).toUpperCase().padStart(extended ? 8 : 3, '0');
}
export function hexBytes(hex) {
  if (!hex) return '';
  return hex.toUpperCase().match(/.{1,2}/g).join(' ');
}
export function bytesText(n) {
  if (n == null || !Number.isFinite(n)) return DASH;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${num(n / 1024, 1)} kB`;
  return `${num(n / 1024 / 1024, 1)} MB`;
}
export function durText(s) {
  if (s == null || !Number.isFinite(s)) return DASH;
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  if (h) return t('{h} u {m} min', { h, m: String(m).padStart(2, '0') });
  if (m) return t('{m} min {s} s', { m, s: String(r).padStart(2, '0') });
  return t('{s} s', { s: r });
}
/** Running time as m:ss or h:mm:ss. */
export function elapsedClock(sec) {
  if (sec == null || !Number.isFinite(sec)) return DASH;
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), r = sec % 60;
  const p = (n) => String(n).padStart(2, '0');
  return h ? `${h}:${p(m)}:${p(r)}` : `${m}:${p(r)}`;
}
export function clock(ts) {
  if (!ts) return DASH;
  return new Date(ts * 1000).toLocaleTimeString(localeTag(), { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}
export function clockMs(ts) {
  if (!ts) return DASH;
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString(localeTag(), { hour: '2-digit', minute: '2-digit', second: '2-digit' }) + '.' + String(d.getMilliseconds()).padStart(3, '0');
}
export function dateTime(ts) {
  if (!ts) return DASH;
  return new Date(ts * 1000).toLocaleString(localeTag(), { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}
export function ago(ts) {
  if (!ts) return DASH;
  const s = Date.now() / 1000 - ts;
  if (s < 45) return t('zonet');
  if (s < 3600) return t('{n} min geleden', { n: Math.round(s / 60) });
  if (s < 86400) return t('{n} u geleden', { n: Math.round(s / 3600) });
  return dateTime(ts);
}

// ---------------------------------------------------------------- levels
/** Map API levels/severities to UI classes. */
export function levelClass(level) {
  switch (level) {
    case 'ok': return 'ok';
    case 'let op': case 'warn': case 'warning': return 'warn';
    case 'ernstig': case 'error': case 'crit': return 'crit';
    case 'info': return 'info';
    default: return 'off';
  }
}
export const LEVEL_ICON = { ok: 'checkCircle', warn: 'alert', crit: 'octagon', info: 'info', off: 'minusCircle' };
export const SEVERITY_TEXT = tx({ info: 'Ter info', 'let op': 'Let op', ernstig: 'Ernstig' });

/** Coding risk: never only a colour; the icon and word carry the meaning. */
export function riskInfo(risk) {
  const r = String(risk || '').toLowerCase();
  if (/hoog|high/.test(r)) return { level: 'crit', text: t('Hoog risico'), icon: 'octagon' };
  if (/midd|medium|matig/.test(r)) return { level: 'warn', text: t('Middel risico'), icon: 'alert' };
  if (/laag|low/.test(r)) return { level: 'ok', text: t('Laag risico'), icon: 'checkCircle' };
  return { level: 'off', text: t('Risico onbekend'), icon: 'minusCircle' };
}

// ---------------------------------------------------------------- connection
export const CONN_TEXT = tx({
  disconnected: 'Niet verbonden',
  connecting: 'Verbinden…',
  connected: 'Verbonden',
  reconnecting: 'Opnieuw verbinden…',
  error: 'Verbinding mislukt',
});
export const CONN_LEVEL = { disconnected: 'off', connecting: 'info', connected: 'ok', reconnecting: 'warn', error: 'crit' };

export const KIND_LABEL = tx({
  auto: 'Automatisch herkennen', elm327: 'ELM327 / STN', gvret: 'GVRET', pythoncan: 'python-can',
  simulator: 'Simulator', replay: 'Opname afspelen', j2534: 'J2534 PassThru',
});
export const TRANSPORT_LABEL = tx({
  serial: 'USB-kabel', bluetooth: 'Bluetooth', ble: 'Bluetooth LE', tcp: 'WiFi / netwerk',
  'python-can': 'CAN-adapter', virtual: 'Opname (virtueel)', j2534: 'J2534-stuurprogramma',
});
export const CAP_TEXT = tx({
  diag: ['Diagnose (OBD/UDS)', 'gauge'], sniff: ['CAN meelezen', 'list'], send: ['CAN zenden', 'send'],
  multi_bus: ['Meerdere bussen', 'layers'], fd: ['CAN FD', 'can'], set_bitrate: ['Bitrate instelbaar', 'settings'],
  battery: ['Accu meten', 'battery'], exclusive_monitor: ['Meelezen pauzeert diagnose', 'pause'],
});

const BRANDS = [
  [/vlink|vgate|icar/i, 'vLinker'], [/obdlink|\bstn\d*/i, 'OBDLink'], [/veepeak/i, 'Veepeak'], [/konnwei/i, 'Konnwei'],
  [/carista/i, 'Carista'], [/kiwi/i, 'Kiwi'], [/flipper|can3/i, 'Flipper CAN3'], [/esp32ret/i, 'ESP32RET'],
  [/macchina|\bm2\b/i, 'Macchina M2'], [/canable|candlelight|gs_usb/i, 'CANable'], [/pcan|peak/i, 'PCAN'],
  [/kvaser/i, 'Kvaser'], [/slcan/i, 'slcan'], [/elm ?327|obd ?ii|obd2/i, 'ELM327'],
];
export function brandOf(...texts) {
  const s = texts.filter(Boolean).join(' ');
  for (const [re, name] of BRANDS) if (re.test(s)) return name;
  return null;
}
const VIA = { serial: 'USB', bluetooth: 'Bluetooth', ble: 'BLE', tcp: 'WiFi', 'python-can': 'CAN-adapter', virtual: 'opname' };
export function plainLabel(kind, transport, ...texts) {
  if (kind === 'replay') return t('Opname afspelen');
  const brand = brandOf(...texts);
  const k = brand || (kind === 'elm327' ? 'ELM327' : kind === 'gvret' ? 'GVRET-adapter' : kind === 'pythoncan' ? t('CAN-adapter') : kind === 'simulator' ? t('Demo-auto') : t('Onbekende adapter'));
  return t('{naam} via {via}', { naam: k, via: t(VIA[transport] || transport || '?') });
}

// ---------------------------------------------------------------- which make is this?
// AutoCAN has no favourite make. The Security Gateway (a protected port in front of the car's computers) is documented for the
// FCA group from about model year 2018; nothing in the repository says another make has one, so for any other make the app
// stays silent about it. An unknown make (nothing scanned yet) gets the neutral wording.
export const FCA_RE = /alfa|fiat|jeep|chrysler|dodge|\bram\b|maserati|lancia|abarth/i;
/** The manufacturer from the last scan (state.vehicle.vin_info), or null. */
export function makeOf(v) { const m = v && v.vin_info && v.vin_info.manufacturer; return typeof m === 'string' && m ? m : null; }
/** true: a make with a documented Security Gateway; false: any other known make; null: make not known yet. */
export function sgwMake(make) { return make ? FCA_RE.test(make) : null; }

// ---------------------------------------------------------------- troubleshooting tips
// SGW facts: the FCA Secure Gateway (Alfa Romeo, Fiat, Jeep, Chrysler ...) from MY2018 (some sources 2017); OBD read of DTCs/live data
// usually works, other requests from aftermarket tools are filtered. Sources: klavkarr.com/blog/security-gateway-alfa-romeo,
// youcanic.com/fca-security-gateway, alfaobd.com.
export const TIP = tx({
  ignition: 'Zet het contact aan (of start de motor). Zonder contact antwoordt de auto niet.',
  plug: 'Duw de adapter stevig in de OBD-poort (meestal links onder het stuur).',
  cable: 'Probeer een andere USB-poort of kabel. Een USB-hub kan storen.',
  cu: 'Kies op een Mac het /dev/cu.…-apparaat, niet /dev/tty.…',
  otherApp: 'Sluit andere apps die de adapter gebruiken (Torque, Car Scanner, een terminal).',
  baud: 'ELM327 via USB: probeer baudrate “auto”, of 38400 / 115200.',
  bleMac: 'macOS: geef Terminal (of Python) Bluetooth-toegang via Systeeminstellingen › Privacy en beveiliging › Bluetooth.',
  bleNear: 'BLE: houd de computer dicht bij de adapter en koppel hem niet in de macOS-Bluetooth-instellingen.',
  btPair: 'Bluetooth-klassiek: koppel de adapter eerst in macOS (pincode meestal 1234 of 0000).',
  wifi: 'WiFi-adapter: verbind eerst met het wifi-netwerk van de adapter (vaak “WiFi_OBDII”), adres 192.168.0.10:35000.',
  bitrate: 'Ruwe CAN: de OBD-poort draait meestal op 500 kbit/s. Een verkeerde snelheid geeft busfouten.',
  pins: 'Eigen adapter: CAN-High = pin 6, CAN-Low = pin 14 van de OBD-poort.',
  sgw: 'Bij sommige auto\'s vanaf ±2018 (vooral van de FCA-groep) zit een Security Gateway: uitlezen lukt meestal, maar wissen en sommige modules worden geblokkeerd. Dat kan alleen een garage met een toestel dat bij de fabrikant is aangemeld.',
  clone: 'Goedkope ELM327-klonen zijn traag of missen commando’s; een vLinker, OBDLink of STN-adapter is betrouwbaarder.',
  busy: 'AutoCAN is nog bezig met een andere taak. Wacht tot die klaar is of annuleer ze.',
  settings: 'Dit staat uit voor je veiligheid. Zet het aan bij Instellingen als je weet wat je doet.',
  server: 'Start AutoCAN opnieuw (start.command / start.bat) en herlaad deze pagina.',
});

/** Tips for an error code + free detail text, most likely first. */
export function tipsFor(code, detail = '', transport = '') {
  const d = `${detail || ''} ${transport || ''}`.toLowerCase();
  const out = [];
  const add = (...k) => k.forEach((x) => { if (TIP[x] && !out.includes(TIP[x])) out.push(TIP[x]); });
  if (/ble|bluetooth le|toestemming|permission|unauthori/.test(d)) add('bleMac', 'bleNear');
  if (/bluetooth|spp|rfcomm/.test(d)) add('btPair');
  if (/no data|geen antwoord van de auto|contact/.test(d)) add('ignition', 'plug');
  if (/baud|echo|elm327|unable to connect|onleesbaar/.test(d)) add('baud', 'clone');
  if (/poort|port|serial|usb|busy|in gebruik|permission denied|resource busy/.test(d)) add('otherApp', 'cu', 'cable');
  if (/tcp|wifi|192\.168|refused|geweigerd|netwerk/.test(d)) add('wifi');
  if (/bitrate|bus-off|bus off|ack|can error/.test(d)) add('bitrate', 'pins');
  if (/gateway|sgw|security|beveilig/.test(d)) add('sgw');
  switch (code) {
    case 'no_data': add('ignition', 'plug', 'sgw'); break;
    case 'timeout': add('ignition', 'plug', 'baud', 'clone'); break;
    case 'bus_error': add('bitrate', 'ignition', 'pins'); break;
    case 'not_connected': out.unshift(t('Verbind eerst een adapter op het tabblad Verbinden.')); break;
    case 'busy': add('busy'); break;
    case 'blocked': add('settings'); break;
    case 'unsupported': add('clone'); break;
    case 'network': add('server'); break;
    default: break;
  }
  if (!out.length) add('ignition', 'plug', 'baud');
  return out.slice(0, 5);
}

// ---------------------------------------------------------------- DTC kinds
export const DTC_KIND = tx({
  stored: { label: 'Opgeslagen', help: 'Bevestigde fout. Zet vaak het motorlampje aan.' },
  pending: { label: 'In afwachting', help: 'Eén keer gezien; wordt bevestigd als het opnieuw gebeurt.' },
  permanent: { label: 'Permanent', help: 'Kan niet gewist worden; verdwijnt pas als de auto zelf vaststelt dat het probleem weg is.' },
  uds: { label: 'Module (UDS)', help: 'Gelezen rechtstreeks uit de module, ook buiten de motor-diagnose.' },
});

// ---------------------------------------------------------------- live gauges
// Display ranges for gauges (UI only; the backend's PidDef min/max are theoretical maxima).
export const GAUGE_RANGE = {
  0x04: [0, 100], 0x05: [-20, 130], 0x06: [-25, 25], 0x07: [-25, 25], 0x0B: [0, 255], 0x0C: [0, 7000],
  0x0D: [0, 240], 0x0E: [-20, 50], 0x0F: [-20, 80], 0x10: [0, 200], 0x11: [0, 100], 0x2F: [0, 100],
  0x33: [80, 110], 0x42: [10, 16], 0x45: [0, 100], 0x46: [-20, 45], 0x49: [0, 100], 0x5C: [-20, 150],
};
export const DEFAULT_FAVS = [0x0C, 0x0D, 0x05, 0x42, 0x04, 0x11];

export const CHART_COLORS = ['#52d0c3', '#72b3ff', '#f3b544', '#c39bff', '#ff8fa3', '#9be07a'];

// ---------------------------------------------------------------- UDS
// Safety policy, mirror of autocan/session/core.py (READ_ONLY_SIDS / needs_write). ALLOWLIST: without
// With "Wijzigen in de auto toestaan" off only these read-only services go to the car; every other service (0x2E, 0x31, 0x14,
// 0x27, 0x11, 0x28, 0x2F, 0x34-0x38, 0x3B, 0x3D, 0x85, 0x87, OBD 04/08, programming session 10 02, unknown ids...)
// shows the lock icon instead of a 403 from the server. Keep both lists identical.
export const READ_ONLY_SIDS = new Set([0x01, 0x02, 0x03, 0x05, 0x06, 0x07, 0x09, 0x0a, 0x18, 0x19, 0x1a, 0x21, 0x22, 0x23, 0x3e]);
export const OBD_MODES = new Set([0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0a]);
export const SAFE_SESSIONS = new Set([0x01, 0x03]);
export const WRITE_SIDS = new Set([0x2e, 0x31, 0x14, 0x27, 0x11, 0x28, 0x85, 0x3d, 0x34, 0x35, 0x36, 0x37,
  0x2f, 0x38, 0x3b, 0x87, 0x04, 0x08]); // known write services (for texts); the gate itself is needsWrite()
/** hex: cleaned hex string of the request. functional: sent to the broadcast address (7DF / 18DB....). */
export function needsWrite(hex, functional = false) {
  if (!isHex(hex)) return false;
  const sid = parseInt(hex.slice(0, 2), 16);
  if (functional) return !OBD_MODES.has(sid) || sid === 0x04 || sid === 0x08;
  if (READ_ONLY_SIDS.has(sid)) return false;
  if (sid === 0x10 && hex.length >= 4 && SAFE_SESSIONS.has(parseInt(hex.slice(2, 4), 16) & 0x7f)) return false;
  return true;
}
/** Standard diagnostic addresses; anything else needs "CAN-berichten zenden". */
export function isDiagId(id, ext) { return ext ? (id >>> 16) === 0x18da || (id >>> 16) === 0x18db : id >= 0x700 && id <= 0x7ff; }
export function isFunctionalId(id, ext) { return ext ? (id >>> 16) === 0x18db : id === 0x7df; }
export const UDS_QUICK = tx([
  { label: 'VIN', data: '22f190', help: 'Chassisnummer (DID F190)' },
  { label: 'Onderdeelnummer', data: '22f187', help: 'Onderdeelnummer fabrikant (DID F187)' },
  { label: 'Software', data: '22f195', help: 'Softwareversie (DID F195)' },
  { label: 'Hardware', data: '22f191', help: 'Hardwareversie (DID F191)' },
  { label: 'Serienummer', data: '22f18c', help: 'Serienummer module (DID F18C)' },
  { label: 'Uitgebreide sessie', data: '1003', help: 'Uitgebreide diagnosesessie' },
  { label: 'Standaardsessie', data: '1001', help: 'Terug naar normale sessie' },
  { label: 'TesterPresent', data: '3e00', help: 'Houdt de sessie open' },
  { label: 'Foutcodes', data: '1902ff', help: 'Lees alle foutcodes (19 02 FF)' },
]);

export function isHex(s) { return /^([0-9a-f]{2})+$/i.test(s); }
export function cleanHex(s) { return (s || '').replace(/0x/gi, '').replace(/[\s:,-]/g, '').toLowerCase(); }
export function parseIdHex(s) {
  const c = cleanHex(s);
  if (!/^[0-9a-f]{1,8}$/.test(c)) return null;
  return parseInt(c, 16);
}

// ---------------------------------------------------------------- 12 V battery: one judgement, one set of words (see battery.js for the value)
/** 'off' unknown, 'ok', 'warn', 'crit'. The same thresholds on every screen. */
export function batteryLevel(v) {
  if (v == null || typeof v !== 'number' || !Number.isFinite(v)) return 'off';
  if (v < 11.8 || v > 15.5) return 'crit';
  if (v < 12.2 || v > 15.0) return 'warn';
  return 'ok';
}
export const BATT_TEXT = tx({ ok: 'Goed', warn: 'Let op', crit: 'Te laag of te hoog', off: 'Onbekend' });
/** {level, text} for a voltage; unknown stays unknown. */
export function batteryInfo(v) {
  const level = batteryLevel(v);
  return { level, text: BATT_TEXT[level] };
}
