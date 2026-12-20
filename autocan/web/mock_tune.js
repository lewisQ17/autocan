// Demo backend of the Tunen screen (docs/V4.md, section HTTP). Everything here is SIMULATED: a made-up "sim ECU", made-up tables and
// made-up logs, and a small mock of the policy (limits) that the real backend implements in autocan/tune/policy.py. No real ECU is read
// or written. It answers only /tune/*; install(ctx) returns async route(method, p, seg, body, query) (undefined = not mine).
//
// Response shapes the screen reads (proposed contract, see the UI report):
//   GET  /tune/status        {sim, ident: EcuIdent|null, family: FamilyInfo|null, notes[], plugins[{name,families,source}], limits:{drivetrain_limit_nm},
//                              profiles[{id,title_nl,explain_nl,not_promised_nl,max_delta{role:fraction}}], user_plugins_enabled, journal_pending}
//   POST /tune/ident         {ident, family, confidence}
//   GET  /tune/families      {items: FamilyInfo[]}
//   GET/POST /tune/images    {items: CalImage[]} / CalImage            GET/POST /tune/defs  {items:[{id,name,fmt,tables,warnings[]}]} / one item
//   GET  /tune/tables        {items:[{name,title,category,role,forbidden,forbidden_reason,unit,rows,cols,description,changed}]}
//   GET  /tune/table         {name,title,description,category,role,forbidden,forbidden_reason,unit,rows,cols,x,y,x_axis{name,unit},y_axis{name,unit},values,raw,stock|null}
//   POST /tune/check         {issues: LimitIssue[]}      POST /tune/apply {image: CalImage, issues}      GET /tune/diff {items:[{table,title,count,cells[{row,col,a,b}]}]}
//   POST /tune/propose       {editset:{edits[{table,row,col,value,old,at,reason}],profile,author,note}, issues, explanation_nl, empty_reason_nl?}
//   GET  /tune/logs          {items:[{id,name,started,duration_s,samples,hz}], running: null|{id,name,started,samples,hz}}
//   GET  /tune/logs/{id}/health?baseline=   {health: Health, series:{t[],keys{key:[]},wot[[t0,t1]]}}
//   POST /tune/flash/preflight {ok, problems[], checks[{id,label,ok:true|false|null,detail,human?}]}
//   GET  /tune/flash/status  {state:'idle|running|done|failed|aborted', phase, progress, message, dry_run, dry_run_done_for, recovery[], verify}
//   GET  /tune/export/{id}   a zip (image + manifest.json)
//   v4.1 AI-lus (all simulated): GET|POST /tune/logs/config · GET /tune/logs/live?since&max&wait · GET /tune/logs/now · POST /tune/logs/import ·
//   GET /tune/logs/{id}/query · GET /tune/logs/compare?a&b · POST /tune/logs/{id}/notes · POST /tune/edits/propose · GET /tune/proposals ·
//   GET|POST /tune/sessions · GET /tune/sessions/{id} · POST /tune/sessions/{id}/steps · GET /tune/sessions/{id}/markdown
//   v4.2 (simulated): GET|POST /tune/requests · GET /tune/requests/{id} · POST /tune/requests/{id}/approve|reject ·
//   POST /tune/checks/preflight · POST /tune/checks/dry_run
//   Also answers /functions/learned* (the proxi-learn flow of the Functies screen): the demo has no car, so it keeps recipes in memory.
const Q = new URLSearchParams(typeof location !== "undefined" ? location.search : "");   // node (tests) has no location

// ---------------------------------------------------------------- small helpers
function hex64(seedText) {
  let a = 2166136261 ^ seedText.length, out = '';
  for (let i = 0; i < 64; i++) { a = Math.imul(a ^ (seedText.charCodeAt(i % seedText.length) || 7) ^ i, 16777619) >>> 0; out += (a >>> 7 & 15).toString(16); }
  return out;
}
const lin = (a, b, n) => Array.from({ length: n }, (_, i) => (n === 1 ? a : a + ((b - a) * i) / (n - 1)));
const r2 = (v, d = 2) => Math.round(v * 10 ** d) / 10 ** d;
const copy = (t) => JSON.parse(JSON.stringify(t));

function crc32(bytes) {
  let c, crc = 0xffffffff;
  for (let n = 0; n < bytes.length; n++) { c = (crc ^ bytes[n]) & 0xff; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; crc = (crc >>> 8) ^ c; }
  return (crc ^ 0xffffffff) >>> 0;
}
/** A real (stored, uncompressed) zip so a download opens on a phone. files: [[name, Uint8Array]] */
function zip(files) {
  const enc = new TextEncoder();
  const parts = [], central = [];
  let offset = 0;
  const u16 = (v) => [v & 255, (v >> 8) & 255], u32 = (v) => [v & 255, (v >> 8) & 255, (v >> 16) & 255, (v >>> 24) & 255];
  for (const [name, data] of files) {
    const nm = enc.encode(name), crc = crc32(data);
    const local = Uint8Array.from([0x50, 0x4b, 3, 4, ...u16(20), ...u16(0), ...u16(0), ...u16(0), ...u16(0x21), ...u32(crc), ...u32(data.length), ...u32(data.length), ...u16(nm.length), ...u16(0)]);
    parts.push(local, nm, data);
    central.push(Uint8Array.from([0x50, 0x4b, 1, 2, ...u16(20), ...u16(20), ...u16(0), ...u16(0), ...u16(0), ...u16(0x21), ...u32(crc), ...u32(data.length), ...u32(data.length), ...u16(nm.length), ...u16(0), ...u16(0), ...u16(0), ...u16(0), ...u32(0), ...u32(offset)]), nm);
    offset += local.length + nm.length + data.length;
  }
  const cdSize = central.reduce((s, x) => s + x.length, 0);
  const end = Uint8Array.from([0x50, 0x4b, 5, 6, ...u16(0), ...u16(0), ...u16(files.length), ...u16(files.length), ...u32(cdSize), ...u32(offset), ...u16(0)]);
  return new Blob([...parts, ...central, end], { type: 'application/zip' });
}

// ---------------------------------------------------------------- the simulated ECU: definition + stock tables
const RPM8 = [1000, 1500, 2000, 3000, 4000, 5000, 6000, 6500];
const RPM12 = [1000, 1500, 2000, 2500, 3000, 3500, 4000, 4500, 5000, 5500, 6000, 6500];
const LOAD6 = [20, 40, 60, 80, 90, 100];
const PEDAL6 = [0, 20, 40, 60, 80, 100];
const grid = (rows, cols, f) => Array.from({ length: rows }, (_, r) => Array.from({ length: cols }, (_, c) => r2(f(r, c))));
const NOTE_FORBIDDEN = {
  verboden_emissie: 'Dit hoort bij het uitlaat- of emissiesysteem. AutoCAN past dat nooit aan: het is verboden en AutoCAN weigert elke wijziging hier.',
  verboden_kilometer: 'De kilometerstand aanpassen is verboden. AutoCAN weigert elke wijziging hier.',
  verboden_immobilizer: 'Dit hoort bij de startblokkering en de sleutels. AutoCAN raakt dit nooit aan.',
};
const DEF_TABLES = [
  { name: 'Koppel_max', title: 'Koppelgrens (sim)', category: 'koppel', role: 'torque_limit', unit: 'Nm', x: RPM12, xa: ['Toerental', 'tpm'], y: null, ya: null, min: 0, max: 600,
    desc: 'Het hoogste koppel dat de gesimuleerde motor per toerental mag leveren.', stock: () => [[260, 330, 380, 400, 400, 400, 400, 395, 385, 370, 350, 330]] },
  { name: 'Pedaal_naar_koppel', title: 'Gaspedaal naar koppel (sim)', category: 'pedaal', role: 'torque_request', unit: '% van max', x: RPM8, xa: ['Toerental', 'tpm'], y: PEDAL6, ya: ['Gaspedaal', '%'], min: 0, max: 100,
    desc: 'Hoeveel procent van het maximale koppel de motor vraagt bij een pedaalstand en een toerental.', stock: () => grid(6, 8, (r, c) => Math.min(100, PEDAL6[r] * (0.55 + 0.045 * c) + (r === 0 ? 0 : 3))) },
  { name: 'Boost_doel', title: 'Boostdoel (sim)', category: 'lucht_turbo', role: 'boost_target', unit: 'kPa', x: RPM8, xa: ['Toerental', 'tpm'], y: LOAD6, ya: ['Belasting', '%'], min: 90, max: 260,
    desc: 'De absolute inlaatdruk die de gesimuleerde turbo moet opbouwen.', stock: () => grid(6, 8, (r, c) => 100 + LOAD6[r] * (0.5 + 0.12 * Math.min(c, 5) + 0.02 * (c > 5 ? 5 - c : 0))) },
  { name: 'Ontsteking_basis', title: 'Basisontsteking (sim)', category: 'ontsteking', role: 'ignition_base', unit: '° voor TDC', x: RPM8, xa: ['Toerental', 'tpm'], y: LOAD6, ya: ['Belasting', '%'], min: -5, max: 45,
    desc: 'De ontstekingsvoorsprong in graden, per belasting en toerental. Hogere belasting geeft minder voorsprong.', stock: () => grid(6, 8, (r, c) => 38 - r * 4.2 - (c > 5 ? 2 : 0) + c * 0.6) },
  { name: 'Lambda_volgas', title: 'Mengsel bij vol gas (sim)', category: 'brandstof', role: 'lambda_wot', unit: 'lambda', x: RPM8, xa: ['Toerental', 'tpm'], y: null, ya: null, min: 0.75, max: 1.05,
    desc: 'Het gewenste mengsel bij vol gas. Onder 1 is rijker.', stock: () => [[0.9, 0.88, 0.86, 0.85, 0.85, 0.84, 0.84, 0.84]] },
  { name: 'Toerental_begrenzer', title: 'Toerentalbegrenzer (sim)', category: 'begrenzers', role: 'rev_limit', unit: 'tpm', x: null, xa: null, y: null, ya: null, min: 5000, max: 8000,
    desc: 'Het toerental waarop de gesimuleerde motor afknijpt.', stock: () => [[6800]] },
  { name: 'Snelheid_begrenzer', title: 'Snelheidsbegrenzer (sim)', category: 'begrenzers', role: 'speed_limit', unit: 'km/u', x: null, xa: null, y: null, ya: null, min: 100, max: 300,
    desc: 'De snelheid waarop de gesimuleerde auto afknijpt.', stock: () => [[250]] },
  { name: 'Ventilator_start', title: 'Koelventilator start (sim)', category: 'koeling', role: null, unit: '°C', x: [90, 95, 100, 105], xa: ['Koelvloeistof', '°C'], y: null, ya: null, min: 60, max: 120,
    desc: 'Bij welke koelvloeistoftemperatuur de ventilator op welke stand begint.', stock: () => [[40, 60, 80, 100]] },
  { name: 'EGR_doel', title: 'EGR-doel (sim)', category: 'verboden_emissie', role: null, unit: '%', x: RPM8, xa: ['Toerental', 'tpm'], y: LOAD6, ya: ['Belasting', '%'], min: 0, max: 40,
    desc: 'Hoeveel uitlaatgas teruggevoerd wordt.', stock: () => grid(6, 8, (r, c) => 4 + r * 1.5 + (c % 3)) },
  { name: 'Katalysator_opwarmen', title: 'Katalysator opwarmen (sim)', category: 'verboden_emissie', role: null, unit: 's', x: [0, 20, 40, 60], xa: ['Buitentemperatuur', '°C'], y: null, ya: null, min: 0, max: 120,
    desc: 'Hoe lang de ontsteking wordt vertraagd om de katalysator snel warm te krijgen.', stock: () => [[40, 30, 20, 10]] },
  { name: 'Kilometerstand_offset', title: 'Kilometerstand (sim)', category: 'verboden_kilometer', role: null, unit: 'km', x: null, xa: null, y: null, ya: null, min: 0, max: 999999,
    desc: 'Een gesimuleerde kilometerstand.', stock: () => [[48210]] },
  { name: 'Startblokkering_sleutel', title: 'Sleutelcode (sim)', category: 'verboden_immobilizer', role: null, unit: '', x: [1, 2, 3, 4], xa: ['Sleutel', 'nr'], y: null, ya: null, min: 0, max: 255,
    desc: 'Een gesimuleerde tabel voor sleutelherkenning.', stock: () => [[11, 22, 33, 44]] },
];
const defOf = (n) => DEF_TABLES.find((t) => t.name === n);
const forbidden = (t) => String(t.category).startsWith('verboden_');
const stockTables = () => Object.fromEntries(DEF_TABLES.map((t) => [t.name, t.stock()]));

// Largest relative change per role the mock allows (the real numbers live in the backend's profiles).
const MAX_DELTA = { torque_limit: 0.1, torque_request: 0.1, boost_target: 0.08, boost_limit: 0.08, ignition_base: 0.08, lambda_wot: 0.05, rev_limit: 0.05, speed_limit: 0.1, throttle_response: 0.1 };
const PROFILES = [
  { id: 'zuinig', title_nl: 'Zuinig', explain_nl: 'Maakt het gaspedaal onder halve belasting wat rustiger en geeft de ontsteking in lage belasting een kleine voorsprong. Gesimuleerd voorstel.', not_promised_nl: 'Belooft geen vast percentage minder verbruik. Meet het zelf met een log voor en na.', max_delta: { torque_request: 0.05, ignition_base: 0.02 } },
  { id: 'koppel', title_nl: 'Meer koppel', explain_nl: 'Verhoogt het koppel en de boostdoelen een klein beetje, buiten het gebied waar klopgevaar bij laag toerental het grootst is. Gesimuleerd voorstel.', not_promised_nl: 'Belooft geen vast aantal pk of Nm. Dat meet je op een rollenbank.', max_delta: { torque_limit: 0.05, boost_target: 0.05, torque_request: 0.05 } },
  { id: 'levensduur', title_nl: 'Lange levensduur', explain_nl: 'Verlaagt de pieken in koppel en turbodruk en het toerental van de begrenzer. Gesimuleerd voorstel.', not_promised_nl: 'Belooft geen langere levensduur van onderdelen; het verlaagt alleen de belasting.', max_delta: { torque_limit: 0.05, boost_target: 0.05, rev_limit: 0.03 } },
  { id: 'standaard', title_nl: 'Standaard', explain_nl: 'Houdt alles zoals in je stock-beeld.', not_promised_nl: 'Verandert niets.', max_delta: {} },
];

// ---------------------------------------------------------------- families (from docs/research/tune-ecu.md; unknown stays null)
const FAMILIES = {
  sim: { key: 'sim', name: 'Gesimuleerde ECU (demo)', supplier: 'AutoCAN demo', kind: 'motor', obd_read: true, obd_write: true, bench: false, boot: false, tools: ['AutoCAN (alleen deze demo)'],
    vehicles: ['Demo-auto'], autocan: 'volledig', notes_nl: 'Een verzonnen motorcomputer in de demo. Bestaat nergens anders.', sources: [], confidence: 'hoog', match: {} },
  mm10ja: { key: 'mm10ja', name: 'Magneti Marelli MM10JA', supplier: 'Magneti Marelli', kind: 'motor', obd_read: true, obd_write: true, bench: true, boot: true,
    tools: ['Autotuner (OBD, werkbank, boot)', 'Alientech KESS3 (werkbank)'], vehicles: ['Alfa Romeo Giulia 2.0 Turbo', 'Alfa Romeo Stelvio 2.0 Turbo'], autocan: 'lezen_importeren',
    notes_nl: 'Schrijven via de OBD-poort vraagt volgens de leverancier een "adaptatie" die niet openbaar beschreven is. Een openbare, open-source flash voor deze ECU is onbekend. Of jouw bouwjaar dezelfde hardware heeft, is onbekend: laat de ECU herkennen.',
    sources: ['https://www.autotuner.com/blogs/news/magneti-marelli-10ja', 'https://www.alientech-tools.com/?p=103044'], confidence: 'middel', match: {} },
  zf8hp: { key: 'zf8hp', name: 'ZF 8HP (versnellingsbak)', supplier: 'ZF / Bosch', kind: 'versnellingsbak', obd_read: true, obd_write: null, bench: null, boot: null, tools: ['Alientech KESS3 (OBD, volgens een leveranciersbericht)'],
    vehicles: ['Alfa Romeo Giulia', 'Alfa Romeo Stelvio'], autocan: 'lezen_importeren', notes_nl: 'Of jouw uitvoering een 8HP50 of 8HP75 heeft, is niet vastgesteld. De module leest het type uit.',
    sources: ['https://www.alientech-tools.com/?p=352940'], confidence: 'middel', match: {} },
};
const famKey = Q.get('tunefam') === 'mm10ja' ? 'mm10ja' : 'sim';
const startUnidentified = Q.get('tunefam') === 'none';

const IDENT = {
  sim: { address: 0x7e0, extended: false, dids: { F187: 'SIM-PART-001', F18A: 'AUTOCAN-DEMO', F18C: 'SIM-0001-DEMO', F190: 'DEMOVIN00000000000', F194: 'SIMSW-2.4', F191: 'SIMHW-1' },
    hardware: 'SIMHW-1', software: 'SIMSW-2.4', serial: 'SIM-0001-DEMO', vin: null, supplier: 'AutoCAN demo', family: 'sim', family_confidence: 'hoog' },
  mm10ja: { address: 0x7e0, extended: false, dids: { F18C: 'DEMO-0002', F194: 'demo' }, hardware: 'demo', software: 'demo', serial: 'DEMO-0002', vin: null, supplier: 'Magneti Marelli', family: 'mm10ja', family_confidence: 'middel' },
};

// ---------------------------------------------------------------- installer
/** Shared with the pro demo files (mock_pro_editor.js): the same definition, stock values and limit check, so the demo pro editor
 * edits the tables that Kaarten shows and its range check is the one 'Maak nieuw beeld' meets. Filled by install(). */
export const SHARED = { tables: DEF_TABLES };

export function install(ctx) {
  const { HttpErr, S, now } = ctx;
  const t0 = () => now();
  let identified = !startUnidentified;
  let limitNm = Q.get('tunelimit') ? Number(Q.get('tunelimit')) : null;
  const ecuKey = () => `${famKey}:${IDENT[famKey].hardware}:${IDENT[famKey].software}:${IDENT[famKey].serial}`;

  // Mirrors manager._typed_ecu_key: family + serial required, key = family:hardware:software:serial ('?' when unknown).
  const typedEcuKey = (raw) => {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new HttpErr(400, 'bad_request', "'ecu' moet een object zijn met familie, serienummer en eventueel hardware en software.");
    const v = {};
    for (const k of ['family', 'hardware', 'software', 'serial']) {
      const x = raw[k];
      if (x === undefined || x === null || x === '') { v[k] = null; continue; }
      if (typeof x !== 'string' || x.trim().length > 64 || !/^[\w .\-/+]+$/.test(x.trim())) throw new HttpErr(400, 'bad_request', `Ongeldige waarde voor '${k}' (letters, cijfers, spatie, punt, streepje; max 64 tekens).`);
      v[k] = x.trim();
    }
    if (!v.family || !v.serial) throw new HttpErr(400, 'bad_request', 'Geef minstens de familie (bv. mm10ja) en het serienummer van de motorcomputer op; dat staat op het label of in de uitlezing van je tool.');
    return `${v.family}:${v.hardware || '?'}:${v.software || '?'}:${v.serial}`;
  };

  const mkImage = (label, over, tables) => {
    const id = hex64(`${label}|${Math.random()}|${Date.now()}`);
    return { id, size: 2097152, source: 'import', label, ecu_key: ecuKey(), stock: false, parent: null, created: t0(), note: '', verified: true, checksum: 'ok', tables: tables || stockTables(), ...over };
  };
  let IMAGES = [mkImage('Sim-stock, gelezen met AutoCAN', { source: famKey === 'sim' ? 'sim' : 'import', stock: true, created: t0() - 86400 * 2, note: 'Gesimuleerd beeld. Niets uit een echte ECU.' })];
  IMAGES[0].id = hex64('sim-stock-' + famKey);
  const DEF_ID = hex64('sim-def');
  let DEFS = [{ id: DEF_ID, name: 'sim-demo.json', fmt: 'json', tables: DEF_TABLES.length, family: famKey, warnings: [] }];
  const pub = (i) => { const { tables, verified, checksum, ...rest } = i; return rest; };
  const img = (id) => { const i = IMAGES.find((x) => x.id === id); if (!i) throw new HttpErr(404, 'no_data', 'Dit beeld bestaat niet (meer).'); return i; };
  const stockImg = () => IMAGES.find((i) => i.stock) || null;
  SHARED.values = (imageId, name) => { const t = img(imageId).tables[name]; return t ? copy(t) : null; };
  SHARED.check = (imageId, edits) => check(img(imageId), edits);

  // ---- policy mock
  function check(base, edits) {
    const stock = stockImg() || base;
    const issues = [];
    const byTable = new Map();
    for (const e of edits) { if (!byTable.has(e.table)) byTable.set(e.table, []); byTable.get(e.table).push(e); }
    for (const [name, es] of byTable) {
      const d = defOf(name);
      if (!d) { issues.push({ severity: 'blok', table: name, message: `De tabel ${name} staat niet in de definitie.`, cells: [], rule: 'def' }); continue; }
      if (forbidden(d)) { issues.push({ severity: 'blok', table: name, message: NOTE_FORBIDDEN[d.category] || 'Deze tabel is verboden terrein.', cells: es.map((e) => [e.row, e.col]), rule: 'T2' }); continue; }
      const st = stock.tables[name];
      const cap = d.role ? MAX_DELTA[d.role] : undefined;
      const range = [], delta = [], lspi = [], tq = [], ign = [], over = [];
      for (const e of es) {
        const sv = st && st[e.row] ? st[e.row][e.col] : undefined;
        if (sv === undefined) { range.push([e.row, e.col]); continue; }
        if ((d.min != null && e.value < d.min) || (d.max != null && e.value > d.max)) range.push([e.row, e.col]);
        if (cap != null && sv !== 0 && Math.abs(e.value - sv) / Math.abs(sv) > cap + 1e-9) delta.push([e.row, e.col]);
        const raises = e.value > sv + 1e-9;
        if (raises && ['torque_limit', 'torque_request', 'boost_target', 'boost_limit'].includes(d.role)) {
          tq.push([e.row, e.col]);
          const rpm = d.x ? d.x[e.col] : null;
          const loadMax = d.y ? Math.max(...d.y) : null;
          const loadFrac = d.y ? d.y[e.row] / loadMax : 1;
          if (rpm != null && rpm < 2500 && loadFrac >= 0.6) lspi.push([e.row, e.col]);
          if (d.role === 'torque_limit' && limitNm != null && e.value > limitNm) over.push([e.row, e.col]);
        }
        if (d.role === 'ignition_base' && e.value - sv > 2) ign.push([e.row, e.col]);
      }
      if (range.length) issues.push({ severity: 'blok', table: name, message: `Waarde buiten wat deze tabel kan bevatten (${d.min} tot ${d.max} ${d.unit}).`, cells: range, rule: 'range' });
      if (delta.length) issues.push({ severity: 'blok', table: name, message: `Meer dan ${Math.round(cap * 100)} % verandering ten opzichte van je stock-beeld is niet toegestaan voor deze soort tabel.`, cells: delta, rule: 'T3-delta' });
      if (tq.length && limitNm == null) issues.push({ severity: 'blok', table: name, message: 'Een wijziging die koppel of turbodruk verhoogt kan pas als je bij Profielen de koppelgrens van je versnellingsbak hebt ingevuld.', cells: tq, rule: 'T3-torque' });
      if (over.length) issues.push({ severity: 'blok', table: name, message: `Boven de koppelgrens die je hebt ingevuld (${limitNm} Nm).`, cells: over, rule: 'T3-torque' });
      if (lspi.length) issues.push({ severity: 'blok', table: name, message: 'Onder 2500 tpm bij hoge belasting mag het koppel of de turbodruk niet omhoog: dat geeft kans op ongecontroleerde ontsteking (LSPI).', cells: lspi, rule: 'T3-lspi' });
      if (ign.length) issues.push({ severity: 'let_op', table: name, message: 'Meer dan 2° extra ontstekingsvoorsprong vergroot de kans op kloppen. Controleer met een log.', cells: ign, rule: 'T3-ignition' });
    }
    return issues;
  }
  const hasBlock = (issues) => issues.some((i) => i.severity === 'blok');
  function applyEdits(base, edits) {
    const tables = copy(base.tables);
    for (const e of edits) tables[e.table][e.row][e.col] = e.value;
    return tables;
  }
  const changed = (a, b, name) => JSON.stringify(a.tables[name]) !== JSON.stringify(b.tables[name]);

  // ---- proposals (simulated)
  function propose(profile, base) {
    const stock = stockImg() || base;
    const edits = [];
    const at = (d, r, c) => `${d.y ? `${d.ya[0]} ${d.y[r]} ${d.ya[1]}, ` : ''}${d.x ? `${d.xa[0]} ${d.x[c]} ${d.xa[1]}` : ''}` || 'enkele waarde';
    const push = (name, r, c, value, reason) => { const d = defOf(name); const old = stock.tables[name][r][c]; if (Math.abs(value - old) > 1e-9) edits.push({ table: name, row: r, col: c, value: r2(value), old, at: at(d, r, c), reason }); };
    if (profile === 'zuinig') {
      const d = defOf('Pedaal_naar_koppel');
      for (let r = 1; r <= 2; r++) for (let c = 0; c < 8; c++) push('Pedaal_naar_koppel', r, c, stock.tables.Pedaal_naar_koppel[r][c] * 0.96, 'Rustiger gaspedaal onder halve belasting: minder onnodig koppel bij lichte pedaalstand.');
      const o = defOf('Ontsteking_basis');
      for (let r = 0; r <= 1; r++) for (let c = 2; c <= 5; c++) push('Ontsteking_basis', r, c, stock.tables.Ontsteking_basis[r][c] + 0.5, 'Een halve graad extra voorsprong in lage belasting; daar is het klopgevaar klein.');
    } else if (profile === 'koppel') {
      for (let c = 4; c < 12; c++) push('Koppel_max', 0, c, stock.tables.Koppel_max[0][c] * 1.03, 'Boven 3500 tpm mag het koppel 3 % hoger; onder 2500 tpm blijft het gelijk (LSPI).');
      for (let r = 3; r < 6; r++) for (let c = 3; c < 8; c++) push('Boost_doel', r, c, stock.tables.Boost_doel[r][c] * 1.03, 'Boven 3000 tpm 3 % meer turbodruk bij hoge belasting.');
    } else if (profile === 'levensduur') {
      for (let c = 0; c < 12; c++) push('Koppel_max', 0, c, stock.tables.Koppel_max[0][c] * 0.97, 'De koppelpieken 3 % lager: minder belasting op motor en versnellingsbak.');
      push('Toerental_begrenzer', 0, 0, stock.tables.Toerental_begrenzer[0][0] - 200, 'De toerentalbegrenzer 200 tpm lager.');
    }
    const issues = check(base, edits);
    const p = PROFILES.find((x) => x.id === profile);
    const out = { editset: { edits, profile, author: 'profiel', note: '' }, issues, explanation_nl: edits.length ? `Gesimuleerd voorstel “${p.title_nl}”: ${edits.length} wijzigingen, elk met een reden. Het wordt pas toegepast als jij het bevestigt.` : '' };
    if (!edits.length) out.empty_reason_nl = 'Dit profiel is de uitgangspositie: er is niets te veranderen ten opzichte van je stock-beeld.';
    return out;
  }

  // ---- logs (simulated, deterministic)
  const logSeries = (variant) => {
    const hz = 5, dur = 60, n = dur * hz;
    const t = [], rpm = [], boost = [], lam = [], ign = [], klop = [], iat = [], speed = [];
    for (let i = 0; i < n; i++) {
      const s = i / hz;
      const wot = s >= 20 && s <= 38;
      const k = wot ? (s - 20) / 18 : 0;
      t.push(s);
      rpm.push(Math.round(wot ? 2200 + 4100 * k : 1400 + 500 * Math.sin(s / 4) + (s > 38 ? 900 * Math.exp(-(s - 38) / 3) : 0)));
      boost.push(r2(wot ? 105 + (variant === 'koppel' ? 98 : 90) * Math.sin(Math.min(1, k * 1.6) * Math.PI / 2) - 8 * k * k : 100 + 4 * Math.sin(s / 3)));
      lam.push(r2(wot ? 0.9 - 0.06 * k - (variant === 'stop' ? 0.05 : 0) : 1.0 + 0.01 * Math.sin(s), 3));
      ign.push(r2(wot ? 22 - 8 * k - (variant === 'stop' ? 4 * Math.max(0, k - 0.4) : variant === 'koppel' ? 1.2 * k : 0) : 30 + Math.sin(s / 2)));
      klop.push(r2(variant === 'stop' && wot && k > 0.45 ? 3.5 * (k - 0.4) * 6 : 0, 1));
      iat.push(r2(28 + (wot ? 9 * k : 1.5 * Math.sin(s / 7)), 1));
      speed.push(Math.round(wot ? 60 + 90 * k : 35 + 8 * Math.sin(s / 5)));
    }
    return { t, keys: { rpm, boost_kpa: boost, lambda: lam, ignition: ign, klop_indicatie: klop, intake_temp: iat, speed }, wot: [[20, 38]] };
  };
  let LOGS = [
    { id: 'log-stock', name: 'stock, 3e versnelling', started: t0() - 86400 * 2 + 600, duration_s: 60, samples: 300, hz: 5, variant: 'stock' },
    { id: 'log-koppel', name: 'na profiel Meer koppel', started: t0() - 86400, duration_s: 60, samples: 300, hz: 5, variant: 'koppel' },
    { id: 'log-stop', name: 'proef met te veel voorsprong', started: t0() - 3600 * 5, duration_s: 60, samples: 300, hz: 5, variant: 'stop' },
  ];
  let running = null;
  let logSeq = 0;
  function health(log, baseline) {
    const rel = baseline ? 't.o.v. stock-log' : 'indicatief (forumbron)';
    const series = logSeries(log.variant);
    const f = [];
    if (log.variant === 'stock') return { health: { verdict: 'goed', findings: [{ level: 'goed', text: 'Gesimuleerd log: geen opvallende afwijkingen bij volgas.', basis: 'gemeten' }], summary_nl: 'Het volgas-stuk ziet er gewoon uit. Gebruik dit log als vergelijking voor latere logs.', wot_windows: 1 }, series };
    if (log.variant === 'koppel') {
      f.push({ level: 'goed', text: 'Turbodruk volgt het doel zonder pieken.', signal: 'boost_kpa', basis: baseline ? 't.o.v. stock-log' : 'gemeten' });
      f.push({ level: 'let_op', text: baseline ? 'De ontstekingsvoorsprong is bij volgas gemiddeld 1,2° lager dan in het stock-log. De motor nam dus iets terug.' : 'De ontstekingsvoorsprong zakt bij volgas. Zonder stock-log kan AutoCAN niet zeggen of dat meer is dan normaal.', signal: 'ignition', t_from: 28, t_to: 38, basis: rel });
      return { health: { verdict: 'let_op', findings: f, summary_nl: 'Let op: kijk naar de ontsteking in het laatste deel van het volgas-stuk. Gesimuleerde bevinding.', wot_windows: 1 }, series };
    }
    f.push({ level: 'stop', text: baseline ? 'De klopindicatie is veel hoger dan in het stock-log, vooral boven 4500 tpm.' : 'De klopindicatie loopt op tijdens volgas. Een log van je stock-beeld ontbreekt, dus dit is een richtwaarde.', signal: 'klop_indicatie', t_from: 29, t_to: 38, basis: rel });
    f.push({ level: 'let_op', text: 'Het mengsel wordt rijker dan het doel in het laatste deel van het volgas-stuk.', signal: 'lambda', t_from: 30, t_to: 38, basis: rel });
    return { health: { verdict: 'stop', findings: f, summary_nl: 'Stop: de motor neemt veel ontsteking terug. Rij niet verder met dit beeld voordat je weet waarom. Gesimuleerde bevinding.', wot_windows: 1 }, series };
  }

  // ---- flash (simulated)
  const PHASE_IDS = ['sessie', 'beveiliging', 'wissen', 'download', 'overdracht', 'controle', 'reset'];
  let flash = { state: 'idle', phase: null, progress: 0, message: '', dry_run: false, dry_run_done_for: null, recovery: [], verify: null };
  let timer = null;
  const batt = Q.get('tunebatt') ? Number(Q.get('tunebatt')) : 12.8;
  function preflight(body) {
    const i = body.image ? IMAGES.find((x) => x.id === body.image) : null;
    const fam = FAMILIES[famKey];
    const wired = !S.conn || !S.conn.adapter || ['serial', 'usb', 'virtual'].includes(S.conn.adapter.transport);
    const backup = IMAGES.find((x) => x.stock && x.verified && x.ecu_key === ecuKey());
    const checks = [
      { id: 'allow_write', label: 'Wijzigen in de auto toestaan staat aan', ok: !!S.settings.allow_write, detail: S.settings.allow_write ? '' : 'Zet dit aan bij Instellingen. Het gaat vanzelf weer uit bij elke nieuwe verbinding.' },
      { id: 'wired', label: 'De adapter zit met een kabel in de auto', ok: S.conn && S.conn.state === 'connected' ? wired : null, detail: S.conn && S.conn.state === 'connected' ? (wired ? '' : 'Wifi en bluetooth zijn niet toegestaan.') : 'Er is geen verbinding met de auto.' },
      { id: 'speed', label: 'De auto staat stil', ok: S.conn && S.conn.state === 'connected' ? true : null, detail: 'Snelheid 0 km/u.' },
      { id: 'rpm', label: 'De motor staat uit', ok: S.conn && S.conn.state === 'connected' ? true : null, detail: 'Toerental 0.' },
      { id: 'battery', label: 'De Accu staat op minstens 12,6 V', ok: batt >= 12.6, detail: `Gemeten: ${String(batt).replace('.', ',')} V.` },
      { id: 'charger', label: 'Er hangt een acculader aan de auto', ok: !!body.charger_connected, human: true, detail: body.charger_connected ? '' : 'Bevestig dit hierboven.' },
      { id: 'estop', label: 'De noodstop is niet actief', ok: !(S.scripts && S.scripts.estop), detail: '' },
      { id: 'backup', label: 'Er is een gecontroleerde back-up van precies deze ECU', ok: !!backup, detail: backup ? `Beeld ${backup.label}, controlesom en handtekening kloppen.` : 'Markeer eerst een gelezen beeld als stock.' },
      { id: 'method', label: 'Er is een methode voor deze ECU', ok: fam.autocan === 'volledig', detail: fam.autocan === 'volledig' ? 'Plug-in “sim”.' : 'Geen methode-plug-in voor deze ECU. Exporteer het bestand en schrijf het met een gereedschap.' },
      { id: 'checksum', label: 'De controlesom van het beeld klopt', ok: i ? (fam.autocan === 'volledig' ? i.checksum === 'ok' : null) : null, detail: i ? (fam.autocan === 'volledig' ? '' : 'Voor deze ECU is geen controlesom-plug-in: onbekend.') : 'Kies een beeld.' },
      { id: 'dryrun', label: 'Een proefrun op ditzelfde beeld is gelukt', ok: !!(i && flash.dry_run_done_for === i.id), detail: i && flash.dry_run_done_for === i.id ? '' : 'Doe de proefrun hieronder.' },
    ];
    const problems = checks.filter((c) => c.ok !== true).map((c) => c.detail || c.label).filter(Boolean);
    return { ok: checks.every((c) => c.ok === true), problems, checks };
  }
  function runFlash(dry, imageId) {
    clearTimeout(timer);
    flash = { state: 'running', phase: PHASE_IDS[0], progress: 0.02, message: dry ? 'Proefrun: er wordt niets geschreven.' : 'Bezig met schrijven…', dry_run: dry, dry_run_done_for: flash.dry_run_done_for, recovery: [], verify: null };
    let i = 0;
    const step = () => {
      if (flash.state !== 'running') return;
      i += 1;
      if (i >= PHASE_IDS.length) {
        flash = { ...flash, state: 'done', phase: 'reset', progress: 1, message: dry ? 'Proefrun klaar.' : 'Klaar. De gesimuleerde ECU is herstart.', dry_run_done_for: dry ? imageId : flash.dry_run_done_for, verify: dry ? null : { ok: true, text: 'De gesimuleerde ECU is teruggelezen en komt overeen met het beeld.' } };
        return;
      }
      flash = { ...flash, phase: PHASE_IDS[i], progress: (i + 0.5) / PHASE_IDS.length };
      timer = setTimeout(step, 650);
    };
    timer = setTimeout(step, 650);
  }

  // ---------------------------------------------------------------- v4.1 AI-lus (simulated)
  const LIVE_COLS = [['rpm', 'tpm'], ['speed', 'km/u'], ['boost', 'kPa'], ['lambda', ''], ['advance', '°'], ['iat', '°C']];
  const AVAILABLE = [['rpm', 'tpm', 'Toerental'], ['speed', 'km/u', 'Snelheid'], ['load', '%', 'Motorbelasting'], ['map', 'kPa', 'Inlaatdruk (absoluut)'], ['boost', 'kPa', 'Turbodruk (inlaatdruk min luchtdruk)'],
    ['iat', '°C', 'Inlaattemperatuur'], ['lambda', '', 'Lambda (gemeten of gevraagd)'], ['advance', '°', 'Ontstekingsvoorsprong'], ['klop', '', 'Klop-indicatie (indirect)'], ['coolant', '°C', 'Koelvloeistof'], ['pedal', '%', 'Gaspedaal']];
  let logCfg = { columns: null, hz: 10, extra: {}, extra_units: {}, dids: [], by: 'mens' };
  const cfgJson = () => ({ ...logCfg, available: AVAILABLE.map(([column, unit, label]) => ({ column, unit, label })), hz_range: [1, 20], max_dids: 8,
    text: 'Demo. Extra fabrikantwaarden worden alleen gelezen (dienst 0x22, fysiek adres, hoogstens 1 keer per seconde). Een formule komt van jou of je bron; AutoCAN verzint er geen.' });
  // One simulated drive: idle, a wide-open-throttle pull from 20 s to 38 s, then easing off. Deterministic in t.
  const simRow = (t) => {
    const s = t % 60, wot = s >= 20 && s <= 38, k = wot ? (s - 20) / 18 : 0;
    return [r2(wot ? 2200 + 4100 * k : 1400 + 500 * Math.sin(s / 4), 0), r2(wot ? 60 + 90 * k : 35 + 8 * Math.sin(s / 5), 0), r2(wot ? 105 + 90 * Math.sin(Math.min(1, k * 1.6) * Math.PI / 2) : 100 + 4 * Math.sin(s / 3)),
      r2(wot ? 0.9 - 0.06 * k : 1.0 + 0.01 * Math.sin(s), 3), r2(wot ? 22 - 8 * k : 30 + Math.sin(s / 2), 1), r2(28 + (wot ? 9 * k : 1.5 * Math.sin(s / 7)), 1)];
  };
  const liveCols = () => LIVE_COLS.filter(([c]) => !logCfg.columns || logCfg.columns.includes(c));
  const liveAnswer = (since, max) => {
    if (!running) return { active: false, id: null, cursor: since, more: false, lost: 0, columns: [], units: {}, row_format: ['t'], rows: [], events: [], hz: null, text: 'Er loopt geen log. Start er een met tune_log_start.' };
    const hz = running.hz, n = Math.max(0, Math.floor((now() - running.started) * hz));
    const from = Math.max(0, Math.min(since, n)), to = Math.min(n, from + max);
    const cols = liveCols(), idx = cols.map(([c]) => LIVE_COLS.findIndex((x) => x[0] === c));
    const rows = [];
    for (let i = from; i < to; i++) { const t = r2(i / hz, 2); const v = simRow(i / hz); rows.push([t, ...idx.map((j) => v[j])]); }
    const events = [];
    for (let i = from; i < to; i++) { const t = i / hz, s = t % 60, prev = (i - 1) / hz % 60; if (s >= 20 && prev < 20 && i > 0) events.push({ seq: i, t: r2(t, 2), kind: 'wot_start', text: 'Volgas begint', value: null }); if (s > 38 && prev <= 38 && i > 0) events.push({ seq: i + 1, t: r2(t, 2), kind: 'wot_end', text: 'Volgas eindigt', value: null }); }
    return { active: true, id: running.id, cursor: to, more: to < n, lost: 0, columns: cols.map(([c]) => c), units: Object.fromEntries(cols), row_format: ['t', ...cols.map(([c]) => c)], rows, events, hz };
  };
  const LOG_COLS = ['rpm', 'boost', 'lambda', 'advance'];
  const logById = (id) => { const l = LOGS.find((x) => x.id === id); if (!l) throw new HttpErr(404, 'no_data', 'Dit log bestaat niet (meer).'); return l; };
  const NOTES = new Map();
  // CSV import: the demo recognises a handful of header names and says what it did with each (the real backend: autocan/tune/logimport.py).
  const HEADER_MAP = { rpm: ['rpm', 'toerental', 'engine speed', 'motordrehzahl'], boost: ['boost', 'boost kpa', 'turbodruk'], lambda: ['lambda'], advance: ['timing', 'ignition', 'advance', 'ontsteking', 'zuendwinkel'], iat: ['iat', 'intake temp'], speed: ['speed', 'snelheid', 'vehicle speed'] };
  const UNIT = { rpm: 'tpm', boost: 'kPa', lambda: '', advance: '°', iat: '°C', speed: 'km/u' };
  function importCsv(text, name, mapping) {
    const lines = String(text).split(/\r?\n/).filter((l) => l.trim());
    if (lines.length < 3) throw new HttpErr(400, 'bad_request', 'Het bestand heeft geen metingen: een kopregel en minstens twee regels.');
    const sep = [';', '\t', ','].map((c) => [c, lines[0].split(c).length]).sort((a, b) => b[1] - a[1])[0][0];
    const headers = lines[0].split(sep).map((h) => h.trim().replace(/^"|"$/g, ''));
    const mapped = new Set();
    const report = headers.map((h) => {
      if (/^(time|tijd|t|zeit)(\s*\(.*\))?$/i.test(h)) return { header: h, column: 't', unit: 's', note: 'tijdkolom' };
      const key = h.toLowerCase().replace(/\s*\(.*\)\s*$/, '');
      const unitOf = (/\(([^)]*)\)/.exec(h) || [])[1] || '';
      if (h in mapping) return mapping[h] ? { header: h, column: mapping[h], unit: UNIT[mapping[h]] || unitOf, note: 'zo gekozen door jou' } : { header: h, column: null, note: 'weggelaten op verzoek' };
      const col = Object.keys(HEADER_MAP).find((c) => HEADER_MAP[c].includes(key));
      if (!col || mapped.has(col)) return { header: h, column: null, note: 'niet herkend: weggelaten (kies zelf een koppeling)' };
      mapped.add(col);
      return { header: h, column: col, unit: UNIT[col], unit_from: unitOf || UNIT[col], note: unitOf && unitOf !== UNIT[col] ? 'eenheid niet exact om te rekenen: kolom weggelaten' : 'herkend aan de kolomnaam' };
    });
    const rows = lines.length - 1;
    const id = `log-import-${++logSeq}`;
    const dur = Math.max(1, Math.round(rows / 10));
    LOGS = [{ id, name: name || 'import', started: now(), duration_s: dur, samples: rows, hz: 10, variant: 'stock', source: 'import' }, ...LOGS];
    return { id, rows, duration_s: dur, columns: report.filter((r) => r.column && r.column !== 't').map((r) => r.column), mapping: report,
      warnings: report.some((r) => !r.column) ? ['Een of meer kolommen zijn niet gebruikt. AutoCAN raadt geen eenheden of koppelingen.'] : [] };
  }
  // Proposals and werkboeken (simulated). A seeded proposal "from your AI" so the screen has something to show.
  const SESSIONS = [];
  let sessSeq = 0, propSeq = 0;
  const addStep = (sess, kind, text, author, extra = {}) => { const st = { n: sess.steps.length + 1, at: now(), kind, author, text, ref: null, ...extra }; sess.steps.push(st); sess.updated = st.at; return st; };
  const newSession = (goal, title, author) => { const x = { id: `ts_${(++sessSeq).toString(16).padStart(12, '0')}`, title: title || goal, goal, ecu_key: ecuKey(), created: now(), updated: now(), author, steps: [], status: 'open', trusted: true }; SESSIONS.unshift(x); return x; };
  const PROPOSALS = [];
  function makeProposal(body, author) {
    const base = img(body.image);
    if (!Array.isArray(body.edits) || !body.edits.length) throw new HttpErr(400, 'bad_request', 'Geef minstens één wijziging.');
    const stock = stockImg() || base;
    const edits = body.edits.map((e) => {
      const d = defOf(e.table);
      if (d && forbidden(d)) throw new HttpErr(403, 'blocked', `Een voorstel in een verboden tabel wordt altijd geweigerd. ${NOTE_FORBIDDEN[d.category] || ''}`);
      if (!e.reason || !String(e.reason).trim()) throw new HttpErr(400, 'bad_request', 'Geef bij elke wijziging een reden.');
      const old = d && stock.tables[e.table] && stock.tables[e.table][e.row] ? stock.tables[e.table][e.row][e.col] : null;
      const at = d ? `${d.y ? `${d.ya[0]} ${d.y[e.row]} ${d.ya[1]}, ` : ''}${d.x ? `${d.xa[0]} ${d.x[e.col]} ${d.xa[1]}` : ''}` || 'enkele waarde' : null;
      return { table: e.table, row: e.row, col: e.col, value: e.value, old, at, reason: String(e.reason) };
    });
    const issues = check(base, edits);
    const rec = { id: `vs_${(++propSeq).toString(16).padStart(8, '0')}`, at: now(), author, profile: body.profile || null, image: body.image, def: body.def, edits: edits.length, editset: { edits, profile: body.profile || null, author, note: body.note || '' }, issues, kind: 'vrij', note: body.note || '', session: body.session || null };
    PROPOSALS.unshift(rec);
    if (body.session) { const sx = SESSIONS.find((z) => z.id === body.session); if (sx) addStep(sx, 'proposal', `Voorstel met ${edits.length} wijzigingen.`, author, { ref: rec.id }); }
    return { proposal: { id: rec.id, text: 'Dit is een voorstel. Alleen een mens kan het in de app bekijken en toepassen.' }, editset: rec.editset, issues, blocking: hasBlock(issues), applied: false, session_step: null };
  }
  {
    const s0 = newSession('Soepeler gaspedaal onder 3000 tpm, zonder minder ontsteking', null, 'agent:Claude');
    s0.created -= 3600; addStep(s0, 'note', 'Gesimuleerd voorbeeld. Eerst een basislog van de auto zoals hij nu is.', 'agent:Claude');
    addStep(s0, 'log', 'Basislog gemaakt: 60 seconden met een volgas-stuk in de 3e versnelling.', 'agent:Claude', { ref: 'log-stock' });
    addStep(s0, 'health', 'Het basislog ziet er gewoon uit: geen opvallende afwijkingen bij volgas.', 'agent:Claude', { ref: 'log-stock' });
    try {
      makeProposal({ image: IMAGES[0].id, def: DEF_ID, session: s0.id, note: 'Kleine stap: het pedaal onder halve belasting 3 % rustiger. Ik meet daarna opnieuw en vergelijk met het basislog.',
        edits: [1, 2].flatMap((r) => [0, 1, 2, 3].map((c) => ({ table: 'Pedaal_naar_koppel', row: r, col: c, value: r2(defOf('Pedaal_naar_koppel').stock()[r][c] * 0.97), reason: 'Rustiger pedaalrespons in lage belasting en laag toerental: minder onnodig koppel bij lichte pedaalstand.' }))) }, 'agent:Claude');
    } catch (e) { console.debug('geen voorbeeldvoorstel', e && e.message); }
  }
  // v4.2 "AI vraagt, jij keurt goed" (simulated): requests of an outside AI; only the person approves. Two seeded examples.
  const REQ_KINDS = { apply: 'Wijzigingen toepassen (nieuw beeld)', export: 'Beeld exporteren', mark_stock: 'Stock-beeld aanwijzen', set_limits: 'Koppelgrens of profiel zetten', set_roles: 'Rollen van tabellen zetten', flash: 'De motorcomputer schrijven', mapfind_save: 'Gevonden kaarten als definitie bewaren', checksum_fix: 'Checksums corrigeren (nieuw beeld)' };
  const REQ_PARAMS = { apply: ['image', 'def', 'edits', 'profile', 'note', 'proposal'], export: ['image', 'def'], mark_stock: ['image', 'ecu'], set_limits: ['drivetrain_limit_nm', 'profile'], set_roles: ['def', 'roles'], flash: ['image', 'def'], mapfind_save: ['image', 'name', 'maps'], checksum_fix: ['image', 'plugin'] };
  const REQ_STATE = { wacht: 'wacht op jou', uitgevoerd: 'uitgevoerd', mislukt: 'mislukt', geweigerd: 'geweigerd door jou', verlopen: 'verlopen (na 24 uur)' };
  const REQUESTS = [];
  let reqSeq = 0;
  const reqPub = (r) => ({ ...r, kind_nl: REQ_KINDS[r.kind], state_nl: REQ_STATE[r.state] || r.state, trusted: true,
    needs: r.kind === 'flash' ? ['confirm', 'charger_connected', 'serial'] : r.kind === 'set_limits' && r.params.drivetrain_limit_nm != null ? ['confirm', 'drivetrain_limit_nm'] : ['confirm'] });
  function makeRequest(body, agent) {
    const kind = body.kind;
    if (kind === 'plugins' || kind === 'delete_image') throw new HttpErr(403, 'blocked', 'Dat beslist alleen een mens, zonder verzoek.');
    if (!REQ_KINDS[kind]) throw new HttpErr(400, 'bad_request', `Onbekend soort verzoek. Kies uit: ${Object.keys(REQ_KINDS).join(', ')}.`);
    const params = body.params || {};
    const extra = Object.keys(params).filter((k) => !REQ_PARAMS[kind].includes(k));
    if (extra.length) throw new HttpErr(400, 'bad_request', `Onbekend veld in 'params' voor ${kind}: ${extra.join(', ')}.`);
    if (!body.reason || String(body.reason).trim().length < 10) throw new HttpErr(400, 'bad_request', 'Geef een reden van minstens 10 tekens.');
    const chk = { stock: (stockImg() || {}).id || null, limits: { drivetrain_limit_nm: limitNm }, issues: [], diff: [], summary: REQ_KINDS[kind] + '. Gesimuleerd verzoek.' };
    if (kind === 'apply') {
      const p = params.proposal ? PROPOSALS.find((x) => x.id === params.proposal) : null;
      const edits = p ? p.editset.edits : params.edits || [];
      if (edits.some((e) => { const d = defOf(e.table); return d && forbidden(d); })) throw new HttpErr(403, 'blocked', 'Verzoek geweigerd: een verboden tabel.');
      Object.assign(params, { image: p ? p.image : params.image, def: p ? p.def : params.def, edits });
      chk.diff = edits; chk.issues = check(img(params.image), edits);
      chk.summary = `${edits.length} wijziging(en); een nieuw beeld, niets naar de auto. Gesimuleerd verzoek.`;
    }
    if (kind === 'set_limits') chk.summary = `Koppelgrens van ${limitNm || 'geen'} naar ${params.drivetrain_limit_nm} Nm. Controleer het getal in de gegevens van je versnellingsbak.`;
    if (kind === 'mapfind_save') { params.maps = (params.maps || []).map(({ role, ...m }) => m); chk.tables = params.maps.map((m) => m.name); chk.summary = `${params.maps.length} gevonden kaart(en) als nieuwe kaartdefinitie bewaren, zonder rol. Gesimuleerd verzoek.`; }
    if (kind === 'flash') chk.summary = 'Dit beeld naar de gesimuleerde ECU schrijven. Bij goedkeuren bevestig jij de acculader en typ je het serienummer.';
    const t = now();
    const r = { id: `tr_${(++reqSeq).toString(16).padStart(12, '0')}`, kind, params, agent, reason: String(body.reason).slice(0, 1000), session: body.session || null, created: t, expires: t + 86400, state: 'wacht', check: chk, result: null, error: null, decided: null, decided_by: null };
    REQUESTS.unshift(r);
    return r;
  }
  function approveRequest(r, body) {
    if (r.state !== 'wacht') throw new HttpErr(403, 'blocked', `Dit verzoek is al afgehandeld (status: ${REQ_STATE[r.state] || r.state}).`);
    if (body.confirm !== true) throw new HttpErr(400, 'bad_request', 'Bevestig dat je dit verzoek wilt uitvoeren (confirm: true).');
    const p = r.params;
    let result = null;
    if (r.kind === 'set_limits') {
      if (p.drivetrain_limit_nm != null && Number(body.drivetrain_limit_nm) !== p.drivetrain_limit_nm) throw new HttpErr(400, 'bad_request', 'Typ de koppelgrens van het verzoek zelf over.');
      if (p.drivetrain_limit_nm != null) limitNm = p.drivetrain_limit_nm;
      result = { limits: { drivetrain_limit_nm: limitNm } };
    } else if (r.kind === 'apply') {
      const base = img(p.image);
      const out = mkImage(`Bewerkt (verzoek) ${IMAGES.length}`, { source: 'edited', parent: base.id, note: `${p.edits.length} cellen aangepast op verzoek.` }, applyEdits(base, p.edits));
      IMAGES = [...IMAGES, out];
      const pr = p.proposal && PROPOSALS.find((x) => x.id === p.proposal); if (pr) pr.applied_image = out.id;
      result = { image: pub(out) };
    } else if (r.kind === 'mark_stock') {
      IMAGES = IMAGES.map((x) => ({ ...x, stock: x.id === p.image }));
      result = { image: pub(img(p.image)) };
    } else if (r.kind === 'flash') {
      if (body.charger_connected !== true) throw new HttpErr(400, 'bad_request', 'Bevestig dat de acculader aangesloten is en aanstaat.');
      if (String(body.serial || '').trim() !== IDENT[famKey].serial) throw new HttpErr(403, 'blocked', 'Het serienummer dat je typte komt niet overeen met de ECU.');
      const pf = preflight({ image: p.image, charger_connected: true });
      const bad = pf.checks.find((c) => c.ok !== true && c.id !== 'dryrun');
      if (bad) throw new HttpErr(403, 'blocked', `Schrijven geweigerd: ${bad.detail || bad.label}`);
      runFlash(false, p.image);
      result = { flash: { ...flash } };
    } else {
      result = { ok: true, demo: 'Gesimuleerd uitgevoerd.' };
    }
    Object.assign(r, { state: 'uitgevoerd', decided: now(), decided_by: 'mens', result });
    return reqPub(r);
  }
  try {
    makeRequest({ kind: 'set_limits', params: { drivetrain_limit_nm: 480 }, reason: 'Gesimuleerd voorbeeld: volgens de fiche van de versnellingsbak mag die 480 Nm. Zonder grens weigert AutoCAN elke koppelverhoging.' }, 'agent:Claude');
    if (PROPOSALS[0]) makeRequest({ kind: 'apply', params: { proposal: PROPOSALS[0].id }, reason: 'Gesimuleerd voorbeeld: het voorstel uit het werkboek toepassen, daarna meet ik opnieuw en vergelijk met het basislog.' }, 'agent:Claude');
  } catch (e) { console.debug('geen voorbeeldverzoek', e && e.message); }

  // Proxi-learn (Functies screen): recipes in memory. The diff is computed from the two pasted hex dumps, like the real backend does.
  const hexBytes = (t) => { const m = String(t || '').match(/[0-9a-fA-F]{2}/g); return m ? m.map((x) => parseInt(x, 16)) : []; };
  const bitsOf = (v) => v.toString(2).padStart(8, '0');
  const LEARNED = [];
  function learnDiff(body) {
    const a = hexBytes(body.before), b = hexBytes(body.after);
    if (!a.length || !b.length) throw new HttpErr(400, 'bad_request', 'Plak allebei de uitlezingen als hexadecimale tekst, bijvoorbeeld 4F 55 54.');
    if (a.length !== b.length) throw new HttpErr(400, 'bad_request', `De uitlezingen zijn niet even lang (${a.length} en ${b.length} bytes). Dan is het niet hetzelfde blok: lees beide opnieuw uit in dezelfde tool.`);
    const base = body.index_base === 0 || body.index_base === 1 ? body.index_base : null;
    const changes = [];
    a.forEach((x, i) => { const y = b[i]; if (x === y) return; const xor = x ^ y; const bits = (m) => [0, 1, 2, 3, 4, 5, 6, 7].filter((k) => m & (1 << k));
      changes.push({ index0: i, byte_no: base == null ? null : i + base, byte_no_als_0: i, byte_no_als_1: i + 1, before: x.toString(16).toUpperCase().padStart(2, '0'), after: y.toString(16).toUpperCase().padStart(2, '0'), before_bits: bitsOf(x), after_bits: bitsOf(y), changed_bits: bits(xor), bits_set: bits(xor & y), bits_cleared: bits(xor & x) }); });
    const warnings = [];
    if (changes.length > 4) warnings.push(`${changes.length} bytes zijn veranderd. Bij één gewijzigde instelling zijn dat er meestal maar enkele; tellers, controlegetallen of een tweede wijziging kunnen meespelen. Controleer welke bytes echt bij jouw wijziging horen.`);
    if (base == null) warnings.push('De bytenummering (vanaf 0 of 1) is voor deze uitlezing niet te bewijzen: beide nummers staan erbij. Kies zelf een nummering alleen als je die zeker weet.');
    const c0 = changes[0];
    const summary = !changes.length ? 'De twee uitlezingen zijn gelijk: er is niets veranderd. Controleer of je echt de nieuwe uitlezing hebt geplakt.'
      : changes.length === 1 ? `Eén byte is veranderd: ${c0.byte_no != null ? `byte ${c0.byte_no}` : `byte ${c0.byte_no_als_0} (vanaf 0) of ${c0.byte_no_als_1} (vanaf 1)`}, van ${c0.before} naar ${c0.after}.` : `${changes.length} bytes zijn veranderd.`;
    return { identical: !changes.length, length: a.length, before_sha256: hex64(`b|${body.before}`), after_sha256: hex64(`a|${body.after}`), index_base: { base, method: base == null ? null : 'gekozen door jou', evidence: [], conflict: false }, changes, warnings, summary_nl: summary, read_only: true };
  }
  const learnedPublic = (r) => ({ ...r, can_apply: 'nee', same_vin: false, fits: 'zelfde_model', safety_note_nl: 'Of deze byte veiligheidsrelevant is, weten we niet. Behandel een geleerde byte als onbekend en schrijf er niet naartoe zonder de gewone, door een mens bevestigde coderingsstap.',
    ...(r.provenance !== 'zelf geleerd' ? { warning_nl: 'Dit recept komt van iemand anders en is niet geverifieerd. Het is een aanwijzing, geen feit: controleer het op je eigen auto met twee uitlezingen voor je er iets op baseert.' } : {}) });
  async function learnedRoute(method, seg, body, query) {
    const id = seg[2] ? decodeURIComponent(seg[2]) : null;
    if (method === 'GET' && !id) return { items: LEARNED.map(learnedPublic), count: LEARNED.length, imported: LEARNED.filter((r) => r.provenance !== 'zelf geleerd').length,
      summary_nl: LEARNED.length ? `${LEARNED.length} geleerd(e) recept(en).` : 'Je hebt nog niets geleerd. Lees de proxi twee keer uit, met één gewijzigde instelling ertussen.', note_nl: 'Geleerde recepten beschrijven alleen bytes. Ze schrijven niets naar de auto. Demo: er is geen echte auto.' };
    if (method === 'POST' && id === 'diff') return learnDiff(body);
    if (method === 'POST' && !id) {
      const name = String(body.name || '').trim();
      if (name.length < 3) throw new HttpErr(400, 'bad_request', "Geef de wijziging een naam, bijvoorbeeld 'Achterruitverwarming nazorg aan'. Dat is wat jij zelf veranderde.");
      const d = learnDiff(body);
      let changes = d.changes;
      if (Array.isArray(body.indexes)) changes = changes.filter((c) => body.indexes.includes(c.index0));
      if (!changes.length) throw new HttpErr(400, 'bad_request', 'Er is niets veranderd tussen de twee uitlezingen.');
      const rid = `geleerd-${hex64(name + d.before_sha256).slice(0, 12)}`;
      const rec = { format: 'autocan-learned-recipes', version: 1, id: rid, name, note: String(body.note || ''), status: 'bevestigd door de eigenaar', human_confirmed: true, provenance: 'zelf geleerd', learned_at: new Date().toISOString().slice(0, 10),
        car: { make: body.make || null, model: body.model || null, year: Number.isInteger(body.year) ? body.year : null }, dumps: { before_sha256: d.before_sha256, after_sha256: d.after_sha256, length: d.length }, index_base: { base: d.index_base.base, method: d.index_base.method }, changes, safety: 'onbekend', apply_mode: 'none' };
      const at = LEARNED.findIndex((r) => r.id === rid);
      if (at >= 0) LEARNED[at] = rec; else LEARNED.unshift(rec);
      return { stored: true, updated: at >= 0, recipe: learnedPublic(rec), message_nl: 'Opgeslagen als geleerd recept.' };
    }
    if (method === 'GET' && id === 'export') {
      const ids = (query.get('ids') || '').split(',').filter(Boolean);
      const recs = LEARNED.filter((r) => !ids.length || ids.includes(r.id)).map(({ human_confirmed, status, ...r }) => ({ ...r, origin: r.provenance }));
      return { format: 'autocan-learned-recipes', version: 1, exported_at: new Date().toISOString().slice(0, 10), count: recs.length, recipes: recs, note_nl: 'Door de eigenaar zelf geleerd uit twee uitlezingen. Niet geverifieerd door AutoCAN.' };
    }
    if (method === 'POST' && id === 'import') {
      let payload = body;
      if (body instanceof FormData) { const f = body.get('file'); try { payload = JSON.parse(await f.text()); } catch { throw new HttpErr(400, 'bad_request', 'Dit bestand is geen geldig recept-bestand.'); } }
      const recs = payload && payload.format === 'autocan-learned-recipes' && Array.isArray(payload.recipes) ? payload.recipes : null;
      if (!recs) throw new HttpErr(400, 'bad_request', 'Dit is geen recept-bestand van AutoCAN.');
      let added = 0, skipped = 0;
      for (const r of recs) {
        if (!r || typeof r.id !== 'string' || !Array.isArray(r.changes) || LEARNED.some((x) => x.id === r.id)) { skipped++; continue; }
        LEARNED.push({ format: 'autocan-learned-recipes', version: 1, id: r.id, name: String(r.name || '').slice(0, 120), note: String(r.note || '').slice(0, 600), status: 'niet geverifieerd', human_confirmed: false, provenance: 'van een andere gebruiker, niet geverifieerd',
          learned_at: String(r.learned_at || ''), car: r.car || {}, dumps: r.dumps || {}, index_base: r.index_base || { base: null }, changes: r.changes.slice(0, 32), safety: 'onbekend', apply_mode: 'none' });
        added++;
      }
      return { imported: added, skipped, summary_nl: `${added} recept(en) ingelezen, ${skipped} overgeslagen. Ze staan als niet geverifieerd.` };
    }
    if (method === 'GET' && id) { const r = LEARNED.find((x) => x.id === id); if (!r) throw new HttpErr(404, 'no_data', 'Dit geleerde recept bestaat niet.'); return learnedPublic(r); }
    if (method === 'DELETE' && id) { const at = LEARNED.findIndex((x) => x.id === id); if (at < 0) throw new HttpErr(404, 'no_data', 'Dit geleerde recept bestaat niet.'); LEARNED.splice(at, 1); return { ok: true }; }
    return undefined;
  }

  return async (method, p, seg, body, query) => {
    if (seg[0] === 'functions' && seg[1] === 'learned') return learnedRoute(method, seg, body, query);
    if (seg[0] !== 'tune') return undefined;
    const sub = seg[1];
    const fam = FAMILIES[famKey];
    if (method === 'GET' && sub === 'status') {
      return { sim: famKey === 'sim', ident: identified ? IDENT[famKey] : null, family: identified ? fam : null, notes: ['Alle waarden in deze demo zijn verzonnen.'],
        plugins: [{ name: 'sim', families: ['sim'], source: 'sim' }], limits: { drivetrain_limit_nm: limitNm }, profiles: PROFILES, user_plugins_enabled: false, journal_pending: false, agent_proposals: PROPOSALS.map((p) => ({ ...p })) };
    }
    if (method === 'POST' && sub === 'ident') { identified = true; return { ident: IDENT[famKey], family: fam, confidence: IDENT[famKey].family_confidence }; }
    if (method === 'GET' && sub === 'families') return { items: Object.values(FAMILIES) };
    if (sub === 'images' && !seg[2]) {
      if (method === 'GET') return { items: IMAGES.map(pub) };
      if (method === 'POST') {
        const f = body instanceof FormData ? body.get('file') : null;
        if (!f) throw new HttpErr(400, 'bad_request', "Geen bestand ontvangen (veld 'file').");
        if (f.size > 16 * 1024 * 1024) throw new HttpErr(413, 'bad_request', 'Dit beeld is groter dan 16 MB.');
        const label = (body.get('label') || '').trim() || f.name;
        const i = mkImage(label, { size: f.size, source: 'import', note: 'Demo: de inhoud van het bestand wordt niet gelezen; de tabellen zijn die van de gesimuleerde ECU.' });
        IMAGES = [...IMAGES, i];
        return pub(i);
      }
    }
    if (sub === 'images' && seg[2]) {
      const id = decodeURIComponent(seg[2]);
      if (method === 'POST' && seg[3] === 'stock') {
        const i = img(id);
        if (body && body.confirm !== true) throw new HttpErr(400, 'bad_request', 'Bevestig dat dit het originele beeld van de motorcomputer is (confirm: true).');
        let key = null;
        if (body && body.attach_ident === true) key = ecuKey();
        else if (body && body.ecu != null) key = typedEcuKey(body.ecu);   // offline path: the human types what the image belongs to
        if (key) IMAGES = IMAGES.map((x) => (x.id === i.id ? { ...x, ecu_key: key, stock: true } : (x.ecu_key === key ? { ...x, stock: false } : x)));
        else IMAGES = IMAGES.map((x) => ({ ...x, stock: x.id === i.id }));
        return pub(img(id));
      }
      if (method === 'DELETE') { const i = img(id); if (i.stock) throw new HttpErr(400, 'bad_request', 'Je stock-beeld kan je niet verwijderen.'); IMAGES = IMAGES.filter((x) => x.id !== id); return { ok: true }; }
    }
    if (sub === 'defs') {
      if (method === 'GET') return { items: DEFS };
      if (method === 'POST') {
        const f = body instanceof FormData ? body.get('file') : null;
        if (!f) throw new HttpErr(400, 'bad_request', "Geen bestand ontvangen (veld 'file').");
        if (!/\.(xdf|a2l|xml|json)$/i.test(f.name)) throw new HttpErr(400, 'bad_request', 'Dit lijkt geen kaartdefinitie. Verwacht: .xdf, .a2l, een RomRaider/ECUFlash-xml of een AutoCAN-json.');
        const d = { id: hex64('def-' + f.name + Date.now()), name: f.name, fmt: f.name.split('.').pop().toLowerCase(), tables: DEF_TABLES.length, family: famKey, warnings: ['Demo: de inhoud van het bestand wordt niet gelezen; de tabellen zijn die van de gesimuleerde ECU.'] };
        DEFS = [...DEFS, d];
        return d;
      }
    }
    if (method === 'GET' && sub === 'tables') {
      const base = img(query.get('image') || '');
      const stock = stockImg();
      return { items: DEF_TABLES.map((d) => ({ name: d.name, title: d.title, category: d.category, role: d.role, forbidden: forbidden(d), forbidden_reason: forbidden(d) ? NOTE_FORBIDDEN[d.category] : null,
        unit: d.unit, rows: base.tables[d.name].length, cols: base.tables[d.name][0].length, description: d.desc, changed: stock ? changed(base, stock, d.name) : false })) };
    }
    if (method === 'GET' && sub === 'table') {
      const base = img(query.get('image') || '');
      const d = defOf(query.get('name') || '');
      if (!d) throw new HttpErr(404, 'no_data', 'Deze tabel staat niet in de definitie.');
      const stock = stockImg();
      const values = base.tables[d.name];
      return { name: d.name, title: d.title, description: d.desc, category: d.category, role: d.role, forbidden: forbidden(d), forbidden_reason: forbidden(d) ? NOTE_FORBIDDEN[d.category] : null,
        unit: d.unit, rows: values.length, cols: values[0].length, x: d.x, y: d.y, x_axis: d.xa ? { name: d.xa[0], unit: d.xa[1] } : null, y_axis: d.ya ? { name: d.ya[0], unit: d.ya[1] } : null,
        values, raw: values.map((r) => r.map((v) => Math.round(v * 10))), stock: stock && stock.id !== base.id ? stock.tables[d.name] : stock ? stock.tables[d.name] : null };
    }
    if (method === 'POST' && sub === 'check') { const base = img(body.image); return { issues: check(base, body.edits || []) }; }
    if (method === 'POST' && sub === 'apply') {
      const base = img(body.image);
      const edits = body.edits || [];
      const axisEdits = Array.isArray(body.axis_edits) ? body.axis_edits : [];
      if (!edits.length && !axisEdits.length) throw new HttpErr(400, 'bad_request', 'Er zijn geen wijzigingen om toe te passen.');
      if (axisEdits.some((a) => { const d = defOf(a.table); return !d || forbidden(d); })) throw new HttpErr(403, 'blocked', 'Een as van een verboden tabel wordt altijd geweigerd.');
      if (axisEdits.length && SHARED.axisNeedsConfirm && SHARED.axisNeedsConfirm(axisEdits) && body.confirm_axis !== true) throw new HttpErr(422, 'blocked', 'Een aspunt verschuift meer dan 10 % van stock: bevestig de aswijziging eerst.');
      const issues = check(base, edits);
      if (issues.some((i) => i.rule === 'T2')) throw new HttpErr(403, 'blocked', 'Een wijziging in een verboden tabel wordt altijd geweigerd.');
      if (hasBlock(issues)) throw new HttpErr(422, 'blocked', `De wijziging is geweigerd: ${issues.find((i) => i.severity === 'blok').message}`);
      const n = IMAGES.filter((x) => x.source === 'edited').length + 1;
      const label = body.profile ? `Bewerkt (${(PROFILES.find((x) => x.id === body.profile) || {}).title_nl || body.profile}) ${n}` : `Bewerkt ${n}`;
      const out = mkImage(label, { source: 'edited', parent: base.id, note: `${edits.length} ${edits.length === 1 ? 'cel' : 'cellen'} aangepast${body.profile ? `, profiel ${body.profile}` : ''}.` }, applyEdits(base, edits));
      IMAGES = [...IMAGES, out];
      if (body.session) { const sx = SESSIONS.find((z) => z.id === body.session); if (sx) addStep(sx, 'applied', `Toegepast als nieuw beeld (${edits.length} ${edits.length === 1 ? 'cel' : 'cellen'}).`, 'mens', { ref: body.proposal || out.id }); }
      return { image: pub(out), issues };
    }
    if (method === 'GET' && sub === 'diff') {
      const a = img(query.get('a') || ''), b = img(query.get('b') || '');
      const items = [];
      for (const d of DEF_TABLES) {
        const cells = [];
        a.tables[d.name].forEach((row, r) => row.forEach((v, c) => { const w = b.tables[d.name][r][c]; if (Math.abs(v - w) > 1e-9) cells.push({ row: r, col: c, a: v, b: w }); }));
        if (cells.length) items.push({ table: d.name, title: d.title, count: cells.length, cells: cells.slice(0, 50) });
      }
      return { items };
    }
    if (method === 'POST' && sub === 'propose') {
      if (!PROFILES.some((x) => x.id === body.profile)) throw new HttpErr(400, 'bad_request', 'Onbekend profiel.');
      return propose(body.profile, img(body.image));
    }
    if (method === 'PUT' && sub === 'limits') {
      const v = Number(body.drivetrain_limit_nm);
      if (!Number.isFinite(v) || v <= 0 || v > 2000) throw new HttpErr(400, 'bad_request', 'Typ een koppelgrens tussen 1 en 2000 Nm.');
      limitNm = v;
      return { drivetrain_limit_nm: v };
    }
    if (method === 'GET' && sub === 'export' && seg[2]) {
      const i = img(decodeURIComponent(seg[2]));
      const stock = stockImg();
      const edits = [];
      if (stock) for (const d of DEF_TABLES) i.tables[d.name].forEach((row, r) => row.forEach((v, c) => { const s = stock.tables[d.name][r][c]; if (Math.abs(v - s) > 1e-9) edits.push({ table: d.name, row: r, col: c, from: s, to: v }); }));
      if (stock && edits.some((e) => forbidden(defOf(e.table)))) throw new HttpErr(403, 'blocked', 'Een beeld met een wijziging in een verboden tabel wordt niet geëxporteerd.');
      const manifest = { demo: true, stock_sha256: stock ? stock.id : null, edited_sha256: i.id, profile: null, edits, limits: { drivetrain_limit_nm: limitNm }, checksum_status: i.checksum === 'ok' ? 'gecontroleerd (simulator)' : 'onbekend',
        waarschuwing: 'Niet getest op een echte auto. Een gesimuleerd beeld uit de demo.', juridisch: 'Meer vermogen kan je verzekering raken: meld het. Sleutelen aan emissiesystemen is verboden. Een aangepaste auto kan bij de keuring afgekeurd worden.' };
      const enc = new TextEncoder();
      const blob = zip([['manifest.json', enc.encode(JSON.stringify(manifest, null, 1))], ['beeld-demo.bin', enc.encode(`DEMO ${i.id}\n`)]]);
      return new Response(blob, { status: 200, headers: { 'Content-Type': 'application/zip', 'Content-Disposition': `attachment; filename="autocan-tune-demo-${i.id.slice(0, 8)}.zip"` } });
    }
    if (sub === 'logs' && seg[2] === 'config') {
      if (method === 'GET') return cfgJson();
      if (method === 'POST') {
        const hz = Number(body.hz ?? 10);
        if (!Number.isFinite(hz) || hz < 1 || hz > 20) throw new HttpErr(400, 'bad_request', 'De frequentie moet tussen 1 en 20 per seconde liggen.');
        if (body.columns != null) {
          if (!Array.isArray(body.columns) || !body.columns.length) throw new HttpErr(400, 'bad_request', "'columns' moet een lijst kolomnamen zijn (of weglaten voor alle).");
          const bad = body.columns.find((c) => !AVAILABLE.some((a) => a[0] === c));
          if (bad) throw new HttpErr(400, 'bad_request', `Onbekende kolom '${String(bad).slice(0, 40)}'.`);
        }
        const dids = Array.isArray(body.dids) ? body.dids : [];
        if (dids.length > 8) throw new HttpErr(400, 'bad_request', 'Hoogstens 8 extra waarden.');
        for (const d of dids) if (!d || !d.expression) throw new HttpErr(400, 'bad_request', `Geef een formule bij '${(d && d.name) || 'een extra waarde'}'; AutoCAN verzint er geen.`);
        logCfg = { columns: body.columns ? [...new Set(body.columns)] : null, hz, extra: body.extra && typeof body.extra === 'object' ? body.extra : {}, extra_units: {}, dids, by: 'mens' };
        return cfgJson();
      }
    }
    if (method === 'GET' && sub === 'logs' && seg[2] === 'live') {
      const since = Math.max(0, Number(query.get('since') || 0)), max = Math.min(600, Math.max(1, Number(query.get('max') || 200)));
      return liveAnswer(since, max);
    }
    if (method === 'GET' && sub === 'logs' && seg[2] === 'now') {
      if (!running) return { active: false, id: null, t: null, values: {}, events: [], text: 'Er loopt geen log.' };
      const a = liveAnswer(Math.max(0, Math.floor((now() - running.started) * running.hz) - 1), 1);
      const last = a.rows[a.rows.length - 1];
      if (!last) return { active: true, id: running.id, t: null, values: {}, events: [], text: 'Nog geen meting in deze log.' };
      const values = Object.fromEntries(a.columns.map((c, i) => [c, { value: last[i + 1], unit: a.units[c] || '', label: (AVAILABLE.find((x) => x[0] === c) || [])[2] || c }]));
      return { active: true, id: running.id, cursor: a.cursor, t: last[0], values, in_wot: last[0] % 60 >= 20 && last[0] % 60 <= 38, events: a.events, unknown: [] };
    }
    if (method === 'POST' && sub === 'logs' && seg[2] === 'import') {
      let text = null, name = '', mapping = {};
      if (body instanceof FormData) {
        const f = body.get('file');
        if (!f) throw new HttpErr(400, 'bad_request', "Geen bestand ontvangen (veld 'file').");
        if (f.size > 8 * 1024 * 1024) throw new HttpErr(413, 'bad_request', 'Dit bestand is groter dan 8 MB.');
        text = await f.text(); name = (body.get('name') || '').trim() || f.name;
        try { mapping = JSON.parse(body.get('mapping') || '{}'); } catch { throw new HttpErr(400, 'bad_request', 'De koppeling is geen geldige JSON.'); }
      } else { text = body.csv; name = body.name || ''; mapping = body.mapping || {}; }
      if (typeof text !== 'string' || !text.trim()) throw new HttpErr(400, 'bad_request', 'Geen CSV-tekst ontvangen.');
      return importCsv(text, name, mapping);
    }
    if (method === 'GET' && sub === 'logs' && seg[2] === 'compare') {
      const a = logById(query.get('a') || ''), b = logById(query.get('b') || '');
      const sa = logSeries(a.variant), sb = logSeries(b.variant);
      const bins = [];
      for (const [col, key] of [['boost', 'boost_kpa'], ['advance', 'ignition'], ['lambda', 'lambda']]) {
        for (let rpm = 2500; rpm <= 6000; rpm += 500) {
          const mean = (ser) => { const v = []; ser.t.forEach((_, i) => { const r = ser.keys.rpm[i]; if (ser.t[i] >= 20 && ser.t[i] <= 38 && r >= rpm && r < rpm + 500) v.push(ser.keys[key][i]); }); return v.length >= 3 ? r2(v.reduce((x, y) => x + y, 0) / v.length) : null; };
          const am = mean(sa), bm = mean(sb);
          if (am != null && bm != null) bins.push({ column: col, rpm, a_mean: am, b_mean: bm, delta: r2(bm - am) });
        }
      }
      return { a: { wot: [{ t_from: 20, t_to: 38 }] }, b: { wot: [{ t_from: 20, t_to: 38 }] }, bins, only_in_a: [], only_in_b: [], notes_nl: ['Gesimuleerde logs: de verschillen zijn verzonnen.'] };
    }
    if (method === 'GET' && sub === 'logs' && seg[3] === 'query') {
      const l = logById(decodeURIComponent(seg[2]));
      const ser = logSeries(l.variant);
      const want = (query.get('columns') || LOG_COLS.join(',')).split(',').filter(Boolean);
      const keyOf = { rpm: 'rpm', boost: 'boost_kpa', lambda: 'lambda', advance: 'ignition', iat: 'intake_temp', speed: 'speed' };
      const cols = want.filter((c) => keyOf[c]);
      if (!cols.length) throw new HttpErr(400, 'bad_request', `Onbekende kolom. Kies uit: ${Object.keys(keyOf).join(', ')}.`);
      const lo = query.get('t_from') != null ? Number(query.get('t_from')) : -Infinity, hi = query.get('t_to') != null ? Number(query.get('t_to')) : Infinity;
      const idx = ser.t.map((t, i) => i).filter((i) => ser.t[i] >= lo && ser.t[i] <= hi);
      const step = Math.max(1, Math.ceil(idx.length / Math.min(2000, Math.max(1, Number(query.get('max_points') || 200)))));
      const rows = idx.filter((_, k) => k % step === 0).map((i) => [ser.t[i], ...cols.map((c) => ser.keys[keyOf[c]][i])]);
      const stats = Object.fromEntries(cols.map((c) => { const v = idx.map((i) => ser.keys[keyOf[c]][i]); return [c, { n: v.length, min: Math.min(...v), max: Math.max(...v), mean: r2(v.reduce((x, y) => x + y, 0) / v.length) }]; }));
      return { id: l.id, name: l.name, columns: cols, units: Object.fromEntries(cols.map((c) => [c, UNIT[c] ?? ''])), row_format: ['t', ...cols], rows, matched: idx.length, returned: rows.length, step, stats, annotations: NOTES.get(l.id) || [], where: [], duration_s: l.duration_s, text: 't = seconden vanaf het begin van de log; leeg (null) = onbekend op dat moment.' };
    }
    if (method === 'POST' && sub === 'logs' && seg[3] === 'notes') {
      const l = logById(decodeURIComponent(seg[2]));
      if (!body.text || !String(body.text).trim()) throw new HttpErr(400, 'bad_request', 'Een notitie mag niet leeg zijn.');
      const n = { t: Number(body.t) || 0, text: String(body.text).slice(0, 300), author: 'mens', at: now() };
      NOTES.set(l.id, [...(NOTES.get(l.id) || []), n]);
      return n;
    }
    if (method === 'POST' && sub === 'edits' && seg[2] === 'propose') return makeProposal(body, 'agent:onbekend');
    if (method === 'GET' && sub === 'proposals') return { items: PROPOSALS.map((p) => ({ ...p })), text: 'Voorstellen doen niets tot een mens ze in de app bekijkt en toepast (Tunen).' };
    if (sub === 'requests') {
      if (method === 'GET' && !seg[2]) return { items: REQUESTS.map(reqPub), open: REQUESTS.filter((r) => r.state === 'wacht').length, trusted: true, warning: null, text: 'Gesimuleerd. Verzoeken doen niets tot een mens ze goedkeurt.' };
      if (method === 'POST' && !seg[2]) return { request: reqPub(makeRequest(body || {}, 'agent:onbekend')), text: 'Niets uitgevoerd. Alleen een mens kan dit verzoek goedkeuren.' };
      const r = REQUESTS.find((x) => x.id === decodeURIComponent(seg[2] || ''));
      if (!r) throw new HttpErr(404, 'no_data', 'Dit verzoek bestaat niet (meer).');
      if (method === 'GET' && !seg[3]) return reqPub(r);
      if (method === 'POST' && seg[3] === 'approve') return approveRequest(r, body || {});
      if (method === 'POST' && seg[3] === 'reject') {
        if (r.state !== 'wacht') throw new HttpErr(403, 'blocked', 'Dit verzoek is al afgehandeld.');
        Object.assign(r, { state: 'geweigerd', decided: now(), decided_by: 'mens', error: (body && body.reason) || null });
        return reqPub(r);
      }
    }
    if (method === 'POST' && sub === 'checks') {
      if (seg[2] === 'preflight') { const pf = preflight({ image: body.image, charger_connected: false }); return { ...pf, checks: [{ id: 'human', label: 'Een mens bedient de app', ok: false, human: true, detail: 'Alleen de mens keurt goed.' }, ...pf.checks], ok_except_human: pf.checks.every((c) => c.ok === true || c.human || c.id === 'dryrun'), text: 'Gesimuleerd. Alleen gecontroleerd, niets gewijzigd.' }; }
      if (seg[2] === 'dry_run') { const i = img(body.image); return { ok: i.checksum === 'ok', problems: i.checksum === 'ok' ? [] : ['De controlesom klopt niet.'], counts_for_flash: false, text: 'Gesimuleerde proefrun zonder busverkeer; telt niet als die van de mens.' }; }
    }
    if (sub === 'sessions') {
      if (method === 'GET' && !seg[2]) return { items: SESSIONS.map((x) => ({ id: x.id, title: x.title, goal: x.goal, ecu_key: x.ecu_key, created: x.created, updated: x.updated, steps: x.steps.length, status: x.status, trusted: true })) };
      if (method === 'POST' && !seg[2]) {
        if (!String(body.goal || '').trim()) throw new HttpErr(400, 'bad_request', "Geef het werkboek een doel (bv. 'meer koppel tussen 3000 en 4500 tpm, zelfde gezondheid').");
        return newSession(String(body.goal).trim().slice(0, 500), body.title && String(body.title).slice(0, 120), 'mens');
      }
      const sx = SESSIONS.find((z) => z.id === decodeURIComponent(seg[2] || ''));
      if (!sx) throw new HttpErr(404, 'no_data', 'Dit werkboek bestaat niet (meer).');
      if (method === 'GET' && !seg[3]) return sx;
      if (method === 'GET' && seg[3] === 'markdown') {
        const md = [`# ${sx.title}`, '', `Doel: ${sx.goal}`, '', ...sx.steps.map((st) => `${st.n}. **${st.kind}** (${st.author})${st.verdict ? ` — ${st.verdict}` : ''}: ${st.text}`), ''].join('\n');
        return new Response(md, { status: 200, headers: { 'Content-Type': 'text/markdown' } });
      }
      if (method === 'POST' && seg[3] === 'steps') {
        const kinds = ['note', 'log', 'health', 'proposal', 'applied', 'verdict'];
        if (!kinds.includes(body.kind)) throw new HttpErr(400, 'bad_request', `Onbekende stap. Kies uit: ${kinds.join(', ')}.`);
        if (body.kind === 'verdict' && !(body.text || '').trim()) throw new HttpErr(400, 'bad_request', 'Zeg bij een oordeel waarop het steunt (gemeten in welke log).');
        if (body.kind === 'note' && !(body.text || '').trim()) throw new HttpErr(400, 'bad_request', 'Een notitie mag niet leeg zijn.');
        return addStep(sx, body.kind, String(body.text || '').slice(0, 2000), 'mens', { ref: body.ref || null, ...(body.verdict ? { verdict: body.verdict } : {}) });
      }
    }
    if (method === 'GET' && sub === 'logs' && !seg[2]) {
      if (running) { const el = Math.max(0, now() - running.started); running = { ...running, samples: Math.round(el * running.hz) }; }
      return { items: LOGS.map(({ variant, ...r }) => r), running };
    }
    if (method === 'POST' && sub === 'logs' && seg[2] === 'start') {
      if (!S.conn || S.conn.state !== 'connected') throw new HttpErr(409, 'no_connection', 'Er is geen verbinding met de auto.');
      if (running) throw new HttpErr(409, 'busy', 'Er loopt al een opname.');
      running = { id: `log-${++logSeq}-${Date.now()}`, name: body.name || 'log', started: now(), samples: 0, hz: body.hz || 10 };
      return { id: running.id };
    }
    if (method === 'POST' && sub === 'logs' && seg[2] === 'stop') {
      if (!running) throw new HttpErr(409, 'bad_request', 'Er loopt geen opname.');
      const el = Math.max(1, now() - running.started);
      const l = { id: running.id, name: running.name, started: running.started, duration_s: Math.round(el), samples: Math.round(el * running.hz), hz: running.hz, variant: 'stock' };
      LOGS = [l, ...LOGS]; running = null;
      return { id: l.id };
    }
    if (method === 'GET' && sub === 'logs' && seg[3] === 'health') {
      const l = LOGS.find((x) => x.id === decodeURIComponent(seg[2]));
      if (!l) throw new HttpErr(404, 'no_data', 'Dit log bestaat niet (meer).');
      return health(l, query.get('baseline'));
    }
    if (sub === 'flash') {
      if (method === 'POST' && seg[2] === 'dismiss') return { journal_pending: null };
      if (method === 'POST' && seg[2] === 'preflight') return preflight(body);
      if (method === 'GET' && seg[2] === 'status') return { ...flash, journal_pending: false };
      if (method === 'POST' && seg[2] === 'start') {
        if (flash.state === 'running') throw new HttpErr(409, 'busy', 'Er loopt al een schrijfactie.');
        const i = img(body.image);
        const pf = preflight(body);
        if (body.dry_run) {
          const must = ['wired', 'battery', 'estop', 'method', 'checksum'].map((id) => pf.checks.find((c) => c.id === id));
          const bad = must.find((c) => c.ok !== true);
          if (bad) throw new HttpErr(403, 'blocked', `Proefrun niet mogelijk: ${bad.detail || bad.label}`);
          runFlash(true, i.id);
          return { ...flash };
        }
        if (!pf.ok) throw new HttpErr(403, 'blocked', `Schrijven geweigerd: ${pf.problems[0]}`);
        if (String(body.serial || '').trim() !== IDENT[famKey].serial) throw new HttpErr(403, 'blocked', 'Het serienummer dat je typte komt niet overeen met de ECU.');
        runFlash(false, i.id);
        return { ...flash };
      }
      if (method === 'POST' && seg[2] === 'abort') {
        if (flash.state !== 'running') return { ...flash };
        clearTimeout(timer);
        flash = { ...flash, state: 'aborted', message: 'Afgebroken door jou.', recovery: [
          'Laat de stroom aan en haal de kabel niet los.',
          'Start AutoCAN opnieuw en kijk of de ECU nog antwoordt.',
          'Antwoordt de ECU niet meer: schrijf je back-up terug met een gereedschap dat jouw ECU ondersteunt.'] };
        return { ...flash };
      }
    }
    throw new HttpErr(404, 'bad_request', 'Onbekend API-pad.');
  };
}
export default install;
