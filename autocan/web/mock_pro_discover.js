// Demo backend of the Tunen signal discovery (autocan/tune/pro/discover_routes.py). Everything is SIMULATED: made-up DIDs and made-up
// evidence; no car is read. It mirrors the response shapes only. install(ctx) returns async route(method, p, seg, body, query)
// (undefined = not mine).
export function install(ctx) {
  const { HttpErr } = ctx;
  const bad = (m) => new HttpErr(400, 'bad_request', m);
  const traces = [];
  let recording = null;
  const proposals = new Map();
  const requests = new Map();
  const confirmed = new Map();
  let seq = 0;
  const id = (p) => `${p}_${(++seq).toString(16).padStart(12, '0')}`;
  const NOTES = ['Dit zoekt naar aanwijzingen, geen zekerheid (demo).', 'Niets hiervan is getest op een echte auto.'];
  const demoProposals = (trace) => [
    { id: id('pr'), trace, ecu: 'ecm', did: '1A2B', length: 4, interp: 'u16be@0', interp_label: 'bytes 0-1 (groot-endian)', raw_expression: 'A*256+B',
      expression: '(A*256+B)*0.1-50', kind: 'gelijkend', matches: 'boost', matches_label: 'Turbodruk', unit: 'kPa', confidence: 'hoog',
      evidence: { r: 0.9981, spearman: 0.997, r_diff: 0.93, r_half: [0.998, 0.997], n: 320, lag_s: 0, unique_values: 194,
        fit: { a: 0.1, b: -50, r2: 0.996, rmse: 0.23, relative_rmse: 0.002 }, event: { kind: 'wot', d_candidate: 6.2, d_reference: 6.1, same_direction: true },
        knock: null, ambiguous_with: null },
      held_back_by: [], alternatives: [], text_nl: 'DID 1A2B lijkt op Turbodruk (r=+1.00, n=320), zekerheid hoog. Bewijs, geen garantie (demo).', status: 'voorstel' },
    { id: id('pr'), trace, ecu: 'ecm', did: '3000', length: 1, interp: 'u8@0', interp_label: 'byte 0 (zonder teken)', raw_expression: 'A', expression: 'A',
      kind: 'klop_kandidaat', matches: 'klop', matches_label: 'Klop-indicatie (indirect)', unit: '', confidence: 'laag',
      evidence: { r: 0.62, spearman: 0.4, r_diff: 0.3, r_half: [0.6, 0.65], n: 320, lag_s: 0, unique_values: 4, fit: null, event: null,
        knock: { candidate: true, effect_size_d: 2.4, events: 8, clusters: 4, corrected_for: ['toerental', 'belasting'] }, ambiguous_with: null },
      held_back_by: ['klop is alleen indirect bekend: dit blijft een kandidaat'], alternatives: [],
      text_nl: 'DID 3000 is een kandidaat voor een klop- of ontstekingsterugname-signaal (demo). Welke cilinder het is blijft onbekend.', status: 'voorstel' },
  ];
  return async (method, p, seg, body = {}, query = {}) => {
    if (seg[0] !== 'tune' || seg[1] !== 'pro' || seg[2] !== 'discover') return undefined;
    const sub = seg[3];
    if (sub === 'status' && method === 'GET') {
      return { notes: NOTES, limits: { max_window: 64, max_candidates: 8, max_requests_per_second: 8, max_per_did_hz: 2, max_record_seconds: 1200, lags_s: [-1, -0.5, 0, 0.5, 1] },
        recording: recording || { active: false }, traces, proposals: proposals.size, open_requests: [...requests.values()].filter((q) => q.status === 'wacht').length,
        confirmed: confirmed.size, integrity: 'ok', signed: true,
        modules: [{ key: '7e0', name: 'Motor (demo)', critical: true }, { key: '7e1', name: 'Versnellingsbak (demo)', critical: true }, { key: '7c0', name: 'Instrumentenpaneel (demo)', critical: false }] };
    }
    if (sub === 'probe' && method === 'POST') { if (!body.ecu || !body.dids) throw bad('Geef de module en de DID\'s.'); return { probe: id('pb'), job: { id: 'demo', state: 'running' }, critical_module: true, note_nl: 'Alleen-lezen (0x22), traag, en alleen bij stilstand met een gezonde accu.' }; }
    if (sub === 'record' && seg[4] === 'start' && method === 'POST') {
      if (!body.ecu || !Array.isArray(body.dids) || !body.dids.length) throw bad('Kies 1 tot 8 DID\'s om op te nemen.');
      recording = { active: true, id: id('tr'), rows: 0, dids: body.dids, stopped_reason: null };
      return { id: recording.id, status: recording, note_nl: 'Rijd een paar vol-gas-trekken (demo).' };
    }
    if (sub === 'record' && seg[4] === 'stop' && method === 'POST') {
      if (recording) { traces.push({ id: recording.id, name: 'demo-opname', ecu: 'ecm', dids: recording.dids, rows: 1600, started: Date.now() / 1000, stopped_reason: 'Opname gestopt door jou.' }); recording = { active: false, last_id: recording.id, rows: 0, dids: [], stopped_reason: 'Opname gestopt door jou.' }; }
      return { id: recording?.last_id || null, status: recording || { active: false } };
    }
    if (sub === 'record' && seg[4] === 'status') return recording || { active: false };
    if (sub === 'traces' && method === 'GET') return { items: traces };
    if (sub === 'analyse' && method === 'POST') {
      if (!traces.some((t) => t.id === body.trace)) throw new HttpErr(404, 'not_found', 'Deze opname bestaat niet (meer).');
      const ps = demoProposals(body.trace); ps.forEach((x) => proposals.set(x.id, x));
      return { proposals: ps, skipped: [{ did: 'BEEF', reason: 'past met geen enkele uitlezing op een bekend signaal' }, { did: '4444', reason: 'de waarde verandert nooit in deze opname (waarschijnlijk configuratie)' }], events: { wot_windows: 8, knock_rows: 8 }, notes: [], trace: body.trace, note_nl: NOTES[0] };
    }
    if (sub === 'proposals' && method === 'GET') return { items: [...proposals.values()], notes: NOTES };
    if (sub === 'proposals' && method === 'POST') {
      const pr = proposals.get(seg[4]);
      if (!pr) throw new HttpErr(404, 'not_found', 'Dit voorstel bestaat niet (meer).');
      if (seg[5] === 'confirm') {
        if (body.confirm !== true) throw bad('Bevestig met confirm: true.');
        if (!/^[a-z][a-z0-9_]{0,23}$/.test(body.name || '')) throw bad('De naam is kleine letters, cijfers en _.');
        if (['laag', 'geen'].includes(pr.confidence) && body.accept_low !== true) throw bad('Dit voorstel heeft maar een lage zekerheid. Bevestig toch met accept_low: true als je het zelf gecontroleerd hebt.');
        pr.status = 'bevestigd'; pr.confirmed_as = body.name;
        const rec = { id: pr.id, name: body.name, ecu: pr.ecu, did: pr.did, kind: pr.kind, matches: pr.matches, confidence: pr.confidence, custom_pid: body.name, log_entry: { name: body.name, address: '7E0', did: pr.did, expression: pr.expression, unit: pr.unit }, at: Date.now() / 1000 };
        confirmed.set(pr.id, rec); return { confirmed: rec, custom_pid_saved: true };
      }
      if (seg[5] === 'reject') { pr.status = 'afgewezen'; return pr; }
      if (seg[5] === 'request') { const q = { id: id('rq'), proposal: pr.id, name: body.name, reason: body.reason, by: 'agent:demo', status: 'wacht', summary: pr.text_nl, confidence: pr.confidence, evidence: pr.evidence, created: Date.now() / 1000 }; requests.set(q.id, q); return q; }
    }
    if (sub === 'requests' && method === 'GET') return seg[4] ? requests.get(seg[4]) : { items: [...requests.values()] };
    if (sub === 'requests' && method === 'POST') {
      const q = requests.get(seg[4]);
      if (!q) throw new HttpErr(404, 'not_found', 'Dit verzoek bestaat niet (meer).');
      if (seg[5] === 'approve') { q.status = 'goedgekeurd'; const pr = proposals.get(q.proposal); pr.status = 'bevestigd'; confirmed.set(pr.id, { id: pr.id, name: q.name, did: pr.did, confidence: pr.confidence, log_entry: { name: q.name, did: pr.did } }); return { request: q }; }
      if (seg[5] === 'reject') { q.status = 'geweigerd'; return q; }
    }
    if (sub === 'confirmed' && method === 'GET') return { items: [...confirmed.values()], log_dids: [...confirmed.values()].map((c) => c.log_entry) };
    throw new HttpErr(404, 'bad_request', 'Onbekend API-pad.');
  };
}
export default install;
