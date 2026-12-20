// Demo backend of Tunen > Checksums (autocan/tune/pro/checksums_routes.py). SIMULATED: it computes nothing over a real image; the
// report and the calculator return fixed example values, clearly labelled as demo. install(ctx) returns async route(method, p, seg,
// body, query); undefined = not mine. Chain it BEFORE mock_tune's route (that one answers every unknown /tune/* path with a 404).
export function install(ctx) {
  const { HttpErr } = ctx;
  const VW = 'https://github.com/bri3d/VW_Flash';
  const plugins = [
    { name: 'vwflash_simos18_1', families: ['simos18_1'], description: 'Demo: Simos18.1 CAL-blok (CRC32 + ECM3).', source: VW, licence: 'BSD-2-Clause', registered: true, can_fix: true },
    { name: 'vwflash_dq250_mqb', families: ['dq250_mqb'], description: 'Demo: DSG DQ250 (JAMCRC).', source: VW, licence: 'BSD-2-Clause', registered: true, can_fix: true },
    { name: 'motronic_bmw_173', families: ['bosch_motronic_173'], description: 'Demo: BMW DME 173.', source: 'https://github.com/matiss/motronic-checksum', licence: 'MIT', registered: true, can_fix: true },
    { name: 'medc17_rapport', families: ['bosch_med17', 'bosch_edc17'], description: 'Demo: alleen controle.', source: 'https://github.com/ConnorHowell/medc17-checksum-tool', licence: 'MIT', registered: false, can_fix: false },
  ];
  const coverage = [
    { family: 'mm10ja', name: 'Magneti Marelli MM10JA', checksum: 'nee', plugin: null, source: 'docs/research/tune-ecu.md', licence: null, notes_nl: 'Onbekend: niets openbaars gevonden. De schrijftool moet de checksum corrigeren.' },
    { family: 'simos18_1', name: 'Continental Simos18.1 / 18.6', checksum: 'ja', plugin: 'vwflash_simos18_1', source: VW, licence: 'BSD-2-Clause', notes_nl: 'Alleen het CAL-blok.' },
    { family: 'bosch_med17', name: 'Bosch MED17', checksum: 'alleen_controle', plugin: 'medc17_rapport', source: 'https://github.com/ConnorHowell/medc17-checksum-tool', licence: 'MIT', notes_nl: 'Rapport, geen correctie.' },
  ];
  const algos = [
    { id: 'crc32_ieee', label: 'CRC-32 (IEEE/zlib)', bits: 32, init: false },
    { id: 'crc32_msb', label: 'CRC-32 poly 0x04C11DB7, niet gespiegeld (Simos: begin 0)', bits: 32, init: true },
    { id: 'add16_le', label: 'Som van 16-bitwoorden, little-endian', bits: 16, init: true },
  ];
  const fixedOnce = new Set();
  const report = (image, plugin) => {
    const name = plugin || 'none';
    if (name === 'none') return { plugin: 'none', ok: false, checks: [], text: 'Demo: geen checksum-plug-in voor deze familie.', image, image_family: null, can_fix: false };
    const ok = fixedOnce.has(image);
    return { plugin: name, ok, image, image_family: null, can_fix: name !== 'medc17_rapport', source: VW, licence: 'BSD-2-Clause',
      text: ok ? 'Demo: alle checksums kloppen.' : 'Demo: niet bevestigd: CRC32 (CAL-kop 0x300): klopt niet.',
      checks: [{ name: 'CRC32 (CAL-kop 0x300)', area: '0x304', stored: '0x12345678', computed: ok ? '0x12345678' : '0x9ABCDEF0', ok, source: '' }] };
  };
  return async (method, p, seg, body) => {
    if (seg[0] !== 'tune' || seg[1] !== 'checksums') return undefined;
    const b = body || {};
    if (method === 'GET' && !seg[2]) return { plugins, coverage };
    if (method === 'GET' && seg[2] === 'algorithms') return { items: algos };
    if (method === 'POST' && seg[2] === 'report') {
      if (!b.image) throw new HttpErr(400, 'bad_request', 'Kies een beeld (ongeldige beeld-id).');
      return report(b.image, b.plugin);
    }
    if (method === 'POST' && seg[2] === 'calc') {
      if (!algos.some((a) => a.id === b.algorithm)) throw new HttpErr(400, 'bad_request', 'Onbekend algoritme.');
      const start = Number(b.start) || 0; const end = Number(b.end) || 0;
      if (!(end > start)) throw new HttpErr(400, 'bad_request', 'Het gebied ligt niet binnen het beeld.');
      return { algorithm: b.algorithm, start, end, bytes: end - start, value: 0xCAFE, hex: '0x0000CAFE', note: 'Demo: verzonnen waarde.' };
    }
    if (method === 'POST' && seg[2] === 'fix') {
      if (b.plugin === 'medc17_rapport' || !b.plugin) throw new HttpErr(400, 'bad_request', 'Voor deze keuze kan AutoCAN de checksum niet corrigeren (demo).');
      if (fixedOnce.has(b.image)) return { unchanged: true, image: { id: b.image }, report: report(b.image, b.plugin) };
      fixedOnce.add(b.image);
      return { unchanged: false, image: { id: b.image, parent: b.image }, report: report(b.image, b.plugin), changed_bytes: 4, spans: [[772, 776]], note: 'Demo: niets opgeslagen.' };
    }
    throw new HttpErr(404, 'bad_request', 'Onbekend API-pad.');
  };
}
export default install;
