// The part of the bake that runs in the browser (it needs a canvas for the masks): builds the car, merges it per material, traces how much
// daylight reaches every point of the cabin, and packs everything as typed arrays. See bake.mjs.
import * as THREE from '../../autocan/web/vendor/three/three.module.min.js';
import { mergeVertices } from '../../autocan/web/vendor/three/BufferGeometryUtils.js';
import * as B from './body.js';
import { buildCar } from './car.js';
import { makeDecals, WINDOWS } from './masks.js';

// kinds that belong to the cabin and get traced daylight
const CABIN = new Set(['pad', 'leather', 'perf', 'grip', 'soft', 'liner2', 'suede', 'carpet', 'mat', 'brushed', 'gloss', 'gap', 'glow', 'mesh', 'thread', 'white', 'red', 'belt', 'steel', 'mirror', 'lampc', 'cabin', 'inner', 'tub']);

function clean(geo, matrix, tol = 1e-5) {
  let g = geo.clone(); for (const k of Object.keys(g.attributes)) if (k !== 'position' && k !== 'normal') g.deleteAttribute(k);
  if (!g.index) g = mergeVertices(g, tol);
  g.applyMatrix4(matrix);
  const pos = g.getAttribute('position').array, nor = g.getAttribute('normal').array, src = g.index.array, idx = [], flip = matrix.determinant() < 0;
  // drop unused points and faces without a surface
  const map = new Map(), P = [], N = [], at = (i) => { let k = map.get(i); if (k === undefined) { k = map.size; map.set(i, k); P.push(pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]); N.push(nor[i * 3], nor[i * 3 + 1], nor[i * 3 + 2]); } return k; };
  const d = (a, b) => (pos[a * 3] - pos[b * 3]) ** 2 + (pos[a * 3 + 1] - pos[b * 3 + 1]) ** 2 + (pos[a * 3 + 2] - pos[b * 3 + 2]) ** 2;
  for (let i = 0; i < src.length; i += 3) { const [a, b, c] = [src[i], src[i + 1], src[i + 2]]; if (d(a, b) < 1e-14 || d(b, c) < 1e-14 || d(a, c) < 1e-14) continue; idx.push(at(a), at(flip ? c : b), at(flip ? b : c)); }
  return { P, N, idx };
}

const inside = (poly, x, y) => { let r = false; for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) { const [a, b] = poly[i], [c, d] = poly[j]; if ((b > y) !== (d > y) && x < (c - a) * (y - b) / (d - b) + a) r = !r; } return r; };

// ------------------------------------------------------------------ surface textures of the cabin: R G = slope of the leather grain, B = carpet pile, A = fine noise. 256 x 256, seamless
function grain() {
  const n = 256, cells = 22, rnd = (() => { let s = 7; return () => (s = (s * 16807) % 2147483647) / 2147483647; })(), pt = Array.from({ length: cells * cells }, () => [rnd(), rnd()]), h = new Float32Array(n * n), out = new Uint8Array(n * n * 4);
  const noise = Float32Array.from({ length: n * n }, rnd), at = (a, x, y) => a[((y + n) % n) * n + (x + n) % n];
  for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) {
    const fx = x / n * cells, fy = y / n * cells; let d1 = 9, d2 = 9;
    for (let j = -1; j <= 1; j++) for (let i = -1; i <= 1; i++) { const cx = Math.floor(fx) + i, cy = Math.floor(fy) + j, p = pt[((cy + cells) % cells) * cells + (cx + cells) % cells], d = Math.hypot(cx + p[0] - fx, cy + p[1] - fy); if (d < d1) { d2 = d1; d1 = d; } else if (d < d2) d2 = d; }
    h[y * n + x] = Math.min(1, (d2 - d1) * 2.6) ** 0.5;
  }
  const byte = (v) => Math.max(0, Math.min(255, Math.round(v)));
  for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) {
    const o = (y * n + x) * 4; let soft = 0; for (let j = -1; j <= 1; j++) for (let i = -1; i <= 1; i++) soft += at(noise, x + i, y + j) / 9;
    out[o] = byte(128 + 110 * (at(h, x - 1, y) - at(h, x + 1, y))); out[o + 1] = byte(128 + 110 * (at(h, x, y - 1) - at(h, x, y + 1))); out[o + 2] = byte(255 * (0.5 + (soft - 0.5) * 2.4)); out[o + 3] = byte(255 * at(noise, x, y));
  }
  return { w: n, h: n, data: out };
}

/** Store the difference with the element `step` places back (wraps round): small numbers, so gzip packs them far better. */
function delta(a, step) { const o = a.slice(); for (let i = a.length - 1; i >= step; i--) o[i] = a[i] - a[i - step]; return o; }

/** Half the size, each pixel the mean of four: the shader cuts the edges sharp again (car3d-materials.js), at a quarter of the memory. */
function halve({ data, width: W, height: H }) {
  const w = W >> 1, h = H >> 1, o = new Uint8Array(w * h * 4);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) for (let c = 0; c < 4; c++) { const p = (y * 2 * W + x * 2) * 4 + c; o[(y * w + x) * 4 + c] = (data[p] + data[p + 4] + data[p + W * 4] + data[p + W * 4 + 4] + 2) >> 2; }
  return { data: o, width: w, height: h };
}

export async function bake(trace = null) {
  const t0 = performance.now(), car = buildCar(), T = { build: performance.now() - t0 }, lap = (k) => { T[k] = performance.now() - t0; }; car.root.updateMatrixWorld(true);
  const names = new Map([[car.root, 'root']]);
  for (const [k, h] of Object.entries(car.hinges)) names.set(h.group, `hinge:${k}`);
  car.wheels.forEach((w, i) => { names.set(w.root, `wheel:${i}`); names.set(w.spin, `spin:${i}`); });
  const buckets = new Map();
  car.root.traverse((o) => {
    if (!o.isMesh) return;
    const desc = o.material.userData.desc; let up = o.parent; while (!names.has(up)) up = up.parent;
    const node = names.get(up);
    if (/^(wheel|spin):[1-3]/.test(node) && !(node === 'wheel:1' || node === 'wheel:2' || node === 'wheel:3')) return;                     // the four wheels share what turns; only the callipers differ
    const id = desc.tub ? 'tub' : desc.paint ? `paint:${desc.paint}` : `${desc.zone}/${desc.kind}`, key = `${node}|${id}`;
    if (!buckets.has(key)) buckets.set(key, { node, zone: o.userData.zone || null, kind: desc.tub ? 'tub' : desc.kind || null, paint: desc.paint || null, shell: !!o.userData.shell, up, P: [], N: [], idx: [], parts: 0 });
    const b = buckets.get(key), m = desc.paint || desc.kind === 'inner' ? o.matrixWorld : new THREE.Matrix4().copy(up.matrixWorld).invert().multiply(o.matrixWorld), g = clean(o.geometry, m), base = b.P.length / 3;
    for (const v of g.P) b.P.push(v); for (const v of g.N) b.N.push(v); 
    for (let i = 0; i < g.idx.length; i += 3) {
      const f = [g.idx[i], g.idx[i + 1], g.idx[i + 2]], mid = (k) => (g.P[f[0] * 3 + k] + g.P[f[1] * 3 + k] + g.P[f[2] * 3 + k]) / 3 + (desc.kind === 'liner' ? up.getWorldPosition(new THREE.Vector3()).getComponent(k) : 0);
      if (node.startsWith('hinge') && (desc.kind === 'inner' || desc.kind === 'liner') && mid(0) > 0.82 && mid(1) > 0.94) continue;   // the inside of the door's top corner would stick up behind the glass
      b.idx.push(f[0] + base, f[1] + base, f[2] + base);
    }
    b.parts++;
  });
  lap('merge');
  // ---- daylight: what blocks the light is the cabin and its shell without the windows
  const tris = [], win = [WINDOWS.front(), WINDOWS.rear()], top = car.root;
  const glass = (x, y, z) => { const a = Math.abs(z), roofEdge = B.yTop(x) - 0.16;
    if (y > B.ySh(x) - 0.02 && a > 0.55 && win.some((w) => inside(w, x, y))) return true;
    if (x > 0.25 && x < 0.97 && y > B.surfaceY(x, Math.min(a, 0.6)) - 0.12 && a < 0.62 && y > 0.94) return true;
    return x < -1.22 && x > -1.74 && y > B.surfaceY(x, Math.min(a, 0.5)) - 0.12 && a < 0.53 && y > 1.0; };
  const world = (b) => { const m = b.kind === 'inner' ? new THREE.Matrix4() : b.up.matrixWorld, v = new THREE.Vector3(), out = new Float32Array(b.P.length); for (let i = 0; i < b.P.length; i += 3) { v.set(b.P[i], b.P[i + 1], b.P[i + 2]).applyMatrix4(m); out[i] = v.x; out[i + 1] = v.y; out[i + 2] = v.z; } return out; };
  const skip = new Set(['inner', 'thread', 'white', 'glow']);
  for (const b of buckets.values()) if (CABIN.has(b.kind)) {
    b.W = world(b); if (skip.has(b.kind)) continue;
    for (let i = 0; i < b.idx.length; i += 3) { const t = [0, 1, 2].flatMap((k) => [...b.W.subarray(b.idx[i + k] * 3, b.idx[i + k] * 3 + 3)]);
      if (b.kind === 'tub' && glass((t[0] + t[3] + t[6]) / 3, (t[1] + t[4] + t[7]) / 3, (t[2] + t[5] + t[8]) / 3)) continue; tris.push(...t); }
  }
  lap('occluders'); let traced = 0; const jobs = [], seen = new Map(), points = [];
  for (const b of buckets.values()) if (b.W) {
    const n = b.P.length / 3, s = b.kind === 'tub' ? -1 : 1, v = new THREE.Vector3(), rot = new THREE.Matrix3().getNormalMatrix(b.up.matrixWorld), q = new Float32Array(n * 6);
    for (let i = 0; i < n; i++) { v.fromArray(b.N, i * 3).applyMatrix3(rot).normalize().multiplyScalar(s); q.set([b.W[i * 3] + v.x * 0.0025, b.W[i * 3 + 1] + v.y * 0.0025, b.W[i * 3 + 2] + v.z * 0.0025, v.x, v.y, v.z], i * 6); }
    // neighbours that look the same way share one trace (stitches, keys, slats)
    b.A = new Float32Array(n).fill(1); b.ref = new Uint32Array(n);
    for (let i = 0; i < n; i++) { const o = i * 6, key = [q[o], q[o + 1], q[o + 2]].map((v) => Math.round(v / 0.007)).join() + [q[o + 3], q[o + 4], q[o + 5]].map((v) => Math.round(v * 2.5)).join(); let k = seen.get(key); if (k === undefined) { k = seen.size; seen.set(key, k); for (let e = 0; e < 6; e++) points.push(q[o + e]); } b.ref[i] = k; }
    jobs.push(b);
  }
  traced = seen.size;
  const light = trace ? await trace(new Float32Array(tris), new Float32Array(points)) : null;
  if (light) for (const b of jobs) for (let i = 0; i < b.A.length; i++) b.A[i] = light[b.ref[i]];
  lap('trace');
  // ---- pack
  const chunks = [], meshes = []; let size = 0, nTri = 0, nVert = 0;
  const put = (arr) => { const u = new Uint8Array(arr.buffer, arr.byteOffset, arr.byteLength), off = size; chunks.push(u); size += u.length; while (size % 4) { chunks.push(new Uint8Array(1)); size++; } return off; };
  for (const b of buckets.values()) {
    const n = b.P.length / 3, flt = !!b.paint || b.kind === 'tub' || b.kind === 'inner', lo = [9, 9, 9], hi = [-9, -9, -9];
    for (let i = 0; i < b.P.length; i++) { const k = i % 3; lo[k] = Math.min(lo[k], b.P[i]); hi[k] = Math.max(hi[k], b.P[i]); }
    const c = flt ? b.up.getWorldPosition(new THREE.Vector3()).negate().toArray() : lo.map((l, k) => (l + hi[k]) / 2), half = flt ? 1 : Math.max(...lo.map((l, k) => (hi[k] - l) / 2));
    const prec = half > 0.5 ? 1 : half > 0.2 ? 2 : 8;
    const pos = new Int16Array(n * 4), nor = new Int16Array(n * 4);
    for (let i = 0; i < n; i++) { for (let k = 0; k < 3; k++) pos[i * 4 + k] = flt ? Math.round(b.P[i * 3 + k] * 1e4) : Math.max(-32760, Math.min(32760, Math.round((b.P[i * 3 + k] - c[k]) / half * 32767 / prec) * prec)); const l = Math.hypot(b.N[i * 3], b.N[i * 3 + 1], b.N[i * 3 + 2]) || 1; for (let k = 0; k < 3; k++) nor[i * 4 + k] = flt ? Math.round(b.N[i * 3 + k] / l * 32767) : Math.round(b.N[i * 3 + k] / l * 511) * 64; nor[i * 4 + 3] = Math.round((b.A ? b.A[i] : 1) * 255) * 128; }
    const wide = n > 65535, idx = wide ? new Uint32Array(b.idx) : new Uint16Array(b.idx);
    meshes.push({ node: b.node, zone: b.zone, kind: b.kind, paint: b.paint, shell: b.shell, n, i: b.idx.length, wide, flt, c: c.map((v) => +v.toFixed(6)), s: +half.toFixed(6), p: put(delta(pos, 4)), q: put(delta(nor, 4)), x: put(delta(idx, 1)) });
    nTri += b.idx.length / 3; nVert += n;
  }
  const g = grain(), grainOff = put(g.data);
  const round = (a) => a.map((v) => +v.toFixed(5));
  const head = { meshes, grain: { off: grainOff, w: g.w, h: g.h }, anchors: Object.fromEntries(Object.entries(car.anchors).map(([k, v]) => [k, round(v.toArray())])), screens: Object.fromEntries(Object.entries(car.screens).map(([k, s]) => [k, { p: round(s.p), q: round(s.q), w: s.w, h: s.h }])),
    hinges: Object.fromEntries(Object.entries(car.hinges).map(([k, h]) => [k, { p: round(h.group.position.toArray()), axis: h.axis, open: h.open }])), wheels: car.wheels.map((w) => ({ p: round(w.root.position.toArray()), left: w.left, front: w.front })) };
  const model = new Uint8Array(size); { let o = 0; for (const u of chunks) { model.set(u, o); o += u.length; } }
  const d = makeDecals(), masks = []; let mo = 0; const mk = [];
  for (const k of ['side', 'top', 'front', 'rear']) { const { data, width, height } = halve(d[k].image); masks.push({ k, w: width, h: height, off: mo }); mo += data.length; mk.push(data); }
  const maskBytes = new Uint8Array(mo); mk.forEach((u, i) => maskBytes.set(u, masks[i].off)); head.masks = masks;
  return { head, model, masks: maskBytes, info: { laps: T, occluders: tris.length / 9, triangles: nTri, vertices: nVert, meshes: meshes.length, traced, ms: Math.round(performance.now() - t0), perKind: Object.fromEntries([...buckets].map(([k, b]) => [k, b.idx.length / 3]).sort((a, b) => b[1] - a[1]).slice(0, 14)) } };
}
