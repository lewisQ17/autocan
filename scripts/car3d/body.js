// Car3D, part 1: the shape of the car. Pure geometry, no scene, no DOM (except canvases for the decal masks).
// The body is ONE smooth loft: a cross-section ring per station along the car (x, front = +x, up = +y, right = +z), built from side profiles
// (roof line, shoulder line, floor line) and a plan-view taper. Windows, lamps, grille, trim, door seams and the wheel-arch holes are
// painted by the shader from four small mask textures (side / top / front / rear), see car3d-materials.js. Doors and the boot lid are
// separate patches cut from the SAME surface (surfaceZ / surfaceY), so they close flush and can swing on their hinges.
// A generic modern sports saloon with a fast tail: 4.30 x 1.82 x 1.43 m, wheelbase 2.68 m. No brand shapes.
import * as THREE from '../../autocan/web/vendor/three/three.module.min.js';

// ------------------------------------------------------------------ dimensions (metres)
// length 4.30 (nose 2.22, tail -2.08), width 1.82 without mirrors, height 1.43, wheelbase 2.68 (front axle 1.34), overhangs 0.88 / 0.74,
// wheels 0.70 m, track 1.56 m
export const DIM = {
  X0: -2.08, X1: 2.22,        // tail / nose
  W: 0.91,                    // half width of the body
  wheelR: 0.35, wheelX: [1.34, -1.34], wheelZ: 0.785, archR: 0.378, belt: 0.03,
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
// yTop: centre line (bonnet, windscreen, roof, rear window, ducktail). Long low bonnet to the cowl at x = 1.02, a fast windscreen, the roof
// peak just behind the driver, and one flowing line over the rear window into a short deck with a crisp lip.
export const yTop = pchip([[-2.08, 0.95], [-2.066, 1.026], [-2.03, 1.062], [-1.94, 1.066], [-1.8, 1.09], [-1.55, 1.186], [-1.25, 1.303], [-0.9, 1.392], [-0.5, 1.428], [-0.15, 1.432],
  [0.1, 1.418], [0.28, 1.378], [0.48, 1.292], [0.75, 1.142], [0.96, 1.022], [1.06, 0.982], [1.3, 0.95], [1.6, 0.9], [1.88, 0.838], [2.07, 0.778], [2.17, 0.73], [2.22, 0.67]]);
const yBot = pchip([[-2.08, 0.46], [-2.0, 0.34], [-1.82, 0.25], [-1.5, 0.2], [1.6, 0.2], [1.95, 0.215], [2.12, 0.255], [2.22, 0.32]]);
/** The shoulder / beltline at the side of the body (the fender top in front of the cowl). */
export const ySh = pchip([[-2.08, 0.885], [-1.95, 0.98], [-1.6, 1.012], [-1.2, 1.003], [-0.7, 0.98], [-0.2, 0.962], [0.4, 0.945], [1.0, 0.922], [1.34, 0.89], [1.7, 0.826], [1.95, 0.762], [2.12, 0.69], [2.22, 0.61]]);

// plan-view outline of nose and tail (cap: half width of the last ring of the loft; a shallow dome closes it): a superellipse corner of depth Lc plus a gentle convex bulge, so the bumper faces curve in plan
const NOSE = { Lc: 0.6, bulge: 0.13, n: 2.6, cap: 0.3 };
const TAIL = { Lc: 0.46, bulge: 0.075, n: 2.8, cap: 0.3 };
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
  return 0.03 * b;
}
/** The fenders swell over the wheels (more at the rear) and the doors draw in between them: x -> metres outward. */
const bump = (x, c, w) => Math.exp(-Math.pow((x - c) / w, 2));
const haunch = (x) => 0.016 * bump(x, -1.36, 0.48) + 0.01 * bump(x, 1.36, 0.42) - 0.014 * bump(x, 0.05, 0.75);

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
  // side: sill, a hollow above it that catches the light, a full flank, a crisp shoulder crease and the shelf under the windows
  const hu = haunch(x) * k, sc = tk * 0.95;
  const P = [
    [0, yB], [Math.max(W * 0.4, W - o(0.3)), yB + 0.003], [W - tk - o(0.12), yB + 0.014 * f], [W - tk * 0.7 - o(0.04), yB + 0.055 * f], [W - tk * 0.5 - o(0.01), yB + 0.125 * f],
    [W - sc - o(0.012) + hu * 0.4, yB + hb * 0.34], [W - sc * 0.35 - o(0.004) + hu * 0.8, yB + hb * 0.56], [W + hu, yS - 0.165 * f], [W - o(0.002) + hu, yS - 0.128 * f], [W - o(0.013) + hu, yS - 0.108 * f],
    [W - o(0.036) + hu * 0.8, yS - 0.055 * f], [W - o(0.058) + hu * 0.6, yS],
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
/** Fractional index in the ring at height y (side) or at |z| = z (top): where a panel point lies on the loft. */
function ringParam(x, y, z = null) {
  const r = ringHalf(x);
  if (z === null) {
    for (let i = 1; i < r.length; i++) if (y <= r[i][1]) return i - 1 + clamp((y - r[i - 1][1]) / Math.max(1e-6, r[i][1] - r[i - 1][1]), 0, 1);
    return r.length - 1;
  }
  let i0 = 0; for (let i = 0; i < r.length; i++) if (r[i][0] > r[i0][0]) i0 = i;
  for (let i = i0 + 1; i < r.length; i++) if (z >= r[i][0]) return i - 1 + clamp((z - r[i - 1][0]) / (r[i][0] - r[i - 1][0] || -1e-6), 0, 1);
  return r.length - 1;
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
let skin = null;
/** A coarser copy of the body for the inner shell. */
export const coarseBody = () => { const keep = skin, g = buildBodyGeometry(80); skin = keep; return g; };   // { stations, m, n }: the smooth normals of the loft, shared by the doors and the boot lid
export function buildBodyGeometry(N = 190) {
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
  // both ends are closed by a cap that leaves every point of the last section in the direction the loft had there and runs flat into the
  // middle, so nose and tail have no edge where the loft stops
  const all = Array.from(pos), STEPS = 10;
  const addCap = (ring, outX) => {
    const o = ring * M, before = (ring - outX * 5) * M; let yc = 0; for (let j = 0; j < M; j++) yc += pos[(o + j) * 3 + 1] / M;
    const c = [pos[o * 3] + outX * 0.03, yc, 0], quad = (p, q, r) => { if (outX > 0) idx.push(p, r, q); else idx.push(p, q, r); };
    const lead = [];
    for (let j = 0; j < M; j++) {
      const v = [0, 1, 2].map((k) => pos[(o + j) * 3 + k] - pos[(before + j) * 3 + k]), l = Math.hypot(...v) || 1;
      const d = Math.hypot(yc - pos[(o + j) * 3 + 1], pos[(o + j) * 3 + 2]);
      lead.push(v.map((q) => q / l * d));
    }
    const base = all.length / 3;
    let prev = o;
    for (let i = 1; i < STEPS; i++) {
      const t = i / STEPS, t2 = t * t, t3 = t2 * t, h0 = 2 * t3 - 3 * t2 + 1, h1 = t3 - 2 * t2 + t, h2 = 3 * t2 - 2 * t3, h3 = t3 - t2, start = all.length / 3;
      for (let j = 0; j < M; j++) {
        const p0 = [0, 1, 2].map((k) => pos[(o + j) * 3 + k]), end = [0, c[1] - p0[1], -p0[2]];
        for (let k = 0; k < 3; k++) all.push(h0 * p0[k] + h1 * lead[j][k] + h2 * c[k] + h3 * end[k]);
      }
      for (let j = 0; j < M; j++) { const k = (j + 1) % M; quad(prev + j, prev + k, start + j); quad(prev + k, start + k, start + j); }
      prev = start;
    }
    const mid = all.length / 3; all.push(...c);
    // even out the inner rings (the outer three keep the direction of the loft), so there is no star where the curves meet
    const at = (i, j, k) => all[(i >= STEPS ? mid : base + (i - 1) * M + (j + M) % M) * 3 + k];
    for (let round = 0; round < 90; round++) {
      for (let i = 4; i < STEPS; i++) for (let j = 0; j < M; j++) for (const k of [0, 1, 2]) all[(base + (i - 1) * M + j) * 3 + k] = (at(i - 1, j, k) + at(i + 1, j, k) + at(i, j - 1, k) + at(i, j + 1, k)) / 4;
      let x = 0; for (let j = 0; j < M; j++) x += at(STEPS - 1, j, 0) / M;
      all[mid * 3] = x;
    }
    for (let j = 0; j < M; j++) quad(prev + j, prev + (j + 1) % M, mid);
  };
  addCap(0, -1); addCap(N, 1);
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(all, 3));
  geo.setIndex(idx);
  geo.computeVertexNormals();
  skin = { stations, m, M, n: geo.getAttribute('normal').array };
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

/** Give a panel the normals of the body it was cut from, so the reflections run on across the seams. at(k) -> [x, ring parameter, side]. */
function skinNormals(g, at, inward = false) {
  if (!skin) return g;
  const { stations: S, m, M, n } = skin, N = S.length - 1, a = g.getAttribute('normal'), v = new THREE.Vector3(), w = inward ? -1 : 1;
  for (let k = 0; k < a.count; k++) {
    const [x, u, side] = at(k);
    const fi = clamp(Math.acos(clamp(1 - 2 * (x - DIM.X0) / (DIM.X1 - DIM.X0), -1, 1)) / Math.PI * N, 0, N - 1e-4), i = Math.floor(fi), s = fi - i;
    const j = Math.min(m - 2, Math.floor(u)), t = u - j;
    v.set(0, 0, 0);
    for (const [ii, jj, c] of [[i, j, (1 - s) * (1 - t)], [i + 1, j, s * (1 - t)], [i, j + 1, (1 - s) * t], [i + 1, j + 1, s * t]]) {
      const q = (ii * M + jj) * 3; v.x += n[q] * c; v.y += n[q + 1] * c; v.z += n[q + 2] * c;
    }
    v.normalize(); a.setXYZ(k, v.x * w, v.y * w, v.z * side * w);
  }
  return g;
}

/** A door panel as a patch of the body surface. shape = { xr(t), xf(t), y0, top(x) }; side = +1 right, -1 left. */
export function buildDoor(shape, side) {
  // the rows of the grid run along the lines of the loft (constant ring index), so the shoulder crease stays one clean line; at the bottom
  // and top they are cut off by the outline of the door
  const nu = 30, thick = 0.036, cols = [];
  const ringY = (x, u) => { const r = ringHalf(x), i = Math.min(r.length - 2, Math.floor(u)); return lerp(r[i][1], r[i + 1][1], u - i); };
  let lo = Infinity, hi = 0;
  for (let i = 0; i <= nu; i++) { const x = lerp(shape.xr(0.5), shape.xf(0.5), i / nu); lo = Math.min(lo, ringParam(x, shape.y0)); hi = Math.max(hi, ringParam(x, shape.top(x))); }
  lo = Math.floor(lo) - 1; const nv = Math.ceil(hi) + 1 - lo;
  for (let j = 0; j <= nv; j++) for (let i = 0; i <= nu; i++) {
    let x = lerp(shape.xr(0.5), shape.xf(0.5), i / nu), y = 0, u = lo + j;
    for (let q = 0; q < 4; q++) {
      const top = shape.top(x);
      u = clamp(lo + j, ringParam(x, shape.y0), ringParam(x, top)); y = clamp(ringY(x, u), shape.y0, top);
      if (q < 3) { const t = (y - shape.y0) / (top - shape.y0); x = lerp(shape.xr(t), shape.xf(t), i / nu); }
    }
    cols.push([x, y, u]);
  }
  const f = (s, t) => { const [x, y] = cols[Math.round(t * nv) * (nu + 1) + Math.round(s * nu)]; return [x, y, surfaceZ(x, y) * side]; };
  const dir = new THREE.Vector3(0, 0, side), at = (k) => [cols[k][0], cols[k][2], side];
  const outer = offsetAlongNormals(skinNormals(gridMesh(nu, nv, f, dir), at), 0.0015);
  const inner = offsetAlongNormals(skinNormals(gridMesh(nu, nv, f, dir, true), at, true), thick);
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
  const at = (k) => { const s = (k % (nu + 1)) / nu, t = Math.floor(k / (nu + 1)) / nv, x = lerp(shape.xf, shape.xr, s), z = shape.half(x) * (t * 2 - 1); return [x, ringParam(x, 0, Math.abs(z)), z < 0 ? -1 : 1]; };
  return { outer: offsetAlongNormals(skinNormals(gridMesh(nu, nv, f, up), at), 0.0015), inner: offsetAlongNormals(gridMesh(nu, nv, f, up, true), thick) };
}
