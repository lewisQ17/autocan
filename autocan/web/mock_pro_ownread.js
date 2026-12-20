// Demo backend of the "Eigen leesmethode" screen (autocan/tune/pro/ownread_routes.py). Everything is SIMULATED and lives in memory:
// no key file is read, nothing is sent to a car. install(ctx) returns async route(method, p, seg, body, query) (undefined = not mine).
export function install(ctx) {
  const { HttpErr, now } = ctx;
  const NOTES = ['DEMO: met een eigen leesmethode lees je het geheugen van je eigen motor- of versnellingsbakcomputer, om te zien welke tabellen erin staan.',
    'De methode is alleen-lezen: AutoCAN schrijft, wist en herstart met een eigen leesmethode nooit.'];
  const CANNOT = ['AutoCAN bevat geen sleutels, sleutel-algoritmes of geheugenkaarten van echte motorcomputers en raadt ze niet.',
    'AutoCAN omzeilt geen Security Gateway en geen handtekening. Weigert de gateway, dan stopt het daar.',
    'Startonderbreker, sleutels, RF-hub, keyless en de comfortmodule (BCM) leest AutoCAN nooit met een eigen methode.'];
  const DENY = /immo|startonderbre|sleutel|key|rf ?hub|bcm|body|comfort/i;
  const configs = [];
  let job = { state: 'idle', config: null, name: null, phase: null, progress: 0, message: null, image: null, sha256: null };
  let polls = 0;
  const num = (v) => (typeof v === 'string' ? Number(v) : v);
  const bad = (m) => { throw new HttpErr(400, 'bad_request', m); };
  const status = () => ({ configs, job, user_plugins_enabled: true, keys_dir: '~/autocan/tune/plugins/keys', warning_nl: 'Dit is een demo: er wordt niets gelezen.',
    notes_nl: NOTES, cannot_nl: CANNOT, sgw: { present: false }, limits: { max_image: 16777216, max_chunk: 4093 },
    key_files: [{ file: 'mijn_motor.py', approved: true }, { file: 'nieuw.py', approved: false }] });
  const save = (b) => {
    if (!b.name || !String(b.name).trim()) bad('Geef de methode een naam.');
    if (DENY.test(b.name)) bad('Een startonderbreker-, sleutel-, RF-hub-, keyless- of comfortmodule (BCM) leest AutoCAN nooit met een eigen leesmethode.');
    if (!['motor', 'versnellingsbak'].includes(b.kind)) bad('Kies motorcomputer of versnellingsbakcomputer.');
    if (!(num(b.tx_id) > 0)) bad('Vul het adres van de computer in (bv. 0x7E0).');
    const size = num(b.image_size);
    if (!(size > 0)) bad('Vul de grootte van het geheugen in.');
    const id = b.id || `or_${Math.random().toString(16).slice(2, 14).padEnd(12, '0')}`;
    const c = { id, name: String(b.name).trim(), kind: b.kind, tx_id: num(b.tx_id), rx_id: b.rx_id == null || b.rx_id === '' ? null : num(b.rx_id), extended: !!b.extended,
      session: num(b.session) || 2, security_level: b.security_level == null || b.security_level === '' ? null : num(b.security_level), key_file: b.key_file || null,
      memory_base: num(b.memory_base) || 0, image_size: size, read_regions: b.read_regions || [[0, size - 1]], read_service: num(b.read_service) || 0x35,
      alfid: num(b.alfid) || 0x44, max_chunk: b.max_chunk == null ? null : num(b.max_chunk), created: now() };
    const i = configs.findIndex((x) => x.id === id);
    if (i >= 0) configs[i] = c; else configs.push(c);
    return c;
  };
  const need = (id) => { const c = configs.find((x) => x.id === id); if (!c) throw new HttpErr(404, 'not_found', 'Deze leesmethode bestaat niet (meer).'); return c; };
  return async (method, p, seg, body) => {
    if (seg[0] !== 'tune' || seg[1] !== 'pro' || seg[2] !== 'ownread') return undefined;
    const [, , , kind, id, sub] = seg;
    if (kind === 'status' && method === 'GET') return status();
    if (kind === 'job' && !id && method === 'GET') {
      if (job.state === 'running') {
        polls += 1; job = { ...job, progress: Math.min(1, polls / 3), phase: 'lezen', message: 'DEMO: lezen...' };
        if (polls >= 3) job = { ...job, state: 'done', progress: 1, message: 'Klaar (DEMO).', image: { id: 'ab'.repeat(32), label: `${job.name} (DEMO)`, size: 4096, source: 'autocan_read' }, sha256: 'ab'.repeat(32) };
      }
      return job;
    }
    if (kind === 'job' && id === 'cancel') { job = { ...job, state: 'cancelled', message: 'Afgebroken.' }; return job; }
    if (kind === 'configs' && !id && method === 'POST') return save(body || {});
    if (kind === 'configs' && id && !sub && method === 'DELETE') { need(id); configs.splice(configs.findIndex((x) => x.id === id), 1); return { ok: true }; }
    if (kind === 'configs' && sub === 'probe') { const c = need(id); return { config: c.id, outcome: 'doorgelaten', step: 'beveiliging', nrc: null, nrc_text: null, text: 'DEMO: de computer antwoordt en geeft een seed. Er is geen sleutel gestuurd.', sent: ['10 02', '27 01', '10 01'] }; }
    if (kind === 'configs' && sub === 'read') {
      const c = need(id); polls = 0;
      job = { state: 'running', config: c.id, name: c.name, phase: 'voorbereiden', progress: 0, message: 'DEMO: starten...', image: null, sha256: null };
      return job;
    }
    return undefined;
  };
}
