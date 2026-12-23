// Daylight in the cabin: rays from every point, in worker threads of Node (see bake.mjs).
import { parentPort, workerData } from 'worker_threads';

// ------------------------------------------------------------------ ray tracing: closest hit in a bounding-box tree
function tracer(tris) {
  const n = tris.length / 9, order = new Uint32Array(n).map((_, i) => i), c = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) for (let k = 0; k < 3; k++) c[i * 3 + k] = (tris[i * 9 + k] + tris[i * 9 + 3 + k] + tris[i * 9 + 6 + k]) / 3;
  const box = [], kids = [], axes = [];
  const build = (a, b) => {
    const id = box.length / 6; axes.push(0); const lo = [9, 9, 9], hi = [-9, -9, -9]; box.push(0, 0, 0, 0, 0, 0); kids.push(0, 0);
    for (let i = a; i < b; i++) for (let v = 0; v < 9; v++) { const q = tris[order[i] * 9 + v], k = v % 3; if (q < lo[k]) lo[k] = q; if (q > hi[k]) hi[k] = q; }
    for (let k = 0; k < 3; k++) { box[id * 6 + k] = lo[k]; box[id * 6 + 3 + k] = hi[k]; }
    if (b - a <= 4) { kids[id * 2] = -a - 1; kids[id * 2 + 1] = b; return id; }
    const e = hi.map((h, k) => h - lo[k]), ax = e.indexOf(Math.max(...e)), s = order.slice(a, b).sort((p, q) => c[p * 3 + ax] - c[q * 3 + ax]); order.set(s, a);
    axes[id] = ax; // cut where the two boxes are cheapest to visit (surface area x number of faces)
    const N = b - a, L = new Float32Array(N); let m = (a + b) >> 1, best = Infinity;
    const grow = (x, i) => { for (let v = 0; v < 9; v++) { const q = tris[s[i] * 9 + v], k = v % 3; if (q < x[k]) x[k] = q; if (q > x[k + 3]) x[k + 3] = q; } const p = x[3] - x[0], q = x[4] - x[1], r = x[5] - x[2]; return p * q + q * r + r * p; };
    { const x = [9, 9, 9, -9, -9, -9]; for (let i = 0; i < N; i++) L[i] = grow(x, i); }
    { const x = [9, 9, 9, -9, -9, -9]; for (let i = N - 1; i > 0; i--) { const cost = grow(x, i) * (N - i) + L[i - 1] * i; if (cost < best) { best = cost; m = a + i; } } }
    const l = build(a, m), r = build(m, b); kids[id * 2] = l; kids[id * 2 + 1] = r; return id;
  };
  build(0, n);
  const BX = new Float32Array(box), K = new Int32Array(kids), st = new Int32Array(128);
  return (ox, oy, oz, dx, dy, dz, far) => {
    let best = far, sp = 0, far1 = 0; st[sp++] = 0; const ix = 1 / dx, iy = 1 / dy, iz = 1 / dz;
    while (sp) {
      const id = st[--sp], o = id * 6;
      const x1 = (BX[o] - ox) * ix, x2 = (BX[o + 3] - ox) * ix, y1 = (BX[o + 1] - oy) * iy, y2 = (BX[o + 4] - oy) * iy, z1 = (BX[o + 2] - oz) * iz, z2 = (BX[o + 5] - oz) * iz;
      const t0 = Math.max(Math.min(x1, x2), Math.min(y1, y2), Math.min(z1, z2), 0), t1 = Math.min(Math.max(x1, x2), Math.max(y1, y2), Math.max(z1, z2), best);
      if (t0 > t1) continue;
      if (K[id * 2] >= 0) { st[sp++] = K[id * 2 + 1 - (far1 = (axes[id] === 0 ? dx : axes[id] === 1 ? dy : dz) < 0 ? 1 : 0)]; st[sp++] = K[id * 2 + far1]; continue; }
      for (let i = -K[id * 2] - 1; i < K[id * 2 + 1]; i++) {
        const q = order[i] * 9, ax = tris[q], ay = tris[q + 1], az = tris[q + 2], e1x = tris[q + 3] - ax, e1y = tris[q + 4] - ay, e1z = tris[q + 5] - az, e2x = tris[q + 6] - ax, e2y = tris[q + 7] - ay, e2z = tris[q + 8] - az;
        const px = dy * e2z - dz * e2y, py = dz * e2x - dx * e2z, pz = dx * e2y - dy * e2x, det = e1x * px + e1y * py + e1z * pz; if (Math.abs(det) < 1e-14) continue;
        const inv = 1 / det, tx = ox - ax, ty = oy - ay, tz = oz - az, u = (tx * px + ty * py + tz * pz) * inv; if (u < 0 || u > 1) continue;
        const qx = ty * e1z - tz * e1y, qy = tz * e1x - tx * e1z, qz = tx * e1y - ty * e1x, v = (dx * qx + dy * qy + dz * qz) * inv; if (v < 0 || u + v > 1) continue;
        const t = (e2x * qx + e2y * qy + e2z * qz) * inv; if (t > 1e-4 && t < best) best = t;
      }
    }
    return best;
  };
}
/** Share of the daylight that reaches each point (x y z nx ny nz): open sky through the windows counts most, near surfaces darken. */
function daylight(hit, pts, rays) {
  const dirs = [], out = new Float32Array(pts.length / 6); for (let i = 0; i < rays; i++) { const y = 1 - 2 * (i + 0.5) / rays, r = Math.sqrt(1 - y * y), a = i * 2.399963; dirs.push([Math.cos(a) * r + 1e-6, y + 1e-6, Math.sin(a) * r + 1e-6]); }
  for (let i = 0; i < out.length; i++) {
    const [ox, oy, oz, nx, ny, nz] = pts.subarray(i * 6, i * 6 + 6); if (ox > 1.06 || ox < -1.98) { out[i] = 0.08; continue; }
    let sum = 0, tot = 0;
    for (const [dx, dy, dz] of dirs) { const c = dx * nx + dy * ny + dz * nz; if (c <= 0.02) continue; tot += c; const t = hit(ox, oy, oz, dx, dy, dz, 2.5); sum += c * (t >= 2.5 ? 0.75 + 0.45 * Math.max(0, dy) : 0.36 * Math.pow(Math.min(1, t / 0.55), 0.7)); }
    out[i] = Math.min(1, sum / tot * 1.5);
  }
  return out;
}

const { tris, pts, rays } = workerData;
parentPort.postMessage(daylight(tracer(tris), pts, rays));
