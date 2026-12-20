// Demo backend of the Werkplaats screen (autocan/tune/pro/workshop_routes.py). Everything is SIMULATED and lives in memory:
// made-up customers and cars, nothing is stored. install(ctx) returns async route(method, p, seg, body, query) (undefined = not mine).
// Chain it BEFORE mock_tune's route (that one answers every unknown /tune/* path with a 404).
export function install(ctx) {
  const { HttpErr, now } = ctx;
  const id = (p) => `${p}_${Math.random().toString(16).slice(2, 14).padEnd(12, '0')}`;
  const t = () => now();
  const C = [{ id: 'wc_0000000000a1', name: 'Demo Klant', phone: '', email: '', note: 'Verzonnen klant.', created: t(), updated: t(), trusted: true }];
  const V = [{ id: 'wv_0000000000b1', customer_id: C[0].id, vin: '', plate: '1-DEM-001', make: 'Demo', model: 'Sim', year: 2018, km: 100000, km_log: [], ecu_ident: 'sim', ecu_key: 'sim:1:1:SIM', notes: '', files: [], created: t(), updated: t(), trusted: true }];
  const J = [];
  const need = (list, i) => { const x = list.find((r) => r.id === i); if (!x) throw new HttpErr(404, 'bad_request', 'Dit bestaat niet (meer).'); return x; };
  const vsum = (v) => ({ ...v, files: v.files.length });
  const LABELS = ['ori', 'stage1', 'stage2', 'stage3', 'aangepast'];
  return async (method, p, seg, body, query) => {
    if (seg[0] !== 'tune' || seg[1] !== 'workshop') return undefined;
    const [, , kind, rid, sub] = seg;
    const q = query || {};
    if (kind === 'customers') {
      if (!rid) {
        if (method === 'GET') return { items: C.map((c) => ({ ...c, vehicles: V.filter((v) => v.customer_id === c.id).length })) };
        if (!String(body.name || '').trim()) throw new HttpErr(400, 'bad_request', 'Vul de naam in.');
        const c = { id: id('wc'), name: body.name, phone: body.phone || '', email: body.email || '', note: body.note || '', created: t(), updated: t(), trusted: true };
        C.push(c); return c;
      }
      const c = need(C, rid);
      if (method === 'GET' && sub === 'export') return { format: 'autocan-workshop-customer', customer: c, vehicles: V.filter((v) => v.customer_id === rid), jobs: [] };
      if (method === 'GET') return { ...c, vehicles: V.filter((v) => v.customer_id === rid).map(vsum) };
      if (method === 'PUT') { Object.assign(c, { name: body.name ?? c.name, phone: body.phone ?? c.phone, email: body.email ?? c.email, note: body.note ?? c.note, updated: t() }); return c; }
      if (method === 'DELETE') {
        if (body.confirm !== true) throw new HttpErr(400, 'bad_request', 'Bevestig het verwijderen met confirm:true.');
        C.splice(C.indexOf(c), 1); const vs = V.filter((v) => v.customer_id === rid); vs.forEach((v) => V.splice(V.indexOf(v), 1));
        return { deleted: { customer: 1, vehicles: vs.length, jobs: 0 } };
      }
    }
    if (kind === 'vehicles') {
      if (!rid) {
        if (method === 'GET') return { items: V.filter((v) => !q.customer || v.customer_id === q.customer).map(vsum) };
        need(C, body.customer_id);
        const v = { id: id('wv'), customer_id: body.customer_id, vin: (body.vin || '').toUpperCase(), plate: (body.plate || '').toUpperCase(), make: body.make || '', model: body.model || '', year: body.year || null, km: body.km ?? null, km_log: [], ecu_ident: body.ecu_ident || '', ecu_key: body.ecu_key || '', notes: body.notes || '', files: [], created: t(), updated: t(), trusted: true };
        V.push(v); return { ...v, warnings: [] };
      }
      const v = need(V, rid);
      if (method === 'GET' && sub === 'history') return { vehicle: v.id, files: v.files.map(({ n, kind: k, ref, label, parent_n, at }) => ({ n, kind: k, ref, label, parent_n, at })) };
      if (method === 'GET') return { ...v, jobs: J.filter((j) => j.vehicle_id === rid), files: v.files.map((f) => ({ ...f, exists: null })) };
      if (method === 'PUT') { Object.assign(v, body, { id: v.id, files: v.files, updated: t() }); return { ...v, warnings: [] }; }
      if (method === 'POST' && sub === 'files') {
        if (!LABELS.includes(body.label)) throw new HttpErr(400, 'bad_request', `Label moet een van deze zijn: ${LABELS.join(', ')}.`);
        if (!/^[A-Za-z0-9][A-Za-z0-9_.\-]{0,95}$/.test(body.ref || '')) throw new HttpErr(400, 'bad_request', 'Geef de id van het beeld, de log of het werkboek.');
        const e = { n: v.files.length + 1, at: t(), kind: body.kind || 'image', ref: body.ref, label: body.label, note: body.note || '', parent_n: body.parent_n ?? null, by: 'mens' };
        v.files.push(e); return e;
      }
      if (method === 'DELETE') { V.splice(V.indexOf(v), 1); return { deleted: { vehicles: 1, jobs: 0 } }; }
    }
    if (kind === 'jobs') {
      if (!rid) {
        if (method === 'GET') return { items: J.filter((j) => !q.vehicle || j.vehicle_id === q.vehicle) };
        const v = need(V, body.vehicle_id);
        if (!String(body.title || '').trim()) throw new HttpErr(400, 'bad_request', 'Geef de opdracht een titel.');
        const j = { id: id('wj'), vehicle_id: v.id, customer_id: v.customer_id, status: 'open', created: t(), updated: t(), closed: null, title: body.title, work_done: body.work_done || '', price_note: body.price_note || '', before_logs: body.before_logs || [], after_logs: body.after_logs || [], images: body.images || [], dyno: body.dyno || {}, trusted: true };
        J.push(j); return j;
      }
      const j = need(J, rid);
      if (method === 'GET' && sub === 'report') return '<!DOCTYPE html><meta charset="utf-8"><title>Demo-rapport</title><h1>Demo-rapport: ' + String(j.title).replace(/</g, '&lt;') + '</h1><p>Gesimuleerd. Het echte rapport komt van de AutoCAN-server.</p>';
      if (method === 'GET') return j;
      if (method === 'PUT') { if (j.status !== 'open') throw new HttpErr(400, 'bad_request', 'Een afgesloten opdracht wijzig je niet meer.'); Object.assign(j, body, { id: j.id, status: j.status, updated: t() }); return j; }
      if (method === 'POST' && sub === 'close') { if (j.status !== 'open') throw new HttpErr(400, 'bad_request', 'Deze opdracht is al afgesloten.'); j.status = body.status || 'klaar'; j.closed = t(); return j; }
    }
    if (kind === 'search' && method === 'GET') {
      const n = String(q.q || '').trim().toLowerCase();
      if (n.length < 2) throw new HttpErr(400, 'bad_request', 'Typ minstens 2 tekens om te zoeken.');
      const out = [];
      for (const c of C) if (JSON.stringify(c).toLowerCase().includes(n)) out.push({ type: 'klant', id: c.id, title: c.name, snippet: c.name, customer_id: c.id });
      for (const v of V) if (JSON.stringify(v).toLowerCase().includes(n)) out.push({ type: 'voertuig', id: v.id, title: `${v.make} ${v.model}`, snippet: v.plate, customer_id: v.customer_id, vehicle_id: v.id });
      for (const j of J) if (JSON.stringify(j).toLowerCase().includes(n)) out.push({ type: 'opdracht', id: j.id, title: j.title, snippet: j.work_done, vehicle_id: j.vehicle_id });
      return { items: out };
    }
    if (kind === 'exchange') throw new HttpErr(400, 'bad_request', 'Uitwisselen werkt alleen met de echte AutoCAN-server; in de demo is er geen bestand om te ondertekenen.');
    throw new HttpErr(404, 'bad_request', 'Onbekend API-pad.');
  };
}
export default install;
