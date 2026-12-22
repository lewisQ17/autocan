// Demo backend for the v2 endpoints (rijden, ritten, scripts, leren, functies, AI, Security Gateway). All data is invented and
// labelled: State.demo is true and trip/script names say "demo". Installed by the demo backend; nothing here runs in the real app.
export function installV2({ S, now, r1, car, emit, pushState, runJob, wait, HttpErr, need, Q }) {
  // coding plan/apply: the v6 service recipes that follow (session/coding.py after_recipes), in order
  const AFTER_RECIPES = ['giorgio_eps_stuurhoek_kalibreren', 'giorgio_abs_versnellingssensoren_kalibreren', 'giorgio_abs_druksensor_kalibreren', 'giorgio_camera_kalibratie_statisch', 'giorgio_radar_uitlijnen'];
  const startedAt = now();
  S.demo = true;
  Object.assign(S.settings, { sgw: 'auto', auto_trip: true, ai_provider: Q.get('ai') === '0' ? 'uit' : 'claude', ai_model: 'demo-model', ai_base_url: '', ai_share_vin: false });
  S.sgw = { state: 'waarschijnlijk' };
  S.trip = { running: false };
  S.scripts = { running: true, enabled: Q.get('scripts') === '0' ? [] : ['demo-koude-motor'], estop: Q.get('estop') === '1', active_runs: 0,
    warnings: Q.get('scripts') === '0' ? [] : [{ id: 'demo-koude-motor', script: 'Demo: koude motor', line: 2, msg: 'Signaal "achteruit" is nog niet gezien: voorwaarde telt als onwaar.', count: 1, t: now() }] };
  S.ai = { provider: S.settings.ai_provider, ready: S.settings.ai_provider !== 'uit' };

  // ------------------------------------------------------------ SGW
  const sgw = () => ({
    setting: S.settings.sgw,
    detected: { state: S.settings.sgw === 'bypass' ? 'ongefilterd' : S.settings.sgw === 'afwezig' ? 'waarschijnlijk_afwezig' : 'waarschijnlijk',
      evidence: ['Demo: VIN wijst op Alfa Romeo, bouwjaar 2019 (FCA vanaf ±2018).', 'Demo: alleen diagnose-antwoorden gezien op de OBD-poort, geen doorlopend CAN-verkeer.'] },
    effective: S.settings.sgw === 'auto' ? 'aanwezig' : (S.settings.sgw === 'bypass' ? 'omzeild' : S.settings.sgw),
    effects: S.settings.sgw === 'bypass' ? ['Demo: rechtstreeks op de bus, acties en coderen zijn mogelijk (na de veiligheidscontroles).']
      : ['Demo: uitlezen van foutcodes en live-waarden werkt.', 'Demo: geleerde acties en coderen via de OBD-poort worden door de gateway waarschijnlijk geweigerd. Een bypass-kabel is nodig.'],
  });

  // ------------------------------------------------------------ signals
  let watching = S.conn.state === 'connected';
  const signalsNow = (t) => {
    const c = car(t), stamp = (v, u, src, label) => ({ v, u, src, label, t });
    const gear = c.speed < 1 ? null : Math.max(1, Math.min(8, Math.round(c.speed / 18)));
    const boost = c.map - c.baro;
    const k = Math.max(0, Math.min(1, (c.load - 35) / 90 + 0.05 * Math.sin(t / 2)));
    return {
      rpm: stamp(Math.round(c.rpm), 'tpm', 'obd', 'Toerental'), speed: stamp(r1(c.speed, 0), 'km/u', 'obd', 'Snelheid'),
      coolant_temp: stamp(r1(c.coolant, 0), '°C', 'obd', 'Koelvloeistof'), oil_temp: stamp(r1(c.oil, 0), '°C', 'obd', 'Olie'),
      intake_temp: stamp(r1(c.iat, 0), '°C', 'obd', 'Inlaatlucht'), ecu_voltage: stamp(r1(c.volt, 2), 'V', 'obd', 'Accu'),
      map: stamp(r1(c.map, 0), 'kPa', 'obd', 'Inlaatdruk'), pedal_d: stamp(r1(c.pedal, 0), '%', 'obd', 'Gaspedaal'),
      'afgeleid.accu': stamp(r1(c.volt, 2), 'V', 'afgeleid', 'Accu'), 'afgeleid.versnelling_bron': stamp('geschat', '', 'afgeleid', 'Bron van de versnelling'),
      'afgeleid.versnelling': stamp(gear, '', 'afgeleid', 'Versnelling'), 'afgeleid.boost_kpa': stamp(r1(boost, 0), 'kPa', 'afgeleid', 'Turbodruk'),
      'afgeleid.klop_indicatie': stamp(r1(k, 2), '', 'afgeleid', 'Klop (indirect)'), 'afgeleid.ontsteking_terugname': stamp(r1(k * 3.2, 1), '°', 'afgeleid', 'Ontstekingsterugname'),
      'afgeleid.verbruik_l100': stamp(r1(5 + c.load / 12, 1), 'L/100', 'afgeleid', 'Verbruik'), 'afgeleid.vermogen_kw': stamp(r1(c.load * 1.6, 0), 'kW', 'afgeleid', 'Vermogen'),
      'afgeleid.versnelling_g': stamp(r1(0.05 + 0.12 * Math.sin(t / 3), 2), 'g', 'afgeleid', 'G-kracht'),
      // demo picture for the digital car: the passenger door stands open while the car is parked, the dipped beam is on
      'dbc.BCM_1.DOOR_FR': stamp(c.speed < 1 ? 1 : 0, '', 'dbc', 'Deur rechts voor'),
      'dbc.LIGHTS.LOW_BEAM': stamp(1, '', 'dbc', 'Dimlicht'),
    };
  };
  setInterval(() => { if (watching && S.conn.state === 'connected') emit('signals', { t: now(), values: signalsNow(now()) }); }, 250);

  // ------------------------------------------------------------ trips
  const DEMO_EVENTS = [
    ['koud_belast', 'let op', 'Koude motor te hard belast', 'De olie was nog maar 62 °C bij 4.100 tpm. Wacht tot de olie boven 80 °C is.', { olie: 62, toeren: 4100 }],
    ['hard_optrekken', 'info', 'Hard opgetrokken', 'Rustiger accelereren spaart de motor en brandstof.', { g: 0.31 }],
    ['lage_laadspanning', 'let op', 'Lage laadspanning', 'Accu zakte onder 13 V terwijl de motor liep.', { spanning: 12.8 }],
    ['klop_indirect', 'let op', 'Mogelijke klop (indirect)', 'De ontsteking werd teruggenomen onder belasting. Tank eens RON98 of kijk of het aanhoudt.', { terugname: 2.8 }],
    ['oververhitting', 'ernstig', 'Koelvloeistof te heet', 'Motor ging boven 118 °C. Stop veilig en kijk de koeling na.', { koelvloeistof: 119 }],
  ];
  const makeSamples = (dur) => Array.from({ length: Math.round(dur / 10) }, (_, i) => {
    const f = i / (dur / 10);
    return { t: i * 10, v: r1(70 + 40 * Math.sin(f * 12) + 15 * Math.sin(f * 37), 0), n: Math.round(2100 + 700 * Math.sin(f * 12) + 300 * Math.sin(f * 43)) };
  });
  const score = (totaal, rustig, zorg, zuinig) => ({
    totaal, uitleg_nl: 'Demo: score uit rijgedrag.', gewichten: { rustig: 1, motor_zorg: 1, zuinig: 1 },
    onderdelen: {
      rustig: { score: rustig, naam: 'Rustig rijden', aftrek: [], uitleg_nl: rustig < 100 ? `Demo: −${100 - rustig}: hard optrekken en remmen.` : 'Geen aftrek.' },
      motor_zorg: { score: zorg, naam: 'Zorg voor de motor', aftrek: [], uitleg_nl: zorg < 100 ? `Demo: −${100 - zorg}: koude motor belast.` : 'Geen aftrek.' },
      zuinig: { score: zuinig, naam: 'Zuinig rijden', aftrek: [], beperkt: false, uitleg_nl: zuinig < 100 ? `Demo: −${100 - zuinig}: verbruik boven de richtwaarde.` : 'Geen aftrek.' },
    },
  });
  const fuel = (liters, km) => ({ label: 'schatting', liters, l100: r1((liters / km) * 100, 1), bron: 'demo', dekking: 1, kosten_eur: null, uitleg_nl: 'Demo-schatting.' });
  const toEv = (list, gap, start) => list.map(([kind, severity, title_nl, advice_nl, values], i) => ({ t: start + i * gap, kind, severity, title_nl, advice_nl, values }));
  let TRIPS = [
    { id: 'demo-1', name: 'Demo-rit: Leuven – Brussel', started: now() - 3600 * 3, ended: now() - 3600 * 2.3, open: false, reason: 'auto', events_count: 4,
      summary: { distance_km: 41.3, duration_s: 2640, avg_speed_kmh: 56, max_speed_kmh: 124, fuel: fuel(3.2, 41.3), score: score(76, 68, 74, 86),
        tips: ['Demo: warm eerst rustig op; 2 keer hoog toerental met koude olie.', 'Demo: op de autosnelweg was je zuinig.', 'Demo: laat de laadspanning eens nakijken als de melding terugkomt.'] },
      events: toEv(DEMO_EVENTS.slice(0, 4), 520, 180), samples: makeSamples(2640) },
    { id: 'demo-2', name: 'Demo-rit: boodschappen', started: now() - 86400, ended: now() - 85620, open: false, reason: 'handmatig', events_count: 0,
      summary: { distance_km: 6.1, duration_s: 780, avg_speed_kmh: 28, max_speed_kmh: 52, fuel: fuel(0.7, 6.1), score: score(91, 95, 88, 90), tips: ['Demo: rustig gereden, niets op te merken.'] },
      events: [], samples: makeSamples(780) },
    { id: 'demo-3', name: 'Demo-rit: stevig optrekken', started: now() - 86400 * 2, ended: now() - 86400 * 2 + 1560, open: false, reason: 'handmatig', events_count: 5,
      summary: { distance_km: 18.7, duration_s: 1560, avg_speed_kmh: 43, max_speed_kmh: 148, fuel: fuel(2.4, 18.7), score: score(48, 35, 55, 42),
        tips: ['Demo: harde stoten kosten verbruik en slijtage.', 'Demo: motor was koud bij het eerste hard optrekken.'] },
      events: toEv(DEMO_EVENTS, 290, 120), samples: makeSamples(1560) },
  ];
  let evIndex = 0;
  setInterval(() => {
    if (!S.trip.running) return;
    S.trip.duration_s = Math.round(now() - S.trip.started);
    S.trip.distance_km = r1(S.trip.duration_s * 0.013, 1);
    emit('trip', { ...S.trip });
    if (Math.floor(now()) % 7 === 0) {
      const [kind, severity, title_nl, advice_nl, values] = DEMO_EVENTS[evIndex++ % DEMO_EVENTS.length];
      emit('trip_event', { t: now(), kind, severity, title_nl, advice_nl, values });
    }
  }, 1000);
  if (Q.get('trip') === '1') { S.trip = { running: true, started: now() - 427, id: 'demo-live', reason: 'auto', duration_s: 427, distance_km: 5.4 }; }

  // perf
  const PERF = { armed: [], last: null, last_abort: {}, speed: null, hint: {}, warning_nl: 'Demo: alleen op een afgesloten terrein of circuit gebruiken, nooit in het verkeer.',
    results: [{ kind: '0-100', label: '0 tot 100 km/u', seconds: 7.42, t: now() - 86400 * 3 }, { kind: '80-120', label: '80 tot 120 km/u', seconds: 5.31, t: now() - 86400 * 2 }, { kind: '100-0', label: '100 tot 0 km/u', seconds: 2.94, t: now() - 86400 }] };

  // ------------------------------------------------------------ scripts
  let SCRIPTS = Q.get('scripts') === '0' ? [] : [
    { id: 'demo-koude-motor', name: 'Demo: koude motor', enabled: true, running: true, fault: null, valid: true, errors: [], warnings: [], text: 'script "Demo: koude motor"\nals koelvloeistof < 60 en toerental > 3000\n  melding "De motor is nog koud: rustig aan"\n' },
    { id: 'demo-spiegels', name: 'Demo: spiegels bij achteruit', enabled: Q.get('acting') === '1', running: Q.get('acting') === '1', fault: null, valid: true, errors: [], warnings: [], text: 'script "Spiegels omlaag bij achteruit"\nals achteruit en snelheid < 15\n  doe spiegels_omlaag\n  melding "Spiegels omlaag"\nanders\n  doe spiegels_terug\n' },
  ];
  const SCRIPT_LOG = [{ t: now() - 300, script: 'Demo: koude motor', kind: 'melding', msg: 'Voorwaarde waar: melding getoond.', line: 3 }];
  const validate = (text) => {
    const errors = [];
    const lines = String(text || '').split('\n');
    if (!/^\s*script\s+"/.test(lines[0] || '')) errors.push({ line: 1, msg: 'Elk script begint met: script "naam".' });
    lines.forEach((l, i) => {
      if (/\b(allss|alls)\b/.test(l)) errors.push({ line: i + 1, msg: 'Bedoel je "als"?' });
      if (/doe\s*$/.test(l)) errors.push({ line: i + 1, msg: 'Na "doe" moet de naam van een geleerde actie komen.' });
      if ((l.match(/"/g) || []).length % 2) errors.push({ line: i + 1, msg: 'Aanhalingsteken niet gesloten.' });
    });
    return errors;
  };
  const acts = (x) => /^\s*doe\s+\S/m.test(x.text || '');   // like engine.status(): enabled scripts with a `doe` step can act on the car
  const refreshScriptCounts = () => {
    S.scripts = { ...S.scripts, enabled: SCRIPTS.filter((x) => x.enabled).map((x) => x.id), enabled_actions: SCRIPTS.filter((x) => x.enabled && acts(x)).map((x) => x.id) };
    pushState();
  };
  S.scripts = { ...S.scripts, enabled: SCRIPTS.filter((x) => x.enabled).map((x) => x.id), enabled_actions: SCRIPTS.filter((x) => x.enabled && acts(x)).map((x) => x.id) };

  // ------------------------------------------------------------ learn
  const SESSIONS = new Map();
  const frame = (id) => [{ bus: 1, id, x: false, d: '0000000000010000' }];
  let LEARNED = [
    { id: 'l-1', name: 'Spiegels omlaag', slug: 'spiegels_omlaag', kind: 'actie', frames: frame(0x3a2), flags: [], tested: true, tested_at: now() - 86400, max_speed_kmh: 15 },
    { id: 'l-2', name: 'Spiegels terug', slug: 'spiegels_terug', kind: 'actie', frames: frame(0x3a2), flags: [], tested: false, tested_at: null, max_speed_kmh: 15 },
    { id: 'l-3', name: 'Stand ruitenwisser', slug: 'stand_ruitenwisser', kind: 'signaal', key: 'geleerd.stand_ruitenwisser', bus: 1, arb_id: 0x2c1, x: false, flags: [] },
  ];
  const CANDIDATES = [
    { bus: 1, id: 0x3a2, x: false, start_bit: 40, length: 1, rest: 0, action: 1, score: 0.94, flags: [], actie_mogelijk: true, byte_order: 'little', explain: 'Demo: dit bit ging bij elke druk op de knop van 0 naar 1 en bleef verder 0.' },
    { bus: 1, id: 0x2c1, x: false, start_bit: 12, length: 4, rest: 3, action: 7, score: 0.61, flags: ['alleen_bij_actie'], actie_mogelijk: true, byte_order: 'little', explain: 'Demo: dit veld veranderde soms, maar niet bij elke druk.' },
    { bus: 0, id: 0x1ae, x: false, start_bit: 56, length: 4, rest: null, action: null, score: 0.52, flags: ['teller'], actie_mogelijk: false, byte_order: 'little', explain: 'Demo: dit veld telt op, ook in rust. Het lijkt op een teller.' },
  ];

  // ------------------------------------------------------------ coding
  const fnJ = (key, byte, name, effect, risk, mask, values, prerequisites, notes, extra = {}) => ({ key, byte, name, effect, risk, mask, values, prerequisites, notes, plannable: true, refusal: null, state: 'onbekend', current: null, ...extra });
  const CATALOG = [
    fnJ('filepiloot', 166, 'Filepiloot, snelwegpiloot en intelligente snelheid', 'Zet filepiloot, snelwegpiloot en intelligente snelheid aan (|= 0x8C).', 'middel', '8c', {}, [], ['Bits 4-5 moeten op stand 2 blijven staan.', 'Bit 6 is de dodehoekbewaking: niet aanraken.']),
    fnJ('verkeersborden', 159, 'Verkeersborden: menu en afwijkingsdrempel', 'Toont het menu voor verkeersborden en de afwijkingsdrempel (|= 0xC0).', 'middel', 'c0', {}, [], [], { state: 'uit' }),
    fnJ('hand_op_stuur', 167, 'Hand-op-stuur-sensor', 'Zet de hand-op-stuur-sensor aan (|= 0x08).', 'middel', '08', {}, ['Controleer eerst of de hardware er is: bit 3 van byte 167.'], []),
    fnJ('menu_intelligente_snelheid', 177, 'Menu intelligente snelheid', 'Toont het menu voor intelligente snelheid (|= 0x40).', 'middel', '40', {}, [], []),
    fnJ('race_stand', 88, 'Race-stand', 'CC = race met weergave, EC = race zonder weergave, AC = fabriek.', 'middel', null, { ac: 'fabriek', cc: 'race met weergave', ec: 'race zonder weergave' }, ['Lees eerst je eigen waarde uit: niet elke auto staat op AC.'], ['Bijwerking: het gaspedaal volgt altijd de N-map.', 'Byte 66 nooit aanraken.'], { state: 'fabriek', current: 'ac' }),
    fnJ('afstandsstart', 108, 'Afstandsstart', 'Zou afstandsstart activeren (|= 0x01).', 'hoog', '01', {}, ['Vraagt sleutelprocedures die AutoCAN niet kan uitvoeren.'], ['Volgens de notities niet voor dit modeljaar: twee eigenaars konden daarna niet meer starten.'], { plannable: false, refusal: 'Afstandsstart voert AutoCAN niet uit: het hoge risico en de nodige sleutelprocedures vallen buiten wat AutoCAN veilig kan doen.' }),
  ];
  const BLOCK_LEN = 220;
  const readBlock = () => Array.from({ length: BLOCK_LEN }, (_, i) => (i === 88 ? 0xac : i === 166 ? 0x20 : (i * 7) % 256).toString(16).padStart(2, '0')).join('');
  const bcm = { key: '18da40f1', name: 'Demo: Carrosserie (BCM)' };
  let BACKUPS = [{ id: 'b-1', ecu: bcm, did: 0xf1a5, created: now() - 86400 * 4, hex: readBlock(), reason: 'voor schrijven', vin: null }];
  const PLANS = new Map();

  // ------------------------------------------------------------ AI
  let PROPOSALS = [
    { id: 'p-1', kind: 'script', title: 'Demo: waarschuwing bij koude motor', rationale: 'Je rijdt vaak korte ritten. Dit script waarschuwt bij hoge toeren als de motor nog koud is.', state: 'wacht', created: now() - 600, payload: { name: 'Koude motor', gevalideerd: true, text: 'script "Koude motor"\nals koelvloeistof < 60 en toerental > 3000\n  melding "Rustig aan, motor is koud"\n' }, origin: 'chat' },
    { id: 'p-2', kind: 'coding_plan', title: 'Demo: menu intelligente snelheid aanzetten', rationale: 'Dit is een laag risico-menu-item uit je projectnotities.', state: 'wacht', created: now() - 500, payload: { ecu: '18da40f1', did: 'f1a5', changes: [{ byte: 177, or: 0x40 }] }, origin: 'chat' },
    { id: 'p-3', kind: 'action_test', title: 'Demo: spiegels_terug testen', rationale: 'Deze actie is nog niet getest.', state: 'afgewezen', created: now() - 7200, decided: now() - 7000, payload: { learned_id: 'l-2', name: 'spiegels_terug' }, origin: 'chat' },
  ];

  return async function routeV2(method, p, seg, body, query) {
    if (method === 'GET' && p === '/sgw') return sgw();
    if (method === 'GET' && p === '/signals') return { values: S.conn.state === 'connected' ? signalsNow(now()) : {} };
    if (p === '/drive/watch') { need(); watching = method === 'POST'; return { watching }; }

    // ---- trips / perf / insights
    if (method === 'GET' && p === '/trips') return { items: TRIPS.map(({ samples, ...t }) => t) };
    if (seg[0] === 'trips' && seg[1]) {
      const id = decodeURIComponent(seg[1]);
      const t = TRIPS.find((x) => x.id === id);
      if (!t) throw new HttpErr(404, 'bad_request', 'Deze rit bestaat niet (meer).');
      if (method === 'DELETE') { TRIPS = TRIPS.filter((x) => x.id !== id); return { ok: true }; }
      return t;
    }
    if (method === 'POST' && p === '/trip/start') { need(); S.trip = { running: true, started: now(), id: 'demo-live', reason: 'handmatig', duration_s: 0, distance_km: 0 }; pushState(); return S.trip; }
    if (method === 'POST' && p === '/trip/stop') {
      const was = S.trip;
      S.trip = { running: false };
      if (was.running) {
        TRIPS.unshift({ id: `demo-${Math.floor(now())}`, name: 'Demo-rit: zojuist', started: was.started, ended: now(), open: false, reason: was.reason, events_count: 0,
          summary: { distance_km: was.distance_km ?? 0, duration_s: was.duration_s ?? 0, avg_speed_kmh: 40, max_speed_kmh: 90, fuel: null, score: score(82, 80, 85, 81), tips: ['Demo: mooi gereden.'] },
          events: [], samples: makeSamples(Math.max(60, was.duration_s ?? 60)) });
      }
      pushState();
      return S.trip;
    }
    if (method === 'POST' && p === '/sim/press') return { ok: true, item: body.item || 'spiegel' };
    if (method === 'GET' && p === '/perf') return PERF;
    if (method === 'POST' && p === '/perf/arm') { need(); PERF.armed = [{ kind: body.kind || '0-100', label: body.kind, phase: 'wacht', uitleg_nl: 'Sta stil; de tijd start zodra je wegrijdt.' }]; return PERF; }
    if (method === 'GET' && p === '/keuring') return { verdict: 'niet klaar', checks: [], lines: ['Demo: motorlampje brandt (P0420).', 'Demo: permanente foutcode aanwezig.', 'Demo: 7 van 8 keuringstests klaar; EVAP moet nog lopen.'] };
    if (method === 'GET' && p === '/history') return { vins: [{ vin: 'ZARFAEBN6K7612345', label: 'Alfa Romeo 2019 (demo)', aantal: 2, battery_trend: { punten: [], tekst_nl: 'Demo: rustspanning 12,7 V → 12,5 V sinds vorige maand.' },
      scans: [{ t: now() - 86400 * 2, battery_v: 12.5, diff: { tekst_nl: 'Demo: Nieuw: P0128. Verdwenen: P0301.' } }, { t: now() - 86400 * 30, battery_v: 12.7, diff: { tekst_nl: 'Demo: eerste scan van deze auto.' } }] }] };
    if (method === 'GET' && p === '/report') return new Response('<!doctype html><meta charset="utf-8"><title>AutoCAN rapport (demo)</title><h1>Demo-rapport</h1><p>Voorbeeldgegevens, geen echte auto.</p>', { headers: { 'Content-Type': 'text/html' } });
    if (method === 'POST' && p === '/battery/test') { need(); return runJob('battery', ['Wachten op de start van de motor', 'Spanningsval meten', 'Laadspanning controleren'], () => {}); }

    // ---- scripts
    if (p === '/scripts' && method === 'GET') return { items: SCRIPTS };
    if (p === '/scripts/names' && method === 'GET') {
      return { keywords: ['script', 'als', 'anders', 'zolang', 'elke', 'bij', 'doe', 'melding', 'log', 'markeer', 'wacht', 'zet', 'en', 'of', 'niet'],
        functions: [{ name: 'gem', usage: 'gem(signaal, 10s)', help: '' }, { name: 'tijd_sinds', usage: 'tijd_sinds(voorwaarde)', help: '' }],
        signals: ['snelheid', 'toerental', 'koelvloeistof', 'gaspedaal', 'accu', 'versnelling', 'achteruit', 'turbodruk'].map((name) => ({ name, label: name, unit: '', kind: 'naam' })),
        actions: LEARNED.filter((x) => x.kind === 'actie').map((x) => x.slug), events: [], snippets: [], levels: [] };
    }
    if (p === '/scripts/examples' && method === 'GET') return undefined;     // ready-made scripts live in the Bibliotheek now; the editor has no gallery
    if (p === '/scripts/validate' && method === 'POST') { const errors = validate(body.text); return { ok: !errors.length, errors, warnings: [] }; }
    if (p === '/scripts' && method === 'POST') {
      const errors = validate(body.text);
      if (errors.length) { const e = new HttpErr(400, 'bad_request', 'Dit script bevat fouten.'); e.extra = { errors }; throw e; }
      const name = (String(body.text).match(/script\s+"([^"]+)"/) || [])[1] || body.name || 'Naamloos script';
      const sc = { id: `s-${Math.floor(now() * 1000)}`, name, enabled: false, running: false, fault: null, valid: true, errors: [], warnings: [], text: body.text };
      SCRIPTS.push(sc); refreshScriptCounts();
      return sc;
    }
    if (p === '/scripts/estop' && method === 'POST') { S.scripts = { ...S.scripts, estop: true }; pushState(); return { estop: true }; }
    if (p === '/scripts/estop/release' && method === 'POST') {
      if (body.confirm !== true) throw new HttpErr(400, 'blocked', 'Bevestiging ontbreekt.');
      S.scripts = { ...S.scripts, estop: false }; pushState(); return { estop: false };
    }
    if (p === '/scripts/log' && method === 'GET') return { items: SCRIPT_LOG };
    if (seg[0] === 'scripts' && seg[1]) {
      const id = decodeURIComponent(seg[1]);
      const sc = SCRIPTS.find((x) => x.id === id);
      if (!sc) throw new HttpErr(404, 'bad_request', 'Dit script bestaat niet (meer).');
      if (seg[2] === 'enable') {
        if (S.scripts.estop) throw new HttpErr(403, 'blocked', 'De noodstop is actief. Hef die eerst op.');
        sc.enabled = true; refreshScriptCounts(); return sc;
      }
      if (seg[2] === 'disable') { sc.enabled = false; refreshScriptCounts(); return sc; }
      if (seg[2] === 'dry-run') {
        await wait(300);
        return { ok: true, fault: null, duration_s: 60, ticks: 240, signals: ['koelvloeistof', 'toerental'], entries_dropped: 0, truncated: false, note: null,
          entries: [{ t: 12, offset_s: 12, kind: 'melding', text: 'Demo: de motor is nog koud', line: 3, note: 'niveau: info' }, { t: 40, offset_s: 40, kind: 'doe', text: 'spiegels_omlaag', line: 3, note: 'Zou geweigerd worden: snelheid is op dit moment onbekend.' }],
          warnings: ['Demo: signaal "achteruit" ontbrak in de opname, voorwaarde telt als onwaar.'] };
      }
      if (method === 'PUT') {
        const errors = validate(body.text);
        if (errors.length) { const e = new HttpErr(400, 'bad_request', 'Dit script bevat fouten.'); e.extra = { errors }; throw e; }
        sc.text = body.text; sc.name = (String(body.text).match(/script\s+"([^"]+)"/) || [])[1] || sc.name; refreshScriptCounts(); return sc;
      }
      if (method === 'DELETE') { SCRIPTS = SCRIPTS.filter((x) => x.id !== id); refreshScriptCounts(); return { ok: true }; }
    }

    // ---- learn
    if (method === 'POST' && p === '/learn/start') { need(); const id = `sess-${SESSIONS.size + 1}`; const session = { id, name: body.name, kind: body.kind, bus: body.bus ?? null, phase: 'wacht', instructions: '', presses: 0, rests: 0 }; SESSIONS.set(id, session); S.monitor.running = true; pushState(); return session; }
    if (seg[0] === 'learn' && seg[1] === 'correlate') { need(); return runJob('correlate', ['Waarden verzamelen', 'Berekenen'], () => {}); }
    if (seg[0] === 'learn' && seg[1] && seg[2]) {
      const id = decodeURIComponent(seg[1]);
      const s = SESSIONS.get(id);
      if (!s) throw new HttpErr(404, 'bad_request', 'Deze leersessie bestaat niet (meer).');
      if (seg[2] === 'mark') { s.phase = body.phase; if (body.phase === 'actie') s.presses += 1; else s.rests += 1; return s; }
      if (seg[2] === 'finish') {
        const need2 = s.kind === 'knop' ? 3 : 1;
        if (s.presses < need2 || s.rests < need2) throw new HttpErr(400, 'bad_request', `Nog niet genoeg gemeten: minstens ${need2} keer rust en ${need2} keer actie nodig (nu ${s.rests} en ${s.presses}).`);
        await wait(400); s.phase = 'klaar'; s.candidates = CANDIDATES; return { candidates: CANDIDATES };
      }
      if (seg[2] === 'save') {
        const c = CANDIDATES[body.index];
        if (body.as === 'actie' && c.actie_mogelijk === false) throw new HttpErr(403, 'blocked', 'Dit bericht bevat een teller of controlegetal en kan geen actie worden.');
        const slug = String(body.name).toLowerCase().replace(/[^a-z0-9_]+/g, '_');
        const it = body.as === 'actie'
          ? { id: `l-${Math.floor(now() * 1000)}`, name: body.name, slug, kind: 'actie', frames: frame(c.id), flags: c.flags, tested: false, tested_at: null, max_speed_kmh: body.max_speed_kmh }
          : { id: `l-${Math.floor(now() * 1000)}`, name: body.name, slug, kind: 'signaal', key: `geleerd.${slug}`, bus: c.bus, arb_id: c.id, x: c.x, flags: c.flags };
        LEARNED.push(it); return it;
      }
    }
    if (method === 'GET' && p === '/learned') return { items: LEARNED };
    if (method === 'GET' && p === '/learned.dbc') return new Response('VERSION "demo"\n', { headers: { 'Content-Type': 'text/plain' } });
    if (seg[0] === 'learned' && seg[1]) {
      const id = decodeURIComponent(seg[1]);
      const it = LEARNED.find((x) => x.id === id);
      if (!it) throw new HttpErr(404, 'bad_request', 'Niet gevonden.');
      if (method === 'DELETE') { LEARNED = LEARNED.filter((x) => x.id !== id); return { ok: true }; }
      if (seg[2] === 'test') {
        if (body.confirm !== true) throw new HttpErr(400, 'blocked', 'Bevestiging ontbreekt.');
        if (!S.settings.allow_send) throw new HttpErr(403, 'blocked', 'Zenden staat uit (Instellingen › CAN-berichten zenden).');
        if (S.scripts.estop) throw new HttpErr(403, 'blocked', 'De noodstop is actief.');
        it.tested = true; it.tested_at = now(); return { ok: true, id: it.id, name: it.name, frames: 1 };
      }
    }

    // ---- DID scan
    if (seg[0] === 'ecus' && seg[2] === 'didscan' && method === 'POST') { need(); return runJob('did_scan', ['DID-bereik doorlopen', 'Lengtes vergelijken'], () => {}); }
    if (seg[0] === 'ecus' && seg[2] === 'dids' && method === 'GET') {
      return { ecu: seg[1], protected: 2, complete: true, stopped: null,
        dids: [{ did: 0xf190, length: 17, value: '5a415246', ascii: 'ZARF… (demo)', changed: false }, { did: 0xf1a5, length: BLOCK_LEN, value: '00ac', ascii: null, changed: false }, { did: 0xf1a7, length: 8, value: '0102', ascii: null, changed: true }],
        proxi_candidates: [{ did: 0xf1a5, length: BLOCK_LEN, score: 3, index_base: 0, zeker: false, evidence: ['Demo: lang genoeg voor byte 202.', 'Demo: byte 88 heeft een bekende race-waarde.'] }] };
    }

    // ---- coding
    if (method === 'GET' && p === '/coding/catalog') return { functions: CATALOG };
    if (method === 'POST' && p === '/coding/read') { need(); await wait(300); BACKUPS.unshift({ id: `b-${Math.floor(now())}`, ecu: bcm, did: body.did, created: now(), hex: readBlock(), reason: 'lezen', vin: null }); return { ecu: body.ecu, did: body.did, hex: readBlock(), length: BLOCK_LEN, backup: 'demo', functions: CATALOG, candidate: { score: 3, index_base: 0, length_ok: true, zeker: false, evidence: ['Demo: lang genoeg voor byte 202.', 'Demo: byte 88 heeft een bekende race-waarde.'] } }; }
    if (method === 'GET' && p === '/coding/backups') return { items: BACKUPS };
    if (seg[0] === 'coding' && seg[1] === 'backups' && seg[3] === 'restore') {
      if (body.confirm !== true) throw new HttpErr(400, 'blocked', 'Bevestiging ontbreekt.');
      if (!S.settings.allow_write) throw new HttpErr(403, 'blocked', 'Wijzigen in de auto staat uit (Instellingen › Wijzigen in de auto toestaan).');
      await wait(300); return { ok: true, stage: 'klaar', verified: true, written: true, nrc: null, explain: 'Demo: backup teruggezet en teruggelezen.' };
    }
    if (method === 'POST' && p === '/coding/plan') {
      const block = readBlock();
      const diff = (body.changes || []).map((c) => {
        const old = parseInt(block.slice(c.byte * 2, c.byte * 2 + 2), 16);
        const nw = c.value != null ? c.value : (old | (c.or || 0)) & (c.and ?? 255);
        const fn = CATALOG.find((f) => f.byte === c.byte);
        return { byte: c.byte, index: c.byte, before: old.toString(16).padStart(2, '0'), after: nw.toString(16).padStart(2, '0'), name: fn ? fn.name : null, risk: fn ? fn.risk : null };
      });
      const plan_id = `plan-${Math.floor(now())}`;
      PLANS.set(plan_id, body);
      return { plan_id, diff, warnings: ['Demo: controleer de hardware van deze auto eerst.', 'Demo: bij een fout zet je de backup terug bij Functies.'], after_steps: ['Stem daarna de andere modules af: Functies › Andere modules afstemmen.', 'Lees de foutcodes van de remmodule. Vraagt ze om kalibreren, gebruik dan de recepten hieronder.'], after_recipes: AFTER_RECIPES };
    }
    // Schrijfrecht-proef (session/coding.py probe_write): same bytes back, nothing changes. ?probe=beveiliging|geen_antwoord|sessie|geweigerd demos the other answers.
    if (method === 'POST' && p === '/coding/probe') {
      if (body.confirm !== true) throw new HttpErr(400, 'blocked', 'Bevestig de proef eerst: AutoCAN schrijft dezelfde waarde terug die er al staat.');
      if (!S.settings.allow_write) throw new HttpErr(403, 'blocked', 'Wijzigen in de auto staat uit (Instellingen › Wijzigen in de auto toestaan).');
      need(); await wait(400);
      BACKUPS.unshift({ id: `b-${Math.floor(now())}`, ecu: bcm, did: body.did, created: now(), hex: readBlock(), reason: 'voor schrijfrecht-proef', vin: null });
      const verdict = ['mag', 'beveiliging', 'geen_antwoord', 'sessie', 'geweigerd'].includes(Q.get('probe')) ? Q.get('probe') : 'mag';
      const EXPLAIN = {
        mag: 'Demo: de module liet schrijven toe zonder beveiligde toegang. AutoCAN schreef dezelfde waarde terug, er is niets veranderd. Instellingen in dit blok kan AutoCAN dus zelf wijzigen.',
        beveiliging: 'Demo: de module vraagt eerst beveiligde toegang (NRC 33) voor ze schrijven toelaat. Er is niets veranderd. Zonder sleutel voor die toegang kan AutoCAN dit blok niet zelf schrijven.',
        geen_antwoord: 'Demo: de module antwoordde niet op de schrijfproef. Meestal houdt de gateway (SGW) ze tegen: probeer opnieuw met de bypass-kabel.',
        sessie: 'Demo: de module weigerde de diagnosesessie, dus de proef kon niet gebeuren.',
        geweigerd: 'Demo: de module weigerde de proef.',
      };
      return { ok: verdict === 'mag', stage: verdict === 'mag' ? 'klaar' : verdict === 'sessie' ? 'sessie' : 'schrijven', verified: verdict === 'mag', written: verdict === 'mag',
        nrc: verdict === 'beveiliging' ? 0x33 : verdict === 'geweigerd' ? 0x22 : null, verdict, explain: EXPLAIN[verdict], backup: 'demo', probe: true };
    }
    if (method === 'POST' && p === '/coding/apply') {
      if (body.confirm !== true) throw new HttpErr(400, 'blocked', 'Bevestiging ontbreekt.');
      if (!S.settings.allow_write) throw new HttpErr(403, 'blocked', 'Wijzigen in de auto staat uit (Instellingen › Wijzigen in de auto toestaan).');
      if (!PLANS.has(body.plan_id)) throw new HttpErr(404, 'bad_request', 'Dit plan bestaat niet (meer).');
      await wait(500);
      BACKUPS.unshift({ id: `b-${Math.floor(now())}`, ecu: bcm, did: 0xf1a5, created: now(), hex: readBlock(), reason: 'voor schrijven', vin: null });
      return { ok: true, stage: 'klaar', verified: true, written: true, nrc: null, explain: 'Demo: geschreven en teruggelezen.', backup: 'demo', after_steps: ['Stem daarna de andere modules af: Functies › Andere modules afstemmen.', 'Lees de foutcodes van de remmodule. Vraagt ze om kalibreren, gebruik dan de recepten hieronder.'], after_recipes: AFTER_RECIPES };
    }

    // ---- AI
    if (method === 'GET' && p === '/ai/status') return { provider: S.settings.ai_provider, model: 'demo-model', ready: S.settings.ai_provider !== 'uit', note: S.settings.ai_provider === 'uit' ? 'De AI staat uit.' : null };
    if (method === 'PUT' && p === '/ai/key') return { ok: true };
    if (method === 'POST' && p === '/ai/chat') {
      await wait(700);
      const last = (body.messages || []).slice(-1)[0];
      const proposal = /script/i.test((last && last.content) || '') ? { id: `p-${Math.floor(now())}`, kind: 'script', title: 'Demo: voorgesteld script', rationale: 'Op basis van je vraag.', state: 'wacht', created: now(), payload: { text: 'script "Voorstel"\nals toerental > 4000\n  melding "Rustig aan"\n' }, origin: 'chat' } : null;
      if (proposal) PROPOSALS.unshift(proposal);
      return { reply: `Demo-antwoord op: "${(last && last.content) || ''}". Dit is geen echte AI en geen echte auto.`, tool_trace: [{ tool: 'get_dtcs', args: {}, ok: true, ms: 12, note: 'demo' }, { tool: 'list_trips', args: {}, ok: true, ms: 8, note: 'demo' }], proposals: proposal ? [proposal] : [] };
    }
    if (method === 'GET' && p === '/ai/proposals') return { items: PROPOSALS };
    if (seg[0] === 'ai' && seg[1] === 'proposals' && seg[2] && seg[3]) {
      const id = decodeURIComponent(seg[2]);
      const pr = PROPOSALS.find((x) => x.id === id);
      if (!pr) throw new HttpErr(404, 'bad_request', 'Dit voorstel bestaat niet (meer).');
      if (seg[3] === 'approve') {
        if (body.confirm !== true) throw new HttpErr(400, 'blocked', 'Bevestiging ontbreekt.');
        await wait(200);
        pr.state = 'goedgekeurd'; pr.decided = now();
        if (pr.kind === 'script') { SCRIPTS.push({ id: `s-${Math.floor(now() * 1000)}`, name: pr.title, enabled: false, running: false, fault: null, valid: true, errors: [], warnings: [], text: pr.payload.text }); refreshScriptCounts(); }
        return pr;
      }
      if (seg[3] === 'reject') { pr.state = 'afgewezen'; pr.decided = now(); return pr; }
    }
    return undefined;
  };
}
