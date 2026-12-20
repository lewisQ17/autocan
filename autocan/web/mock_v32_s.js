// Demo backend for the script library, the one-tap packs, "Leer deze knop" and the .script download. Everything here is invented
// and labelled "Demo"; it models the shape of the real answers (autocan/script/routes.py) and nothing about a real car.
// Consulted first by the demo backend; it answers only its own paths (library, packs, check, upload, download, learned, decode/action).
export function install({ HttpErr }) {
  const DEMO = 'Demo: ';
  const slugOf = (name) => String(name || '').toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 48);
  const text = (name, extra = '') => `# beschrijving: ${DEMO}${name}\n# categorie: onderhoud\n# moeilijkheid: makkelijk\nscript "${name}"\n\nals snelheid > 130 gedurende 5s\n  melding "Demo: ${name}"\n${extra}`;
  const MIRROR = `# beschrijving: Kantelt de spiegel naar beneden als je in je achteruit zet.\n# categorie: comfort\n# moeilijkheid: gevorderd\n# vereist: actie:spiegels_omlaag, actie:spiegels_terug\nscript "Spiegels omlaag bij achteruit"\n\nals achteruit en snelheid < 15\n  doe spiegels_omlaag\n  melding "Spiegels omlaag"\nanders\n  doe spiegels_terug\n`;

  let learned = [];                                   // {id, name, slug, kind:'actie', tested, flags, created}
  let n = 0;
  const stateOf = (slug) => { const it = learned.find((x) => x.slug === slug); return !it ? 'ontbreekt' : it.tested ? 'klaar' : 'niet_getest'; };
  const STATE_NL = {
    klaar: 'Aangeleerd en getest: klaar voor gebruik.',
    niet_getest: 'Aangeleerd, maar nog niet getest. Test hem één keer met de auto stil (bij Ontdekken, Geleerde acties).',
    ontbreekt: 'Nog niet aangeleerd. Druk de knop in de auto in terwijl AutoCAN meekijkt, dan onthoudt AutoCAN hem.',
  };
  const learnOf = (slugs) => slugs.map((slug) => { const state = stateOf(slug); return { slug, label_nl: slug.replace(/_/g, ' '), state, state_nl: STATE_NL[state], ready: state === 'klaar', learn_url: `#discover?leer=${slug}` }; });
  const readyNl = (learn) => {
    if (!learn.length) return null;
    const todo = learn.filter((x) => !x.ready);
    return todo.length ? `Nog niet klaar: leer eerst ${todo.map((x) => x.label_nl).join(', ')}. Daarna werkt het script.` : 'Klaar: alle knoppen die dit script nodig heeft zijn aangeleerd en getest.';
  };

  const BASE = [
    { id: 'koude-motor', name: 'Waarschuw bij koude motor', description: `${DEMO}seintje als je hoog in de toeren gaat terwijl de motor nog koud is.`, category: 'motor_beschermen', difficulty: 'makkelijk', needs_signals: ['koelvloeistof', 'toerental'], compatible: 'ja', why: 'Past bij jouw auto.' },
    { id: 'ramen-dicht', name: 'Ramen dicht bij regen', description: `${DEMO}sluit de ramen als een regensensor iets meldt.`, category: 'comfort', difficulty: 'gevorderd', needs_signals: ['geleerd.regen'], compatible: 'nee', why: 'Demo: deze auto meldt geen regensensor.' },
    { id: 'motor-te-warm', name: 'Motor te warm', description: `${DEMO}waarschuwt als de motor te warm wordt.`, category: 'motor_beschermen', difficulty: 'makkelijk', needs_signals: ['koelvloeistof'], compatible: 'ja', why: 'Past bij jouw auto.' },
    { id: 'foutcode-nieuw-uitleg', name: 'Nieuwe foutcode melden', description: `${DEMO}meldt een nieuwe foutcode in gewone taal.`, category: 'onderhoud', difficulty: 'makkelijk', needs_signals: [], compatible: 'ja', why: 'Past bij jouw auto.' },
    { id: 'tank-bijna-leeg', name: 'Tank bijna leeg', description: `${DEMO}waarschuwt op tijd als de tank bijna leeg is.`, category: 'brandstof', difficulty: 'makkelijk', needs_signals: ['brandstofniveau'], compatible: 'ja', why: 'Past bij jouw auto.' },
    { id: 'accu-trend-daling', name: 'Accu zakt tijdens het rijden', description: `${DEMO}waarschuwt als de spanning in vijf minuten duidelijk zakt.`, category: 'accu', difficulty: 'gemiddeld', needs_signals: ['accu', 'toerental'], compatible: 'ja', why: 'Past bij jouw auto.' },
    { id: 'nul-naar-honderd', name: '0 naar 100 benaderen', description: `${DEMO}noteert hoe lang je over 0 naar 100 deed.`, category: 'track', difficulty: 'gemiddeld', needs_signals: ['snelheid'], compatible: 'ja', why: 'Past bij jouw auto.' },
    { id: 'opname-bij-foutcode', name: 'Opname bij nieuwe foutcode', description: `${DEMO}start een opname bij een nieuwe foutcode.`, category: 'opnames', difficulty: 'makkelijk', needs_signals: [], compatible: 'ja', why: 'Past bij jouw auto.' },
    { id: 'kosten-per-100-km', name: 'Brandstofkosten per 100 kilometer', description: `${DEMO}schrijft de kosten per 100 km in het logboek.`, category: 'brandstof', difficulty: 'makkelijk', needs_signals: ['verbruik'], compatible: 'deels', why: 'Nog niet gezien: verbruik. Wordt berekend uit wat de auto doorgeeft.' },
    { id: 'dpf-regeneratie-bezig', name: 'Roetfilter brandt schoon', description: `${DEMO}meldt dat het roetfilter schoonbrandt.`, category: 'diesel', difficulty: 'makkelijk', needs_signals: ['roetfilter_temperatuur'], compatible: 'nee', why: 'Dit script is voor een dieselmotor; jouw auto is een benzinemotor.' },
    { id: 'ev-batterij-laag', name: 'Rijaccu bijna leeg', description: `${DEMO}waarschuwt als de rijaccu leegraakt.`, category: 'elektrisch', difficulty: 'makkelijk', needs_signals: ['hybride_accu'], compatible: 'nee', why: 'Jouw auto geeft Resterende levensduur hybride accu niet door.' },
    { id: 'vw-banden-vergelijken', name: 'Banden vergelijken (Volkswagen)', description: `${DEMO}vergelijkt de wielsnelheden van een Volkswagen.`, category: 'merk', difficulty: 'gevorderd', needs_signals: ['dbc.ESP_19.ESP_VL_Radgeschw_02'], compatible: 'deels', why: 'Nog niet gezien: zet de CAN-monitor aan en laad de bijpassende database.' },
  ];
  const SPIEGEL = { id: 'spiegels-omlaag-bij-achteruit', name: 'Spiegels omlaag bij achteruit', description: `${DEMO}kantelt de spiegel omlaag in je achteruit.`, category: 'comfort', difficulty: 'gevorderd', needs_signals: ['achteruit', 'snelheid'], actions: ['spiegels_omlaag', 'spiegels_terug'], text: MIRROR };
  let installed = {};                                  // library id -> {script_id, enabled}

  const build = (it) => {
    const actions = it.actions || [];
    const learn = learnOf(actions);
    let compatible = it.compatible, why = it.why;
    if (actions.length) {
      const states = actions.map(stateOf);
      compatible = states.every((s) => s === 'klaar') ? 'ja' : states.every((s) => s === 'ontbreekt') ? 'nee' : 'deels';
      why = compatible === 'ja' ? 'Past bij jouw auto.'
        : `De knop "${actions.filter((a) => stateOf(a) !== 'klaar').map((a) => a.replace(/_/g, ' ')).join(', ')}" heb je nog niet aangeleerd: laat AutoCAN hem eerst zien (bij Ontdekken) en test hem één keer.`;
    }
    const inst = installed[it.id];
    return { ...it, needs_actions: actions, optional_signals: [], compatible, why, learn, ready_nl: readyNl(learn), notes: [], sources: [`${DEMO}geen echte bron`],
      text: it.text || text(it.name), installed: !!inst, installed_as: inst ? inst.script_id : null, enabled: !!(inst && inst.enabled) };
  };
  const all = () => [...BASE, SPIEGEL].map(build);

  const PACKS = [
    { id: 'dagelijks', name: 'Dagelijks gebruik', icon: 'car', what_nl: 'Een rustige basis voor elke auto: je hoort het als de motor te warm wordt, de tank leeg raakt of er een nieuwe foutcode is.', ids: ['motor-te-warm', 'foutcode-nieuw-uitleg', 'tank-bijna-leeg', 'kosten-per-100-km'], note_nl: `${DEMO}de grenzen zijn voorbeelden.` },
    { id: 'accu', name: 'Accu', category: 'accu', icon: 'battery', what_nl: 'Houdt de spanning van de accu en de dynamo in de gaten en schrijft een logboek.', ids: ['accu-trend-daling', 'motor-te-warm'], note_nl: '' },
    { id: 'circuit', name: 'Circuit en sprint', category: 'track', icon: 'flag', what_nl: 'Tijden voor 0 naar 100 en remmen, plus een bescherming voor olie en koelwater.', ids: ['nul-naar-honderd', 'motor-te-warm'], note_nl: 'Meten doe je alleen op een afgesloten terrein.' },
    { id: 'diesel', name: 'Diesel', category: 'diesel', icon: 'thermo', what_nl: 'Voor een dieselauto: het roetfilter in de gaten houden.', ids: ['dpf-regeneratie-bezig', 'motor-te-warm'], note_nl: '' },
    { id: 'elektrisch', name: 'Elektrisch en hybride', category: 'elektrisch', icon: 'power', what_nl: 'Voor elektrische en hybride auto\'s: de lading van de rijaccu.', ids: ['ev-batterij-laag', 'foutcode-nieuw-uitleg'], note_nl: '' },
    { id: 'opnames', name: 'Opnames', category: 'opnames', icon: 'record', what_nl: 'Neemt vanzelf op als er iets misgaat.', ids: ['opname-bij-foutcode'], note_nl: '' },
  ];
  const packJson = (p) => {
    const lib = all();
    const items = p.ids.map((id) => lib.find((x) => x.id === id)).filter(Boolean)
      .map((x) => ({ id: x.id, name: x.name, description: x.description, compatible: x.compatible, why: x.why, installed: x.installed, enabled: x.enabled, learn: x.learn }));
    const counts = { ja: 0, deels: 0, nee: 0 };
    items.forEach((x) => { counts[x.compatible] += 1; });
    const parts = [];
    if (counts.ja) parts.push(`${counts.ja} passen zeker`);
    if (counts.deels) parts.push(`${counts.deels} misschien (de auto moet het nog laten zien)`);
    if (counts.nee) parts.push(`${counts.nee} passen niet bij deze auto`);
    return { id: p.id, name: p.name, category: p.category || null, what_nl: p.what_nl, icon: p.icon, note_nl: p.note_nl, items, counts, installed: items.filter((x) => x.installed).length,
      to_install: items.filter((x) => !x.installed && x.compatible !== 'nee').length, summary_nl: `Van de ${items.length}: ${parts.join(', ')}.` };
  };
  const file = (body, type, name) => new Response(body, { headers: { 'Content-Type': `${type}; charset=utf-8`, 'Content-Disposition': `attachment; filename="${name}"` } });

  return async (method, p, seg, body) => {
    // ---- learned actions (shared with Ontdekken in the demo)
    if (seg[0] === 'learned' && !seg[1] && method === 'GET') return { items: learned };
    if (seg[0] === 'learned' && seg[1] && seg[2] === 'test' && method === 'POST') {
      const it = learned.find((x) => x.id === decodeURIComponent(seg[1]));
      if (!it) return undefined;
      it.tested = true;
      return { ok: true, tested: true };
    }
    if (seg[0] === 'decode' && seg[1] === 'action' && method === 'POST') {
      const name = String((body && body.name) || '').trim();
      const slug = slugOf(name);
      if (!slug) throw new HttpErr(400, 'bad_request', 'Geef de actie een naam.');
      if (!learned.find((x) => x.slug === slug)) learned = [...learned, { id: `a${++n}`, name, slug, kind: 'actie', tested: false, flags: [], created: Date.now() / 1000 }];
      return { ok: true, action: { id: `a${n}`, name, flags: [] }, note: 'Demo: test dit eerst zelf, met de auto stil.' };
    }
    if (seg[0] === 'sim' && seg[1] === 'press' && method === 'POST') return { ok: true, item: 'spiegel' };
    if (seg[0] !== 'scripts') return undefined;
    // ---- scripts
    if (seg[1] === 'check' && method === 'POST') {
      const t = String((body && body.text) || '');
      const actions = [...new Set([...t.matchAll(/^\s*doe\s+([A-Za-z0-9_]+)/gm)].map((m) => m[1]))];
      const learn = learnOf(actions);
      const states = actions.map(stateOf);
      const compatible = !actions.length ? 'ja' : states.every((s) => s === 'klaar') ? 'ja' : states.every((s) => s === 'ontbreekt') ? 'nee' : 'deels';
      return { valid: true, errors: [], compatible, why: compatible === 'ja' ? `${DEMO}alles wat dit script nodig heeft is aanwezig.` : `${DEMO}er ontbreekt een geleerde knop.`, signals: {}, optional_signals: {}, actions: Object.fromEntries(actions.map((a) => [a, stateOf(a)])), requirements: [], learn, ready_nl: readyNl(learn), needs_signals: [], needs_actions: actions, header: {} };
    }
    if (seg[1] === 'library' && !seg[2] && method === 'GET') {
      const items = all();
      const counts = { ja: 0, deels: 0, nee: 0 };
      items.forEach((x) => { counts[x.compatible] += 1; });
      return { items, counts, categories: [], car: { make: 'Demo', model: 'Demo-auto', year: null, engine: null }, evidence: { connected: true, note_nl: `${DEMO}geen echte auto.` } };
    }
    if (seg[1] === 'library' && seg[2] && seg[3] === 'install' && method === 'POST') {
      const id = decodeURIComponent(seg[2]);
      if (!all().find((x) => x.id === id)) throw new HttpErr(404, 'not_found', 'Dit script staat niet in de bibliotheek.');
      installed[id] = installed[id] || { script_id: `s-${id}`, enabled: false };
      return { ok: true, already: false, script_id: installed[id].script_id, enabled: false, message_nl: 'Toegevoegd aan je scripts en staat nog UIT.' };
    }
    if (seg[1] === 'library' && seg[2] && seg[3] === 'download' && method === 'GET') {
      const it = all().find((x) => x.id === decodeURIComponent(seg[2]));
      if (!it) throw new HttpErr(404, 'not_found', 'Dit script staat niet in de bibliotheek.');
      return file(it.text, 'text/plain', `${it.id}.script`);
    }
    if (seg[1] === 'packs' && !seg[2] && method === 'GET') return { items: PACKS.map(packJson), car: { make: 'Demo', model: 'Demo-auto', year: null, engine: null }, evidence: { connected: true, note_nl: `${DEMO}geen echte auto.` } };
    if (seg[1] === 'packs' && seg[2] && !seg[3] && method === 'GET') {
      const pk = PACKS.find((x) => x.id === decodeURIComponent(seg[2]));
      if (!pk) throw new HttpErr(404, 'not_found', 'Dit pakket bestaat niet.');
      return packJson(pk);
    }
    if (seg[1] === 'packs' && seg[2] && seg[3] === 'install' && method === 'POST') {
      const pk = PACKS.find((x) => x.id === decodeURIComponent(seg[2]));
      if (!pk) throw new HttpErr(404, 'not_found', 'Dit pakket bestaat niet.');
      const lib = all();
      const added = [], already = [], skipped = [];
      for (const id of pk.ids) {
        const it = lib.find((x) => x.id === id);
        if (!it) continue;
        if (installed[id]) { already.push(id); continue; }
        if (it.compatible === 'nee') { skipped.push({ id, name: it.name, why: it.why }); continue; }
        installed[id] = { script_id: `s-${id}`, enabled: false };
        added.push({ id, name: it.name, script_id: installed[id].script_id, compatible: it.compatible });
      }
      const parts = [`${added.length} ${added.length === 1 ? 'script' : 'scripts'} uit '${pk.name}' toegevoegd (ze staan nog uit)`];
      if (already.length) parts.push(`${already.length} stond al in je scripts`);
      if (skipped.length) parts.push(`${skipped.length} past niet bij deze auto en is overgeslagen`);
      return { ok: true, pack: pk.id, added, already, skipped, failed: [], summary_nl: `${parts.join(', ')}.` };
    }
    if (seg[1] === 'upload' && method === 'POST') {
      const f = body instanceof FormData ? body.get('file') : null;
      if (!f) throw new HttpErr(400, 'bad_request', 'Stuur een bestand mee in het veld \'file\'.');
      if (/fout/i.test(f.name)) throw new HttpErr(400, 'bad_script', 'Dit script klopt niet.', { errors: [{ line: 2, msg: 'Demo: onbekend woord "dan".' }] });
      return { ok: true, installed: 1, kind: 'script', results: [{ file: f.name, status: 'geinstalleerd', id: 's-upload', name: f.name.replace(/\.script$/, ''), enabled: false, compatible: 'deels', why: `${DEMO}geen echte auto.` }], summary_nl: '1 script toegevoegd (ze staan nog uit).' };
    }
    if (seg[1] === 'export.zip' && method === 'GET') return file('demo', 'application/zip', 'autocan-scripts-demo.zip');
    if (seg[1] && seg[2] === 'download' && method === 'GET' && seg[1] !== 'library') return file(text('Mijn script'), 'text/plain', `${decodeURIComponent(seg[1])}.script`);
    if (seg[1] && seg[2] === 'enable' && method === 'POST') {
      const id = decodeURIComponent(seg[1]);
      const lid = Object.keys(installed).find((k) => installed[k].script_id === id);
      if (lid) { installed[lid].enabled = true; return { ok: true, enabled: true }; }
    }
    return undefined;
  };
}
