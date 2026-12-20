// Demo backend of the "Schrijven met een extern toestel" screen (autocan/tune/pro/extwrite_routes.py). Everything is SIMULATED and lives in
// memory: made-up values, nothing is read from a car or written. install(ctx) returns async route(method, p, seg, body, query) (undefined = not mine).
export function install(ctx) {
  const { HttpErr, now } = ctx;
  const MODES = { obd: 'Via OBD', bench: 'Op de tafel (bench)', boot: 'Boot-modus', anders: 'Anders' };
  const UNKNOWN = ['Welk bestandsformaat je extern toestel terug wil: onbekend voor de MM10JA.', 'Of je toestel zelf de checksums herstelt: onbekend voor de MM10JA.'];
  const jobs = new Map();
  const id = () => `xw_${Math.random().toString(16).slice(2, 14).padEnd(12, '0')}`;
  const snapOf = (v) => ({ at: now(), by: 'mens', simulator: true, dids: { F188: 'DEMO-SW', F191: 'DEMO-HW' }, mode09: { '04': v, '06': 'AABBCCDD', '0A': 'DEMO-ECU' },
    dtcs: { '03': [], '07': [], '0A': [] }, monitors: { mil: false, raw: '00076100' }, sent_services_hex: { '09': 3, '03': 1, '22': 2 }, notes_nl: ['Dit is een DEMO: niets is gemeten.'] });
  const compare = (b, a) => {
    const rows = [];
    const add = (key, label, x, y) => rows.push({ key, label, before: x, after: y, state: x == null || y == null ? 'niet_uitgelezen' : JSON.stringify(x) === JSON.stringify(y) ? 'gelijk' : 'veranderd', note_nl: '' });
    Object.keys((a && a.mode09) || {}).forEach((k) => add(`mode09:${k}`, `Mode 09 ${k}`, b && b.mode09[k], a.mode09[k]));
    Object.keys((a && a.dtcs) || {}).forEach((k) => add(`dtc:${k}`, `Foutcodes ${k}`, b && b.dtcs[k], a.dtcs[k]));
    const counts = { gelijk: 0, veranderd: 0, niet_uitgelezen: 0 };
    rows.forEach((r) => { counts[r.state] += 1; });
    return { rows: rows.map((r) => ({ ...r, new: [], gone: [] })), counts, summary_nl: b ? `${counts.gelijk} gelijk, ${counts.veranderd} veranderd, ${counts.niet_uitgelezen} niet uitgelezen (DEMO).` : 'Geen meting van vóór het schrijven.' };
  };
  const view = (j) => {
    const c = j.checklist || {};
    const items = [
      { id: 'power', label: 'Stroom in orde', ok: c.power_ok === 'lader' || (c.power_ok === 'accu' && c.battery_v >= 12.6), detail: '' },
      { id: 'serial', label: 'Serienummer overgetypt', ok: !!c.serial, detail: '' },
      { id: 'backup_kept', label: 'Eigen kopie van de originele uitlezing', ok: c.backup_kept === true, detail: '' },
      { id: 'tool', label: 'Toestel en stand genoteerd', ok: !!c.tool && !!MODES[c.mode], detail: '' },
    ];
    return { ...j, before_taken: !!j.before, after_taken: !!j.after, checklist_view: { items, stock_backup_ok: true }, checklist_done: items.every((i) => i.ok), comparison: j.after ? compare(j.before, j.after) : null };
  };
  const need = (i) => { const j = jobs.get(i); if (!j) throw new HttpErr(404, 'not_found', 'Deze schrijfopdracht bestaat niet (meer).'); return j; };
  return async (method, p, seg, body) => {
    if (seg[0] !== 'tune' || seg[1] !== 'pro' || seg[2] !== 'extwrite') return undefined;
    const [, , , kind, jid, sub, extra] = seg;
    if (kind === 'status') return { schema: 'autocan-extwrite/1', notes_nl: ['DEMO: AutoCAN schrijft deze motorcomputer niet zelf.'], unknown_nl: UNKNOWN, after_advice_nl: ['Rijd een rustige rit zodat de computer opnieuw leert.'], read_only_nl: 'Alles in deze controle is alleen-lezen.', logs_link: { tab: 'logs' }, modes: MODES, jobs: [...jobs.values()].map((j) => ({ id: j.id, label: j.label })), connected: true, vendor_claims_nl: [], read_sids_hex: ['01', '03', '07', '09', '0A', '22'] };
    if (kind === 'jobs' && !jid) {
      if (method === 'GET') return { items: [...jobs.values()].map((j) => ({ id: j.id, label: j.label })) };
      if (!body || !body.image) throw new HttpErr(400, 'bad_request', 'Kies een beeld.');
      const j = { id: id(), created: now(), state: 'voorbereid', image: body.image, label: 'demo-beeld', checklist: {}, before: null, after: null, history: null,
        manifest: { size: 2097152, file: { name: 'demo_000.bin' }, changed_bytes: { count: 4, ranges: [] }, changed_tables: [{ table: 'Ontsteking A', cells: 1 }], external_tool_nl: 'Je extern toestel moet zelf de checksums corrigeren (DEMO).', unknown_nl: UNKNOWN } };
      jobs.set(j.id, j); return view(j);
    }
    const j = need(jid);
    if (!sub) return view(j);
    if (sub === 'files') return { demo: true, file: extra };
    if (sub === 'checklist') { j.checklist = { ...body }; return view(j); }
    if (sub === 'snapshot') { j[extra === 'before' ? 'before' : 'after'] = snapOf('DEMO-CAL'); return view(j); }
    if (sub === 'finish') {
      if (!view(j).checklist_done) throw new HttpErr(400, 'bad_request', 'Vul eerst de hele controlelijst in.');
      j.state = 'afgerond'; j.history = { recorded: false, reason_nl: 'Er is geen voertuig aan deze opdracht gekoppeld.' }; return view(j);
    }
    return undefined;
  };
}
