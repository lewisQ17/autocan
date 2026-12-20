// Demo backend of Tunen > Bestanden (formats area of the pro round). SIMULATED: it only looks at the first line of a file to recognise Intel HEX
// or S-record, converts nothing and stores nothing. The real backend is autocan/tune/pro/formats_routes.py. install(ctx) returns
// async route(method, p, seg, body, query); undefined = not mine.
export function install(ctx) {
  const { HttpErr } = ctx;
  const hex64 = (s) => { let a = 2166136261, out = ''; for (let i = 0; i < 64; i++) { a = Math.imul(a ^ (s.charCodeAt(i % s.length) || 7) ^ i, 16777619) >>> 0; out += (a >>> 7 & 15).toString(16); } return out; };
  const kind = async (f) => {
    if (/\.(slave|kess3?|ktag)$/i.test(f.name)) throw new HttpErr(400, 'bad_request', 'Dit lijkt een bestand van een tuning-tool (bijvoorbeeld een slave-bestand van KESS of Autotuner). Zulke bestanden zijn versleuteld of in een eigen indeling en AutoCAN leest ze niet. Exporteer in die tool een onversleuteld origineel (.bin of .ori) en importeer dat.');
    const head = await f.slice(0, 64).text();
    return head.startsWith(':') ? 'ihex' : /^S[0-9]/i.test(head) ? 'srec' : 'bin';
  };
  return async (method, p, seg, body) => {
    if (seg[0] !== 'tune' || seg[1] !== 'formats') return undefined;
    if (method === 'GET' && !seg[2]) return { formats: [{ id: 'bin' }, { id: 'ihex' }, { id: 's19' }, { id: 's28' }, { id: 's37' }], notes: ['Demo: er wordt niets echt geconverteerd.'] };
    if (method === 'POST' && seg[2] === 'sniff') {
      const f = body instanceof FormData ? body.get('file') : null;
      if (!f) throw new HttpErr(400, 'bad_request', "Geen bestand ontvangen (veld 'file').");
      const format = await kind(f);
      return format === 'bin' ? { format, bytes: f.size, notes: [] }
        : { format, bytes: f.size, runs: 1, low: 0x80000000, high: 0x80000000 + f.size, start: null, header: '', gap_count: 0, gaps: [], filled_bytes: 0, image_size: f.size, notes: ['Demo: dit zijn verzonnen cijfers.'] };
    }
    if (method === 'POST' && seg[2] === 'import') {
      const f = body instanceof FormData ? body.get('file') : null;
      if (!f) throw new HttpErr(400, 'bad_request', "Geen bestand ontvangen (veld 'file').");
      const format = await kind(f);
      return { id: hex64(f.name + f.size), size: f.size, source: 'import', label: f.name, stock: false, note: 'Demo: niet echt ingelezen.', conversion: { format, base: 0, size: f.size, gaps: [], gap_count: 0, filled_bytes: 0 } };
    }
    if (method === 'POST' && seg[2] === 'split') {
      const items = (Array.isArray(body && body.regions) ? body.regions : []).map((r) => ({ name: r.name, start: r.start, size: r.size, sha256: hex64(`${r.name}${r.start}`) }));
      return { items, stored: false };
    }
    if (method === 'POST' && seg[2] === 'defs') throw new HttpErr(400, 'bad_request', 'Demo: definities samenvoegen kan alleen met de echte server.');
    throw new HttpErr(404, 'bad_request', 'Onbekend API-pad.');
  };
}
export default install;
