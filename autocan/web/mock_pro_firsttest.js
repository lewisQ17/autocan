// Demo backend of the Eerste test screen (autocan/tune/pro/firsttest_routes.py). Everything is SIMULATED and lives in memory: made-up results,
// nothing is measured. install(ctx) returns async route(method, p, seg, body, query) (undefined = not mine). Chain it BEFORE mock_tune's route.
export function install(ctx) {
  const { HttpErr, now } = ctx;
  const STEPS = [
    ['adapter', 'Adapter controleren', 5, 'adapter verbonden', 'Welke adapter is verbonden en wat kan hij.'],
    ['buses', 'Bussen en bitrate per kanaal', 15, 'contact aan', 'Luistert per CAN-kanaal mee; zendt nooit.'],
    ['sgw', 'Security Gateway (SGW)', 2, 'geen', 'Wat AutoCAN weet of afleidt over de gateway.'],
    ['ecus', 'Motor- en versnellingsbakcomputer herkennen', 30, 'contact aan', 'Vindt ECM en TCM en leest de identificatie (alleen lezen).'],
    ['obd_pids', 'Standaard OBD-waarden', 10, 'motor aan of uit', 'Leest de waarden die Tunen nodig heeft.'],
    ['mfr_dids', "Merk-DID's beschikbaar?", 10, "DID's die jij opgeeft", "Probeert alleen de DID's die jij opgeeft."],
    ['idle_log', 'Stationair-log (2 minuten)', 120, 'motor aan, auto stil', 'Neemt stationair draaien op.'],
    ['drive_log', 'Korte rit-log', 300, 'veilig en legaal rijden', 'Neemt een korte rit op.'],
    ['health', 'Gezondheid en zelfdiagnose', 5, 'bij voorkeur eerst de rit-log', 'Draait de log-analyse en controleert AutoCAN zelf.'],
  ].map(([id, title, seconds, needs, what]) => ({ id, title, seconds, needs, what }));
  const NOTES = ['Alles hier is alleen-lezen.', 'Niets hiervan is eerder op een echte auto getest; dit is een DEMO met verzonnen uitkomsten.'];
  const runs = new Map();
  const saved = [];
  const rid = () => `ft_${Math.random().toString(16).slice(2, 14).padEnd(12, '0')}`;
  const FAKE = {
    adapter: ['geslaagd', 'Demo-adapter verbonden.', ['Dit is een DEMO: niets is gemeten.']],
    buses: ['onbekend', 'Demo: op 2 van 3 kanalen verkeer.', ['Kanaal 2: geen verkeer in 2 s (onbekend).']],
    sgw: ['geslaagd', 'Gateway: omzeild (demo).', ['Ingesteld door jou.']],
    ecus: ['geslaagd', 'Demo-computers herkend.', ['Motor (ECM): adres 7E0.', 'Versnellingsbak (TCM): adres 7E1.']],
    obd_pids: ['geslaagd', '16 van 16 waarden (demo).', ['PID 0C Toerental: 850 tpm (verzonnen).']],
    mfr_dids: ['onbekend', 'Geen DID\'s om te testen.', ['AutoCAN verzint geen merk-DID\'s.']],
    idle_log: ['geslaagd', 'Stationair gelogd (demo).', ['Toerental: mediaan 850 tpm (verzonnen).']],
    drive_log: ['onbekend', 'De auto reed niet (demo).', ['Rijd een stuk en herhaal.']],
    health: ['onbekend', 'Nog niet te beoordelen (demo).', ['Geen vol-gas-trek herkend.']],
  };
  const overall = (r) => {
    const counts = { geslaagd: 0, mislukt: 0, onbekend: 0 };
    Object.values(r.results).forEach((x) => { counts[x.status] += 1; });
    const not_done = STEPS.map((s) => s.id).filter((i) => !r.results[i]);
    const verdict = counts.mislukt ? 'mislukt' : not_done.length ? 'onvolledig' : counts.onbekend ? 'onbekend' : 'geslaagd';
    return { verdict, counts, not_done, attention: [] };
  };
  const view = (r) => ({ id: r.id, label: r.label, created: r.created, simulator: true, by: 'mens', done: Object.keys(r.results), verdict: overall(r).verdict, current: null, location_opt_in: r.gps, overall: overall(r), results: r.results, vehicle: {}, sent_services_hex: { '01': 3, '22': 8 } });
  const need = (i) => { const r = runs.get(i); if (!r) throw new HttpErr(404, 'not_found', 'Deze eerste test bestaat niet (meer).'); return r; };
  const md = (r) => `# AutoCAN eerste test (${r.id})\n\n- Simulator: ja (DEMO, zegt niets over een echte auto)\n- Eindoordeel: **${overall(r).verdict.toUpperCase()}**\n\n${STEPS.map((s) => `- ${s.title}: ${(r.results[s.id] || { status: 'niet gedaan' }).status}`).join('\n')}\n`;
  return async (method, p, seg, body, query) => {
    if (seg[0] !== 'tune' || seg[1] !== 'pro' || seg[2] !== 'firsttest') return undefined;
    const [, , , kind, id, sub, step] = seg;
    if (kind === 'status') return { steps: STEPS, notes_nl: NOTES, read_sids_hex: ['01', '02', '03', '07', '09', '0A', '22'], limits: {}, runs: [...runs.values()].map(view), saved, busy: false, connected: true };
    if (kind === 'runs' && !id) {
      if (method === 'GET') return { items: [...runs.values()].map(view) };
      const r = { id: rid(), label: String(body.label || ''), created: now(), gps: false, results: {} };
      runs.set(r.id, r); return view(r);
    }
    if (kind === 'runs') {
      const r = need(id);
      if (!sub && method === 'GET') return view(r);
      if (sub === 'steps' && method === 'POST') {
        if (!FAKE[step]) throw new HttpErr(404, 'not_found', 'Deze stap bestaat niet.');
        const [status, summary, evidence] = FAKE[step];
        r.results[step] = { status, summary, evidence, data: {}, attention: status !== 'geslaagd', seconds: 0 };
        return { run: r.id, step, state: 'bezig' };
      }
      if (sub === 'cancel') return { cancelled: false };
      if (sub === 'report') { const j = { schema: 'autocan-firsttest/1', run: r.id, simulator: true, redacted: true, overall: overall(r) }; return (query || {}).format === 'markdown' ? md(r) : (query || {}).format === 'json' ? j : { json: j, markdown: md(r) }; }
      if (sub === 'save') { saved.push({ id: r.id, generated: new Date().toISOString(), verdict: overall(r).verdict, simulator: true }); return { saved: r.id, redacted: true }; }
    }
    if (kind === 'reports') return id ? { json: { run: id }, markdown: '' } : { items: saved };
    throw new HttpErr(404, 'not_found', 'Onbekend pad.');
  };
}
