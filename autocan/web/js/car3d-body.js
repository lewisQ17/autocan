// Car3D, part 1: the shape of the car. Pure geometry, no scene, no DOM (except canvases for the decal masks).
// The body is ONE smooth loft: a cross-section ring per station along the car (x, front = +x, up = +y, right = +z), built from side profiles
// (roof line, shoulder line, floor line) and a plan-view taper. Windows, lamps, grille, trim, door seams and the wheel-arch holes are
// painted by the shader from four small mask textures (side / top / front / rear), see car3d-materials.js. Doors and the boot lid are
// separate patches cut from the SAME surface (surfaceZ / surfaceY), so they close flush and can swing on their hinges.
// A generic modern C-segment 5-door hatchback / crossover: 4.30 x 1.82 x 1.46 m, wheelbase 2.68 m. No brand shapes.
import * as THREE from '../vendor/three/three.module.min.js';

// ------------------------------------------------------------------ dimensions (metres)
// length 4.30 (nose 2.22, tail -2.08), width 1.82 without mirrors, height 1.46, wheelbase 2.68 (front axle 1.34), overhangs 0.88 / 0.74,
// wheels 0.68 m, track 1.56 m
export const DIM = {
  X0: -2.08, X1: 2.22,        // tail / nose
  W: 0.91,                    // half width of the body
  wheelR: 0.34, wheelX: [1.34, -1.34], wheelZ: 0.78, archR: 0.37, belt: 0.03,
};
// decal mask frames: the shader and the canvas painter use the same numbers
export const MASK = { sx0: -2.3, sx1: 2.4, sy1: 1.6, tz: 1.1, fz: 1.0, fy1: 1.6, fx: 1.88, rx: -1.8 };   // fx / rx: in front of / behind these x the front / rear mask is used

// ------------------------------------------------------------------ small maths
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const smooth = (a, b, v) => { const t = clamp((v - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
const lerp = (a, b, t) => a + (b - a) * t;

/** Monotone cubic through [x, y] points (no overshoot, so the profiles never wobble). */
function pchip(pts) {
  const n = pts.length, xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const h = [], d = [], m = new Array(n);
  for (let i = 0; i < n - 1; i++) { h[i] = xs[i + 1] - xs[i]; d[i] = (ys[i + 1] - ys[i]) / h[i]; }
  m[0] = d[0]; m[n - 1] = d[n - 2];
  for (let i = 1; i < n - 1; i++) {
    if (d[i - 1] * d[i] <= 0) m[i] = 0;
    else { const w1 = 2 * h[i] + h[i - 1], w2 = h[i] + 2 * h[i - 1]; m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i]); }
  }
  return (x) => {
    if (x <= xs[0]) return ys[0] + m[0] * (x - xs[0]);
    if (x >= xs[n - 1]) return ys[n - 1] + m[n - 1] * (x - xs[n - 1]);
    let i = 0; while (x > xs[i + 1]) i++;
    const t = (x - xs[i]) / h[i], t2 = t * t, t3 = t2 * t;
    return (2 * t3 - 3 * t2 + 1) * ys[i] + (t3 - 2 * t2 + t) * h[i] * m[i] + (-2 * t3 + 3 * t2) * ys[i + 1] + (t3 - t2) * h[i] * m[i + 1];
  };
}

/** Centripetal Catmull-Rom through 2D points [z, y]; k samples per segment. */
function crSpline(P, k, lead, trail) {
  const n = P.length, out = [];
  const ext = [lead || [2 * P[0][0] - P[1][0], 2 * P[0][1] - P[1][1]], ...P, trail || [2 * P[n - 1][0] - P[n - 2][0], 2 * P[n - 1][1] - P[n - 2][1]]];
  const td = (a, b) => Math.max(1e-3, Math.pow(Math.hypot(a[0] - b[0], a[1] - b[1]), 0.5));
  for (let i = 0; i < n - 1; i++) {
    const p0 = ext[i], p1 = ext[i + 1], p2 = ext[i + 2], p3 = ext[i + 3];
    const t0 = 0, t1 = t0 + td(p0, p1), t2 = t1 + td(p1, p2), t3 = t2 + td(p2, p3);
    for (let j = 0; j < k; j++) {
      const t = lerp(t1, t2, j / k);
      const A = [0, 1].map((c) => lerp(p0[c], p1[c], (t - t0) / (t1 - t0)));
      const B = [0, 1].map((c) => lerp(p1[c], p2[c], (t - t1) / (t2 - t1)));
      const C = [0, 1].map((c) => lerp(p2[c], p3[c], (t - t2) / (t3 - t2)));
      const AB = [0, 1].map((c) => lerp(A[c], B[c], (t - t0) / (t2 - t0)));
      const BC = [0, 1].map((c) => lerp(B[c], C[c], (t - t1) / (t3 - t1)));
      out.push([0, 1].map((c) => lerp(AB[c], BC[c], (t - t1) / (t2 - t1))));
    }
  }
  out.push(P[n - 1].slice());
  return out;
}

// ------------------------------------------------------------------ side profiles
// yTop: centre line (bonnet, windscreen, roof, rear window, spoiler lip). Short bonnet, gentle rise to the cowl at x = 1.08, windscreen
// raked 60 degrees from the vertical (30 above the horizontal), roof peak at x = -0.3, long roof falling to a fast rear window,
// a small lip at the top of the tailgate.
export const yTop = pchip([[-2.08, 0.93], [-2.06, 1.035], [-2.0, 1.078], [-1.9, 1.118], [-1.75, 1.172], [-1.4, 1.29], [-1.05, 1.395], [-0.7, 1.446], [-0.3, 1.46],
  [0.05, 1.452], [0.3, 1.418], [0.5, 1.335], [0.7, 1.218], [0.9, 1.1], [1.08, 1.003], [1.2, 0.972], [1.45, 0.924], [1.8, 0.862], [2.08, 0.82], [2.17, 0.79], [2.22, 0.73]]);
const yBot = pchip([[-2.08, 0.46], [-2.0, 0.34], [-1.82, 0.25], [-1.5, 0.2], [1.6, 0.2], [1.95, 0.215], [2.12, 0.255], [2.22, 0.32]]);
/** The shoulder / beltline at the side of the body (the fender top in front of the cowl). */
export const ySh = pchip([[-2.08, 0.93], [-1.95, 1.03], [-1.5, 1.047], [-1.0, 1.024], [-0.3, 1.0], [0.4, 0.975], [1.08, 0.95], [1.5, 0.878], [1.9, 0.826], [2.12, 0.76], [2.22, 0.69]]);

// plan-view outline of nose and tail (cap: half width of the last ring of the loft; a shallow dome closes it): a superellipse corner of depth Lc plus a gentle convex bulge, so the bumper faces curve in plan
const NOSE = { Lc: 0.6, bulge: 0.13, n: 2.6, cap: 0.3 };
const TAIL = { Lc: 0.5, bulge: 0.07, n: 3.0, cap: 0.3 };
const outlineA = (u, c) => c.Lc * (1 - Math.pow(Math.max(0, 1 - Math.pow(u, c.n)), 1 / c.n)) + c.bulge * u * u;   // u = |z| / W: distance behind the tip
// the outline reaches its virtual tip a little beyond the last ring: the loft ends at x = X1 / X0 where the half width is `cap`
const TIP_N = DIM.X1 + outlineA(NOSE.cap / DIM.W, NOSE), TIP_T = DIM.X0 - outlineA(TAIL.cap / DIM.W, TAIL);
/** Plan-view half width: full along the cabin, rounded off at nose and tail. */
export function planW(x) {
  const d1 = TIP_N - x, d2 = x - TIP_T, c = d1 < d2 ? NOSE : TAIL, d = Math.min(d1, d2);
  if (d >= c.Lc + c.bulge) return DIM.W;
  if (d <= 0) return c.cap;
  let lo = 0, hi = 1;
  for (let i = 0; i < 26; i++) { const mid = (lo + hi) / 2; if (outlineA(mid, c) < d) lo = mid; else hi = mid; }
  return Math.max(c.cap, lo * DIM.W);
}
/** x of the nose / tail outline at |z| = z. */
export const noseX = (z) => TIP_N - outlineA(Math.min(1, z / DIM.W), NOSE);
export const tailX = (z) => TIP_T + outlineA(Math.min(1, z / DIM.W), TAIL);

/** How far the sill tucks in between the wheels (0 at the arches): the body reads as sculpted, with haunches over the wheels. */
function sillTuck(x) {
  let b = 1;
  for (const xw of DIM.wheelX) b = Math.min(b, smooth(DIM.archR - 0.02, DIM.archR + 0.32, Math.abs(x - xw)));
  return 0.034 * b;
}

/** Right half of the cross-section at x, from the floor centre up to the roof centre: array of [z, y] samples. */
const ringCache = new Map();
export function ringHalf(x) {
  const key = Math.round(x * 20000);
  const hit = ringCache.get(key);
  if (hit) return hit;
  const W = planW(x), yB = yBot(x), yS = ySh(x), yT = Math.max(yTop(x), yS + 0.03), H = yT - yS;
  const g = smooth(0.10, 0.30, H), k = Math.min(1, W / 0.6);
  const o = (d) => d * k;
  const hb = yS - yB, f = Math.min(1, hb / 0.78), tk = sillTuck(x) * k;
  const P = [
    [0, yB], [Math.max(W * 0.4, W - o(0.3)), yB + 0.003], [W - tk - o(0.12), yB + 0.014 * f], [W - tk - o(0.045), yB + 0.07 * f], [W - tk - o(0.008), yB + 0.17 * f],
    [W - o(0.002), yB + hb * 0.56], [W - o(0.004), yS - 0.165 * f], [W - o(0.016), yS - 0.135 * f], [W - o(0.036), yS - 0.07 * f], [W - o(0.054), yS],
  ];
  const hood = [[0.88 * W, yS + 0.12 * H], [0.66 * W, yS + 0.5 * H], [0.44 * W, yS + 0.8 * H], [0.22 * W, yS + 0.95 * H]];
  const house = [[0.86 * W, yS + 0.06], [0.755 * W, yT - 0.075], [0.6 * W, yT - 0.03], [0.3 * W, yT - 0.007]];
  for (let i = 0; i < 4; i++) P.push([lerp(hood[i][0], house[i][0], g), lerp(hood[i][1], house[i][1], g)]);
  P.push([0, yT]);
  // keep y rising along the ring (the lookups below depend on it)
  for (let i = 1; i < P.length; i++) if (P[i][1] <= P[i - 1][1]) P[i][1] = P[i - 1][1] + 0.0015;
  // a mirrored neighbour at both ends keeps the tangent level at the centre line
  const out = crSpline(P, 5, [-P[1][0], P[1][1]], [-P[P.length - 2][0], P[P.length - 2][1]]);
  ringCache.set(key, out);
  if (ringCache.size > 40000) ringCache.clear();
  return out;
}

/** z on the right side of the body at height y (y must be in the side/greenhouse part of the ring). */
export function surfaceZ(x, y) {
  const r = ringHalf(x);
  if (y <= r[0][1]) return r[0][0];
  for (let i = 1; i < r.length; i++) {
    if (y <= r[i][1]) { const t = (y - r[i - 1][1]) / Math.max(1e-6, r[i][1] - r[i - 1][1]); return lerp(r[i - 1][0], r[i][0], t); }
  }
  return r[r.length - 1][0];
}
/** y on the top of the body at |z| = z (the part of the ring from the widest point to the roof centre, z falling). */
export function surfaceY(x, z) {
  const r = ringHalf(x);
  let imax = 0; for (let i = 0; i < r.length; i++) if (r[i][0] > r[imax][0]) imax = i;
  if (z >= r[imax][0]) return r[imax][1];
  for (let i = imax + 1; i < r.length; i++) {
    if (z >= r[i][0]) { const t = (z - r[i - 1][0]) / (r[i][0] - r[i - 1][0] || -1e-6); return lerp(r[i - 1][1], r[i][1], clamp(t, 0, 1)); }
  }
  return r[r.length - 1][1];
}

// ------------------------------------------------------------------ the body loft
export function buildBodyGeometry(N = 230) {
  const stations = [];
  for (let i = 0; i <= N; i++) stations.push(DIM.X0 + (DIM.X1 - DIM.X0) * (0.5 - 0.5 * Math.cos(Math.PI * i / N)));
  const first = ringHalf(stations[0]), m = first.length, M = 2 * m - 2;
  const pos = new Float32Array((N + 1) * M * 3);
  let p = 0;
  for (const x of stations) {
    const h = ringHalf(x);
    // right side bottom -> top, then the left side top -> bottom (centre points are shared)
    for (let j = 0; j < m; j++) { pos[p++] = x; pos[p++] = h[j][1]; pos[p++] = h[j][0]; }
    for (let j = m - 2; j >= 1; j--) { pos[p++] = x; pos[p++] = h[j][1]; pos[p++] = -h[j][0]; }
  }
  const idx = [];
  for (let i = 0; i < N; i++) for (let j = 0; j < M; j++) {
    const a = i * M + j, b = i * M + (j + 1) % M, c = (i + 1) * M + j, d = (i + 1) * M + (j + 1) % M;
    idx.push(a, b, c, b, d, c);
  }
  // outward check on a roof triangle of a middle station (swap the winding of the whole skin if it points inward)
  {
    const i = N >> 1, j = m - 3, a = i * M + j, b = i * M + j + 1, c = (i + 1) * M + j;
    const g = (v, k) => pos[v * 3 + k];
    const e1 = [0, 1, 2].map((k) => g(b, k) - g(a, k)), e2 = [0, 1, 2].map((k) => g(c, k) - g(a, k));
    const ny = e1[2] * e2[0] - e1[0] * e2[2];
    if (ny < 0) { for (let t = 0; t < idx.length; t += 3) { const x = idx[t + 1]; idx[t + 1] = idx[t + 2]; idx[t + 2] = x; } }
  }
  // both ends are closed by a flat cap on the last ring (ear clipping: the ring is not star-shaped, a fan from the centre would poke out at the
  // shoulder crease); the cap shares the ring's vertices, so the normals blend smoothly into the skin
  const addCap = (ring, outX) => {
    const pts = [];
    for (let j = 0; j < M; j++) pts.push(new THREE.Vector2(pos[(ring * M + j) * 3 + 2], pos[(ring * M + j) * 3 + 1]));
    for (const [a, b, c] of THREE.ShapeUtils.triangulateShape(pts, [])) {
      const ay = pts[b].y - pts[a].y, az = pts[b].x - pts[a].x, by = pts[c].y - pts[a].y, bz = pts[c].x - pts[a].x;
      const nx = ay * bz - az * by;   // x component of (b - a) x (c - a), both vectors lying in the y-z plane
      const o = ring * M;
      if (nx * outX > 0) idx.push(o + a, o + b, o + c); else idx.push(o + a, o + c, o + b);
    }
  };
  addCap(0, -1); addCap(N, 1);
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setIndex(idx);
  geo.computeVertexNormals();
  return geo;
}

/** The inside of the car as one dark shell: the body pushed in a little along its normals, seen from inside. */
export function buildTubGeometry(body, inset = 0.05) {
  const g = body.clone(), p = g.getAttribute('position'), n = g.getAttribute('normal');
  for (let i = 0; i < p.count; i++) p.setXYZ(i, p.getX(i) - n.getX(i) * inset, p.getY(i) - n.getY(i) * inset, p.getZ(i) - n.getZ(i) * inset);
  return g;
}

// ------------------------------------------------------------------ panels cut from the body surface (doors, boot lid)
/** Grid of positions (nu+1)*(nv+1) from f(s, t) -> [x, y, z]; faces wound so that the normal points to `dir` (a THREE.Vector3). */
function gridMesh(nu, nv, f, dir, flip = false) {
  const pos = [];
  for (let j = 0; j <= nv; j++) for (let i = 0; i <= nu; i++) pos.push(...f(i / nu, j / nv));
  const mk = (rev) => {
    const idx = [];
    for (let j = 0; j < nv; j++) for (let i = 0; i < nu; i++) {
      const a = j * (nu + 1) + i, b = a + 1, c = a + nu + 1, d = c + 1;
      if (rev) idx.push(a, b, c, b, d, c); else idx.push(a, c, b, b, c, d);
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); g.computeVertexNormals();
    return g;
  };
  let g = mk(false);
  const k = ((nv >> 1) * (nu + 1) + (nu >> 1)), n = g.getAttribute('normal');
  if (n.getX(k) * dir.x + n.getY(k) * dir.y + n.getZ(k) * dir.z < 0) g = mk(true);
  if (flip) { const idx = g.index.array; for (let i = 0; i < idx.length; i += 3) { const t = idx[i + 1]; idx[i + 1] = idx[i + 2]; idx[i + 2] = t; } g.computeVertexNormals(); }
  return g;
}
const offsetAlongNormals = (g, d) => {
  const p = g.getAttribute('position'), n = g.getAttribute('normal');
  for (let i = 0; i < p.count; i++) p.setXYZ(i, p.getX(i) + n.getX(i) * d, p.getY(i) + n.getY(i) * d, p.getZ(i) + n.getZ(i) * d);
  return g;
};

/** A door panel as a patch of the body surface. shape = { xr(t), xf(t), y0, top(x) }; side = +1 right, -1 left. */
export function buildDoor(shape, side) {
  const nu = 48, nv = 80, thick = 0.045;
  const f = (s, t) => { const x = lerp(shape.xr(t), shape.xf(t), s); const y = lerp(shape.y0, shape.top(x), t); return [x, y, surfaceZ(x, y) * side]; };
  const dir = new THREE.Vector3(0, 0, side);
  const outer = offsetAlongNormals(gridMesh(nu, nv, f, dir), 0.0015);
  const inner = offsetAlongNormals(gridMesh(nu, nv, f, dir, true), thick);
  // rim: a strip between the outer and inner boundary loops
  const loop = [];
  for (let i = 0; i <= nu; i++) loop.push(i);
  for (let j = 1; j <= nv; j++) loop.push(j * (nu + 1) + nu);
  for (let i = nu - 1; i >= 0; i--) loop.push(nv * (nu + 1) + i);
  for (let j = nv - 1; j >= 1; j--) loop.push(j * (nu + 1));
  const sp = [], si = [], po = outer.getAttribute('position'), pi = inner.getAttribute('position');
  for (let q = 0; q < loop.length; q++) {
    const a = loop[q], b = loop[(q + 1) % loop.length], k = sp.length / 3;
    sp.push(po.getX(a), po.getY(a), po.getZ(a), po.getX(b), po.getY(b), po.getZ(b), pi.getX(a), pi.getY(a), pi.getZ(a), pi.getX(b), pi.getY(b), pi.getZ(b));
    si.push(k, k + 2, k + 1, k + 1, k + 2, k + 3);
  }
  const rim = new THREE.BufferGeometry();
  rim.setAttribute('position', new THREE.Float32BufferAttribute(sp, 3)); rim.setIndex(si); rim.computeVertexNormals();
  return { outer, inner, rim };
}

/** Boot lid: s from the hinge edge to the tail, t across the full width. shape = { xf, xr, half(x) }. */
export function buildBoot(shape) {
  const nu = 80, nv = 34, thick = 0.04;
  const f = (s, t) => { const x = lerp(shape.xf, shape.xr, s), z = shape.half(x) * (t * 2 - 1); return [x, surfaceY(x, Math.abs(z)), z]; };
  const up = new THREE.Vector3(0, 1, 0);
  return { outer: offsetAlongNormals(gridMesh(nu, nv, f, up), 0.0015), inner: offsetAlongNormals(gridMesh(nu, nv, f, up, true), thick) };
}
