// Demo backend for the v3 shell endpoints used by Thuis, Mijn scherm and global search. All data is invented and labelled as demo;
// installed by the demo backend only, nothing here runs in the real app.
export function installV3Shell({ S, now, r1, car, runJob, HttpErr, routeV2 }) {
  let probed = false;
  let PACKS = [];
  const ADVICE = {
    P0420: { drive: 'voorzichtig', why: 'Demo: de katalysator werkt minder goed. Doorrijden kan, maar laat het nakijken.', cost_hint: 'Demo: vaak meerdere honderden euro.', first_checks: ['uitlaatlek vóór de achterste sonde', 'andere motorcodes eerst oplossen'], related: ['P0128'] },
    P0128: { drive: 'ja', why: 'Demo: de motor wordt te traag warm. Rijden kan.', first_checks: ['thermostaat'], related: [] },
    C0040: { drive: 'voorzichtig', why: 'Demo: ABS en stabiliteitscontrole kunnen uit staan. Rij rustig en laat het nakijken.', first_checks: ['sensor rechtsvoor en bedrading'], related: [] },
    U0101: { drive: 'voorzichtig', why: 'Demo: communicatiefout, vaak eenmalig.', first_checks: ['accu'], related: [] },
    P0300: { drive: 'nee', why: 'Demo: bij overslaande cilinders kan de katalysator schade oplopen.', first_checks: ['bougies en bobines'], related: ['P0301'] },
    P0301: { drive: 'nee', why: 'Demo: bij overslaande cilinder kan de katalysator schade oplopen.', first_checks: ['bougie en bobine cilinder 1'], related: ['P0300'] },
  };
  const MFR = [
    ['olie_kwaliteit', 'Oliekwaliteit', 'Oil quality', 'Motor', '%', 'ECM', 'Olie', 0.6, (c) => r1(84 - (c.oil - 55) * 0.05, 0)],
    ['dpf_soot', 'Roetfilter vulling', 'DPF soot load', 'Uitlaat', '%', 'ECM', 'Uitlaat', 0.4, (c) => r1(31 + c.load / 30, 0)],
    ['bak_temp', 'Temperatuur automaatbak', 'Transmission temperature', 'Aandrijving', '°C', 'TCM', 'Bak', 0.5, (c) => r1(c.coolant - 4, 0)],
    ['ptf_batt_soh', 'Accu gezondheid', 'Battery state of health', 'Elektrisch', '%', 'BCM', 'Accu', 0.3, () => null],
  ];
  const mfrSignals = (t) => {
    const c = car(t), out = {};
    for (const [id, nl, , , unit, , , , fn] of MFR) {
      const v = fn(c);
      if (v != null) out[`mfr.${id}`] = { v, u: unit, src: 'mfr', label: nl, t };
    }
    return out;
  };
  return async function routeShell(method, p, seg, body, query) {
    if (method === 'GET' && p === '/signals') {
      const base = (await routeV2(method, p, seg, body, query)) || { values: {} };
      return S.conn.state === 'connected' ? { values: { ...base.values, ...mfrSignals(now()) } } : base;
    }
    if (method === 'GET' && p === '/vehicle/profile') {
      if (S.conn.state !== 'connected') throw new HttpErr(409, 'no_car', 'Nog geen auto verbonden.');
      return { make: 'Alfa Romeo', model: 'Giulia', year: 2019, engine: '2.0 (demo)', source_chain: [{ name: 'Demo-profiel', kind: 'sae', commands: 18 }], dbc: null, notes: ['Demo: voorbeeldprofiel, geen echte auto.'] };
    }
    if (method === 'POST' && p === '/vehicle/probe') {
      if (S.conn.state !== 'connected') throw new HttpErr(409, 'not_connected', 'Geen adapter verbonden.');
      probed = true;
      return runJob('probe', ['Standaardwaarden proberen', 'Waarden van de fabrikant proberen'], () => {});
    }
    if (method === 'GET' && p === '/packs') return { packs: PACKS };
    if (method === 'POST' && p === '/packs/upload') { const pk = { id: 'demo-pakket', name: 'Demo-pakket', matches: 'ja' }; PACKS = [pk]; return pk; }
    if (method === 'DELETE' && seg[0] === 'packs' && seg[1]) { PACKS = PACKS.filter((x) => x.id !== decodeURIComponent(seg[1])); return { ok: true }; }
    if (method === 'GET' && p === '/vehicle/values') {
      if (S.conn.state !== 'connected') return { items: [] };
      const c = car(now());
      return { items: MFR.map(([id, label_nl, label_en, group, unit, ecu, , confidence, fn]) => {
        const v = fn(c);
        return { key: `mfr.${id}`, label_nl, label_en, ecu, unit, value: v, group, source: 'demo', confidence, available: probed ? v != null : null };
      }) };
    }
    if (method === 'GET' && seg[0] === 'dtc' && seg[2] === 'advice' && seg[1]) {
      const a = ADVICE[decodeURIComponent(seg[1]).toUpperCase()];
      if (!a) throw new HttpErr(404, 'no_data', 'Geen advies gevonden voor deze code.');
      return a;
    }
    if (method === 'GET' && p === '/functions') {
      return { car: 'Demo', items: [
        { id: 'demo-spiegels', name_nl: 'Spiegels omlaag bij achteruit', what_nl: 'Demo: spiegels kantelen bij achteruitrijden.', category: 'Comfort', state: 'onbekend', how_known: 'demo', can_apply: 'nee', tool: null, hardware_needed: null, risk: 'laag', safety_relevant: false, confidence: 0.2, sources: [], steps_nl: [], recipe: null },
      ] };
    }
    if (method === 'POST' && p === '/export') return new Response('demo-export', { headers: { 'Content-Type': 'application/zip', 'Content-Disposition': 'attachment; filename="autocan-demo.zip"' } });
    return undefined;
  };
}
