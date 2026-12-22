// Demo backend for the v3 feature screens (Agents, Ontdekken, Bibliotheek, Functies, Garage, Exporteren, Adapter testen, Live extras).
// Everything here is invented and labelled "demo", except the Functies recipes: those quote docs/research/features.md with its source
// URLs, because a made-up recipe would look exactly like a real one. Installed by the demo backend; nothing here runs in the real app.
export function installV3Features({ S, now, r1, car, wait, runJob, HttpErr, routeV2 }) {
  const uid = (p) => `${p}-${Math.floor(now() * 1000).toString(36)}${Math.floor(Math.random() * 1e4)}`;
  const file = (text, type, name) => new Response(text, { headers: { 'Content-Type': type, 'Content-Disposition': `attachment; filename="${name}"` } });

  // ------------------------------------------------------------ agents
  let level = 1;
  let shareVin = false;
  let tokens = [{ id: 't1', name: 'Demo: assistent op laptop', created: now() - 86400 * 3, last_used: now() - 120 }];
  const agentLog = [
    { n: 1, t: now() - 120, kind: 'aanroep', by: 'agent', token_id: 't1', tool: 'get_dtcs', outcome: 'ok', detail: 'Demo: foutcodes bekeken', args: {} },
    { n: 2, t: now() - 95, kind: 'aanroep', by: 'agent', token_id: 't1', tool: 'enable_script', outcome: 'voorstel', detail: 'Demo: wilde een script aanzetten. Niveau te laag: er is een voorstel gemaakt.', args: { id: 'demo-koude-motor' } },
    { n: 3, t: now() - 60, kind: 'aanroep', by: 'agent', token_id: 't1', tool: 'plan_function', outcome: 'geweigerd', detail: 'Demo: wilde het gordelalarm wijzigen. Veiligheidsfuncties zijn nooit beschikbaar voor agents.', args: { id: 'gordelwaarschuwing' } },
  ];
  let proposals = [{ id: 'p1', state: 'wacht', title: 'Demo: script “Koude motor” aanzetten', rationale: 'Demo: de agent stelt voor om te waarschuwen bij hoge toeren met een koude motor.', token: 't1', created: now() - 95, tool: 'enable_script', args: { id: 'demo-koude-motor' }, level_needed: 3 }];
  const agent = async (method, seg, body) => {
    const r = seg[1];
    if (method === 'GET' && r === 'status') return { level, share_vin: shareVin, tokens, not_available: [{ what: 'Coderen van veiligheidsfuncties', why: 'dat doet alleen een mens' }],
      mcp: { command: 'python -m autocan mcp --port 8787', token_env: 'AUTOCAN_AGENT_TOKEN', config: { mcpServers: { autocan: { command: 'python', args: ['-m', 'autocan', 'mcp', '--port', '8787'], env: { AUTOCAN_AGENT_TOKEN: '<jouw sleutel>' } } } }, note: 'Demo: zet de sleutel in de omgevingsvariabele.' },
      examples: ["curl -s -H 'Authorization: Bearer <jouw sleutel>' http://127.0.0.1:8787/api/agent/guide", 'OpenAPI: http://127.0.0.1:8787/api/openapi.json'] };
    if (method === 'PUT' && r === 'level') { const n = Number(body.level); if (!(n >= 0 && n <= 4)) throw new HttpErr(400, 'bad_request', 'Dat niveau bestaat niet.'); level = n; if (typeof body.share_vin === 'boolean') shareVin = body.share_vin; return { level, share_vin: shareVin }; }
    if (r === 'tokens') {
      if (method === 'POST') { const t = { id: uid('t'), name: body.name, created: now(), last_used: null }; tokens = [...tokens, t]; return { ...t, token: `demo_${Math.random().toString(36).slice(2, 12)}` }; }
      if (method === 'DELETE' && seg[2]) { tokens = tokens.filter((t) => t.id !== decodeURIComponent(seg[2])); return { ok: true }; }
    }
    if (method === 'GET' && r === 'log') return { items: agentLog };
    if (method === 'GET' && r === 'tools') return { items: [{ name: 'get_dtcs', description_nl: 'Foutcodes lezen', min_level: 1 }, { name: 'start_scan', description_nl: 'Scan starten', min_level: 2 }, { name: 'enable_script', description_nl: 'Script aanzetten', min_level: 3 }, { name: 'plan_function', description_nl: 'Coderingsplan maken', min_level: 4 }] };
    if (method === 'GET' && r === 'guide') return file('# Demo-handleiding voor agents\nDit is demo-tekst.\n', 'text/markdown', 'autocan-handleiding-agent.md');
    if (r === 'proposals') {
      if (method === 'GET') return { items: proposals };
      const pr = proposals.find((p) => p.id === decodeURIComponent(seg[2]));
      if (!pr) throw new HttpErr(404, 'bad_request', 'Dit voorstel bestaat niet (meer).');
      if (seg[3] === 'approve') pr.state = 'goedgekeurd'; else if (seg[3] === 'reject') pr.state = 'afgewezen';
      return pr;
    }
    return undefined;
  };

  // ------------------------------------------------------------ decode
  let running = S.conn.state === 'connected';
  const labels = new Map();
  const decodeMsgs = () => {
    const c = car(now());
    const f = (start, len, kind, value, unit, meaning_nl, confidence, source, extra = {}) => ({ start, len, order: 'little', signed: false, kind, value, scale: 1, offset: 0, unit, meaning_nl, confidence, matched_signal: null, source, ...extra });
    const named = (bus, id, field) => labels.get(`${bus}:${id}:${field.start}:${field.len}`);
    const apply = (m) => ({ ...m, fields: m.fields.map((x) => { const n = named(m.bus, m.id, x); return n ? { ...x, meaning_nl: n.name, unit: n.unit || x.unit, source: 'zelf benoemd', confidence: 'hoog' } : x; }) });
    return [
      { bus: 0, id: 0x2ee, x: false, hz: 50, name: 'Snelheid en stuur (demo)', category: 'bekend', fields: [f(0, 16, 'waarde', r1(c.speed, 0), 'km/u', 'Snelheid (demo)', 'hoog', 'opendbc (demo)'), f(16, 16, 'waarde', r1(Math.sin(now() / 3) * 30, 0), 'graden', 'Stuurhoek (demo)', 'hoog', 'opendbc (demo)'), f(56, 4, 'teller', 7, '', null, 'hoog', 'patroon')] },
      { bus: 0, id: 0x0c1, x: false, hz: 100, name: null, category: 'gevonden', fields: [f(8, 16, 'waarde', Math.round(c.rpm), 'tpm', 'Toerental (afgeleid, demo)', 'midden', 'correlatie met live waarde'), f(40, 8, 'checksum', 171, '', null, 'midden', 'patroon')] },
      { bus: 0, id: 0x3a4, x: false, hz: 10, name: null, category: 'gevonden', fields: [f(0, 1, 'vlag', 1, '', 'Rem ingedrukt (demo)', 'midden', 'verandering gezien'), f(8, 8, 'waarde', 42, '', null, 'laag', 'patroon')] },
      { bus: 0, id: 0x5f0, x: false, hz: 2, name: null, category: 'onbekend', fields: [f(0, 8, 'waarde', 12, '', null, 'laag', 'patroon'), f(16, 16, 'constant', 4660, '', null, 'hoog', 'patroon')] },
      { bus: 0, id: 0x7a1, x: false, hz: 1, name: null, category: 'onbekend', fields: [f(0, 8, 'teller', 3, '', null, 'hoog', 'patroon')] },
    ].map(apply);
  };
  const changes = [];
  let lastChange = 0;
  const produceChange = () => {
    const t = now();
    if (t - lastChange < 3.5) return;
    lastChange = t;
    const opts = [['Rem ingedrukt (demo)', 0x3a4, 'bit 0', 0, 1], ['Stuurhoek (demo)', 0x2ee, 'byte 2-3', -4, 11], ['Onbekende waarde veranderde (demo)', 0x5f0, 'byte 0', 12, 13]];
    const o = opts[Math.floor(Math.random() * opts.length)];
    changes.push({ t, bus: 0, id: o[1], field: o[2], from: o[3], to: o[4], desc: o[0] });
    if (changes.length > 40) changes.shift();
  };
  const decode = async (method, seg, body, query) => {
    const r = seg[1];
    if (method === 'GET' && r === 'status') return { running, frames: running ? Math.round((now() % 1000) * 90) : 0, ids: 34 };
    if (method === 'POST' && (r === 'start' || r === 'stop')) { running = r === 'start'; return { running }; }
    if (method === 'GET' && r === 'summary') {
      if (!running) return { total: 0, text: null, note: null };
      const note = S.sgw && S.sgw.state === 'waarschijnlijk' ? 'Demo: een Security Gateway houdt een deel van het verkeer tegen, dus je ziet minder dan er rondgaat.' : null;
      return { total: 5, known: 1, found: 2, unknown: 2, can_read: ['snelheid', 'toeren', 'stuurhoek', 'rem'], note, text: `Demo: 3 van 5 berichten herkend. Dit konden we al lezen: snelheid, toeren, stuurhoek, rem.${note ? ` ${note}` : ''}` };
    }
    if (method === 'GET' && r === 'messages') return { items: running ? decodeMsgs() : [] };
    if (method === 'GET' && r === 'changed') {
      if (running) produceChange();
      const since = Number(query.get('since') || 0);
      return { now: now(), items: changes.filter((c) => c.t > since) };
    }
    if (method === 'POST' && r === 'label') { labels.set(`${body.bus}:${body.id}:${body.start}:${body.len}`, { name: body.name, unit: body.unit }); return { ok: true, key: `geleerd.${body.name}` }; }
    if (method === 'POST' && r === 'action') return { ok: true, id: uid('a'), note: 'Demo: test dit eerst zelf, met de auto stil.' };
    if (method === 'GET' && r === 'export.dbc') return file('VERSION "demo"\n', 'text/plain', 'autocan-demo.dbc');
    if (method === 'GET' && r === 'export.json') return file('{"demo": true}\n', 'application/json', 'autocan-demo.json');
    return undefined;
  };

  // ------------------------------------------------------------ script library
  let LIB = [
    { id: 'koude-motor', name: 'Waarschuw bij koude motor', description: 'Demo: seintje als je hoog in de toeren gaat terwijl de motor nog koud is.', category: 'Motor', difficulty: 'makkelijk', needs_signals: ['coolant_temp', 'rpm'], needs_actions: [], compatible: 'ja', why: null, installed: false, text: '# beschrijving: demo\nals rpm > 3000 en coolant_temp < 60 dan melding "Motor is nog koud"\n' },
    { id: 'accu-laag', name: 'Accu laag bij stilstand', description: 'Demo: seintje als de spanning te ver zakt.', category: 'Elektrisch', difficulty: 'makkelijk', needs_signals: ['ecu_voltage'], needs_actions: [], compatible: 'ja', why: null, installed: true, text: '# beschrijving: demo\n' },
    { id: 'turbo-afkoelen', name: 'Turbo laten afkoelen', description: 'Demo: herinnert je om even stationair te draaien na stevig rijden.', category: 'Motor', difficulty: 'gemiddeld', needs_signals: ['afgeleid.boost_kpa'], needs_actions: [], compatible: 'deels', why: 'Demo: de turbodruk is op deze auto een schatting.', installed: false, text: '# beschrijving: demo\n' },
    { id: 'ramen-dicht', name: 'Ramen dicht bij regen', description: 'Demo: sluit de ramen als een regensensor iets meldt.', category: 'Comfort', difficulty: 'moeilijk', needs_signals: ['geleerd.regen'], needs_actions: ['ramen_dicht'], compatible: 'nee', why: 'Demo: deze auto meldt geen regensensor en er is geen geleerde actie.', installed: false, text: '# beschrijving: demo\n' },
  ];
  const library = async (method, seg, body) => {
    if (method === 'GET' && seg[2] === 'library' && !seg[3]) return { items: LIB };
    if (method === 'POST' && seg[2] === 'library' && seg[4] === 'install') { const it = LIB.find((x) => x.id === decodeURIComponent(seg[3])); if (!it) throw new HttpErr(404, 'bad_request', 'Dit script bestaat niet.'); it.installed = true; return { ok: true }; }
    if (method === 'POST' && seg[2] === 'upload') {
      const f = body instanceof FormData ? body.get('file') : null;
      if (f && /fout/i.test(f.name)) throw new HttpErr(400, 'bad_script', 'Dit script klopt niet.', { errors: [{ line: 2, msg: 'Demo: onbekend woord "dan".' }] });
      return { ok: true, count: 1 };
    }
    if (method === 'GET' && seg[2] === 'export.zip') return file('demo', 'application/zip', 'autocan-scripts-demo.zip');
    return undefined;
  };

  // ------------------------------------------------------------ functions (facts: docs/research/features.md section 1)
  const GF = 'https://giuliatech.com/t/multiecuscan-mes-settings-for-alfa-romeo-giulia-stelvio-popular-tweaks-list/80';
  const functionsList = () => ({
    car: { make: 'Alfa Romeo', model: 'Giulia', year: 2019 },
    items: [
      { id: 'comfort_windows', name_nl: 'Ruiten open en dicht met de sleutel', what_nl: 'Houd de knop op de sleutel ingedrukt om de ramen te bewegen.', category: 'Comfort', state: 'onbekend', how_known: 'Niet uitgelezen: PROXI lezen kan nog niet rechtstreeks. Plak een uitlezing om dit te zien.', can_apply: 'via_tool', tool: 'AutoCAN kan dit nog niet', hardware_needed: 'Bekabelde adapter; volgens een forum werkt wifi niet voor PROXI-uitlijning.', risk: 'hoog', safety_relevant: false, confidence: 'een_bron', confidence_nl: 'Fora, geen fabrikant', reported_for: 'Giulia/Stelvio', sources: [GF, 'https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-14'], steps_nl: ['Maak eerst een volledige PROXI-uitlezing en bewaar die.', 'Byte 58, bit 1 op 1 zetten (bronnen tellen bytes verschillend: vergelijk met je eigen uitlezing).', 'Daarna PROXI-uitlijning.'], recipe: { byte: 58, bit: 1, off: 'xxxxxx0x', on: 'xxxxxx1x', alignment: true } },
      { id: 'mirror_auto_fold', name_nl: 'Spiegels klappen automatisch in', what_nl: 'Bij sluiten klappen de buitenspiegels in; bij openen klappen ze uit.', category: 'Spiegels', state: 'onbekend', how_known: 'Niet uitgelezen. Werkt alleen met de juiste software in de carrosseriemodule.', can_apply: 'via_tool', tool: 'AutoCAN kan dit nog niet', hardware_needed: null, risk: 'middel', safety_relevant: false, confidence: 'een_bron', confidence_nl: 'Eén forumbericht', reported_for: 'Giulia MY16', sources: ['https://alfisti.net/forum/thread/129996-mes-4-8-menu-mirrors-auto-folding-jemand-probiert/'], steps_nl: ['Byte 146, bit 5: 0 = uit, 1 = aan (op een MY16 gemeld als 00 → 20).'], recipe: { byte: 146, bit: 5 } },
      { id: 'mirror_tilt_reverse', name_nl: 'Spiegel kantelt bij achteruitrijden', what_nl: 'De passagiersspiegel gaat omlaag zodra je achteruit rijdt.', category: 'Spiegels', state: 'onbekend', how_known: 'Fora zeggen tot 2025: geen fabrieksfunctie. Eén niet-bevestigd bericht uit augustus 2025 meldt een optie in een ander programma.', can_apply: 'nee', tool: null, hardware_needed: 'Volgens de Ram-thread is geheugen-spiegelhardware nodig; of dat op de Giulia kan is niet bevestigd.', risk: 'hoog', safety_relevant: false, confidence: 'onbevestigd', confidence_label: 'Niet bevestigd', confidence_nl: 'Eén niet-gelezen thread uit 2025 spreekt oudere fora tegen.', reported_for: 'Giulia/Stelvio', sources: ['https://www.giuliaforums.com/threads/passenger-mirror-tilt-in-reverse.10913/', 'https://www.giuliaforums.com/tags/alfaobd/'], steps_nl: [] },
      { id: 'after_wipe', name_nl: 'Extra veeg na het sproeien', what_nl: 'De wissers vegen nog eens na het sproeien.', category: 'Comfort', state: 'aan', how_known: 'Demo: afgeleid uit een geplakte uitlezing.', can_apply: 'via_tool', tool: 'AutoCAN kan dit nog niet', hardware_needed: null, risk: 'hoog', safety_relevant: false, confidence: 'een_bron', confidence_nl: 'Forum', reported_for: 'Giulia/Stelvio', sources: [GF], steps_nl: ['Byte 126, bit 5: 0 = aan, 1 = uit (zoals de bron het stelt).', 'Daarna PROXI-uitlijning.'] },
      { id: 'seatbelt_chime', name_nl: 'Gordelwaarschuwing uit', what_nl: 'Schakelt het waarschuwingssignaal voor de gordel uit.', category: 'Veiligheid', state: 'uit', how_known: 'Demo: instelling uitgelezen uit het instrumentenpaneel.', can_apply: 'via_tool', tool: 'AutoCAN kan dit nog niet', hardware_needed: null, risk: 'hoog', safety_relevant: true, confidence: 'een_bron', confidence_nl: 'Forum', reported_for: 'Giulia/Stelvio', sources: [GF], steps_nl: ['Dashboard > Instrument Panel > Adjustments.'] },
      { id: 'demo_writable', name_nl: 'Demo: AutoCAN kan dit zelf', what_nl: 'Voorbeeld van een functie die AutoCAN zelf zou kunnen schrijven.', category: 'Demo', state: 'uit', how_known: 'Demo.', can_apply: 'ja', tool: null, hardware_needed: 'Acculader', risk: 'laag', safety_relevant: false, confidence: 'onbevestigd', confidence_nl: 'Demo', reported_for: 'Demo', sources: [], steps_nl: [], recipe: { demo: true } },
    ],
  });
  const functions = async (method, seg, body) => {
    if (method === 'GET' && !seg[1]) return functionsList();
    if (method === 'POST' && seg[1] === 'proxi' && seg[2] === 'import') {
      await wait(250);
      const hex = body instanceof FormData ? 'demo' : String(body.hex || '').replace(/[^0-9a-f]/gi, '');
      if (!(body instanceof FormData) && hex.length < 2) throw new HttpErr(400, 'bad_request', 'Daar staat geen hex in.');
      const meaning = (name_nl, state, item_id) => ({ item_id, name_nl, bits: [1], label_nl: name_nl, reading_nl: `Demo: staat ${state}`, state, confidence: 'een_bron', sources: [GF] });
      return { loaded: true, read_only: true, length: 200, known_rows: 3, unknown_rows: 197, index_base: { base: 0, method: 'demo' }, warnings: [], summary_nl: 'Demo: 200 bytes, geteld vanaf 0. Van 3 bytes weten we iets uit de bronnen; van de overige 197 niet.', note_nl: 'Demo: of dit blok echt de proxi is, is niet zeker.',
        rows: [{ index: 58, byte: 58, hex: '02', bits: '00000010', meanings: [meaning('Ruiten met de sleutel', 'aan', 'comfort_windows')], hints: [] }, { index: 126, byte: 126, hex: '20', bits: '00100000', meanings: [meaning('Extra veeg na sproeien', 'uit', 'after_wipe')], hints: [] }, { index: 118, byte: 118, hex: '80', bits: '10000000', meanings: [], hints: [{ topic_nl: 'Parkeersensoren', source: 'forum' }] }, { index: 7, byte: 7, hex: '4f', bits: '01001111', meanings: [], hints: [] }] };
    }
    if (method === 'POST' && seg[2] === 'plan') {
      await wait(300);
      const fn = functionsList().items.find((f) => f.id === decodeURIComponent(seg[1]));
      if (!fn) throw new HttpErr(404, 'bad_request', 'Deze functie bestaat niet.');
      if (fn.safety_relevant && body.safety_confirm !== true) throw new HttpErr(400, 'blocked', 'Extra bevestiging ontbreekt.');
      if (fn.can_apply === 'ja') { if (!body.ecu || body.did == null) throw new HttpErr(400, 'bad_request', 'Kies de module en de plaats.'); const plan_id = uid('plan'); return { mode: 'autocan', can_apply: 'ja', plan_id, plan: { plan_id, diff: [{ byte: 126, before: '00', after: '20', name: 'Demo-instelling' }], warnings: [], after_steps: ['Demo: contact uit en weer aan.'] }, explain_nl: 'Demo: plan klaar, niets geschreven.', changes_nl: [], steps_nl: [], warnings_nl: ['Demo: nooit getest op een echte auto.'], after_steps: ['Demo: contact uit en weer aan.'] }; }
      return { mode: 'tool', can_apply: 'via_tool', tool: fn.tool, explain_nl: 'AutoCAN kan dit nog niet.', changes_nl: fn.recipe ? ['Demo: byte en bit zoals in de bron.'] : [], steps_nl: fn.steps_nl, warnings_nl: ['Maak eerst een volledige uitlezing en bewaar die.', 'Wijzig één byte per keer.'], after_steps: [] };
    }
    return undefined;
  };

  // ------------------------------------------------------------ garage + maintenance
  let CARS = [{ id: 'c1', name: 'Demo: Giulia', vin: 'ZARFAEDN7K7000000', km: 84250, fuel_price_eur_l: 1.79 }];
  let MAINT = [
    { id: 'm1', car_id: 'c1', title: 'Olie en filter vervangen', last_date: '2025-11-03', last_km: 72000, due_date: null, due_km: 87000, notes: 'Demo-notitie' },
    { id: 'm2', car_id: 'c1', title: 'Keuring', last_date: null, last_km: null, due_date: '2026-11-20', due_km: null, notes: null },
    { id: 'm3', car_id: 'c1', title: 'Banden wisselen', last_date: '2026-04-02', last_km: 81000, due_date: '2026-10-01', due_km: null, notes: null },
  ];
  const garage = async (method, seg, body) => {
    if (method === 'GET') return { items: CARS };
    if (method === 'POST') { const c = { id: uid('c'), ...body }; CARS = [...CARS, c]; return c; }
    if (!seg[1]) return undefined;
    const id = decodeURIComponent(seg[1]);
    if (method === 'PUT') { CARS = CARS.map((c) => (c.id === id ? { ...c, ...body } : c)); return CARS.find((c) => c.id === id); }
    if (method === 'DELETE') { CARS = CARS.filter((c) => c.id !== id); MAINT = MAINT.filter((m) => m.car_id !== id); return { ok: true }; }
    return undefined;
  };
  const maintenance = async (method, seg, body) => {
    if (method === 'GET') return { items: MAINT };
    if (method === 'POST') {
      if (!['interval_km', 'interval_months', 'due_km', 'due_date'].some((k) => body[k])) throw new HttpErr(400, 'bad_request', 'Vul een interval (km of maanden) of een vervaldatum/-kilometerstand in.');
      const m = { id: uid('m'), ...body }; MAINT = [...MAINT, m]; return m;
    }
    if (method === 'DELETE' && seg[1]) { MAINT = MAINT.filter((m) => m.id !== decodeURIComponent(seg[1])); return { ok: true }; }
    return undefined;
  };

  // ------------------------------------------------------------ doctor
  const doctorReport = () => ({
    stages: [
      { id: 'link', state: 'ok', detail_nl: 'De verbinding met de adapter werkt.', raw: '/dev/cu.demo opened' },
      { id: 'adapter', state: 'ok', detail_nl: 'De adapter antwoordt.', raw: 'ATI → ELM327 v2.1' },
      { id: 'init', state: 'warn', detail_nl: 'De adapter snapte twee opdrachten niet.', raw: 'ATCAF0: ?' },
      { id: 'car', state: 'ok', detail_nl: 'De auto antwoordt.', raw: '0100 → 41 00 ...' },
      { id: 'speed', state: 'warn', detail_nl: 'Demo: ongeveer 8 waarden per seconde.', raw: 'pid/s = 8.1' },
    ],
    authenticity: { verdict: 'kloon', reasons_nl: ['Demo: meldt zich als versie 2.1, een versie die vaak door namaak gebruikt wordt.', 'Demo: twee standaardopdrachten werden geweigerd.'] },
    impact: [
      { name_nl: 'Foutcodes lezen en wissen', works: true },
      { name_nl: 'Live waarden', state: 'warn', why_nl: 'Demo: traag, ongeveer 8 per seconde.' },
      { name_nl: 'Meekijken (Ontdekken)', works: false, why_nl: 'Demo: deze adapter kan niet luisteren op de achtergrond.' },
      { name_nl: 'Functies aanpassen', works: false, why_nl: 'Demo: instellingen schrijven vraagt een betrouwbare adapter.' },
    ],
    tips_nl: ['Demo: koop een OBDLink- of vLinker-adapter als je meer wilt dan foutcodes lezen.', 'Sluit andere apps die de adapter gebruiken.'],
    adapter: { demo: true, firmware: 'ELM327 v2.1' },
  });
  let doctorDone = null;
  const doctor = async (method) => {
    if (method === 'GET') { if (!doctorDone) throw new HttpErr(404, 'no_data', 'Nog geen onderzoek gedaan.'); return doctorDone; }
    if (method === 'POST') return runJob('doctor', ['Adapter bereiken', 'Adapter antwoordt', 'Adapter klaarzetten', 'Auto antwoordt', 'Snelheid meten'], () => { doctorDone = doctorReport(); });
    return undefined;
  };

  // ------------------------------------------------------------ export, integrations, custom pids, bookmark, gps
  const CATALOG = [
    { id: 'scans', label_nl: 'Scans', what_nl: 'Alle uitslagen van je scans', count: 4 },
    { id: 'dtcs', label_nl: 'Foutcodes', what_nl: 'Codes en uitleg', count: 2 },
    { id: 'trips_csv', label_nl: 'Ritten (tabel)', what_nl: 'Score, afstand en verbruik per rit', count: 7 },
    { id: 'trips_gpx', label_nl: 'Ritten (kaartbestand)', what_nl: 'De routes voor een kaart-app', count: 3 },
    { id: 'recordings', label_nl: 'Opnames', what_nl: 'Opgenomen CAN-verkeer', bytes: 8423112 },
    { id: 'signals', label_nl: 'Benoemde signalen', count: 1 },
    { id: 'settings', label_nl: 'Instellingen', what_nl: 'Zonder sleutels of wachtwoorden' },
  ];
  // same shape as extras/integrations.py: {config:{mqtt,http,influx}, state:{...}}; a secret is only ever kept as has_password / has_token
  let integrations = { config: { include_vin: false, mqtt: { enabled: false, host: '', port: 1883, tls: false, username: null, base_topic: 'autocan', ha_discovery: true, has_password: false },
    http: { enabled: false, url: '', has_token: false }, influx: { enabled: false, url: '', version: 2, org: '', bucket: '', db: '', measurement: 'autocan', has_token: false } },
    state: { mqtt: { state: 'uit', sent: 0 }, http: { state: 'uit', sent: 0 }, influx: { state: 'uit', sent: 0 } } };
  const putIntegrations = (b) => {
    const c = integrations.config;
    for (const name of ['mqtt', 'http', 'influx']) {
      const sec = b && b[name]; if (!sec) continue;
      const { password, token, ...rest } = sec;
      if (name === 'mqtt' && rest.enabled && !rest.host) throw new HttpErr(400, 'bad_request', 'Vul het adres van de MQTT-broker in.');
      c[name] = { ...c[name], ...rest };
      if (password) c.mqtt.has_password = true; if (token) c[name].has_token = true;
      integrations.state[name] = { state: c[name].enabled ? 'ok' : 'uit', sent: 0 };
    }
    return integrations;
  };
  let PIDS = [{ id: 'cp1', name: 'Demo: oliedruk', header: '7E0', command: '221940', expression: '(A*256+B)/10', unit: 'bar' }];

  return async function routeFeatures(method, p, seg, body, query) {
    switch (seg[0]) {
      case 'agent': return agent(method, seg, body);
      case 'decode': return decode(method, seg, body, query);
      case 'functions': return functions(method, seg, body);
      case 'garage': return garage(method, seg, body);
      case 'maintenance': return maintenance(method, seg, body);
      case 'doctor': return doctor(method);
      case 'export': if (method === 'GET' && seg[1] === 'catalog') return { items: CATALOG }; return undefined;
      case 'integrations': if (method === 'GET') return integrations; if (method === 'PUT') return putIntegrations(body); if (method === 'POST' && seg[1] === 'test') return { ok: true, message_nl: 'Gelukt: de server heeft het bericht aangenomen.' }; return undefined;
      case 'custom-pids':
        if (method === 'GET') return { items: PIDS };
        if (method === 'POST' && seg[1] === 'import') return { ok: true, count: 3 };
        if (method === 'POST') { const x = { id: uid('cp'), ...body }; PIDS = [...PIDS, x]; return x; }
        if (method === 'DELETE' && seg[1]) { PIDS = PIDS.filter((x) => x.id !== decodeURIComponent(seg[1])); return { ok: true }; }
        return undefined;
      case 'logs': if (method === 'POST' && seg[1] === 'convert') { await wait(300); return { ok: true, frames: 12840, note: 'Demo-omzetting.', download: '/api/logs/demo.csv', name: 'omgezet.csv' }; } if (method === 'GET' && seg[1] === 'demo.csv') return file('demo\n', 'text/csv', 'omgezet.csv'); return undefined;
      case 'log': if (method === 'POST' && seg[1] === 'bookmark') return { ok: true, t: now() }; return undefined;
      case 'gps': if (method === 'POST') return { ok: true }; return undefined;
      case 'scripts':
        if (seg[1] === 'library' || seg[1] === 'upload' || seg[1] === 'export.zip') return library(method, ['scripts', '', ...seg.slice(1)], body);
        return undefined;
      case 'trips': {
        const res = await routeV2(method, p, seg, body, query);
        if (seg[1] && method === 'GET' && res && !res.gps) {
          // A fixed demo loop so the route card has something honest to draw.
          const start = res.started || now() - 1800;
          res.gps = Array.from({ length: 120 }, (_, i) => {
            const a = (i / 119) * Math.PI * 1.6;
            return { lat: 50.804 + 0.012 * Math.sin(a) + 0.0015 * Math.sin(a * 5), lon: 4.948 + 0.02 * Math.cos(a) * (1 - 0.3 * Math.cos(a * 2)), t: start + i * 15 };
          });
        }
        return res;
      }
      default: return undefined;
    }
  };
}
