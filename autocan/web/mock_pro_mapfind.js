// Demo backend of Tunen > Kaarten zoeken (mapfind area of the pro round). SIMULATED: made-up candidates in a made-up image; nothing is
// searched, compared or stored. The real backend is autocan/tune/pro/mapfind_routes.py. install(ctx) returns
// async route(method, p, seg, body, query); undefined = not mine.
export function install(ctx) {
  const { HttpErr } = ctx;
  const axis = (address, values, dtype = 'u16', big = true) => ({ address, count: values.length, dtype, big_endian: big, values, count_word: false });
  const cand = (o) => ({ category: 'overig', role: null, group: null, origin: 'zoeken', column_major: false, smoothness: 0.8, score: 0.85,
    reasons: ['Gladheid van de waarden 80 %', 'Regelmaat van de as 100 %', 'Demo: verzonnen kaart.'], ...o, address_hex: `0x${o.address.toString(16).toUpperCase()}` });
  const rpm = [800, 1200, 1600, 2000, 2800, 3600, 4800, 6400], load = [10, 25, 40, 60, 80, 100];
  const ITEMS = [
    cand({ id: '2d-101c-u16be-6x8', kind: '2d', address: 0x101c, rows: 6, cols: 8, dtype: 'u16', big_endian: true, confidence: 'hoog', x_axis: axis(0x1000, rpm), y_axis: axis(0x1010, load), group: 'demo1' }),
    cand({ id: '2d-801c-u16be-6x8', kind: '2d', address: 0x801c, rows: 6, cols: 8, dtype: 'u16', big_endian: true, confidence: 'hoog', x_axis: axis(0x8000, rpm), y_axis: axis(0x8010, load), group: 'demo1' }),
    cand({ id: '2d-500e-u8be-6x8', kind: '2d', address: 0x500e, rows: 6, cols: 8, dtype: 'u8', big_endian: true, confidence: 'hoog', x_axis: axis(0x5000, [20, 40, 60, 80, 100, 120, 140, 160], 'u8'), y_axis: axis(0x5008, [5, 20, 35, 50, 65, 80], 'u8') }),
    cand({ id: '1d-3015-s16le-1x10', kind: '1d', address: 0x3015, rows: 1, cols: 10, dtype: 's16', big_endian: false, confidence: 'middel', score: 0.74, x_axis: axis(0x3001, [-400, -300, -200, -100, 0, 100, 200, 300, 400, 500], 's16', false) }),
  ];
  const raw = (c) => Array.from({ length: c.rows }, (_, r) => Array.from({ length: c.cols }, (_, k) => (c.dtype === 'u8' ? 30 + 4 * r + 3 * k : 1000 + 37 * r + 11 * k)));
  const summary = () => ({ count: ITEMS.length, size: 65536, by_confidence: { hoog: 3, middel: 1, laag: 0 }, by_kind: { '2d': 3, '1d': 1 },
    dtypes: [{ type: 'u16 big-endian', count: 2 }, { type: 'u8', count: 1 }, { type: 's16 little-endian', count: 1 }], dominant: 'u16 big-endian', groups: 1,
    note: 'Demo: verzonnen resultaat. Niet getest op een echte auto.' });
  const scanned = new Set();
  const need = (img) => { if (!img) throw new HttpErr(400, 'bad_request', 'Kies een beeld (ongeldige beeld-id).'); };
  const page = (image) => ({ image, summary: summary(), total: ITEMS.length, offset: 0, items: ITEMS });
  const FORBIDDEN = /kilometer|odometer|immo|wegfahr|vin\b|egr|dpf|adblue|lambda.?sonde|katalys/i;
  const exportDef = (b, human) => {
    const maps = Array.isArray(b && b.maps) ? b.maps : [];
    if (!maps.length) throw new HttpErr(400, 'bad_request', 'Kies minstens één gevonden kaart en geef ze een naam.');
    const warnings = [];
    const tables = maps.map((m) => {
      const c = ITEMS.find((x) => x.id === m.id);
      if (!c) throw new HttpErr(400, 'bad_request', 'Onbekende kaart; zoek opnieuw.');
      if (!String(m.name || '').trim()) throw new HttpErr(400, 'bad_request', `Geef de kaart op ${c.address_hex} een naam.`);
      if (FORBIDDEN.test(m.name)) throw new HttpErr(400, 'bad_request', `Kaart '${m.name}' valt onder een verboden categorie. AutoCAN neemt die niet op in een definitie.`);
      if (m.role && !human) warnings.push(`Kaart '${m.name}': een rol geeft alleen een mens; de rol is weggelaten.`);
      return { name: m.name, address: c.address, rows: c.rows, cols: c.cols, dtype: c.dtype, big_endian: c.big_endian, scale: m.scale || 'X', unit: m.unit || '', category: 'overig', role: human ? m.role || null : null, id: c.id };
    });
    const def = { format: 'autocan-caldef', version: 1, name: b.name || 'Gevonden kaarten (demo)', family: null, base_address: 0, image_size: 65536, ecu_match: {}, tables };
    return { def, warnings };
  };
  return async (method, p, seg, body, query) => {
    if (seg[0] !== 'tune' || seg[1] !== 'pro' || seg[2] !== 'mapfind') return undefined;
    const q = query || new URLSearchParams();
    const sub = seg[3];
    if (method === 'POST' && sub === 'scan') { need(body && body.image); scanned.add(body.image); return page(body.image); }
    if (method === 'GET' && sub === 'candidates') { if (!scanned.has(q.get('image'))) throw new HttpErr(400, 'bad_request', 'Zoek eerst kaarten in dit beeld.'); return page(q.get('image')); }
    if (method === 'GET' && sub === 'preview') {
      const c = ITEMS.find((x) => x.id === q.get('id'));
      if (!c) throw new HttpErr(400, 'bad_request', 'Onbekende kaart; zoek opnieuw.');
      return { id: c.id, raw: raw(c), x: c.x_axis ? c.x_axis.values : null, y: c.y_axis ? c.y_axis.values : null, candidate: c };
    }
    if (method === 'POST' && sub === 'compare') {
      need(body && body.a); need(body && body.b);
      scanned.add(body.a);
      const proposal = cand({ id: 'waarde-c100-u16be-1x1', kind: 'waarde', address: 0xc100, rows: 1, cols: 1, dtype: 'u16', big_endian: true, confidence: 'laag', score: 0.5, origin: 'vergelijken', reasons: ['Gewijzigd t.o.v. het origineel: 2 bytes vanaf 0xC100', 'Losse waarde', 'Demo: verzonnen.'] });
      if (!ITEMS.some((x) => x.id === proposal.id)) ITEMS.push(proposal);
      return { a: body.a, b: body.b, truncated: false, changed_bytes: 98, note: 'Alleen bytes die verschillen; wat de wijziging doet weet AutoCAN niet. (Demo)',
        regions: [{ start: 0x101c, end: 0x107c, size: 96, start_hex: '0x101C', candidates: ['2d-101c-u16be-6x8'], proposal: null },
          { start: 0xc100, end: 0xc102, size: 2, start_hex: '0xC100', candidates: [], proposal }] };
    }
    if (method === 'POST' && sub === 'export') { const { def, warnings } = exportDef(body, true); return { filename: 'autocan-kaarten-demo.json', text: JSON.stringify(def, null, 1), definition: def, warnings }; }
    if (method === 'POST' && sub === 'save') { const { def, warnings } = exportDef(body, true); return { def: { id: 'd'.repeat(64), name: 'autocan-kaarten-demo.json', fmt: 'json', tables: def.tables.length, warnings: ['Demo: niet echt bewaard.'] }, warnings }; }
    return undefined;
  };
}
