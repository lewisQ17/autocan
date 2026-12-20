// Demo backend for the v3.1 role-B screens: Prestaties (dyno, laps), Meldingen, Keuringstests, Aankoopcontrole and Ritten vergelijken.
// Everything is invented and labelled demo; nothing here runs in the real app. Loaded by the demo backend (dynamic import).
// install(ctx) returns an async route function (method, p, seg, body, query) -> value | undefined.
export function install({ S, now, r1, car, emit, runJob, HttpErr, routeV2 }) {
  const uid = (p) => `${p}${Math.floor(now() * 1000).toString(36)}${Math.floor(Math.random() * 1e4).toString(36)}`;
  const connected = () => S.conn.state === 'connected';

  // ------------------------------------------------------------ dyno (a labelled estimate, like the real one)
  const demoCurve = (peakKw, peakRpm, wobble = 0) => {
    const rows = [];
    for (let rpm = 2000; rpm <= 6000; rpm += 250) {
      const f = Math.exp(-(((rpm - peakRpm) / 1700) ** 2));
      const kw = r1(peakKw * (0.35 + 0.65 * f) * (rpm / peakRpm) ** 0.35 * (1 + wobble * Math.sin(rpm / 380)), 1);
      rows.push({ rpm, kw_wheel: r1(kw * 0.85, 1), kw_engine: kw, nm: Math.round((kw * 1000) / ((2 * Math.PI * rpm) / 60)), n: 6 });
    }
    return rows;
  };
  const dynoResult = (kw, rpm, source, weight, t, quality = 'matig') => {
    const curve = demoCurve(kw, rpm, 0.01);
    const tq = curve.reduce((m, c) => (c.nm > m.nm ? c : m), curve[0]);
    return {
      id: uid('d'), t, car_id: null, peak: { kw: r1(kw, 1), pk: Math.round(kw / 0.73549875), rpm, kw_wheel: r1(kw * 0.85, 1), nm: tq.nm, nm_rpm: tq.rpm }, curve, quality,
      warnings_nl: ['Demo: voorbeeldgegevens, geen echte run.', 'Slechts 5,2 metingen per seconde: de uitkomst is grof. Zet andere live-waarden uit voor meer.'],
      samples: 41, duration_s: 7.8, hz: 5.2, speed_from_kmh: 52, speed_to_kmh: 141, source, params: { weight_kg: weight, extra_kg: 0, cda_m2: 0.65, crr: 0.012, drivetrain_loss: 0.15, rot: 0.04 }, assumed: ['cda_m2', 'crr', 'drivetrain_loss', 'rot'],
      label_nl: 'Schatting, geen meting',
      text_nl: `Geschat motorvermogen: ongeveer ${Math.round(kw)} kW (${Math.round(kw / 0.73549875)} pk) bij ${rpm} tpm; geschat koppel ongeveer ${tq.nm} Nm. Dit is een schatting die tientallen procenten kan afwijken; vergelijk alleen met je eigen runs.`,
      assumptions_nl: ['Luchtweerstand (CdA) 0,65 m², rolweerstand 0,012, aandrijfverlies 15 %, draaiende delen +4 % massa. Dit zijn gemiddelde aannames, niet van jouw auto.'],
    };
  };
  let DYNO = [dynoResult(158, 5200, 'live', 1480, now() - 86400 * 4, 'matig')];
  const dynoState = () => ({
    results: DYNO, car: null, running: false, phase: 'uit', needs_weight: true,
    explain_nl: 'Een virtuele dyno rekent uit hoe snel je optrekt hoeveel kracht daarvoor nodig was. Het is een schatting, geen rollenbankmeting. Gebruik het om je eigen runs met elkaar te vergelijken, op dezelfde weg en in dezelfde omstandigheden.',
    howto_nl: ['Kies een vlakke, rechte, rustige en veilige weg waar het mag. Respecteer altijd de verkeersregels: AutoCAN vraagt nooit om te hard te rijden.',
      'Rij in één versnelling (bv. 3e of 4e) vanaf laag toerental met het gaspedaal volledig in, zo lang het veilig en toegestaan is.',
      'Doe de run in beide richtingen: dat middelt wind en helling grotendeels uit.',
      'Geef je gewicht correct op (auto, bestuurder en brandstof): een fout van 100 kg geeft ongeveer evenveel procent fout in het vermogen.'],
    defaults: { cda_m2: 0.65, crr: 0.012, drivetrain_loss: 0.15, rot: 0.04 },
    polling_hint: { pids: [0x0d, 0x0c, 0x49], interval_ms: 50, uitleg_nl: 'Voor een bruikbare run moeten snelheid, toerental en gaspedaal zo vaak mogelijk binnenkomen: zet andere live-waarden even uit.' },
    weight_hint_nl: 'Gewicht van de auto met bestuurder en brandstof. Het leeggewicht staat in het kentekenbewijs of de handleiding; tel de bestuurder en een halve tank erbij.',
  });
  const dyno = async (method, seg, body) => {
    if (method === 'GET' && !seg[1]) return dynoState();
    if (method === 'POST' && seg[1] === 'run') {
      const w = Number(body.weight_kg);
      if (!(w >= 300 && w <= 6000)) throw new HttpErr(400, 'bad_request', 'Geef het gewicht van de auto op (in kg, inclusief bestuurder en brandstof). Zonder gewicht kan geen vermogen geschat worden.');
      if (body.source === 'trip') {
        const r = dynoResult(131 + Math.round(Math.random() * 6), 4800, `rit ${body.trip_id}`, w, now(), 'laag');
        r.warnings_nl.unshift('Ritten worden maar twee keer per seconde bewaard: voor een betere schatting is een live-run nauwkeuriger.');
        DYNO = [...DYNO, r];
        return r;
      }
      if (!connected()) throw new HttpErr(409, 'not_connected', 'Geen adapter verbonden.');
      return runJob('dyno', ['Wacht op een run met vol gas…', 'Meten… blijf doorrijden.', 'Uitrekenen'], () => { DYNO = [...DYNO, dynoResult(160 + Math.round(Math.random() * 8), 5100, 'live', w, now(), 'redelijk')]; });
    }
    if (method === 'DELETE' && seg[1]) { DYNO = DYNO.filter((x) => x.id !== decodeURIComponent(seg[1])); return { ok: true }; }
    return undefined;
  };

  // ------------------------------------------------------------ laps
  let LINE = null;
  let SESSION = null;
  let LAP_START = null;
  let SESSIONS = [{ id: 'ls1', started: now() - 86400 * 3, ended: now() - 86400 * 3 + 900, line: { name: 'Demo-circuit' }, note: null, lap_count: 4, laps: [
    { n: 1, time_s: 84.31, t: 0, delta_best_s: null, max_kmh: 142, uncertain: false, resolution_s: 1.0 }, { n: 2, time_s: 82.94, t: 0, delta_best_s: -1.37, max_kmh: 148, uncertain: false, resolution_s: 1.0 },
    { n: 3, time_s: 83.5, t: 0, delta_best_s: 0.56, max_kmh: 145, uncertain: false, resolution_s: 1.0 }, { n: 4, time_s: 82.41, t: 0, delta_best_s: -0.53, max_kmh: 149, uncertain: true, resolution_s: 3.1 }] }];
  const summary = (s) => { const ok = s.laps.filter((l) => !l.uncertain).map((l) => l.time_s); const best = ok.length ? Math.min(...ok) : null; return { laps: s.laps.length, best_s: best, average_s: ok.length ? r1(ok.reduce((a, b) => a + b, 0) / ok.length, 3) : null, best_lap: null, text_nl: best != null ? `${s.laps.length} ronde(s); beste ${String(best).replace('.', ',')} s.` : 'Nog geen volledige ronde.' }; };
  const lapsState = () => ({
    line: LINE, running: !!SESSION, session: SESSION, current_lap_s: SESSION && LAP_START ? r1(now() - LAP_START, 1) : null,
    sessions: SESSIONS.map(({ laps, ...x }) => ({ ...x, lap_count: laps.length })), best_ever_s: Math.min(...SESSIONS.flatMap((s) => s.laps.filter((l) => !l.uncertain).map((l) => l.time_s)), SESSION ? Infinity : Infinity), limit_nl: 'Een telefoon geeft meestal ongeveer één positie per seconde.', min_lap_s: 15,
    help_nl: 'Zet de start/finish-lijn waar je nu staat, in de rijrichting. Start de sessie en rij: de eerste keer over de lijn start de klok, elke volgende keer geeft een ronde.',
  });
  setInterval(() => {   // demo: a lap comes in every 25 s while a session runs
    if (!SESSION || !LAP_START || now() - LAP_START < 25) return;
    const t = r1(25 + Math.random() * 3, 2);
    const best = Math.min(...SESSION.laps.map((l) => l.time_s), Infinity);
    const lap = { n: SESSION.laps.length + 1, time_s: t, t: now(), delta_best_s: Number.isFinite(best) ? r1(t - best, 3) : null, max_kmh: 96, uncertain: false, resolution_s: 1.0 };
    SESSION.laps.push(lap);
    LAP_START = now();
    emit('lap', { ...lap, text_nl: `Ronde ${lap.n}: ${String(t).replace('.', ',')} s` });
  }, 1000);
  const laps = async (method, seg, body) => {
    if (method === 'GET' && !seg[1]) return lapsState();
    if (method === 'GET' && seg[1]) { const s = SESSIONS.find((x) => x.id === decodeURIComponent(seg[1])); if (!s) throw new HttpErr(404, 'bad_request', 'Deze sessie bestaat niet (meer).'); return { ...s, summary: summary(s) }; }
    if (method === 'POST') {
      switch (body.action) {
        case 'set_line': LINE = { a: { lat: 50.8, lon: 4.9 }, b: { lat: 50.8002, lon: 4.9 }, heading: 90, width_m: 30, name: body.name || null }; return lapsState();
        case 'clear_line': if (SESSION) throw new HttpErr(400, 'bad_request', 'Stop eerst de sessie.'); LINE = null; return lapsState();
        case 'start': if (!LINE) throw new HttpErr(400, 'bad_request', 'Zet eerst een start/finish-lijn.'); SESSION = { id: uid('ls'), started: now(), ended: null, line: LINE, laps: [], note: null }; LAP_START = now(); return lapsState();
        case 'stop': {
          const s = SESSION; SESSION = null; LAP_START = null;
          if (s) { s.ended = now(); if (s.laps.length) SESSIONS = [...SESSIONS, s]; }
          return { ...lapsState(), finished: s ? { id: s.id, lap_count: s.laps.length } : undefined, summary: s ? summary(s) : undefined };
        }
        case 'delete_session': SESSIONS = SESSIONS.filter((x) => x.id !== body.id); return lapsState();
        default: throw new HttpErr(400, 'bad_request', 'Kies een actie: set_line, clear_line, start, stop of delete_session.');
      }
    }
    return undefined;
  };

  // ------------------------------------------------------------ alerts
  const PRESETS = [
    { name: 'Koelvloeistof warm', signal: 'coolant_temp', op: '>', threshold: 108, sustain_s: 5, severity: 'let op', note_nl: 'Voorbeeld (richtwaarde). Pas aan aan je eigen motor.' },
    { name: 'Laadspanning laag', signal: 'ecu_voltage', op: '<', threshold: 12.6, sustain_s: 30, severity: 'let op', only_if: { signal: 'rpm', op: '>', threshold: 600 }, note_nl: 'Voorbeeld (richtwaarde, alleen terwijl de motor draait).' },
    { name: 'Toerental hoog', signal: 'rpm', op: '>', threshold: 6000, sustain_s: 0.3, severity: 'let op', note_nl: 'Voorbeeld: kijk in het instructieboekje naar het maximum van jouw motor.' },
    { name: 'Olie heet', signal: 'oil_temp', op: '>', threshold: 145, sustain_s: 10, severity: 'let op', note_nl: 'Voorbeeld (richtwaarde).' },
    { name: 'Brandstofpeil laag', signal: 'fuel_level', op: '<', threshold: 15, sustain_s: 10, severity: 'info', note_nl: 'Voorbeeld: handig als de meter in je auto onduidelijk is.' },
  ];
  const SIGNALS = [['coolant_temp', 'Koelvloeistoftemperatuur', '°C', (c) => c.coolant], ['ecu_voltage', 'Accu', 'V', (c) => c.volt], ['rpm', 'Toerental', 'tpm', (c) => c.rpm],
    ['oil_temp', 'Olietemperatuur', '°C', (c) => c.oil], ['speed', 'Snelheid', 'km/u', (c) => c.speed], ['fuel_level', 'Brandstofpeil', '%', (c) => c.fuel], ['engine_load', 'Motorbelasting', '%', (c) => c.load]];
  const val = (key) => { const s = SIGNALS.find((x) => x[0] === key); return s && connected() ? s[3](car(now())) : null; };
  let AL = { enabled: true, sound: true, rules: [{ id: 'demo1', signal: 'coolant_temp', op: '>', threshold: 80, sustain_s: 3, cooldown_s: 60, severity: 'let op', sound: true, enabled: true, only_if: null, name: 'Koelvloeistof warm (demo)', message: 'Demo: de motor is warm. Rustig aan.' }] };
  const OPS = { '>': (a, b) => a > b, '<': (a, b) => a < b, '>=': (a, b) => a >= b, '<=': (a, b) => a <= b };
  const OPT = { '>': 'boven', '>=': 'op of boven', '<': 'onder', '<=': 'op of onder' };
  const label = (k) => (SIGNALS.find((x) => x[0] === k) || [])[1] || k;
  const unit = (k) => (SIGNALS.find((x) => x[0] === k) || [])[2] || '';
  const title = (r) => `${r.name || label(r.signal)} ${OPT[r.op]} ${String(r.threshold).replace('.', ',')} ${unit(r.signal)}`.trim();
  const active = new Map();
  const since = new Map();
  setInterval(() => {
    if (!AL.enabled) return;
    for (const r of AL.rules) {
      if (r.enabled === false) { since.delete(r.id); continue; }
      const v = val(r.signal);
      const ok = v != null && OPS[r.op](v, r.threshold) && (!r.only_if || (val(r.only_if.signal) != null && OPS[r.only_if.op](val(r.only_if.signal), r.only_if.threshold)));
      if (ok) {
        const t0 = since.get(r.id) ?? now(); since.set(r.id, t0);
        if (now() - t0 >= (r.sustain_s || 0) && !active.has(r.id)) {
          const ev = { state: 'actief', t: now(), kind: `gebruiker.${r.id}`, source: 'gebruiker', severity: r.severity, title_nl: title(r), advice_nl: r.message || 'Dit is een alarm dat je zelf hebt ingesteld.', values: { [r.signal]: v }, sound: !!(r.sound && AL.sound) };
          active.set(r.id, ev); emit('alert', ev);
        }
      } else { since.delete(r.id); if (active.has(r.id) && v != null) { emit('alert', { ...active.get(r.id), state: 'voorbij', t: now(), sound: false }); active.delete(r.id); } }
    }
  }, 1000);
  const alertsGet = () => ({
    enabled: AL.enabled, sound: AL.sound, presets: PRESETS, ops: Object.keys(OPS), max_rules: 30, active: [...active.values()],
    signals: connected() ? SIGNALS.map(([key, lab, u, f]) => ({ key, label: lab, unit: u, value: r1(f(car(now())), 1) })) : [],
    rules: AL.rules.map((r) => { const v = val(r.signal); return { ...r, current: v == null ? null : r1(v, 1), state: active.has(r.id) ? 'actief' : v == null ? 'geen waarde' : 'rustig', text_nl: title(r) }; }),
    help_nl: 'Kies een waarde, een grens en hoe lang die overschreden moet zijn. Als de waarde niet bekend is (bijvoorbeeld omdat ze niet wordt uitgelezen) gaat het alarm niet af. Dit zijn jouw eigen alarmen, naast de vaste waarschuwingen van AutoCAN.',
  });
  const alerts = async (method, body) => {
    if (method === 'GET') return alertsGet();
    if (method === 'PUT') {
      if (typeof body.enabled === 'boolean') AL.enabled = body.enabled;
      if (typeof body.sound === 'boolean') AL.sound = body.sound;
      if (Array.isArray(body.rules)) {
        AL.rules = body.rules.map((r) => {
          if (!r.signal || !OPS[r.op] || !Number.isFinite(r.threshold)) throw new HttpErr(400, 'bad_request', 'De regel is niet volledig: kies een waarde, een vergelijking en een grens.');
          return { id: r.id || uid('r'), cooldown_s: 60, sustain_s: 0, severity: 'let op', sound: true, enabled: true, only_if: null, ...r };
        });
        for (const id of [...active.keys()]) if (!AL.rules.some((r) => r.id === id)) active.delete(id);
      }
      return alertsGet();
    }
    return undefined;
  };

  // ------------------------------------------------------------ mode 06
  let M6 = null;
  const test = (tid, label_nl, value, min, max) => {
    const near = Math.min(value - min, max - value) / Math.max(1, Math.abs(max)) * 100;
    const st = value < min || value > max ? 'faalt' : near < 10 ? 'dicht_bij_grens' : 'slaagt';
    const side = value < min ? 'onder het minimum' : 'boven het maximum';
    return { tid, label_nl, uasid: 0x10, value, min, max, unit: null, status: st, margin_pct: st === 'faalt' ? null : r1(near, 1),
      text_nl: st === 'faalt' ? `Faalt: de waarde ligt ${side} (${value} tegenover ${min} tot ${max}).` : st === 'dicht_bij_grens' ? `Slaagt, maar dicht bij de grens: nog ongeveer ${Math.round(near)} % marge (onze eigen vuistregel: minder dan 10 % is 'dichtbij').` : `Slaagt met ongeveer ${Math.round(near)} % marge.` };
  };
  const m6 = () => {
    if (!connected()) return { available: false, reason_nl: 'Geen adapter verbonden. Verbind met de auto om de zelftests motor te lezen.', read_at: now(), ecus: [], counts: null, verdict_nl: 'Geen adapter verbonden. Verbind met de auto om de zelftests motor te lezen.' };
    const mon = (mid, name_nl, group_nl, explain_nl, tests) => ({ mid, name_nl, group_nl, explain_nl, tests, status: ['faalt', 'dicht_bij_grens', 'onbekend', 'slaagt'].find((s) => tests.some((t) => t.status === s)) });
    const monitors = [
      mon(0x21, 'Katalysator bank 1 (demo)', 'Katalysator', 'De katalysator reinigt de uitlaatgassen. De test meet hoe goed hij werkt; een waarde dicht bij de grens betekent dat hij slijt.', [test(0x80, 'Opslagcapaciteit', 2310, 2000, 9000), test(0x81, 'Rendement', 1190, 1000, 9000)]),
      mon(0x01, 'Zuurstofsensor voor de katalysator (demo)', 'Zuurstofsensoren', 'De sensoren in de uitlaat die meten of het mengsel te arm of te rijk is.', [test(0x07, 'Reactietijd arm naar rijk', 5200, 0, 12000), test(0x08, 'Reactietijd rijk naar arm', 6100, 0, 12000)]),
      mon(0x39, 'Dampsysteem lektest (demo)', 'Brandstofdampsysteem (EVAP)', 'Het systeem dat benzinedamp opvangt. De lektest kijkt of de tank en de leidingen dicht zijn (denk aan een losse tankdop).', [test(0x80, 'Lekgrootte', 140, 0, 125)]),
      mon(0xa1, 'Misfire cilinder 1 (demo)', 'Misfire (verbrandingsmissers)', 'De motorcomputer telt hoe vaak een cilinder niet goed verbrandt.', [test(0x0b, 'Verbrandingsmissers (laatste 10 000 omwentelingen)', 2, 0, 20)]),
    ];
    const counts = { faalt: 0, dicht_bij_grens: 0, slaagt: 0, onbekend: 0 };
    monitors.forEach((m) => m.tests.forEach((t) => { counts[t.status] += 1; }));
    return { available: true, reason_nl: null, read_at: now(), ecus: [{ rx_id: 0x7e8, name_nl: 'Motor (demo)', monitors }], counts, total: 6,
      verdict_nl: `${counts.faalt} test(s) falen. Dat hoeft nog geen foutcode te geven, maar het kan verklaren waarom een monitor niet klaar is of een code verschijnt. Laat het nakijken als het motorlampje brandt of de auto anders loopt. (Demo-gegevens.)`,
      what_nl: 'Zelftests motor (mode 06) zijn de tests die de motorcomputer zelf draait. Elke test heeft een waarde en een toegestaan bereik. Een test die slaagt maar dicht bij de grens zit, kan een eerste teken zijn van slijtage voordat er een foutcode verschijnt. Een falende test hoeft nog geen foutcode of motorlampje te geven.',
      unit_note_nl: 'De eenheid en schaal van deze getallen staan in de norm (SAE J1979) en zijn voor ons niet beschikbaar. We tonen daarom de ruwe getallen en rekenen niet om: vergelijk een waarde met de grenzen ernaast, niet met getallen van internet.',
      names_note_nl: 'De namen van de tests volgen de gebruikelijke indeling; niet elke fabrikant gebruikt ze op dezelfde manier.' };
  };

  // ------------------------------------------------------------ aankoopcontrole (a fixed demo scenario: freshly cleared codes)
  const purchase = (claimedRaw) => {
    const claimed = claimedRaw == null || claimedRaw === '' ? null : Number(String(claimedRaw).replace(',', '.'));
    if (claimed != null && (!Number.isFinite(claimed) || claimed < 0)) throw new HttpErr(400, 'bad_request', 'De kilometerstand van de verkoper moet een getal zijn.');
    if (!S.vehicle) {
      return { available: false, verdict: 'onvoldoende', level: 'off', generated_at: now(), headline_nl: 'Nog niet te beoordelen: er is nog geen scan van de auto.', summary_nl: ['Verbind met de auto die je wil kopen en doe een diepe scan. Daarna zie je hier wat de auto verklapt.'],
        findings: [], cannot_see_nl: CANNOT, ask_seller_nl: [], disclaimer_nl: DISCLAIMER, scan: null, odometer: { sources: [], agree: null, claimed_km: claimed } };
    }
    const odo = 61240;
    const srcs = [{ id: 'obd', label_nl: 'Kilometerteller via de OBD-poort (standaardwaarde A6)', km: odo }];
    if (claimed != null) srcs.push({ id: 'claimed', label_nl: 'Kilometerstand volgens de verkoper', km: claimed });
    const differ = claimed != null && Math.abs(claimed - odo) > Math.max(100, 0.01 * Math.max(claimed, odo));
    const nf = (n) => n.toLocaleString('nl-BE');
    const F = (id, title_nl, state, detail_nl, ask_nl = null, facts = {}) => ({ id, title_nl, state, level: { goed: 'ok', let_op: 'warn', slecht: 'crit', onbekend: 'off' }[state], detail_nl, ask_nl, facts });
    const findings = [
      F('mil', 'Motorlampje', 'goed', 'Het motorlampje brandt niet. Dat zegt alleen dat er nu geen probleem gemeld wordt, niet dat er nooit een probleem was (zie ook \'Foutcodes gewist?\').', null, { mil: false }),
      F('codes', 'Foutcodes', 'goed', 'Geen foutcodes gevonden in het motormanagement. Dat betekent niet dat er nooit een code was: ze kunnen gewist zijn.', null, { stored: [], pending: [], permanent: [] }),
      F('readiness', 'Keuringstests', 'slecht', '3 van 6 keuringstests klaar; nog niet klaar: Katalysator, Brandstofdampsysteem (EVAP), Zuurstofsensor. De motorcomputer test zichzelf tijdens het rijden. Na het wissen van foutcodes of het loskoppelen van de accu beginnen die tests opnieuw en zijn ze pas klaar na enkele dagen normaal rijden. Samen met de lege lijst foutcodes is dit het typische beeld van een auto waarvan de foutcodes kort voor de verkoop gewist zijn. Dat is een aanwijzing, geen bewijs.',
        'Vraag of de accu losgekoppeld is of de foutcodes gewist zijn, en wanneer.', { available: 6, complete: 3, incomplete: ['Katalysator', 'Brandstofdampsysteem (EVAP)', 'Zuurstofsensor'] }),
      F('cleared', 'Foutcodes gewist of accu losgekoppeld?', 'slecht', 'Sinds de laatste keer wissen is er 38 km gereden en de motor is 3 keer volledig warm geworden (motor aan: 52 min). Dat is nog maar kort. De foutcodes zijn dus pas geleden gewist, of de accu is losgekoppeld, of de motorcomputer kreeg nieuwe software. Dat kan een gewone herstelling zijn. Omdat er nu geen foutcodes staan en keuringstests nog niet klaar zijn, past dit bij een auto waarvan de codes net gewist zijn.',
        'Vraag wat er onlangs aan de auto gedaan is en vraag de factuur.', { dist_since_clear_km: 38, warmups: 3, time_since_clear_min: 52 }),
      differ ? F('odometer', 'Kilometerstand', 'slecht', `De kilometerstanden komen niet overeen: ${srcs[0].label_nl} (${nf(odo)} km) en ${srcs[1].label_nl} (${nf(claimed)} km) verschillen ${nf(Math.abs(claimed - odo))} km. Dat kan een vergissing of een vervangen dashboard zijn, maar ook een aangepaste teller.`, 'Vraag het Car-Pass-document en de onderhoudsfacturen om de stand te controleren.', { sources: srcs })
        : claimed != null ? F('odometer', 'Kilometerstand', 'goed', `${srcs.length} bronnen komen overeen (rond ${nf(odo)} km). Dat is geruststellend, maar het sluit niet uit dat ze allemaal dezelfde (aangepaste) waarde overnemen.`, null, { sources: srcs })
          : F('odometer', 'Kilometerstand', 'let_op', `Er is één bron: de kilometerteller via de OBD-poort (standaardwaarde A6) (${nf(odo)} km). Eén bron kan niet vergeleken worden: als de teller aangepast is, kan dat hier niet opvallen.`, 'Vul de kilometerstand van de verkoper in om te vergelijken, en vraag het Car-Pass-document.', { sources: srcs }),
      F('modules', 'Andere modules (ABS, airbag, ...)', 'goed', 'In de andere modules die AutoCAN kon lezen, staan geen foutcodes. Modules die niet antwoordden, zijn niet bekeken.', null, { deep: true }),
      F('vin', 'Chassisnummer', 'goed', 'Chassisnummer ZARFAEBN6K7612345. Vergelijk het met de inschrijvingspapieren en het plaatje op de auto.', null, {}),
    ];
    return { available: true, verdict: 'waarschuwing', level: 'crit', headline_nl: 'Duidelijke aanwijzingen dat er iets niet in orde is. Vraag uitleg voor je beslist.',
      summary_nl: [`Dit valt op: keuringstests; foutcodes gewist of accu losgekoppeld?${differ ? '; kilometerstand' : ''}.`, 'Demo: dit is een voorbeeldscenario van een auto waarvan de foutcodes net gewist zijn, geen echte auto.'],
      findings, codes: { stored: [], pending: [], permanent: [], other_modules: [] }, readiness: { available: 6, complete: 3, incomplete: ['Katalysator', 'Brandstofdampsysteem (EVAP)', 'Zuurstofsensor'], incomplete_continuous: [] },
      cleared: { dist_since_clear_km: 38, warmups: 3, time_since_clear_min: 52, dist_mil_km: 0 }, odometer: { sources: srcs, agree: claimed == null ? null : !differ, claimed_km: claimed, earlier_km: null, differences: [] },
      ask_seller_nl: findings.filter((f) => f.ask_nl && f.state !== 'goed').map((f) => f.ask_nl).filter((a, i, l) => l.indexOf(a) === i), cannot_see_nl: CANNOT, disclaimer_nl: DISCLAIMER, generated_at: now(),
      scan: { at: S.vehicle.scanned_at || now() - 60, deep: true, vin: 'ZARFAEBN6K7612345', make: 'Alfa Romeo', year: 2019, protocol: 'CAN' } };
  };
  const CANNOT = [
    'Hoe de auto er van buiten en onderaan uitziet: ongevalschade, roest, opnieuw gespoten delen, uitlekkende olie, banden en remmen. Daar meet de OBD-poort niets van.',
    'Problemen die de motorcomputer nog niet heeft opgemerkt. Een fout die nog geen foutcode gaf, zie je hier niet.',
    'Of de kilometerteller in het dashboard is aangepast. Veel auto\'s geven hun kilometerstand niet door aan de OBD-poort, en dan is er niets om mee te vergelijken. In België helpt het Car-Pass-document: dat is verplicht bij de verkoop van een tweedehandsauto.',
    'De geschiedenis van de auto: onderhoud, herstellingen, vorige eigenaars. Vraag het onderhoudsboekje en de facturen.',
    'Of een foutcode vroeger is opgelost of alleen is gewist. We zien alleen wat de auto nu meldt en wat AutoCAN eerder van deze auto zag.',
  ];
  const DISCLAIMER = 'Dit is een hulpmiddel en geen keuring en geen garantie. AutoCAN leest alleen wat de auto via de OBD-poort meldt. De uitkomst kan fout of onvolledig zijn. Laat een auto die je wil kopen altijd ook door een garage nakijken.';
  const reportHtml = (res) => `<!doctype html><meta charset="utf-8"><title>Aankoopcontrole (demo)</title><body style="font:14px system-ui;max-width:760px;margin:24px auto;padding:0 16px"><h1>Aankoopcontrole (demo)</h1><p><b>${res.headline_nl}</b></p>${(res.findings || []).map((f) => `<h3>${f.title_nl}</h3><p>${f.detail_nl}</p>`).join('')}<h2>Wat dit niet kan zien</h2><ul>${CANNOT.map((c) => `<li>${c}</li>`).join('')}</ul><p><small>${DISCLAIMER}</small></p>`;

  // ------------------------------------------------------------ trips compare (same maths as extras/compare.py, simplified)
  const tf = (t) => { const s = t.summary || {}; const sc = s.score || {}; const p = (k) => (sc.onderdelen && sc.onderdelen[k] ? sc.onderdelen[k].score : null);
    return { distance_km: s.distance_km ?? null, duration_s: s.duration_s ?? null, avg_kmh: s.avg_speed_kmh ?? null, max_kmh: s.max_speed_kmh ?? null, l100: s.fuel ? s.fuel.l100 ?? null : null,
      score: typeof sc.totaal === 'number' ? sc.totaal : null, rustig: p('rustig'), motor_zorg: p('motor_zorg'), zuinig: p('zuinig'), events: (t.events || []).length }; };
  const ROWS = [['distance_km', 'Afstand', 'km', 1, null], ['duration_s', 'Duur', 'min', 0, null], ['avg_kmh', 'Gemiddelde snelheid', 'km/u', 0, null], ['max_kmh', 'Hoogste snelheid', 'km/u', 0, null], ['l100', 'Verbruik (schatting)', 'L/100 km', 1, 'laag'],
    ['score', 'Score', '', 0, 'hoog'], ['rustig', 'Rustig rijden', '', 0, 'hoog'], ['motor_zorg', 'Zorg voor de motor', '', 0, 'hoog'], ['zuinig', 'Zuinig rijden', '', 0, 'hoog'], ['events', 'Gebeurtenissen', '', 0, 'laag']];
  const loop = (lat, lon, k) => Array.from({ length: 80 }, (_, i) => { const a = (i / 79) * Math.PI * 1.6; return { lat: lat + 0.012 * Math.sin(a) + 0.0015 * Math.sin(a * 5) + k, lon: lon + 0.02 * Math.cos(a) * (1 - 0.3 * Math.cos(a * 2)) + k, t: i * 15 }; });
  const OV = [['v', 'Snelheid', 'km/u'], ['n', 'Toerental', 'tpm']];
  const compare = async (query) => {
    const a = query.get('a'), b = query.get('b');
    if (!a || !b) throw new HttpErr(400, 'bad_request', 'Kies twee ritten om te vergelijken (a en b).');
    if (a === b) throw new HttpErr(400, 'bad_request', 'Kies twee verschillende ritten.');
    const ta = await routeV2('GET', `/trips/${a}`, ['trips', a], undefined, new URLSearchParams());
    const tb = await routeV2('GET', `/trips/${b}`, ['trips', b], undefined, new URLSearchParams());
    const fa = tf(ta), fb = tf(tb);
    const rows = ROWS.map(([id, label_nl, unit, dec, better]) => {
      let va = fa[id], vb = fb[id];
      if (id === 'duration_s') { va = va == null ? null : va / 60; vb = vb == null ? null : vb / 60; }
      const row = { id, label_nl, unit, a: va, b: vb, diff: null, diff_nl: 'Onbekend bij een van de twee ritten.', better: null };
      if (va == null || vb == null) return row;
      const d = vb - va;
      row.diff = r1(d, 3);
      row.diff_nl = d ? `${d > 0 ? '+' : '−'}${Math.abs(d).toLocaleString('nl-BE', { maximumFractionDigits: dec })}${unit ? ` ${unit}` : ''}` : 'Gelijk';
      if (better) row.better = d === 0 ? 'gelijk' : (better === 'laag' ? (va < vb ? 'a' : 'b') : (va > vb ? 'a' : 'b'));
      return row;
    });
    const sc = rows.find((r) => r.id === 'score');
    const lines = [];
    if (sc.better === 'a' || sc.better === 'b') lines.push(`De score van rit ${sc.better.toUpperCase()} is hoger (${Math.round(Math.max(sc.a, sc.b))} tegen ${Math.round(Math.min(sc.a, sc.b))}): die rit was rustiger en zorgzamer voor de motor.`);
    const l = rows.find((r) => r.id === 'l100');
    if (l.better === 'a' || l.better === 'b') { const hi = Math.max(l.a, l.b), lo = Math.min(l.a, l.b); lines.push(`Rit ${l.better.toUpperCase()} verbruikte ongeveer ${Math.round(((hi - lo) / hi) * 100)} % minder (${lo.toLocaleString('nl-BE')} tegen ${hi.toLocaleString('nl-BE')} L/100 km, een schatting van AutoCAN, geen meting aan de tank).`); }
    lines.push('Demo: voorbeeldritten, geen echte auto.');
    const kinds = (t) => (t.events || []).reduce((m, e) => { const k = e.title_nl || e.kind; m[k] = (m[k] || 0) + 1; return m; }, {});
    const ka = kinds(ta), kb = kinds(tb);
    const ov = OV.map(([key, label_nl, unit]) => ({ key, label_nl, unit, a: (ta.samples || []).filter((s) => s[key] != null).map((s) => [s.t, s[key]]), b: (tb.samples || []).filter((s) => s[key] != null).map((s) => [s.t, s[key]]) })).filter((o) => o.a.length > 1 || o.b.length > 1);
    return { a: { id: ta.id, name: ta.name, started: ta.started, distance_km: fa.distance_km, duration_s: fa.duration_s }, b: { id: tb.id, name: tb.name, started: tb.started, distance_km: fb.distance_km, duration_s: fb.duration_s },
      rows, event_rows: [...new Set([...Object.keys(ka), ...Object.keys(kb)])].sort().map((k) => ({ title_nl: k, a: ka[k] || 0, b: kb[k] || 0 })), overlay: ov, has_overlay: ov.length > 0,
      route: { a: loop(50.804, 4.948, 0), b: loop(50.804, 4.948, 0.0004), same_route: true, note_nl: 'Volgens de plaatsgegevens reden jullie ongeveer dezelfde weg. (Demo: vaste voorbeeldroute.)' },
      verdict_nl: lines, caveats_nl: ['Verbruik is een schatting uit wat de auto meldt; een koude motor, wind, verkeer en de weg tellen mee.', 'Vergelijk liefst ritten op dezelfde weg, met dezelfde auto en vergelijkbaar weer.'] };
  };

  return async function routeB(method, p, seg, body, query) {
    switch (seg[0]) {
      case 'dyno': return dyno(method, seg, body || {});
      case 'laps': return laps(method, seg, body || {});
      case 'gps': return method === 'GET' ? { has_fix: true, age_s: 1.2, fresh: true, accuracy_m: 6, rejected: 0, privacy_nl: 'De positie wordt alleen bewaard terwijl een rit wordt opgenomen, op deze computer.', limit_nl: 'Een telefoon geeft meestal ongeveer één positie per seconde (hangt van het toestel af).' } : undefined;
      case 'alerts': return alerts(method, body || {});
      case 'mode06': return method === 'GET' ? m6() : undefined;
      case 'purchase-check':
        if (seg[1] === 'report' && method === 'GET') return new Response(reportHtml(purchase(query.get('claimed_km'))), { headers: { 'Content-Type': 'text/html' } });
        if (method === 'GET') return purchase(query.get('claimed_km'));
        if (method === 'POST') return purchase((body || {}).claimed_km);
        return undefined;
      case 'trip-compare': return method === 'GET' ? compare(query) : undefined;
      default: return undefined;
    }
  };
}
