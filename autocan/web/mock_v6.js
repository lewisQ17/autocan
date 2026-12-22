// Demo backend of the v6 pro screens (docs/V6.md): topology, modules, recipes, runs, requests. Everything is SIMULATED and lives in
// memory: a Giulia with 9 made-up modules incl. a locked gateway. No FCA numbers: recipes only show their steps in words.
// install(ctx) returns async route(method, p, seg, body, query) (undefined = not mine). ctx.stepMs (optional) speeds up the run demo.
export function install(ctx) {
  const { HttpErr, now, emit } = ctx;
  const STEP_MS = Number(ctx.stepMs) || 900;
  const uid = (p) => `${p}_${Math.random().toString(16).slice(2, 12).padEnd(10, '0')}`;
  const BUSES = [{ index: 0, name: 'CAN-C', bitrate: 500000 }, { index: 1, name: 'CAN-IHS', bitrate: 125000 }];
  const mod = (key, name, short, role, tx, rx, ext, bus, critical, status, dtc, ident, explain) => ({
    key, name, short, role, tx_id: tx, rx_id: rx, extended: ext, bus, critical, status, dtc_count: dtc, ident, explain_nl: explain,
  });
  const id4 = (part, hw, sw, supplier) => ({ part, hw, sw, supplier });
  const MODS = [
    mod('sim:0:7E0:ECM', 'Motor', 'ECM', 'ecm', 0x7E0, 0x7E8, false, 0, true, 'warn', 2, id4('50548965', 'MM10JA', '1037 5A1 B', 'Magneti Marelli'),
      'De motorcomputer regelt inspuiting, ontsteking en turbo. Uitlezen mag altijd; aanpassen alleen via een gekeurd recept.'),
    mod('sim:0:7E1:TCM', 'Versnellingsbak', 'TCM', 'tcm', 0x7E1, 0x7E9, false, 0, true, 'ok', 0, id4('50555112', 'ZF8HP', '8HP50 112', 'ZF'),
      'De computer van de automatische bak. Hij kiest wanneer er geschakeld wordt.'),
    mod('sim:0:18DA28F1:ABS', 'ABS/ESC', 'ABS', 'abs', 0x18DA28F1, 0x18DAF128, true, 0, true, 'ok', 0, id4('50547301', 'IBS 2.0', '0450 3C', 'Continental'),
      'Remcomputer: voorkomt blokkeren van de wielen en houdt de auto recht in een bocht.'),
    mod('sim:0:18DA30F1:EPS', 'Stuurbekrachtiging', 'EPS', 'eps', 0x18DA30F1, 0x18DAF130, true, 0, true, 'ok', 0, id4('50544207', 'EPS-C', '0214', 'ZF'),
      'De elektrische motor die het sturen licht maakt. Hij kent ook de stuurhoek.'),
    mod('sim:0:18DA32F1:EPB', 'Parkeerrem', 'EPB', 'epb', 0x18DA32F1, 0x18DAF132, true, 0, true, 'warn', 1, id4('50553990', 'EPB 3', '0107', 'TRW'),
      'De elektrische handrem. Voor het vervangen van remblokken achter moet ze in servicemodus.'),
    mod('sim:0:18DA58F1:ORC', 'Airbag', 'ORC', 'orc', 0x18DA58F1, 0x18DAF158, true, 0, true, 'ok', 0, id4('50540022', 'ORC 9', '0311', 'Autoliv'),
      'De airbagcomputer. Daar komt AutoCAN niet aan: alleen uitlezen.'),
    mod('sim:1:18DA40F1:BCM', 'Carrosserie', 'BCM', 'bcm', 0x18DA40F1, 0x18DAF140, true, 1, false, 'ok', 0, id4('50548101', 'BCM-G', '0912', 'Continental'),
      'Regelt lichten, ruitenwissers, sloten en veel comfortdingen.'),
    mod('sim:1:18DA60F1:IPC', 'Instrumentenpaneel', 'IPC', 'ipc', 0x18DA60F1, 0x18DAF160, true, 1, false, 'ok', 0, id4('50549876', 'IPC 7"', '0405', 'Visteon'),
      'Het dashboard achter het stuur: snelheid, toerental, meldingen en het onderhoudslampje.'),
    mod('sim:0:18DA10F1:SGW', 'Security Gateway', 'SGW', 'sgw', 0x18DA10F1, 0x18DAF110, true, 0, false, 'lock', null, id4(null, null, null, null),
      'De poortwachter tussen de OBD-poort en de rest van de auto. Uitlezen gaat; wissen en aanpassen alleen met een bypass-kabel of eigen aftakking.'),
  ];
  let scannedAt = now() - 600;
  const IDENT = (m) => [
    { did: 0xF187, name: 'Onderdeelnummer', value: m.ident.part },
    { did: 0xF191, name: 'Hardwareversie', value: m.ident.hw },
    { did: 0xF195, name: 'Softwareversie', value: m.ident.sw },
    { did: 0xF18A, name: 'Leverancier', value: m.ident.supplier },
    { did: 0xF190, name: 'VIN in module', value: m.role === 'sgw' ? null : 'ZAR*******123456' },
  ];
  const DTCS = {
    'sim:0:7E0:ECM': [
      { code: 'P0299', dtc_hex: '029900', status: 0xAF, title_nl: 'Te weinig turbodruk', explain_nl: 'De turbo haalt de gevraagde druk niet. Vaak een lek in een slang of de klep van de turbo.', severity: 'let op' },
      { code: 'P0128', dtc_hex: '012800', status: 0x24, title_nl: 'Motor wordt te traag warm', explain_nl: 'De koelvloeistof blijft te lang koud. Meestal hangt de thermostaat open.', severity: 'info' },
    ],
    'sim:0:18DA32F1:EPB': [
      { code: 'C1A20', dtc_hex: '5A2000', status: 0x28, title_nl: 'Parkeerrem: motor links trage reactie', explain_nl: 'De motor van de linker remklauw deed er te lang over. Kan na het vervangen van remblokken.', severity: 'info' },
    ],
  };
  const dtcRead = {};
  const BITN = ['Test nu mislukt', 'Mislukt in deze rit', 'In afwachting', 'Bevestigd', 'Test niet af sinds wissen', 'Mislukt sinds wissen', 'Test niet af in deze rit', 'Waarschuwingslampje gevraagd'];
  const bits = (b) => BITN.map((n, i) => ({ bit: i, name_nl: n, on: ((b >> i) & 1) === 1 }));
  const findMod = (k) => { const m = MODS.find((x) => x.key === k); if (!m) throw new HttpErr(404, 'not_found', 'Deze module is niet gevonden. Doe eerst een scan.'); return m; };
  const brief = (m) => ({ ...m, dtc_count: m.role === 'sgw' ? null : (DTCS[m.key] || []).length });
  const dtcList = (k) => ({ key: k, read_at: dtcRead[k] || null, mask: 0xFF, dtcs: dtcRead[k] ? (DTCS[k] || []).map((d) => ({ ...d, bits: bits(d.status) })) : [] });

  // ---------------------------------------------------------------- recipes (words only; numbers stay out of the demo)
  const base = {
    makes: ['alfa_romeo'], sources: [], security: { level: null, needs_key_file: false }, target_board_nl: [], learn_hint_nl: null, warnings_nl: [],
    params: [], source: 'bundled', sim_only: true, runnable: true, why_not_nl: [], verify: [], max_seconds: 120, risk: 'middel', confidence: 'bevestigd', status: 'klaar',
  };
  const pre = (engine, extra = []) => ({ speed_zero: true, engine, battery_min_v: 12.0, wired: true, estop_off: true, extra_nl: extra });
  const RECIPES = [
    { ...base, id: 'demo_olie_reset', kind: 'service', category: 'olie', name_nl: 'Onderhoudsinterval terugzetten', module: { role: 'ipc', names: ['IPC'], tx_id: null }, critical: false,
      what_nl: 'Zet de teller van de volgende olieverversing terug op nul.', explain_nl: 'Na een olieverversing onthoudt het dashboard nog de oude datum. Dit zet de teller opnieuw, zodat het lampje pas bij de volgende beurt brandt.',
      preconditions: pre('contact_aan'), risk: 'laag', max_seconds: 60,
      steps: [{ id: 's1', type: 'ask', text_nl: 'Zet het contact aan, motor uit.' }, { id: 's2', type: 'session', text_nl: 'Diagnosesessie openen.' }, { id: 's3', type: 'routine', text_nl: 'Teller terugzetten.' }, { id: 's4', type: 'reset', text_nl: 'Sessie sluiten.' }],
      verify: [{ type: 'read_did', text_nl: 'Teller leest weer de volle afstand.' }] },
    { ...base, id: 'demo_lampen_test', kind: 'actuator', category: 'verlichting', name_nl: 'Lampentest achterlichten', module: { role: 'bcm', names: ['BCM'], tx_id: null }, critical: false,
      what_nl: 'Laat de achterlichten 3 seconden branden.', explain_nl: 'Zo zie je of elke lamp het doet, zonder iemand in de auto. De module krijgt daarna de controle terug.',
      preconditions: pre('maakt_niet_uit'), risk: 'laag', max_seconds: 30,
      steps: [{ id: 's1', type: 'session', text_nl: 'Diagnosesessie openen.' }, { id: 's2', type: 'io', text_nl: 'Achterlichten aan, 3 seconden.' }, { id: 's3', type: 'ask', text_nl: 'Branden alle achterlichten?' }, { id: 's4', type: 'io', text_nl: 'Controle terug aan de module.' }],
      verify: [{ type: 'dtc_absent', text_nl: 'Geen nieuwe foutcode voor de lampen.' }] },
    { ...base, id: 'demo_epb_open', kind: 'service', category: 'remmen', name_nl: 'Parkeerrem: servicemodus openen', module: { role: 'epb', names: ['EPB'], tx_id: null }, critical: true,
      confidence: 'onbevestigd', sources: ['https://voorbeeld.invalid/epb'], risk: 'hoog',
      what_nl: 'Zet de klauwen achter open om de remblokken te vervangen.', explain_nl: 'De elektrische handrem drukt de remblokken met een motortje aan. Voor nieuwe blokken moet dat motortje eerst helemaal terug. Daarna kan je de klauw open maken.',
      preconditions: pre('uit', ['Auto op blokken of in P.']), warnings_nl: ['Zet de auto vast met blokken: de handrem werkt niet zolang de servicemodus open staat.'],
      steps: [{ id: 's1', type: 'ask', text_nl: 'Auto in P en op blokken?' }, { id: 's2', type: 'session', text_nl: 'Diagnosesessie openen.' }, { id: 's3', type: 'routine', text_nl: 'Servicemodus starten.' }, { id: 's4', type: 'poll', text_nl: 'De klauwen gaan open.' }, { id: 's5', type: 'reset', text_nl: 'Sessie sluiten.' }],
      verify: [{ type: 'routine_result', text_nl: 'Module meldt: servicemodus open.' }] },
    { ...base, id: 'demo_abs_pomp', kind: 'actuator', category: 'remmen', name_nl: 'ABS-pomp kort laten draaien', module: { role: 'abs', names: ['ABS'], tx_id: null }, critical: true,
      status: 'leren_nodig', confidence: 'onbevestigd', runnable: false, why_not_nl: ['De nummers van deze test zijn nog niet gekend. Neem ze eerst op bij Leren.'],
      learn_hint_nl: 'Laat een garage dit doen terwijl AutoCAN meeluistert: Leren, Opnemen.', risk: 'hoog',
      what_nl: 'Laat de pomp van het ABS 2 seconden draaien.', explain_nl: 'Handig na het ontluchten om lucht uit het ABS-blok te krijgen. Alleen bij stilstand en met de motor uit.',
      preconditions: pre('uit'),
      steps: [{ id: 's1', type: 'session', text_nl: 'Diagnosesessie openen.' }, { id: 's2', type: 'io', text_nl: 'Pomp aan, 2 seconden.' }, { id: 's3', type: 'io', text_nl: 'Controle terug aan de module.' }] },
    { ...base, id: 'demo_sas_kalibratie', kind: 'service', category: 'stuur', name_nl: 'Stuurhoeksensor kalibreren', module: { role: 'eps', names: ['EPS'], tx_id: null }, critical: true,
      confidence: 'onbevestigd', risk: 'middel', max_seconds: 90,
      what_nl: 'Leer de stuurhoek opnieuw aan met de wielen recht.', explain_nl: 'Na uitlijnen of een nieuwe stuurkolom weet de auto niet meer precies wanneer het stuur recht staat. Dat merk je aan de rijhulp en het ESP-lampje.',
      preconditions: pre('draait', ['Wielen recht vooruit.']),
      steps: [{ id: 's1', type: 'ask', text_nl: 'Staan de wielen recht vooruit en draait de motor?' }, { id: 's2', type: 'session', text_nl: 'Diagnosesessie openen.' }, { id: 's3', type: 'routine', text_nl: 'Kalibratie starten.' }, { id: 's4', type: 'poll', text_nl: 'Wachten op het resultaat.' }],
      verify: [{ type: 'routine_result', text_nl: 'Module meldt: kalibratie gelukt.' }] },
    { ...base, id: 'demo_camera_kalibratie', kind: 'service', category: 'adas', name_nl: 'Camera voorruit kalibreren (statisch)', module: { role: 'camera', names: ['CAMERA'], tx_id: null }, critical: true,
      status: 'leren_nodig', confidence: 'onbevestigd', runnable: false, why_not_nl: ['Geen camera gevonden in de scan.', 'De nummers van deze routine zijn nog niet gekend.'],
      learn_hint_nl: 'Laat een garage dit doen terwijl AutoCAN meeluistert.', target_board_nl: ['Doelbord recht voor de auto, midden op de as.', 'Afstand en hoogte volgens het werkplaatsboek; AutoCAN meet niets zelf.'],
      what_nl: 'Start de kalibratie van de camera achter de voorruit.', explain_nl: 'Na een nieuwe voorruit kijkt de camera een beetje scheef. De module kalibreert zichzelf met een bord voor de auto.',
      preconditions: pre('contact_aan'), steps: [{ id: 's1', type: 'ask', text_nl: 'Staat het doelbord goed?' }, { id: 's2', type: 'routine', text_nl: 'Kalibratie starten.' }] },
    { ...base, id: 'demo_accu_registreren', kind: 'service', category: 'accu', name_nl: 'Nieuwe accu registreren', module: { role: 'bcm', names: ['BCM'], tx_id: null }, critical: false,
      security: { level: 1, needs_key_file: true }, risk: 'laag',
      params: [{ name: 'capaciteit', label_nl: 'Capaciteit (Ah)', type: 'int', pattern: '^[0-9]{2,3}$' }],
      what_nl: 'Vertel de auto dat er een nieuwe accu in zit.', explain_nl: 'De auto laadt een oude accu anders dan een nieuwe. Zonder registratie laadt hij de nieuwe accu te hard of te zacht.',
      preconditions: pre('contact_aan'), steps: [{ id: 's1', type: 'security', text_nl: 'Toegang vragen met jouw sleutelbestand.' }, { id: 's2', type: 'write', text_nl: 'Capaciteit schrijven (met back-up).' }],
      verify: [{ type: 'read_did', text_nl: 'De capaciteit leest terug zoals ingevuld.' }] },
    // The three recipes that follow coding the BCM (coding plan/apply `after_recipes`), same ids and status as the real catalogue
    // (service/recipes/fca_giorgio_service.json): words only, all still to be learned.
    ...[['giorgio_bcm_proxi_uitlijning', 'Proxi-uitlijning', 'bcm', 'BCM', 'Laat alle modules opnieuw dezelfde lijst van opties van de auto kennen.'],
      ['giorgio_eps_stuurhoek_kalibreren', 'Stuurhoeksensor kalibreren', 'eps', 'EPS', 'De auto leert opnieuw welke stand van het stuur rechtdoor is.'],
      ['giorgio_abs_versnellingssensoren_kalibreren', 'Versnellingssensoren kalibreren', 'abs', 'ABS', 'De auto leert opnieuw wat vlak en stil is.'],
      ['giorgio_abs_druksensor_kalibreren', 'Druksensor van de rem kalibreren', 'abs', 'ABS', 'De auto leert opnieuw welke remdruk nul is.'],
      ['giorgio_camera_kalibratie_statisch', 'Voorruitcamera kalibreren, statisch', 'camera', 'CAMERA', 'Kalibreer de camera achter de voorruit met een doelbord voor de auto.'],
      ['giorgio_radar_uitlijnen', 'Radar uitlijnen', 'radar', 'RADAR', 'Lijn de radar voor de afstandsregeling opnieuw uit.']].map(([id, name_nl, role, nm, what_nl]) => ({
      ...base, id, kind: 'service', category: role === 'bcm' ? 'module' : 'adas', name_nl, module: { role, names: [nm], tx_id: null }, critical: role !== 'bcm',
      status: 'leren_nodig', confidence: 'onbevestigd', runnable: false, why_not_nl: ['De nummers van deze routine zijn nog niet gekend. Neem ze eerst op bij Meekijken en leren.'],
      learn_hint_nl: 'Laat een garage dit doen terwijl AutoCAN meeluistert.', what_nl, explain_nl: what_nl, preconditions: pre('contact_aan'),
      steps: [{ id: 's1', type: 'ask', text_nl: 'Is alles klaar zoals het werkplaatsboek zegt?' }, { id: 's2', type: 'routine', text_nl: 'Routine starten.' }] })),
  ];
  const findRecipe = (rid) => { const r = RECIPES.find((x) => x.id === rid); if (!r) throw new HttpErr(404, 'not_found', 'Dit recept bestaat niet (meer).'); return r; };

  // ---------------------------------------------------------------- runs
  const RUNS = new Map();
  const TOKENS = new Map();
  const REQS = [];
  const pub = (j) => JSON.parse(JSON.stringify(j));
  const push = (j) => { if (emit) emit('service_run', pub(j)); };
  const finish = (j, state, reason) => {
    j.state = state; j.ended = now(); j.ask = null; j.stop_reason_nl = reason || null;
    for (const s of j.steps) if (s.state === 'wacht' || s.state === 'loopt') s.state = state === 'gelukt' ? 'ok' : 'overgeslagen';
    j.cleanup = { done: true, detail_nl: 'Controle teruggegeven aan de module en sessie gesloten (simulatie).' };
    if (state === 'gelukt') j.verify = j.verify.map((v) => ({ ...v, result: 'ok', detail_nl: 'Simulator meldt in orde.' }));
    else if (state === 'niet_te_controleren') j.verify = j.verify.map((v) => ({ ...v, result: 'onbekend', detail_nl: 'Het resultaat kon niet teruggelezen worden.' }));
    else j.verify = j.verify.map((v) => ({ ...v, result: 'onbekend', detail_nl: 'Niet gecontroleerd: de run liep niet tot het einde.' }));
    push(j);
  };
  const advance = (j) => {
    if (!['loopt'].includes(j.state)) return;
    if (now() > j.deadline) { finish(j, 'gestopt', 'De tijdslimiet is bereikt.'); return; }
    const cur = j.steps[j.step_index];
    if (!cur) { finish(j, j.onbevestigd ? 'niet_te_controleren' : 'gelukt'); return; }
    if (cur.state === 'wacht') {
      cur.state = 'loopt';
      if (cur.type === 'ask') { j.state = 'wacht_op_mens'; j.ask = { step_id: cur.id, text_nl: cur.text_nl, choices: ['ok', 'nee'] }; push(j); return; }
      push(j); setTimeout(() => advance(j), STEP_MS); return;
    }
    cur.state = 'ok'; cur.detail_nl = 'Simulator antwoordde positief.'; j.step_index++;
    push(j); setTimeout(() => advance(j), STEP_MS / 2);
  };
  const preflight = (body) => {
    const r = findRecipe(body.recipe_id);
    const m = body.ecu_key ? MODS.find((x) => x.key === body.ecu_key) : null;
    const checks = [
      { id: 'recept', label_nl: 'Recept compleet', state: r.status === 'klaar' && r.runnable ? 'ok' : 'fout', detail_nl: r.status === 'klaar' ? 'Alle stappen zijn gekend.' : 'Dit recept mist nog nummers: neem het eerst op bij Leren.' },
      { id: 'module', label_nl: 'Module gevonden', state: m && m.role === r.module.role ? 'ok' : 'fout', detail_nl: m ? m.name : 'Deze module zit niet in de scan.' },
      { id: 'stilstand', label_nl: 'Auto staat stil', state: 'ok', detail_nl: 'Snelheid 0 km/u (simulatie).' },
      { id: 'accu', label_nl: 'Accu', state: 'ok', detail_nl: '12,6 V, minimum 12,0 V.' },
      { id: 'kabel', label_nl: 'Adapter met kabel', state: 'ok', detail_nl: 'Simulator, bekabeld.' },
      { id: 'noodstop', label_nl: 'Noodstop uit', state: 'ok', detail_nl: '' },
      { id: 'sgw', label_nl: 'Gateway open', state: 'ok', detail_nl: 'Instelling: bypass (simulatie).' },
    ];
    if (r.security && r.security.needs_key_file) checks.push({ id: 'sleutel', label_nl: 'Eigen sleutelbestand', state: 'fout', detail_nl: 'Hiervoor is jouw eigen sleutelbestand nodig, of een extern toestel.' });
    const ok = checks.every((c) => c.state === 'ok');
    const tok = ok ? uid('tok') : null;
    if (tok) TOKENS.set(tok, { rid: r.id, at: now() });
    return { ok, checks, run_token: tok, expires_in: 120, onbevestigd: r.confidence === 'onbevestigd', needs_key_file: !!(r.security && r.security.needs_key_file),
      // same shape as the server (autocan/service/engine.py preflight); the real server only sets needed for an own recipe
      critical_confirm: { needed: !!(r.critical && r.source === 'eigen'), module_nl: m ? m.name : null,
        text_nl: r.critical && r.source === 'eigen' && m ? `Ik weet dat '${m.name}' rijkritisch is.` : null },
      summary_nl: ok ? 'Alles in orde. Jij kan starten.' : 'Nog niet alles in orde: zie de rode punten.' };
  };

  return async (method, p, seg, body = {}, query) => {
    if (seg[0] !== 'v6') return undefined;
    const q = query && typeof query.get === 'function' ? (k) => query.get(k) : (k) => (query ? query[k] : undefined);
    const [, a, b, c, d, e] = seg;
    if (a === 'topology') {
      if (method === 'POST' && b === 'scan') {
        const job = ctx.runJob('v6_scan', ['Bussen nagaan', 'Modules zoeken op CAN-C', 'Modules zoeken op CAN-IHS', 'Identificatie lezen', 'Foutcodes tellen'], () => { scannedAt = now(); });
        return { job_id: job.id };
      }
      return { scanned_at: scannedAt, buses: BUSES, gateway: { present: true, state: 'aanwezig', label_nl: 'Gateway aanwezig: uitlezen gaat, schrijven niet zonder bypass.' }, modules: MODS.map(brief) };
    }
    if (a === 'modules' && b) {
      const m = findMod(decodeURIComponent(b));
      if (!c) return { ...brief(m), identification: IDENT(m) };
      if (c === 'ident') return { key: m.key, ident: IDENT(m) };
      if (c === 'dtcs') {
        if (d === 'read') { if (m.role === 'sgw') throw new HttpErr(409, 'no_data', 'De gateway heeft zelf geen foutcodes die AutoCAN kan lezen.'); dtcRead[m.key] = now(); return dtcList(m.key); }
        if (d === 'clear') {
          if (m.status === 'lock') throw new HttpErr(403, 'blocked', 'De gateway is dicht. Wissen gaat alleen met een bypass-kabel of eigen aftakking (instelling SGW: bypass).');
          const before = (DTCS[m.key] || []).length;
          DTCS[m.key] = []; m.status = 'ok'; dtcRead[m.key] = now();
          return { ok: true, cleared: true, before, after: 0, nrc: null, text_nl: `Gewist: ${before} codes. Na het opnieuw lezen staan er 0 (simulatie).` };
        }
        if (d && e === 'detail') {
          const dt = (DTCS[m.key] || []).find((x) => x.dtc_hex === d);
          if (!dt) throw new HttpErr(404, 'not_found', 'Deze foutcode staat niet (meer) in de module.');
          return { key: m.key, dtc_hex: d, note_nl: 'Simulatie: verzonnen waarden.',
            snapshots: [{ record: 1, items: [{ did: 0x0C, name_nl: 'Toerental', value: 2480, unit: 'tpm', raw: '09B0' }, { did: 0x05, name_nl: 'Koelvloeistof', value: 88, unit: '°C', raw: '80' }, { did: null, name_nl: null, value: null, unit: null, raw: '1A2B' }]}],
            extended: [{ record: 1, name_nl: 'Aantal keer gezien', value: 7, raw: '07' }, { record: 0x92, name_nl: null, value: null, raw: '00 3C' }] };
        }
        return dtcList(m.key);
      }
      if (c === 'dids' && d === 'read') {
        const list = (body.dids || []).slice(0, 32);
        const values = {};
        const t = now();
        for (const s of list) {
          const k = String(s).replace(/^0x/i, '').toUpperCase().padStart(4, '0');
          const idn = IDENT(m).find((x) => x.did === parseInt(k, 16));
          if (idn) values[k] = { hex: null, text: idn.value, error_nl: idn.value ? null : 'Geen antwoord.' };
          else if (/^(F40C|F40D|F405|1001|1002)$/.test(k)) {
            const v = { F40C: 800 + 400 * Math.sin(t / 3), F40D: 0, F405: 88 + Math.sin(t / 20), 1001: 12.6 + 0.1 * Math.sin(t), 1002: 50 + 20 * Math.sin(t / 2) }[k];
            values[k] = { hex: Math.round(v).toString(16).toUpperCase().padStart(4, '0'), text: String(Math.round(v * 10) / 10).replace('.', ','), error_nl: null };
          } else values[k] = { hex: null, text: null, error_nl: 'De module kent dit nummer niet (antwoord 31: buiten bereik).' };
        }
        return { values };
      }
    }
    if (a === 'recipes') {
      if (b) return findRecipe(decodeURIComponent(b));
      let items = RECIPES.slice();
      const mk = q('module'), kind = q('kind'), cat = q('category');
      if (mk) { const m = MODS.find((x) => x.key === mk); items = m ? items.filter((r) => r.module.role === m.role) : []; }
      if (kind) items = items.filter((r) => r.kind === kind);
      if (cat) items = items.filter((r) => r.category === cat);
      return { items, disclaimer_nl: 'Demo: verzonnen recepten op een simulator. Nummers die niet bewezen zijn, staan als onbevestigd of leren nodig.' };
    }
    if (a === 'runs') {
      if (b === 'preflight' && method === 'POST') return preflight(body);
      if (b === 'stop-all' && method === 'POST') { for (const j of RUNS.values()) if (['loopt', 'wacht_op_mens'].includes(j.state)) finish(j, 'gestopt', body.reason_nl || 'Alles gestopt.'); return { ok: true }; }
      if (!b && method === 'POST') {
        const tk = TOKENS.get(body.run_token);
        if (!tk || tk.rid !== body.recipe_id || now() - tk.at > 120) throw new HttpErr(403, 'blocked', 'De startsleutel is ongeldig of verlopen. Voer de controles opnieuw uit.');
        if (!body.confirm || body.confirm.approve !== true) throw new HttpErr(403, 'blocked', 'Keur de run eerst goed.');
        const r = findRecipe(body.recipe_id);
        if (r.confidence === 'onbevestigd' && !body.confirm.onbevestigd_ok) throw new HttpErr(403, 'blocked', 'Bevestig eerst dat de nummers van dit recept niet bewezen zijn.');
        const mm = findMod(body.ecu_key);
        if (r.critical && (!body.confirm.critical_module || String(body.confirm.critical_module).toLowerCase() !== String(mm.name).toLowerCase())) throw new HttpErr(403, 'blocked', 'Rijkritisch: typ de naam van de module als tweede bevestiging.');
        TOKENS.delete(body.run_token);
        const m = mm;
        const t = now();
        const j = { id: uid('run'), recipe_id: r.id, recipe_name_nl: r.name_nl, kind: r.kind, ecu_key: m.key, module_name: m.name, state: 'loopt', started: t, ended: null,
          deadline: t + r.max_seconds, step_index: 0, steps: r.steps.map((s) => ({ id: s.id, type: s.type, text_nl: s.text_nl, state: 'wacht', detail_nl: null })),
          ask: null, verify: r.verify.map((v) => ({ text_nl: v.text_nl, result: 'onbekend', detail_nl: null })), stop_reason_nl: null,
          cleanup: { done: false, detail_nl: 'Nog niet nodig.' }, onbevestigd: r.confidence === 'onbevestigd', by: 'mens' };
        RUNS.set(j.id, j); push(j); setTimeout(() => advance(j), STEP_MS / 2);
        return pub(j);
      }
      if (!b) return { items: [...RUNS.values()].reverse().slice(0, 20).map(pub) };
      const j = RUNS.get(b);
      if (!j) throw new HttpErr(404, 'not_found', 'Deze run bestaat niet (meer).');
      if (c === 'stop' && method === 'POST') { if (['loopt', 'wacht_op_mens'].includes(j.state)) finish(j, 'gestopt', body.reason_nl || 'Gestopt door jou.'); return pub(j); }
      if (c === 'answer' && method === 'POST') {
        if (j.state !== 'wacht_op_mens' || !j.ask || j.ask.step_id !== body.step_id) throw new HttpErr(409, 'busy', 'Deze vraag is niet meer open.');
        const s = j.steps.find((x) => x.id === body.step_id);
        if (body.answer !== 'ok') { s.state = 'fout'; s.detail_nl = 'Jij antwoordde nee.'; finish(j, 'gestopt', 'Gestopt: jij antwoordde nee.'); return pub(j); }
        s.state = 'ok'; s.detail_nl = 'Bevestigd door jou.'; j.step_index++; j.ask = null; j.state = 'loopt';
        push(j); setTimeout(() => advance(j), STEP_MS / 2);
        return pub(j);
      }
      return pub(j);
    }
    if (a === 'requests') {
      if (!b) return method === 'GET' ? { items: REQS } : (() => { const r = { id: uid('req'), ...body, state: 'open', created: now(), by: 'agent' }; REQS.push(r); return r; })();
      const r = REQS.find((x) => x.id === b);
      if (!r) throw new HttpErr(404, 'not_found', 'Dit verzoek bestaat niet (meer).');
      if (c === 'approve') { r.state = 'goedgekeurd'; return preflight(r); }
      if (c === 'reject') { r.state = 'geweigerd'; return r; }
    }
    return undefined;
  };
}
