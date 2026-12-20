// Loads every v6 screen module with its outside imports stubbed (stub_hooks.mjs), calls each screen once, and drives mock_v6.js.
import { register } from 'node:module';
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const here = path.dirname(new URL(import.meta.url).pathname);
register(pathToFileURL(path.join(here, 'stub_hooks.mjs')).href);
const web = path.resolve(here, '../../autocan/web');
const out = {};
const SCREENS = { 'topology.js': 'TopologyScreen', 'module.js': 'ModuleScreen', 'service.js': 'ServiceScreen' };
for (const [f, name] of Object.entries(SCREENS)) {
  const m = await import(pathToFileURL(path.join(web, 'js/screens/v6', f)).href);
  out[f] = [typeof m[name], m[name] && m[name].name];
  m[name]({ go() {} });   // one render with stub hooks: catches errors in the render path
}
const MOD = { key: 'k', name: 'Motor', short: 'ECM', role: 'ecm', tx_id: 0x7E0, rx_id: 0x7E8, critical: true, status: 'warn', dtc_count: 1,
  ident: [{ did: 0xF195, name: 'Softwareversie', value: '1' }], explain_nl: 'x' };
const TABS = { 'module-ident.js': 'IdentTab', 'module-dtc.js': 'DtcTab', 'module-live.js': 'LiveTab', 'module-actuators.js': 'ActuatorsTab', 'module-service.js': 'ServiceTab', 'module-coding.js': 'CodingTab' };
for (const [f, name] of Object.entries(TABS)) {
  const m = await import(pathToFileURL(path.join(web, 'js/screens/v6', f)).href);
  m[name]({ mod: MOD });
  m[name]({ mod: { ...MOD, critical: false, ident: [] } });
}
const wz = await import(pathToFileURL(path.join(web, 'js/screens/v6/wizard.js')).href);
wz.Wizard({ recipeId: 'r', ecuKey: 'k', runId: null });

// ---- mock
class HttpErr extends Error { constructor(status, code, msg) { super(msg); this.status = status; this.code = code; } }
const events = [];
const ctx = { S: {}, now: () => Date.now() / 1000, r1: (x, d = 1) => Number(x.toFixed(d)), car: {}, emit: (t, d) => events.push([t, d]), pushState() {},
  runJob: (kind, steps, done) => { setTimeout(done, 1); return { id: 'job-1', kind, state: 'running' }; }, wait: (ms) => new Promise((r) => setTimeout(r, ms)),
  HttpErr, need() {}, Q: {}, stepMs: 5 };
const mm = await import(pathToFileURL(path.join(web, 'mock_v6.js')).href);
out['mock_v6.js'] = typeof mm.install;
const route = mm.install(ctx);
const call = async (method, p, body = {}, query = new URLSearchParams()) => {
  const seg = p.split('/').filter(Boolean);
  try { return await route(method, '/' + seg.join('/'), seg, body, query); } catch (e) { if (e instanceof HttpErr) return { _err: e.status, msg: e.message }; throw e; }
};
const topo = await call('GET', '/v6/topology');
const checks = {};
checks.topology_modules = topo.modules.length;
checks.gateway_lock = topo.modules.some((m) => m.role === 'sgw' && m.status === 'lock');
const recs = (await call('GET', '/v6/recipes')).items;
const ok = recs.find((r) => r.status === 'klaar' && r.runnable);
const ecu = topo.modules.find((m) => m.role === ok.module.role).key;
const pf = await call('POST', '/v6/runs/preflight', { recipe_id: ok.id, ecu_key: ecu, params: {} });
let job = await call('POST', '/v6/runs', { recipe_id: ok.id, ecu_key: ecu, params: {}, run_token: pf.run_token, confirm: { approve: true, onbevestigd_ok: true } });
for (let i = 0; i < 400 && !['gelukt', 'niet_gelukt', 'niet_te_controleren', 'gestopt', 'fout'].includes(job.state); i++) {
  if (job.state === 'wacht_op_mens' && job.ask) await call('POST', `/v6/runs/${job.id}/answer`, { step_id: job.ask.step_id, answer: 'ok' });
  await ctx.wait(5);
  job = await call('GET', `/v6/runs/${job.id}`);
}
checks.run_final = job.state;
const job2 = await call('POST', '/v6/runs', { recipe_id: ok.id, ecu_key: ecu, params: {}, run_token: (await call('POST', '/v6/runs/preflight', { recipe_id: ok.id, ecu_key: ecu, params: {} })).run_token, confirm: { approve: true, onbevestigd_ok: true } });
checks.stop = (await call('POST', `/v6/runs/${job2.id}/stop`, { reason_nl: 'test' })).state;
const learn = recs.find((r) => r.status === 'leren_nodig');
const lk = topo.modules.find((m) => m.role === learn.module.role);
const pf2 = await call('POST', '/v6/runs/preflight', { recipe_id: learn.id, ecu_key: lk ? lk.key : ecu, params: {} });
checks.learn_blocked = pf2.ok === false && pf2.run_token === null;
const gw = topo.modules.find((m) => m.role === 'sgw');
const cl = await call('POST', `/v6/modules/${gw.key}/dtcs/clear`, {});
checks.clear_gateway_refused = cl._err === 403;
checks.unknown_path = (await call('GET', '/elders/iets')) ?? null;
checks.events = events.filter((e) => e[0] === 'service_run').length > 0;
out.mock_checks = checks;
console.log(JSON.stringify(out));
process.exit(0);
