// Measures how long the 3D car takes to load, step by step, on the graphics card of this computer (headless Chrome, a fresh browser per run).
// usage: node scripts/meet-3d.mjs [--runs=5] [folder ...]     prints the median per step in milliseconds; with more folders (an older version in a
// worktree) the runs take turns, so a busy computer slows them all alike
// "bare" is the floor: the same page with three.js, one box and the same renderer settings. No 3D car on three.js can be faster than that.
import { createRequire } from 'module';
import { spawn } from 'child_process';
import { resolve } from 'path';
const pw = createRequire((process.env.PLAYWRIGHT_ROOT || process.env.HOME + '/node_modules') + '/')('playwright-core');
const args = process.argv.slice(2), runs = Number((args.find((a) => a.startsWith('--runs=')) || '--runs=5').slice(7)), roots = args.filter((a) => !a.startsWith('--')).map((a) => resolve(a)); if (!roots.length) roots.push(resolve('.'));
const port = 20000 + Math.floor(Math.random() * 20000);
const servers = roots.map((r, i) => spawn('python3', ['-m', 'http.server', String(port + i), '--bind', '127.0.0.1', '-d', r], { stdio: 'ignore' }));
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const med = (a) => a.slice().sort((x, y) => x - y)[a.length >> 1];
await new Promise((r) => setTimeout(r, 700));
async function once(kind, i) {
  const base = `http://127.0.0.1:${port + i}`;
  const b = await pw.chromium.launch({ headless: true, executablePath: CHROME, args: ['--use-angle=' + (process.env.ANGLE || 'metal'), '--enable-gpu', '--ignore-gpu-blocklist'] });
  try {
    const p = await (await b.newContext({ viewport: { width: 1366, height: 900 }, deviceScaleFactor: 2 })).newPage();
    p.on('pageerror', (e) => console.error('page error', e.message));
    await p.goto(`${base}/tests/web/car3d_harness.html?only=none`); await p.waitForSelector('html[data-ready]');
    return await p.evaluate(kind === 'bare' ? BARE : CAR);
  } finally { await b.close(); }
}
const BARE = `(async () => {
  const t0 = performance.now(), T = await import('/autocan/web/vendor/three/three.module.min.js'), t1 = performance.now();
  const c = document.createElement('canvas'); document.body.append(c);
  const r = new T.WebGLRenderer({ canvas: c, antialias: true, alpha: true }); r.setPixelRatio(2); r.setSize(760, 428, false);
  const s = new T.Scene(), cam = new T.PerspectiveCamera(30, 1.7, 0.1, 50); cam.position.z = 5;
  s.add(new T.Mesh(new T.BoxGeometry(), new T.MeshStandardMaterial()), new T.DirectionalLight());
  r.render(s, cam); const gl = r.getContext(); gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));
  return { 'modules': t1 - t0, 'TOTAL first picture': performance.now() - t0 };
})()`;
const CAR = `(async () => {
  const el = document.createElement('div'); el.className = 'c3 c3--full'; el.innerHTML = '<div class="c3-stage"><div class="c3-overlay"></div></div>'; document.getElementById('app').append(el);
  let long = 0, sum = 0; new PerformanceObserver((l) => { for (const e of l.getEntries()) { long = Math.max(long, e.duration); sum += e.duration; } }).observe({ type: 'longtask' });
  const t0 = performance.now(), D3 = await import('/autocan/web/js/car3d-data.js').catch(() => null), files = D3 && D3.loadCarData();
  const M = await import('/autocan/web/js/car3d-scene.js'), t1 = performance.now(), out = { modules: t1 - t0 };
  if (files) files.masks.then(() => { out['files unpacked (from the start)'] = performance.now() - t0; });
  const mark = (k, t) => { out[k] = (out[k] || 0) + performance.now() - t; };
  let first = 0, full = 0; const D = M.Car3DScene.prototype.draw, P = M.Car3DScene.prototype;
  for (const k of ['theme', 'restyle']) { const f = P[k]; P[k] = function (...a) { const t = performance.now(); try { return f.apply(this, a); } finally { if (!first && k === 'theme') mark('  of which light (env)', t); } }; }
  const s = await new Promise((res) => {
    P.draw = function (...a) { const t = performance.now(); D.apply(this, a); const gl = this.renderer.getContext(); if (!first || !full) gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));
      if (!first) { mark('first frame (shaders + upload)', t); first = performance.now(); }
      if (!full && (!('interiorReady' in this) || this.interiorReady)) { full = performance.now(); res(this); } };
    const t = performance.now();
    const sc = new M.Car3DScene({ stage: el.firstChild, overlay: el.querySelector('.c3-overlay'), names: {}, onSelect() {}, onLost() {} });
    mark('build scene', t); if (sc.prepare) { const p = performance.now(); sc.prepare(files, null).then(() => mark('waiting for files + shaders', p)); }
  });
  out['TOTAL first picture'] = first - t0; out['TOTAL with interior'] = full - t0;
  s.interrupt(); await new Promise((r) => setTimeout(r, 900));
  out['longest block of the page'] = long;
  const gl = s.renderer.getContext(), px = new Uint8Array(4), n = 30; s.mirror = true; s.draw(); gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
  const f0 = performance.now(); for (let i = 0; i < n; i++) { s.draw(); gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px); } out['one frame'] = (performance.now() - f0) / n;
  s.renderer.info.autoReset = false; s.renderer.info.reset(); s.mirror = false; s.draw(); out['# triangles'] = s.renderer.info.render.triangles; out['# draw calls'] = s.renderer.info.render.calls;
  return out;
})()`;
try {
  const jobs = [['bare (floor)', 'bare', 0], ...roots.map((r, i) => [`car in ${r}`, 'car', i])], got = jobs.map(() => []);
  for (let n = 0; n < runs; n++) for (let j = 0; j < jobs.length; j++) got[j].push(await once(jobs[j][1], jobs[j][2]));
  jobs.forEach(([title], j) => {
    console.log(title);
    for (const k of Object.keys(got[j][0])) { const v = got[j].map((a) => a[k]).filter((x) => x !== undefined); console.log(`  ${k.padEnd(34)} ${k[0] === '#' ? med(v) : med(v).toFixed(1).padStart(8)}${k[0] === '#' ? '' : `   (${Math.min(...v).toFixed(0)}-${Math.max(...v).toFixed(0)})`}`); }
  });
} finally { for (const s of servers) s.kill(); }
