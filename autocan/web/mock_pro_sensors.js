// Demo backend of Tunen > Sensoren and Tunen > Dyno (autocan/tune/pro/sensors_routes.py and dyno_routes.py). SIMULATED, in memory:
// a made-up wideband reading and a made-up virtual pull; nothing is read from a real sensor or car. install(ctx) returns
// async route(method, p, seg, body, query) (undefined = not mine). Chain it BEFORE mock_tune's route.
export function install(ctx) {
  const { HttpErr, now } = ctx;
  const PROTOCOLS = [
    { id: 'aem_xseries', naam: 'AEM X-Series (AEMnet, CAN)', status: 'ingebouwd', bron: '', uitleg_nl: '29-bit id 0x180, 500 kbit/s. Vlaggen worden niet gelezen.' },
    { id: 'can_fields', naam: 'Eigen CAN-bericht (zelf beschreven)', status: 'ingebouwd', bron: '', uitleg_nl: 'Je geeft id, byte-positie, breedte, volgorde en schaal.' },
    { id: 'dbc_analog', naam: '0-5 V via CAN-module en eigen DBC', status: 'ingebouwd', bron: '', uitleg_nl: 'Twee ijkpunten rekenen volt om naar lambda of EGT.' },
    { id: 'serial_frame', naam: 'Eigen serieel frame (zelf beschreven)', status: 'ingebouwd', bron: '', uitleg_nl: 'Sync, lengte, controlesom en velden beschrijf je zelf.' },
    { id: 'spartan3_can', naam: '14Point7 Spartan 3 (CAN)', status: 'ingebouwd', bron: 'https://cdn.shopify.com/s/files/1/0189/1312/files/Spartan_3_User_Manual_05f586d2-18ff-4d86-b72b-8c1d7818e26d.pdf', uitleg_nl: '11-bit id 0x400, 500 kbit/s. Statusbyte niet vrijgegeven, niet gebruikt.' },
    { id: 'innovate_isp2', naam: 'Innovate ISP2 (LC-1, LC-2, LM-1, meerkanaals, serieel)', status: 'ingebouwd', bron: 'https://web.archive.org/web/2015/http://www.innovatemotorsports.com/support/downloads/Seriallog-2.pdf', uitleg_nl: '19200 baud, 8N1. AutoCAN luistert alleen en stuurt nooit een commando. Foutcodes als getal (betekenis niet gedocumenteerd). ISP1 niet ondersteund.' },
    { id: 'innovate_mts', naam: 'Innovate MTS / ISP1 (zonder koptwoord)', status: 'onbekend', bron: '', uitleg_nl: 'Geen ingebouwde decoder voor de oude stroom zonder koptwoord (ISP1).' },
    { id: 'spartan_serial', naam: '14Point7 Spartan (serieel/USB)', status: 'onbekend', bron: '', uitleg_nl: 'Geen ingebouwde decoder: geen meetstroom en geen baud-snelheid gedocumenteerd.' },
  ];
  let channels = [];
  const view = () => ({ channels: channels.map((c, i) => ({ ...c, ok: 120 + i, rejected: 0, bad_frames: 0, age_s: 0.1, ...(c.type === 'spartan3_can' || c.type === 'innovate_isp2' ? { state: 'ok', state_nl: 'Meet' } : {}), last: { ext_lambda: 0.87, ext_afr: 12.79 } })), protocols: PROTOCOLS, keys: ['ext_afr', 'ext_lambda'], uitleg_nl: 'Simulatie.', now: now() });
  const rows = Array.from({ length: 17 }, (_, i) => { const rpm = 2000 + i * 250, kw = 40 + 70 * Math.sin(Math.min(1, (rpm - 1800) / 4200) * Math.PI * 0.6); return { rpm, kw_wheel: +(kw * 0.85).toFixed(1), kw_engine: +kw.toFixed(1), nm: Math.round((kw * 9549) / rpm), kw_wheel_corr: +(kw * 0.85).toFixed(1), kw_engine_corr: +kw.toFixed(1), nm_corr: Math.round((kw * 9549) / rpm), n: 5 }; });
  const run = { curve: rows, peak: { kw_engine: 110, kw_engine_corr: 110, pk_corr: 150, rpm: 5500, nm_peak_corr: 300 }, correction: { std: 'none', cf: 1, env: null }, gear: 3, gears_seen: [], quality: 'matig', warnings_nl: ['Demo: verzonnen run.'], samples: 120, duration_s: 12, hz: 10, source: 'demo', label_nl: 'Schatting, geen meting' };
  let sheets = [];
  let runs = [];
  let nid = 0;
  const hid = () => (++nid).toString(16).padStart(10, '0');
  return async (method, p, seg, body, query) => {
    if (seg[0] !== 'tune' || seg[1] !== 'pro') return undefined;
    if (seg[2] === 'sensors') {
      if (method === 'GET' && !seg[3]) return view();
      if (method === 'GET' && seg[3] === 'protocols') return { items: PROTOCOLS };
      if (method === 'GET' && seg[3] === 'log_columns') return { extra: { ext_lambda: 'ext_lambda', ext_afr: 'ext_afr' }, units: { ext_lambda: '', ext_afr: '' } };
      if (method === 'PUT') {
        const list = (body && body.channels) || [];
        for (const c of list) if (c.type === 'innovate_mts' || c.type === 'spartan_serial') throw new HttpErr(400, 'bad_request', 'Onbekend type. Innovate MTS en de seriele Spartan zijn niet ingebouwd (formaat onbekend).');
        channels = list; return view();
      }
      if (method === 'POST') return { ...view(), can_monitor: false };
    }
    if (seg[2] === 'dyno') {
      if (method === 'GET' && seg[3] === 'correction') return { std: query.std || 'j1349', cf: 1.02, warnings_nl: ['Demo.'] };
      if (method === 'POST' && seg[3] === 'analyze') {
        if (!body.log) throw new HttpErr(400, 'bad_request', 'Kies een log.');
        if (body.save) { const k = runs.length; const rec = { ...run, id: hid(), t: now(), name: String(body.name || '').slice(0, 60), peak: { ...run.peak, kw_engine_corr: run.peak.kw_engine_corr * (k % 2 ? 1.1 : 1) } }; runs.push(rec); return rec; }
        return run;
      }
      if (method === 'POST' && seg[3] === 'average') {
        const a = runs.find((r) => r.id === body.a), b = runs.find((r) => r.id === body.b);
        if (!a || !b) throw new HttpErr(404, 'not_found', 'Deze run bestaat niet (meer).');
        const spread = Math.abs(a.peak.kw_engine_corr - b.peak.kw_engine_corr) / Math.max(a.peak.kw_engine_corr, b.peak.kw_engine_corr);
        const kw = (a.peak.kw_engine_corr + b.peak.kw_engine_corr) / 2;
        return { ...a, peak: { ...a.peak, kw_engine_corr: kw, pk_corr: Math.round(kw / 0.7355) }, source: 'gemiddelde van 2 runs', spread: +spread.toFixed(3),
          warnings_nl: [`De pieken van de twee runs verschillen ${Math.round(spread * 100)} %.`, ...(spread > 0.08 ? ['Dat is veel: wind, helling of een afwijkende run speelt mee.'] : []), 'Demo: verzonnen runs.'] };
      }
      if (seg[3] === 'runs') {
        if (method === 'GET' && !seg[4]) return { items: runs.map((r) => ({ id: r.id, t: r.t, name: r.name, peak: r.peak, quality: r.quality, source: r.source })) };
        if (method === 'DELETE' && seg[4]) { if (!runs.some((r) => r.id === seg[4])) throw new HttpErr(404, 'not_found', 'Deze run bestaat niet (meer).'); runs = runs.filter((r) => r.id !== seg[4]); return { ok: true }; }
      }
      if (method === 'POST' && seg[3] === 'roadload') return { crr: 0.011, cda_m2: 0.64, points: 40, warnings_nl: [], label_nl: 'Schatting uit uitrollen' };
      if (seg[3] === 'sheets') {
        if (method === 'GET' && !seg[4]) return { items: sheets };
        if (method === 'POST' && !seg[4]) { const s = { id: hid(), name: 'demoblad', points: 17, peak_kw: 104, basis: 'wiel', std: 'onbekend', notes_nl: [] }; sheets.push(s); return s; }
        if (method === 'DELETE' && seg[4]) { if (!sheets.some((x) => x.id === seg[4])) throw new HttpErr(404, 'not_found', 'Dit blad bestaat niet (meer).'); sheets = sheets.filter((x) => x.id !== seg[4]); return { ok: true }; }
      }
      if (method === 'POST' && seg[3] === 'overlay') {
        const r = rows.map((x) => ({ rpm: x.rpm, sheet_kw: +(x.kw_wheel * 1.03).toFixed(1), virtual_kw: x.kw_wheel, delta_pct: -2.9, sheet_nm: null, virtual_nm: x.nm }));
        return { rows: r, mean_delta_pct: -2.9, basis: body.basis || 'wiel', corrected: false, warnings_nl: [], text_nl: 'Gemiddeld ligt de virtuele curve 2,9 % onder het dynoblad (demo).', label_nl: 'Schatting naast een meting' };
      }
    }
    return undefined;
  };
}
export default install;
