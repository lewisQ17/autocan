// Runs the pure logic of autocan/web/js/screens/v6/model.js in node and prints one JSON line for test_v6d_model.py.
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const here = path.dirname(new URL(import.meta.url).pathname);
const M = await import(pathToFileURL(path.resolve(here, '../../autocan/web/js/screens/v6/model.js')).href);
const out = {};

// ---- statusBits
out.bitsAF = M.statusBits(0xAF);
out.bitsNull = M.statusBits(null);
out.bitsUndef = M.statusBits(undefined);
out.bits0 = M.statusBits(0);

// ---- topologyLayout
const mk = (n, buses = [0, 1]) => Array.from({ length: n }, (_, i) => ({ key: `m${String(i).padStart(2, '0')}`, name: `Module ${i}`, short: `M${i}`, role: 'other', bus: buses[i % buses.length], tx_id: 0x700 + i }));
const gw = { key: 'sgw', name: 'Gateway', short: 'SGW', role: 'sgw', bus: 0, tx_id: 0x18DA10F1 };
const buses = [{ index: 0, name: 'CAN-C', bitrate: 500000 }, { index: 1, name: 'CAN-IHS', bitrate: 125000 }];
const L20 = M.topologyLayout([...mk(20), gw], buses);
const L20b = M.topologyLayout([...mk(20).reverse(), gw], buses);
out.l20 = L20;
out.l20same = JSON.stringify(L20) === JSON.stringify(L20b);
out.l0 = M.topologyLayout([], []);
out.lNoBuses = M.topologyLayout(mk(3, [0, 2]), []);
out.lNullBus = M.topologyLayout([{ key: 'x', name: 'X', short: 'X', role: 'other', bus: null }], buses);

// ---- wizardStage
const R = { id: 'r', params: [], runnable: true };
const Rp = { id: 'r', params: [{ name: 'c', label_nl: 'Code', type: 'hex', pattern: '^[0-9A-F]{4}$' }], runnable: true };
const ok = { ok: true, checks: [{ id: 'a', label_nl: 'A', state: 'ok' }, { id: 'b', label_nl: 'B', state: 'ok' }], run_token: 'tok', expires_in: 120, onbevestigd: false, needs_key_file: false };
const okOnb = { ...ok, onbevestigd: true };
const fout = { ...ok, ok: false, run_token: null, checks: [{ id: 'a', label_nl: 'A', state: 'ok' }, { id: 'b', label_nl: 'Accu', state: 'fout', detail_nl: 'te laag' }] };
const onbek = { ...ok, checks: [{ id: 'a', label_nl: 'Motor', state: 'onbekend' }] };
const noTok = { ...ok, run_token: null };
const ws = (...a) => M.wizardStage(...a);
out.wiz = {
  noRecipe: ws(null, null, null, {}),
  start: ws(R, null, null, {}),
  paramsAsked: ws(Rp, null, null, { step: 'parameters' }),
  paramsSkipped: ws(R, null, null, { step: 'parameters' }),
  controleNoPre: ws(R, null, null, { step: 'controle' }),
  okNoApprove: ws(R, ok, null, { step: 'controle' }),
  okApprove: ws(R, ok, null, { step: 'controle', approve: true }),
  onbNotConfirmed: ws(R, okOnb, null, { step: 'controle', approve: true }),
  onbConfirmed: ws(R, okOnb, null, { step: 'controle', approve: true, onbevestigd_ok: true }),
  fout: ws(R, fout, null, { step: 'controle', approve: true, onbevestigd_ok: true }),
  onbekend: ws(R, onbek, null, { step: 'controle', approve: true }),
  noToken: ws(R, noTok, null, { step: 'controle', approve: true }),
  notRunnable: ws({ ...R, runnable: false, why_not_nl: ['Leren nodig.'] }, ok, null, { step: 'controle', approve: true }),
  expired: ws(R, { ...ok, _at: 1000 }, null, { step: 'controle', approve: true, now: 1000 + 121 }),
  fresh: ws(R, { ...ok, _at: 1000 }, null, { step: 'controle', approve: true, now: 1000 + 30 }),
  badParam: ws(Rp, ok, null, { step: 'controle', approve: true, params: { c: 'zz' } }),
  goodParam: ws(Rp, ok, null, { step: 'controle', approve: true, params: { c: '12AB' } }),
  running: ws(R, ok, { state: 'loopt' }, { approve: true }),
  waiting: ws(R, ok, { state: 'wacht_op_mens' }, {}),
  done: Object.fromEntries(['gelukt', 'niet_gelukt', 'niet_te_controleren', 'gestopt', 'fout'].map((s) => [s, ws(R, ok, { state: s }, {})])),
};

// ---- runView
const run = (state, extra = {}) => ({ id: 'x', state, started: 1000, ended: null, deadline: 1100, step_index: 1, steps: [{ id: 's1', state: 'ok' }, { id: 's2', state: 'loopt' }, { id: 's3', state: 'wacht' }], verify: [], cleanup: { done: false, detail_nl: '' }, ...extra });
out.rv = {
  loopt: M.runView(run('loopt'), 1035),
  late: M.runView(run('loopt'), 1200),
  gelukt: M.runView(run('gelukt', { ended: 1050 }), 1060),
  others: Object.fromEntries(['wacht_op_mens', 'loopt', 'niet_gelukt', 'niet_te_controleren', 'gestopt', 'fout', 'raar', ''].map((s) => [s || 'leeg', M.runView(run(s), 1010)])),
  nullRun: M.runView(null, 1000),
  verifyAllOkButStopped: M.runView(run('gestopt', { verify: [{ text_nl: 'x', result: 'ok' }] }), 1010),
};

// ---- recipeBadge
out.badge = {
  klaar: M.recipeBadge({ status: 'klaar', confidence: 'bevestigd', source: 'bundled' }),
  onbevestigd: M.recipeBadge({ status: 'klaar', confidence: 'onbevestigd', source: 'bundled' }),
  leren: M.recipeBadge({ status: 'leren_nodig', confidence: 'onbevestigd', source: 'bundled' }),
  eigen: M.recipeBadge({ status: 'klaar', confidence: 'eigen', source: 'eigen', tested_by_owner: true }),
  eigenNew: M.recipeBadge({ status: 'klaar', confidence: 'eigen', source: 'eigen', tested_by_owner: false }),
  none: M.recipeBadge(null),
};

// ---- helpers
out.dids = [M.parseDidList('F190, 0xf18c  22 1234'), M.parseDidList('xyz,12345')];
out.paramProblems = [M.paramProblems(Rp, { c: '12ab' }), M.paramProblems(Rp, { c: '' }), M.paramProblems(R, {})];
out.match = M.moduleForRecipe({ module: { role: 'epb', names: ['EPB'] } }, [{ key: 'a', role: 'abs', name: 'ABS' }, { key: 'b', role: 'epb', name: 'Parkeerrem' }]);
out.noMatch = M.moduleForRecipe({ module: { role: 'camera', names: [] } }, [{ key: 'a', role: 'abs' }]);
out.clear = {
  lock: M.clearState({ status: 'lock' }, { dtcs: [{ code: 'P1' }] }),
  none: M.clearState({ status: 'warn' }, { dtcs: [] }),
  notRead: M.clearState({ status: 'warn' }, null),
  ok: M.clearState({ status: 'warn' }, { dtcs: [{ code: 'P1' }] }),
};
out.countdown = [M.fmtCountdown(65), M.fmtCountdown(0), M.fmtCountdown(3600 + 5), M.fmtCountdown(null)];
out.numeric = [M.didNumber({ text: '12,5' }), M.didNumber({ hex: '01F4' }), M.didNumber({ hex: '0102030405' }), M.didNumber({ text: 'abc', hex: null }), M.didNumber(null)];

// ---- identRows / identSummary: the real GET /api/v6/modules/{key} shape (ident object + identification list)
const REAL = { key: 'k', ident: { part: '50557123', hw: 'H1', sw: 'S2', supplier: 'Bosch' },
  identification: [{ did: 0xF187, name: 'Onderdeelnummer', value: '50557123' }, { did: 0xF195, name: 'Softwareversie', value: 'S2' }] };
out.identReal = M.identRows(REAL);
out.identOld = M.identRows({ ident: [{ did: 0xF195, name: 'Softwareversie', value: '1' }] });
out.identNone = M.identRows({ ident: { part: null } });
out.identNull = M.identRows(null);
out.identSummary = M.identSummary(REAL.ident);
out.identSummaryArr = M.identSummary([{ did: 1 }]);
// ---- autoAskClear: the wissen=1 handoff opens the confirm step once, only when clearing is allowed
out.autoAsk = [M.autoAskClear('1', { enabled: true }, false), M.autoAskClear('1', { enabled: false }, false),
  M.autoAskClear('1', { enabled: true }, true), M.autoAskClear(null, { enabled: true }, false), M.autoAskClear('0', { enabled: true }, false)];

console.log(JSON.stringify(out));
