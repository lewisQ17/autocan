// Demo backend of the v7 screens (docs/V7.md): kilometerstand-check, bandenspanning, recepten delen, eigen methode/sleutel,
// rijkritisch coderen, checksum zoeken, PDF-rapport. Everything is SIMULATED in memory; nothing talks to a car and nothing is
// computed over a real image. install(ctx) returns async route(method, p, seg, body, query) => response | undefined.
export function install(ctx) {
  const { HttpErr, now } = ctx;
  const bad = (m) => { throw new HttpErr(400, 'bad_request', m); };
  const iso = () => new Date(now() * 1000).toISOString().slice(0, 19);
  const rid = () => Math.random().toString(16).slice(2, 14).padEnd(12, '0');
  const DISC = 'Niets hiervan is op een echte auto getest. Waar het nummer niet publiek bekend is, staat er \'leren nodig\' en geen gok.';
  // ---- odometer
  let odoLast = null;
  const rd = (id, kind, label, role, km, status, extra = {}) => ({ id, kind, label_nl: label, role, module_key: null, km, status, status_nl: status === 'gelezen' ? 'Gelezen.' : 'Leren nodig.', source_nl: 'Demo', read_at: km == null ? null : iso(), how_to_learn_nl: status === 'leren_nodig' ? 'Neem de kilometerstand op met Meekijken en leren terwijl een ander programma hem leest.' : null, ...extra });
  const odoRun = () => {
    const readings = [
      rd('obd_a6', 'kilometerstand', 'Motorcomputer (standaard OBD, PID A6)', 'ecm', 48210, 'gelezen'),
      rd('obd_31', 'afstand_na_wissen', 'Afstand sinds foutcodes gewist (PID 31)', 'ecm', 312, 'gelezen'),
      rd('ipc', 'kilometerstand', 'Instrumentenpaneel', 'ipc', 48214, 'gelezen'),
      rd('bcm', 'kilometerstand', 'Carrosseriemodule', 'bcm', null, 'leren_nodig'),
      rd('abs', 'kilometerstand', 'Remmen (ABS)', 'abs', null, 'leren_nodig'),
    ];
    return odoLast = { ok: true, at: iso(), simulation: true, read_only: true, readings, cannot_see_nl: [
      'Of de teller op alle modules tegelijk is aangepast. Dan staat overal hetzelfde getal.',
      'Modules waarvan het nummer voor de kilometerstand niet publiek is. Die staan op \'leren nodig\' tot jij ze zelf hebt geleerd.',
      'In België helpt het Car-Pass-document: dat is verplicht bij de verkoop van een tweedehandsauto.'],
      verdict: { state: 'klopt', label_nl: 'Klopt', text_nl: '2 bronnen geven dezelfde kilometerstand (binnen 482 km). Dat is geen bewijs dat er niets is aangepast.', compared: 2, spread_km: 4, tolerance_km: 482,
        tolerance_nl: 'Marge: 100 km of 1 % van de stand, welke groter is. Modules ronden en lezen niet op hetzelfde moment af.', problems_nl: [], notes_nl: ['Demo: verzonnen waarden.'] }, disclaimer_nl: DISC };
  };
  const odoSources = { items: [
    { id: 'obd_a6', kind: 'kilometerstand', role: 'ecm', label_nl: 'Motorcomputer (PID A6)', source_nl: 'SAE J1979-2', status: 'publiek' },
    { id: 'ipc', kind: 'kilometerstand', role: 'ipc', label_nl: 'Instrumentenpaneel', status: 'simulatie' },
    { id: 'bcm', kind: 'kilometerstand', role: 'bcm', label_nl: 'Carrosseriemodule', status: 'leren_nodig' }], simulation: true, read_only: true, disclaimer_nl: DISC };
  // ---- tpms
  let tpmsLast = null;
  const wheels = [['vl', 'Linksvoor'], ['vr', 'Rechtsvoor'], ['al', 'Linksachter'], ['ar', 'Rechtsachter']];
  const tpmsRead = () => (tpmsLast = { ok: true, at: iso(), simulation: true, read_only: true, disclaimer_nl: DISC,
    sensors: wheels.map(([w, l], i) => ({ wheel: w, label_nl: l, status: 'gelezen', sensor_id: 0xA1000 + i, pressure_kpa: 225 + i * 3, temperature_c: 21 + (i % 2), battery_pct: 88 - i * 4, read_at: iso(), status_nl: 'Gelezen.', how_to_learn_nl: null })) });
  // ---- share
  const learned = [{ id: 'eigen_olie1', name_nl: 'Olie-interval terugzetten (mijn versie)', status: 'klaar' }, { id: 'eigen_lamp2', name_nl: 'Lampentest achter', status: 'klaar' }];
  const pending = [];
  // ---- owner
  const owner = { methods: [], key_files: [], checksum_defs: [] };
  const SHA = /^[0-9a-f]{64}$/i;
  // ---- critical coding
  const plans = new Map();
  let lastBackup = null;
  // ---- checksum find
  const hyp = [
    { algorithm: 'CRC-32 (IEEE/zlib)', start: 0x10000, end: 0x1FFFC, store_at: 0x1FFFC, order: 'little-endian', transform: 'gewoon', matches: 3, independent: 3, sterk: true,
      text: 'Demo: de CRC-32 over 0x10000 tot 0x1FFFC staat op 0x1FFFC. Past bij 3 van 3 beelden.' },
    { algorithm: 'Som van 16-bitwoorden', start: 0x0, end: 0x400, store_at: 0x400, order: 'big-endian', transform: 'twee-complement', matches: 2, independent: 1, sterk: false,
      text: 'Demo: past bij 2 van 3 beelden, maar slechts 1 onafhankelijk. Dat is toeval-gevoelig.' }];
  return async (method, p, seg, body = {}) => {
    const b = body || {};
    if (seg[0] === 'v7' && seg[1] === 'odocheck') {
      if (seg[2] === 'sources') return odoSources;
      if (seg[2] === 'last') return odoLast || { ok: true, readings: [], verdict: null, read_only: true };
      if (seg[2] === 'run' && method === 'POST') return odoRun();
    }
    if (seg[0] === 'v7' && seg[1] === 'tpms') {
      if (seg[2] === 'sources') return { status: 'simulatie', wheels: wheels.map(([id, label_nl]) => ({ id, label_nl })), simulation: true, read_only: true, how_to_learn_nl: 'Neem de bandensensoren op met Meekijken en leren terwijl een ander programma ze leest.', disclaimer_nl: DISC };
      if (seg[2] === 'last') return tpmsLast || { ok: true, sensors: [], read_only: true };
      if (seg[2] === 'read' && method === 'POST') return tpmsRead();
      if (seg[2] === 'relearn') return { id: 'tpms_relearn', name_nl: 'Bandensensor opnieuw aanleren', what_nl: 'Beschrijving van het aanleren van een sensor na een wissel.', status: 'leren_nodig', runnable: false };
    }
    if (seg[0] === 'v6' && seg[1] === 'learn' && seg[2] === 'recipes' && method === 'GET' && !seg[3]) return { items: learned };
    if (seg[0] === 'v6' && seg[1] === 'share') {
      if (seg[2] === 'export' && method === 'POST') {
        const ids = Array.isArray(b.ids) ? b.ids : [];
        if (!ids.length) bad('Kies minstens één recept.');
        return { filename: 'recepten.autocan-recipes.json', pack: { format: 'autocan-recipes', schema: 1, author: b.author || null, created: iso(), recipes: ids.map((id) => ({ sha256: rid().repeat(5).slice(0, 64), status: 'klaar', recipe: { id, name_nl: (learned.find((r) => r.id === id) || {}).name_nl } })) } };
      }
      if (seg[2] === 'import' && method === 'POST') {
        const pk = b.pack;
        if (!pk || pk.format !== 'autocan-recipes' || !Array.isArray(pk.recipes) || !pk.recipes.length) bad('Dit is geen geldig receptenbestand. Er is niets opgeslagen.');
        const taken = new Set([...learned.map((r) => r.id), ...pending.map((r) => r.id)]);
        for (const e of pk.recipes) if (!e.recipe || !e.recipe.id || taken.has(e.recipe.id)) bad(`Het recept "${e.recipe && e.recipe.id}" bestaat al of is ongeldig. Het hele bestand is geweigerd en er is niets opgeslagen.`);
        for (const e of pk.recipes) pending.push({ id: e.recipe.id, name_nl: e.recipe.name_nl || e.recipe.id, what_nl: e.recipe.what_nl || '', status: 'onbevestigd', author: pk.author || null, runnable: false, needs_ids: false });
        return { imported: pk.recipes.map((e) => ({ id: e.recipe.id, status: 'onbevestigd' })), pending, note_nl: 'Geïmporteerd als \'onbevestigd\'. Niets kan draaien tot jij een recept bevestigt, en elke run vraagt daarna nog steeds jouw goedkeuring. Niets hiervan is op een echte auto getest.' };
      }
      if (seg[2] === 'pending' && !seg[3]) return { items: pending };
      if (seg[2] === 'pending' && seg[4] === 'confirm' && method === 'POST') { const i = pending.findIndex((x) => x.id === seg[3]); if (i < 0) throw new HttpErr(404, 'not_found', 'Dit recept wacht niet meer.'); const [x] = pending.splice(i, 1); learned.push({ id: x.id, name_nl: x.name_nl, status: 'klaar' }); return { id: x.id, confidence: 'eigen', tested_by_owner: false }; }
      if (seg[2] === 'pending' && method === 'DELETE') { const i = pending.findIndex((x) => x.id === seg[3]); if (i >= 0) pending.splice(i, 1); return { ok: true }; }
    }
    if (seg[0] === 'v7' && seg[1] === 'owner') {
      if (!seg[2]) return owner;
      const list = owner[seg[2]];
      if (!list) throw new HttpErr(404, 'not_found', 'Onbekend onderdeel.');
      if (method === 'POST') {
        if (b.confirm !== true) throw new HttpErr(403, 'blocked', 'Bevestig eerst dat dit bestand van jou is.');
        if (!b.name || !b.path) bad('Geef een naam en een pad.');
        if (!SHA.test(String(b.sha256 || ''))) bad('De sha256 moet uit precies 64 tekens bestaan.');
        const row = { id: rid(), name: String(b.name), path: String(b.path), sha256: String(b.sha256).toLowerCase(), approved: true };
        list.push(row); return row;
      }
      if (method === 'DELETE') { const i = list.findIndex((x) => x.id === seg[3]); if (i >= 0) list.splice(i, 1); return { ok: true }; }
    }
    if (seg[0] === 'coding' && seg[1] === 'critical') {
      if (seg[2] === 'plan' && method === 'POST') {
        const did = Number(b.did); const hex = String(b.value_hex || '');
        if ([0xF190, 0xF1A0, 0xF18C].includes(did) || (did >= 0xF180 && did <= 0xF19F)) throw new HttpErr(403, 'blocked', 'Dit nummer (identificatie, chassisnummer of serienummer) blijft altijd dicht.');
        if (!/^[0-9a-f]+$/i.test(hex) || hex.length % 2) bad('De waarde moet hex zijn met een even aantal tekens.');
        const plan = { plan_id: rid(), ecu: b.ecu, did, current_hex: '00 00 00', new_hex: hex.match(/../g).join(' ').toUpperCase(), summary_nl: `Demo: nummer 0x${did.toString(16).toUpperCase().padStart(4, '0')} krijgt een nieuwe waarde. Er is nog niets geschreven.` };
        plans.set(plan.plan_id, plan); return plan;
      }
      if (seg[2] === 'apply' && method === 'POST') {
        if (b.confirm !== true || !b.critical_confirm) throw new HttpErr(403, 'blocked', 'Rijkritisch: tweede bevestiging ontbreekt.');
        if (!plans.has(b.plan_id)) throw new HttpErr(404, 'not_found', 'Dit voorstel bestaat niet meer.');
        lastBackup = rid(); plans.delete(b.plan_id); return { ok: true, verified: true, backup_id: lastBackup };
      }
      if (seg[2] === 'restore' && method === 'POST') {
        if (b.confirm !== true || !b.critical_confirm) throw new HttpErr(403, 'blocked', 'Rijkritisch: tweede bevestiging ontbreekt.');
        return { ok: true, verified: true, backup_id: b.backup_id };
      }
    }
    if (seg[0] === 'tune' && seg[1] === 'checksums') {
      if (seg[2] === 'find' && method === 'POST') {
        if (!b.image) bad('Kies eerst een beeld.');
        return { hypotheses: hyp, complete: true, note_nl: 'Demo: verzonnen uitslag. AutoCAN rekende niets over een echt beeld.', signatures: [{ start: 0x3F000, length: 256, text_nl: 'Handtekening: kan niet nagemaakt worden. AutoCAN gebruikt dit blok nooit als checksum.' }] };
      }
      if (seg[2] === 'owner' && method === 'POST') {
        if (b.confirm !== true) throw new HttpErr(403, 'blocked', 'Bevestig eerst.');
        const row = { id: rid(), name: b.name || 'Eigen definitie', approved: true, sha256: rid().repeat(5).slice(0, 64) }; owner.checksum_defs.push(row); return row;
      }
    }
    if (seg[0] === 'v6' && seg[1] === 'report' && /\.pdf$/.test(seg[2] || '') && method === 'GET') {
      const pdf = '%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Count 0/Kids[]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n';
      return new Response(pdf, { status: 200, headers: { 'Content-Type': 'application/pdf' } });
    }
    return undefined;
  };
}
export default install;
