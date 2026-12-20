import { decodeChannel, playbackIndex, reportDiff, txLabel, pickRange, requestRate, seriesFromSamples, learnStage } from '../../autocan/web/js/screens/v6tools/model.js';
import { install } from '../../autocan/web/mock_v6_tools.js';

class HttpErr extends Error { constructor(s, c, m) { super(m); this.status = s; } }
const out = {};
out.decode = [
  decodeChannel({ scale: { start: 1, len: 2, signed: false, factor: 0.1, offset: 0 } }, '00012C'),
  decodeChannel({ scale: { start: 0, len: 1, signed: true, factor: 1, offset: -40 } }, 'FF'),
  decodeChannel({ scale: null }, '01ab'),
  decodeChannel({ scale: { start: 3, len: 2, signed: false, factor: 1, offset: 0 } }, '01'),
  decodeChannel({ scale: null }, 'zz'),
];
const smp = [{ t: 10 }, { t: 11 }, { t: 12 }];
out.play = [playbackIndex(smp, 9), playbackIndex(smp, 10), playbackIndex(smp, 11.5), playbackIndex(smp, 99), playbackIndex([], 1)];
const snap = (codes) => ({ modules: [{ dtcs: codes.map((code) => ({ code })) }] });
out.diff = [reportDiff(snap(['P1', 'P2']), snap(['P2', 'U3'])), reportDiff(snap(['P1']), null)];
out.tx = txLabel({ tx_id: 0x740, ext: false, service_nl: 'Routine', req_hex: '31 01 AA BB CC', blocked_reason_nl: null });
out.range = [pickRange(5, 2), pickRange(3, null), pickRange(null, null)];
out.rate = requestRate({ rate_hz: 5, channels: [{ source: 'did', module_key: 'a' }, { source: 'did', module_key: 'a' }, { source: 'did', module_key: 'b' }, { source: 'signal' }] });
out.series = seriesFromSamples({ channels: [{ id: 'c1', label_nl: 'x', unit: 'V' }] }, [{ t: 1, values: { c1: 2 } }, { t: 2, values: { c1: 'AB' } }])[0].pts;
out.stage = [learnStage({ status: { active: true } }), learnStage({ status: { active: false }, traceId: null }), learnStage({ status: {}, traceId: 'x', picked: { from: 1, to: 2 } })];

const ev = [];
const route = install({ HttpErr, now: () => 1.7e9 /* seconds, as mock.js passes it */, emit: (t, d) => ev.push([t, d]) });
const call = (m, p, body) => route(m, p, p.replace(/^\//, '').split('/'), body || {}, new URLSearchParams());
const names = [];
for (const [m, p, b] of [
  ['POST', '/v6/learn/tap/start', { tool_nl: 'AlfaOBD', label_nl: 'x' }], ['GET', '/v6/learn/tap/status'], ['POST', '/v6/learn/tap/mark', { label_nl: 'm' }],
  ['POST', '/v6/learn/tap/stop'], ['GET', '/v6/learn/traces'], ['GET', '/v6/learn/recipes'], ['GET', '/v6/replace/candidates'],
  ['GET', '/v6/reports'], ['GET', '/v6/displays'], ['GET', '/v6/displays/recordings']]) {
  const r = call(m, p, b); names.push(r !== undefined);
}
out.mockAnswers = names;
out.traceStarted = call('GET', '/v6/learn/traces').items.map((t) => t.started);
out.mockOther = route('GET', '/tune/x', ['tune', 'x'], {}, new URLSearchParams()) === undefined;
const tid = call('GET', '/v6/learn/traces').items[0].id;
out.draftBlocked = call('POST', `/v6/learn/traces/${tid}/draft`, { from_seq: 1, to_seq: 5, name_nl: 'abc', kind: 'actuator' }).problems_nl.length > 0;
out.draftOk = call('POST', `/v6/learn/traces/${tid}/draft`, { from_seq: 1, to_seq: 4, name_nl: 'abc', kind: 'actuator' }).problems_nl.length === 0;
let refused = false;
try { call('POST', '/v6/replace/7A0:7A8/snapshot', {}); } catch (e) { refused = true; }
out.rfhubRefused = refused;
console.log(JSON.stringify(out));
