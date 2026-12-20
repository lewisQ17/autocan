// Demo backend for "Eigen waarden" (Live, Expert): list, add, delete, import (WiCAN-profiel, Torque-CSV, AutoCAN-bestand) and export.
// Everything here is invented and labelled "demo": the import only counts what is in the file and never evaluates a formula, and the
// export writes what was typed in this demo. Consulted first by the demo backend; it answers only /custom-pids. Nothing here runs in the real app.
export function install({ HttpErr }) {
  let pids = [{ id: 'cp1', name: 'Demo: oliedruk', header: '7E0', command: '221940', expression: '(A*256+B)/10', unit: 'bar' }];
  let n = 1;
  const file = (text, type, name) => new Response(text, { headers: { 'Content-Type': `${type}; charset=utf-8`, 'Content-Disposition': `attachment; filename="${name}"` } });
  const stamp = () => new Date().toISOString().slice(0, 10).replace(/-/g, '');
  const torqueOk = (p) => /^[A-Z0-9.+\-*/() ]+$/.test(p.expression || '') && !/[A-Za-z]{2,}/.test(p.expression || '') && !p.rax;
  const INDEX_NOTE = 'Demo: WiCAN telt de bytes in zijn formules vanaf B0. Of dat dezelfde byte is als bij AutoCAN staat niet vast; vergelijk een waarde met een meting waarvan je het antwoord kent.';
  const READ = new Set(['01', '21', '22']);

  async function importWican(obj) {
    const skipped = []; let added = 0;
    for (const item of obj.pids || []) {
      const raw = String((item && item.pid) || '').replace(/\s/g, '');
      const cmd = raw.length % 2 ? raw.slice(0, -1) : raw;
      const params = item && item.parameters && typeof item.parameters === 'object' ? Object.entries(item.parameters) : [];
      if (!params.length) { skipped.push({ name: raw || 'pid', reason: 'Dit pid heeft geen parameters (formules).' }); continue; }
      for (const [name, expr] of params) {
        if (!/^[0-9A-Fa-f]{4,}$/.test(cmd)) { skipped.push({ name, reason: `Het pid '${raw}' is geen hexadecimale code (bijvoorbeeld 22D4101).` }); continue; }
        if (!READ.has(cmd.slice(0, 2).toUpperCase())) { skipped.push({ name, reason: `Commando ${cmd} gebruikt dienst ${cmd.slice(0, 2).toUpperCase()}; AutoCAN leest alleen met 01, 21 en 22.` }); continue; }
        const init = String(item.pid_init || obj.init || '');
        const hdr = /ATSH([0-9A-F]+)/i.exec(init);
        const rax = /ATCRA([0-9A-F]+)/i.exec(init);
        pids = [...pids, { id: `cp${++n}`, name, header: hdr ? hdr[1].toUpperCase() : '', rax: rax ? rax[1].toUpperCase() : '', init: init.slice(0, 200), command: cmd.toUpperCase(), expression: String(typeof expr === 'object' && expr ? expr.expression : expr), unit: '' }];
        added += 1;
      }
    }
    return { format: 'wican-profiel', added, skipped, notes: added ? [INDEX_NOTE] : [] };
  }

  return async (method, p, seg, body, query) => {
    if (seg[0] !== 'custom-pids') return undefined;
    if (method === 'GET' && !seg[1]) return { pids, max: 3000 };
    if (method === 'GET' && seg[1] === 'export') {
      if (!pids.length) throw new HttpErr(400, 'bad_request', 'Er zijn nog geen eigen waarden om te exporteren.');
      const fmt = query.get('format') || 'autocan';
      if (fmt !== 'autocan' && fmt !== 'torque') throw new HttpErr(400, 'bad_request', "Kies als formaat 'torque' (CSV) of 'autocan' (JSON).");
      const keep = fmt === 'torque' ? pids.filter(torqueOk) : pids;
      const skipped = fmt === 'torque' ? pids.filter((x) => !torqueOk(x)).map((x) => ({ name: x.name, reason: 'Demo: dit past niet in een Torque-bestand.' })) : [];
      const name = fmt === 'torque' ? `autocan-eigen-waarden-${stamp()}-torque.csv` : `autocan-eigen-waarden-${stamp()}.json`;
      if (query.get('dry')) return { name, exported: keep.length, skipped };
      if (fmt === 'torque') {
        const q = (v) => `"${String(v == null ? '' : v).replace(/"/g, '""')}"`;
        return file(['"Name","ShortName","ModeAndPID","Equation","Min Value","Max Value","Units","Header"', ...keep.map((x) => [q(x.name), q(String(x.name).slice(0, 10)), q(x.command), q(x.expression), q(''), q(''), q(x.unit), q(x.header)].join(','))].join('\r\n') + '\r\n', 'text/csv', name);
      }
      return file(JSON.stringify({ format: 'autocan-custom-pids', version: 1, demo: true, pids: keep.map(({ id, ...rest }) => rest) }, null, 1) + '\n', 'application/json', name);
    }
    if (method === 'POST' && seg[1] === 'import') {
      const f = body instanceof FormData ? body.get('file') : null;
      if (!f) throw new HttpErr(400, 'bad_request', 'Geen bestand ontvangen (veld \'file\').');
      const text = await f.text();
      let obj = null;
      try { obj = JSON.parse(text); } catch { /* csv or garbage */ }
      if (obj && Array.isArray(obj.pids) && obj.pids.some((x) => x && x.pid && x.parameters)) return importWican(obj);
      if (obj && obj.format === 'autocan-custom-pids' && Array.isArray(obj.pids)) { obj.pids.forEach((x) => { pids = [...pids, { ...x, id: `cp${++n}` }]; }); return { format: 'autocan-eigen-waarden', added: obj.pids.length, skipped: [], notes: [] }; }
      if (!obj && /ModeAndPID/i.test(text)) { const rows = text.trim().split(/\r?\n/).slice(1); rows.forEach((r) => { const c = r.split(',').map((x) => x.replace(/^"|"$/g, '')); pids = [...pids, { id: `cp${++n}`, name: c[0], command: c[2], expression: c[3], unit: c[6], header: c[7] }]; }); return { format: 'torque-csv', added: rows.length, skipped: [], notes: [] }; }
      throw new HttpErr(400, 'bad_request', 'Dit bestand is geen bekend formaat. Verwacht: WiCAN-profiel, Car Scanner-profiel (.csp), OBDb-signalen, AutoCAN-export of autopakket.');
    }
    if (method === 'POST') { const x = { id: `cp${++n}`, ...body }; pids = [...pids, x]; return { added: [x], skipped: [] }; }
    if (method === 'DELETE' && seg[1]) { pids = pids.filter((x) => x.id !== decodeURIComponent(seg[1])); return { ok: true }; }
    return undefined;
  };
}
