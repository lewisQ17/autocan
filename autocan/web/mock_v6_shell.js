// Demo backend of the v6 workbench shell (docs/V6.md): GET /api/v6/status and GET /api/v6/udslog, plus a few 'uds' lines on the
// WebSocket. Everything is SIMULATED; nothing is sent to a car. install(ctx) returns route(method, p, seg, body, query) (undefined = not mine).
export function install(ctx) {
  const { S, now, emit } = ctx;
  const LOG = [];
  let seq = 0;
  const add = (e) => {
    const entry = { seq: ++seq, t: now(), rx_id: null, ext: false, bus: 0, note_nl: null, source: 'module', ecu_key: null, ...e };
    LOG.push(entry);
    if (LOG.length > 2000) LOG.shift();
    emit('uds', entry);
    return entry;
  };
  const SAMPLE = [
    { dir: 'tx', tx_id: 0x7e0, hex: '22 F1 90', service_nl: 'Gegevens lezen: chassisnummer', ecu_key: 'ecm' },
    { dir: 'rx', tx_id: 0x7e0, rx_id: 0x7e8, hex: '62 F1 90 5A 41 52 …', service_nl: 'Antwoord: chassisnummer', note_nl: 'deels verborgen', ecu_key: 'ecm' },
    { dir: 'tx', tx_id: 0x7e0, hex: '19 02 FF', service_nl: 'Foutcodes lezen, alle statussen', ecu_key: 'ecm' },
    { dir: 'rx', tx_id: 0x7e0, rx_id: 0x7e8, hex: '59 02 FF 04 20 00 2F', service_nl: 'Antwoord: 1 foutcode', ecu_key: 'ecm' },
    { dir: 'tx', tx_id: 0x18dac0f1, ext: true, hex: '2E F1 8C xx', service_nl: 'Gegevens schrijven', ecu_key: 'sgw', source: 'console' },
    { dir: 'nrc', tx_id: 0x18dac0f1, rx_id: 0x18daf1c0, ext: true, hex: '7F 2E 33', service_nl: 'Geweigerd: beveiligde toegang vereist (NRC 0x33)', ecu_key: 'sgw', source: 'console' },
  ];
  const base = now() - 40;
  SAMPLE.forEach((e, i) => { LOG.push({ seq: ++seq, t: base + i * 0.4, rx_id: null, ext: false, bus: 0, note_nl: null, source: 'module', ecu_key: null, ...e }); });
  // a calm trickle of tester-present lines while the demo is open
  setInterval(() => {
    if (!S.vehicle) return;
    add({ dir: 'tx', tx_id: 0x7e0, hex: '3E 80', service_nl: 'Sessie openhouden (tester aanwezig)', ecu_key: 'ecm' });
  }, 7000);

  const status = () => {
    const connected = S.conn && S.conn.state === 'connected';
    return {
      session: null,
      bus: connected ? [{ index: 0, name: 'CAN-C', bitrate: S.settings.default_bus_bitrate || null, load_pct: S.monitor.running ? 23 : null, fps: S.monitor.running ? 707 : null }] : [],
      sgw: { state: S.sgw && S.sgw.state === 'omzeild' ? 'omzeild' : 'aanwezig', label_nl: S.sgw && S.sgw.state === 'omzeild' ? 'bypass-kabel' : 'vergrendeld' },
      battery_v: S.vehicle && typeof S.vehicle.battery_v === 'number' ? S.vehicle.battery_v : null,
      adapter: connected && S.conn.adapter ? { name: S.conn.adapter.name, wired: true } : null,
      estop: !!(S.scripts && S.scripts.estop),
      mode: S.settings.allow_write || S.settings.allow_send ? 'schrijven aan' : 'alleen-lezen',
      run: null,
    };
  };

  return (method, p, seg, body, query) => {
    if (method === 'GET' && p === '/v6/status') return status();
    if (method === 'GET' && p === '/v6/udslog') {
      const since = Number((query && (query.get ? query.get('since') : query.since)) || 0);
      return { entries: LOG.filter((e) => e.seq > since), seq };
    }
    return undefined;
  };
}
