// Demo backend of the v6 tools screens (autocan/service/tools_routes.py): leren, vervangen, rapport, displays. Everything is
// SIMULATED in memory; nothing talks to a car. install(ctx) returns (method, path, seg, body, query) => response | undefined.
export function install(ctx) {
  const { HttpErr, now } = ctx;
  const bad = (m) => { throw new HttpErr(400, 'bad_request', m); };
  const t0 = () => now();   // ctx.now() of the demo backend is already in seconds, like the server's time.time(); no second /1000 (that showed 1970)
  const tap = { active: false, id: null, tool_nl: null, label_nl: null, started: 0, marks: [] };
  const mkTx = (seq, t, req, resp, svc, kind, blocked) => ({ seq, t, tx_id: 0x740, rx_id: 0x748, ext: false, bus: 0, req_hex: req, resp_hex: resp, service_nl: svc, kind, blocked_reason_nl: blocked || null });
  const demoTxs = (t) => [
    mkTx(1, t, '10 03', '50 03 00 32 01 F4', 'Sessie wisselen', 'session'), mkTx(2, t + 1, '27 01', '67 01 xx xx xx xx', 'Beveiligingstoegang', 'security'),
    mkTx(3, t + 2, '2F 09 12 03 01', '6F 09 12 03 01', 'Uitgang aansturen', 'io'), mkTx(4, t + 5, '2F 09 12 00', '6F 09 12 00', 'Uitgang aansturen', 'io'),
    mkTx(5, t + 6, '34 00 44 00', null, 'Download starten', 'other', 'Download starten neemt AutoCAN nooit over in een recept.'),
  ];
  const traces = [{ id: 'aaaaaaaaaaaa', started: t0() - 3600, ended: t0() - 3500, bus: 0, tool_nl: 'Toestel van een garage', label_nl: 'Demo: lampen testen', marks: [{ t: t0() - 3590, label_nl: 'Ik druk op Start' }], transactions: demoTxs(t0() - 3590) }];
  const drafts = {};
  const owner = [];
  const bayOk = (m) => !/rfhub|immo|keyless/i.test(m);
  const cands = { items: [
    { key: '740:748', name: 'BCM', role: 'bcm', critical: false, offered: true, mode: 'coderen', reason_nl: null },
    { key: '7E0:7E8', name: 'ECM', role: 'ecm', critical: true, offered: true, mode: 'alleen_recepten', reason_nl: 'Rijkritische module: alleen via recepten.' },
    { key: '7A0:7A8', name: 'RFHUB', role: 'rfhub', critical: false, offered: false, mode: 'geweigerd', reason_nl: 'Startonderbreker, sleutels, RF-hub en keyless vervangt AutoCAN niet.' },
  ], note_nl: 'Demo: niets is op een echte auto getest.' };
  const snaps = {};
  const plans = {};
  const reports = {};
  const displays = { d1: { id: 'd1', name: 'Demo: accu en snelheid', rate_hz: 2, layout: 'beide', channels: [
    { id: 'c1', source: 'did', module_key: '740:748', did: '0x1234', label_nl: 'Accu', unit: 'V', scale: { start: 0, len: 2, signed: false, factor: 0.01, offset: 0 } },
    { id: 'c2', source: 'signal', module_key: null, did: null, signal_key: 'speed', label_nl: 'Snelheid', unit: 'km/u', scale: null }] } };
  const running = new Set();
  const recs = {};
  let timer = null;
  const tick = () => {
    for (const id of running) {
      const d = displays[id];
      if (!d) continue;
      const t = t0();
      const values = Object.fromEntries(d.channels.map((c, i) => [c.id, Math.round((12.6 + Math.sin(t / 3 + i) * 0.3) * 100) / 100]));
      const p = { display_id: id, t, values, errors: {} };
      ctx.emit('v6_live', p);
      Object.values(recs).filter((r) => r.display.id === id && r.open).forEach((r) => r.samples.push({ t, values }));
    }
  };
  const ensureTimer = () => { if (!timer) timer = setInterval(tick, 500); };
  const rid = () => Math.random().toString(16).slice(2, 14).padEnd(12, '0');
  const draftOf = (b) => {
    const tr = traces.find((x) => x.id === b.trace_id);
    const txs = tr.transactions.filter((t) => t.seq >= b.from_seq && t.seq <= b.to_seq);
    const problems = txs.filter((t) => t.blocked_reason_nl).map((t) => `Transactie ${t.seq}: ${t.blocked_reason_nl}`);
    if (!txs.some((t) => t.kind === 'io')) problems.push('In dit stuk zit geen handeling.');
    const steps = txs.filter((t) => ['session', 'security', 'io'].includes(t.kind)).map((t, i) => ({ id: `s${i + 1}`, type: t.kind, did: t.kind === 'io' ? '0x0912' : undefined, text_nl: t.service_nl }));
    return { draft_id: rid(), recipe: { id: `eigen_${rid().slice(0, 8)}`, name_nl: b.name_nl, kind: b.kind, module: { role: 'bcm', names: ['BCM'] }, max_seconds: 30,
      security: { level: null, needs_key_file: false }, steps, verify: [] }, problems_nl: problems };
  };
  return (method, p, seg, body, query) => {
    if (seg[0] !== 'v6') return undefined;
    const [, a, b, c] = seg;
    if (a === 'learn') {
      if (b === 'tap' && c === 'status') return { active: tap.active, trace_id: tap.id, transactions: tap.active ? 3 : 0, marks: tap.marks.length, started: tap.started, tool_nl: tap.tool_nl, label_nl: tap.label_nl, note_nl: 'AutoCAN luistert alleen mee en verstuurt niets.' };
      if (b === 'tap' && c === 'start') { if (!body.label_nl) bad('Geef de opname een naam.'); Object.assign(tap, { active: true, id: rid(), tool_nl: body.tool_nl, label_nl: body.label_nl, started: t0(), marks: [] }); return { ...tap, transactions: 0, marks: 0 }; }
      if (b === 'tap' && c === 'mark') { tap.marks.push({ t: t0(), label_nl: body.label_nl }); return { ...tap, transactions: 3, marks: tap.marks.length }; }
      if (b === 'tap' && c === 'stop') { if (!tap.active) bad('Er loopt geen opname.'); tap.active = false; traces.unshift({ id: tap.id, started: tap.started, ended: t0(), bus: 0, tool_nl: tap.tool_nl, label_nl: tap.label_nl, marks: tap.marks, transactions: demoTxs(tap.started) }); return { trace_id: tap.id, transactions: 5 }; }
      if (b === 'traces' && !c) return { items: traces.map((x) => ({ id: x.id, started: x.started, ended: x.ended, bus: x.bus, tool_nl: x.tool_nl, label_nl: x.label_nl, transactions: x.transactions.length, marks: x.marks.length })) };
      if (b === 'traces' && c && seg[4] === 'draft') { const d = draftOf({ ...body, trace_id: c }); drafts[d.draft_id] = d; return d; }
      if (b === 'traces') { const x = traces.find((t) => t.id === c); if (!x) throw new HttpErr(404, 'not_found', 'Deze opname bestaat niet.'); return x; }
      if (b === 'drafts' && seg[4] === 'confirm') { const d = drafts[c]; if (!d) throw new HttpErr(404, 'not_found', 'Dit concept bestaat niet.'); if (d.problems_nl.length) bad(`Dit concept wordt geweigerd: ${d.problems_nl.join(' ')}`); owner.push({ ...d.recipe, tested_by_owner: false }); return d.recipe; }
      if (b === 'recipes' && method === 'GET') return { items: owner };
      if (b === 'recipes' && method === 'DELETE') { const i = owner.findIndex((r) => r.id === c); if (i >= 0) owner.splice(i, 1); return { ok: true }; }
    }
    if (a === 'replace') {
      if (b === 'candidates') return cands;
      if (b === 'plans' && seg[4] === 'apply') { plans[c].applied = true; return { applied: true, results: [{ did: '2023', verified: true }], backups: ['bk1'], text_nl: 'Toegepast, teruggelezen en back-up gemaakt (demo).' }; }
      if (b === 'plans' && seg[4] === 'undo') { plans[c].applied = false; return { undone: true, results: [], text_nl: 'Teruggezet (demo).' }; }
      if (seg[3] === 'snapshot') { const k = decodeURIComponent(b); const cd = cands.items.find((x) => x.key === k); if (!cd || !cd.offered || !bayOk(cd.name)) bad(cd ? cd.reason_nl : 'Onbekende module.'); const id = rid(); snaps[id] = k; return { snapshot_id: id, dids: ['2023'], skipped_nl: [] }; }
      if (seg[3] === 'plan') { const k = decodeURIComponent(b); const cd = cands.items.find((x) => x.key === k); const id = rid(); plans[id] = { applied: false };
        return cd.critical ? { plan_id: id, coding_changes: [], recipes: ['demo_proxi_uitlijnen'], refused_nl: ['Een rijkritische module codeert AutoCAN niet.'] }
          : { plan_id: id, coding_changes: [{ did: '2023', byte: 88, before: 'AC', after: 'CC' }], recipes: [], refused_nl: ['Blok 2023, byte 12: staat niet in de catalogus.'] }; }
    }
    if (a === 'reports') return { items: Object.values(reports).map((r) => ({ id: r.id, label: r.label, started: r.started, finished: r.finished, vin_masked: r.vin_masked, car_nl: r.car_nl })) };
    if (a === 'report') {
      if (b === 'start') { if (!body.label) bad('Geef het rapport een naam.'); const id = rid(); reports[id] = { id, label: body.label, started: t0(), finished: null, vin_masked: 'ZAR********000000', car_nl: 'Alfa Romeo Giulia 2023',
        before: { t: t0(), battery_v: 12.6, modules: [{ key: '7E0:7E8', name: 'ECM', dtcs: [{ code: 'P0300', title_nl: 'Misfire' }] }] }, after: null, actions: [], diff: { fixed: [], new: [], still: [] } }; return reports[id]; }
      if (c === 'finish') { const r = reports[b]; r.finished = t0(); r.after = { t: t0(), battery_v: 12.7, modules: [{ key: '7E0:7E8', name: 'ECM', dtcs: [] }] }; r.diff = { fixed: ['P0300'], new: [], still: [] }; return r; }
      if (reports[b]) return reports[b];
      throw new HttpErr(404, 'not_found', 'Dit rapport bestaat niet.');
    }
    if (a === 'displays') {
      if (b === 'recordings') { if (c) { const r = recs[c]; if (!r) throw new HttpErr(404, 'not_found', 'Deze opname bestaat niet.'); return { display: r.display, samples: r.samples }; }
        return { items: Object.entries(recs).map(([id, r]) => ({ id, display_id: r.display.id, name: r.display.name, started: r.started })) }; }
      if (!b) return { items: Object.values(displays), running: [...running] };
      if (method === 'PUT') { if (!body.name || !body.channels || !body.channels.length) bad('Geef een naam en minstens één kanaal.'); if (body.rate_hz > 10) bad('De snelheid ligt tussen 1 en 10 keer per seconde.'); displays[b] = { ...body, id: b }; return displays[b]; }
      if (method === 'DELETE') { delete displays[b]; running.delete(b); return { ok: true }; }
      if (c === 'start') { running.add(b); ensureTimer(); return { running: true, id: b }; }
      if (c === 'stop') { running.delete(b); Object.values(recs).forEach((r) => { r.open = false; }); return { running: false, id: b }; }
      if (c === 'record' && seg[4] === 'start') { const id = rid(); recs[id] = { display: displays[b], started: t0(), samples: [], open: true }; return { recording: true, recording_id: id }; }
      if (c === 'record' && seg[4] === 'stop') { Object.values(recs).forEach((r) => { r.open = false; }); return { recording: false }; }
    }
    return undefined;
  };
}
