// The status bar, as data (pure, tested in node). Only what the server says: a missing field becomes 'onbekend', never a made-up number.
import { t } from '../i18n.js';
import { decSep } from '../i18n-data.js';
// statusSegments(status from GET /api/v6/status | null, appState | null) -> [{id, label, value, mark}]

const nl = (v, d = 1) => Number(v).toFixed(d).replace('.', decSep());
const isNum = (v) => typeof v === 'number' && Number.isFinite(v);

/** VIN for a screen: brand code and the last six characters, the rest hidden (ZAR********123456 -> ZAR********23456 style). */
export function maskVin(vin) {
  const v = String(vin || '').trim();
  if (v.length < 10) return v ? '*'.repeat(v.length) : null;
  return `${v.slice(0, 3)}${'*'.repeat(v.length - 9)}${v.slice(-6)}`;
}

function fromApp(app) {
  if (!app) return null;
  const conn = app.conn || {};
  const mon = app.monitor || {};
  const sgw = app.sgw && app.sgw.state ? app.sgw.state : null;
  const st = app.settings || {};
  return {
    session: undefined,
    bus: [],
    sgw: sgw ? { state: sgw, label_nl: null } : null,
    battery_v: app.vehicle && isNum(app.vehicle.battery_v) ? app.vehicle.battery_v : undefined,   // measured at the last scan
    adapter: conn.state === 'connected' && conn.adapter ? { name: conn.adapter.name || null, wired: null } : conn.state ? null : undefined,
    estop: !!(app.scripts && app.scripts.estop),
    mode: st.allow_write || st.allow_send ? 'schrijven aan' : 'alleen-lezen',
    fps: mon.running && isNum(mon.fps) ? mon.fps : undefined,
    run: null,
  };
}

const SGW_TEXT = { aanwezig: 'vergrendeld', waarschijnlijk: 'waarschijnlijk aanwezig', afwezig: 'niet aanwezig', omzeild: 'bypass-kabel' };
const SGW_MARK = { aanwezig: 'lock', waarschijnlijk: 'lock', afwezig: 'ok', omzeild: 'ok' };

export function statusSegments(status, appState) {
  const s = status && typeof status === 'object' ? status : fromApp(appState);
  const segs = [];
  if (!s) {
    for (const [id, label] of [['adapter', t('Adapter')], ['bus', t('Bus')], ['fps', t('Verkeer')], ['accu', t('Accu')], ['sessie', t('Sessie')], ['sgw', t('SGW')], ['modus', t('Modus')], ['noodstop', t('Noodstop')]]) {
      segs.push({ id, label, value: t('onbekend'), mark: 'unknown' });
    }
    return segs;
  }
  // adapter
  const ad = s.adapter;
  if (ad === undefined) segs.push({ id: 'adapter', label: t('Adapter'), value: t('onbekend'), mark: 'unknown' });
  else if (ad === null) segs.push({ id: 'adapter', label: t('Adapter'), value: t('niet verbonden'), mark: 'err' });
  else {
    const how = ad.wired === true ? t('kabel') : ad.wired === false ? t('draadloos') : null;
    segs.push({ id: 'adapter', label: t('Adapter'), value: [ad.name || t('onbekend'), how].filter(Boolean).join(' · '), mark: 'ok' });
  }
  // bus
  const bus = Array.isArray(s.bus) && s.bus.length ? s.bus[0] : null;
  if (!bus) segs.push({ id: 'bus', label: t('Bus'), value: t('onbekend'), mark: null });
  else {
    const rate = isNum(bus.bitrate) ? `${Math.round(bus.bitrate / 1000)} kbit/s` : t('snelheid onbekend');
    const load = isNum(bus.load_pct) ? ` · last ${Math.round(bus.load_pct)} %` : '';
    segs.push({ id: 'bus', label: bus.name || 'Bus', value: `${rate}${load}`, mark: null });
  }
  // frames per second
  const fps = bus && isNum(bus.fps) ? bus.fps : isNum(s.fps) ? s.fps : null;
  segs.push({ id: 'fps', label: t('Verkeer'), value: fps == null ? t('onbekend') : t('{n} fr/s', { n: Math.round(fps) }), mark: null });
  // battery
  const v = s.battery_v;
  segs.push(isNum(v)
    ? { id: 'accu', label: t('Accu'), value: `${nl(v, 1)} V`, mark: v < 12.0 ? 'warn' : null }
    : { id: 'accu', label: t('Accu'), value: t('onbekend'), mark: 'unknown' });
  // diagnostic session
  if (s.session === undefined) segs.push({ id: 'sessie', label: t('Sessie'), value: t('onbekend'), mark: null });
  else if (s.session === null) segs.push({ id: 'sessie', label: t('Sessie'), value: t('geen'), mark: null });
  else {
    const k = isNum(s.session.kind) ? ` 10 ${s.session.kind.toString(16).toUpperCase().padStart(2, '0')}` : '';
    segs.push({ id: 'sessie', label: t('Sessie'), value: `${s.session.label_nl || t('open')}${k}`, mark: 'run' });
  }
  // security gateway
  const g = s.sgw;
  if (!g || !g.state) segs.push({ id: 'sgw', label: t('SGW'), value: (g && g.label_nl) || t('onbekend'), mark: 'unknown' });
  else segs.push({ id: 'sgw', label: t('SGW'), value: g.label_nl || t(SGW_TEXT[g.state] || g.state), mark: SGW_MARK[g.state] || 'unknown' });
  // mode
  segs.push({ id: 'modus', label: t('Modus'), value: s.mode === 'schrijven aan' || s.mode === 'alleen-lezen' ? t(s.mode) : t('onbekend'), mark: s.mode === 'schrijven aan' ? 'warn' : null });
  // emergency stop
  segs.push(typeof s.estop === 'boolean'
    ? { id: 'noodstop', label: t('Noodstop'), value: s.estop ? t('actief') : t('uit'), mark: s.estop ? 'err' : null }
    : { id: 'noodstop', label: t('Noodstop'), value: t('onbekend'), mark: 'unknown' });
  // a service function that runs now
  if (s.run && s.run.state) segs.push({ id: 'run', label: t('Functie'), value: `${s.run.recipe_name_nl || s.run.recipe_id || ''} · ${t(s.run.state.replace(/_/g, ' '))}`, mark: s.run.state === 'loopt' ? 'run' : null });
  return segs;
}
