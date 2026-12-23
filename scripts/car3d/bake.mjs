// Bakes the 3D car: scripts/car3d/{body,masks,car,interior}.js -> autocan/web/assets/car3d-model.bin and car3d-masks.bin (gzip inside).
// The app then only loads finished data: nothing is modelled, painted or traced while the user waits. Run this after every change in this folder:
//   node scripts/car3d/bake.mjs            (needs playwright-core and Chrome; about half a minute)     --quick: coarse light; --dark: none (both for trying things out)
// Layout of a file: uint32 length of the JSON header, the header, padding to 4 bytes, the data. tests/web/test_web_car3d.py checks `src` against the sources.
import { createRequire } from 'module';
import { createServer } from 'http';
import { readFileSync, writeFileSync, mkdirSync } from 'fs';
import { createHash } from 'crypto';
import { gzipSync } from 'zlib';
import { Worker } from 'worker_threads';
import { availableParallelism } from 'os';
import { dirname, resolve, extname } from 'path';
import { fileURLToPath } from 'url';
const here = dirname(fileURLToPath(import.meta.url)), root = resolve(here, '../..'), out = resolve(root, 'autocan/web/assets');
const pw = createRequire((process.env.PLAYWRIGHT_ROOT || process.env.HOME + '/node_modules') + '/')('playwright-core');
export const SOURCES = ['bake-page.js', 'body.js', 'car.js', 'interior.js', 'masks.js', 'trace.js'];
const src = createHash('sha256'); for (const f of SOURCES) src.update(readFileSync(resolve(here, f)));
const got = {}, rays = process.argv.includes('--dark') ? 0 : process.argv.includes('--quick') ? 40 : 420;
/** Trace the points in worker threads (at most 6, so the computer stays usable). */
async function light() {
  const f32 = (b) => new Float32Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength)), tris = f32(got.tris), all = f32(got.points), n = all.length / 6, W = Math.max(1, Math.min(6, availableParallelism() - 2)), out = new Float32Array(n);
  await Promise.all(Array.from({ length: W }, (_, w) => new Promise((res, rej) => {
    const pts = new Float32Array(Math.ceil((n - w) / W) * 6); for (let i = w, o = 0; i < n; i += W, o += 6) pts.set(all.subarray(i * 6, i * 6 + 6), o);
    const k = new Worker(resolve(here, 'trace.js'), { workerData: { tris, pts, rays } }); k.on('error', rej); k.on('message', (a) => { for (let i = w, o = 0; i < n; i += W) out[i] = a[o++]; res(); });
  })));
  return Buffer.from(out.buffer);
}
const srv = createServer((q, r) => {
  const u = new URL(q.url, 'http://x');
  if (q.method === 'POST') { const c = []; q.on('data', (d) => c.push(d)); q.on('end', () => { got[u.pathname.slice(1)] = Buffer.concat(c); r.end(); }); return; }
  if (u.pathname === '/light') { light().then((b) => r.end(b), (e) => { console.error(e); r.statusCode = 500; r.end(); }); return; }
  if (u.pathname === '/favicon.ico') { r.end(); return; }
  if (u.pathname === '/') { r.setHeader('content-type', 'text/html'); r.end('<!doctype html>'); return; }
  try { r.setHeader('content-type', extname(u.pathname) === '.js' ? 'text/javascript' : 'application/octet-stream'); r.end(readFileSync(resolve(root, '.' + u.pathname))); } catch { r.statusCode = 404; r.end(); }
});
await new Promise((r) => srv.listen(0, '127.0.0.1', r));
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const b = await pw.chromium.launch({ headless: true, executablePath: CHROME });
try {
  const p = await b.newPage(); p.on('pageerror', (e) => console.error(e.message)); p.on('console', (m) => console.log(m.text()));
  await p.goto(`http://127.0.0.1:${srv.address().port}/`);
  const info = await p.evaluate(async (light) => {
    const m = await import('/scripts/car3d/bake-page.js'), send = (n, body) => fetch(n, { method: 'POST', body });
    const r = await m.bake(light && (async (tris, points) => { await send('/tris', tris); await send('/points', points); return new Float32Array(await (await fetch('/light')).arrayBuffer()); }));
    await send('/model', r.model); await send('/masks', r.masks); await send('/head', JSON.stringify(r.head)); return r.info; }, rays > 0);
  const head = JSON.parse(got.head), masks = head.masks; delete head.masks; head.src = src.digest('hex'); head.rays = rays;
  mkdirSync(out, { recursive: true });
  for (const [name, h, data] of [['car3d-model.bin', head, got.model], ['car3d-masks.bin', { masks }, got.masks]]) {
    let j = Buffer.from(JSON.stringify(h)); j = Buffer.concat([j, Buffer.alloc((4 - j.length % 4) % 4, 32)]); const n = Buffer.alloc(4); n.writeUInt32LE(j.length);
    const raw = Buffer.concat([n, j, data]), z = gzipSync(raw, { level: 9 }); writeFileSync(resolve(out, name), z); console.log(name, `${(z.length / 1024).toFixed(0)} KB (${(raw.length / 1048576).toFixed(1)} MB unpacked)`);
  }
  console.log(JSON.stringify(info, null, 1));
} finally { await b.close(); srv.close(); }
