// The cabin of the 3D car, modelled in code: dashboard, twin-dial binnacle, centre screen, vents, console, steering wheel, sport seats, rear
// bench, door cards, belts, pedals, carpets, visors and mirror. Runs only while baking (scripts/car3d/bake.mjs); the browser gets the result.
// Car frame: x forward, y up, z right, metres. Left-hand drive. A generic cabin, no brand shapes.
import * as THREE from '../../autocan/web/vendor/three/three.module.min.js';
import { RoundedBoxGeometry } from '../../autocan/web/vendor/three/RoundedBoxGeometry.js';
import * as B from './body.js';

const V = (p) => new THREE.Vector3(...p);
const lerp = (a, b, t) => a + (b - a) * t;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const smooth = (a, b, v) => { const t = clamp((v - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
const bump = (x, c, w) => Math.exp(-(((x - c) / w) ** 2));
const RB = (w, h, d, r = 0.01, s = 2) => new RoundedBoxGeometry(w, h, d, s, Math.min(r, w / 2.01, h / 2.01, d / 2.01));
const CYL = (r, l, seg = 32, r2 = r) => new THREE.CylinderGeometry(r2, r, l, seg);
const curve = (pts, closed = false) => new THREE.CatmullRomCurve3(pts.map(V), closed, 'centripetal');
const tube = (pts, r, seg = 48, closed = false, rad = 8) => new THREE.TubeGeometry(curve(pts, closed), seg, r, rad, closed);
const DRIVER = -0.38;

/** Surface from a grid f(i, j) -> [x, y, z]; closedJ joins the last column to the first. pick(i, j) sorts the faces into named parts that keep shared, smooth normals. */
function sheet(ni, nj, f, { closedJ = false, pick = null, flip = false, face = null } = {}) {
  const pos = [], cols = closedJ ? nj : nj + 1, parts = {};
  for (let i = 0; i <= ni; i++) for (let j = 0; j < cols; j++) pos.push(...f(i, j));
  if (closedJ) {                                                                       // closed shapes: turn the faces outwards by the sign of the volume
    let vol = 0; const at = (i, j) => { const o = (i * cols + j % cols) * 3; return [pos[o], pos[o + 1], pos[o + 2]]; }, c = at(ni >> 1, 0);
    for (let i = 0; i < ni; i++) for (let j = 0; j < nj; j++) { const [p, q, r] = [at(i, j), at(i, j + 1), at(i + 1, j)].map((v) => v.map((x, k) => x - c[k])); vol += p[0] * (q[1] * r[2] - q[2] * r[1]) - p[1] * (q[0] * r[2] - q[2] * r[0]) + p[2] * (q[0] * r[1] - q[1] * r[0]); }
    flip = vol < 0;
  }
  if (face) {                                                                          // open sheets of the cabin: turn them towards its middle (face = the origin of the grid in the car frame)
    let s = 0; const at = (i, j) => { const o = (i * cols + j) * 3; return new THREE.Vector3(pos[o] + face[0], pos[o + 1] + face[1], pos[o + 2] + face[2]); }, mid = new THREE.Vector3(-0.2, 0.95, 0);
    for (let i = 0; i < ni; i++) for (let j = 0; j < nj; j++) { const a = at(i, j); s += at(i, j + 1).sub(a).cross(at(i + 1, j).sub(a)).dot(mid.clone().sub(a)); }
    flip = s < 0;
  }
  const all = [];
  for (let i = 0; i < ni; i++) for (let j = 0; j < nj; j++) {
    const a = i * cols + j, b = i * cols + (j + 1) % cols, c = a + cols, d = b + cols, t = flip ? [a, c, b, b, c, d] : [a, b, c, b, d, c];
    all.push(...t); (parts[pick ? pick(i, j) : 'all'] ||= []).push(...t);
  }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(all); g.computeVertexNormals();
  const out = {};
  for (const [k, idx] of Object.entries(parts)) { const h = new THREE.BufferGeometry(); h.setAttribute('position', g.getAttribute('position')); h.setAttribute('normal', g.getAttribute('normal')); h.setIndex(idx); out[k] = h; }
  return out;
}

/** An upholstered cushion: a closed loft along s (0..1) with half width w(s), thickness t(s) and a top contour top(s, q), q = -1..1 across.
 *  Returns { main, insert } (the insert is the middle panel) and at(s, q, off): a point on the top face. */
function cushion({ len, w, t, top = () => 0, ns = 56, q0 = 0.56, s0 = 0.05, s1 = 0.95, end = 0.07, sq = 3.4 }) {
  const half = [];                                                                       // columns over the top, denser at the edges, one exactly on q0
  for (const [a, b, n] of [[-1, -q0, 8], [-q0, q0, 8], [q0, 1, 8]]) for (let i = 0; i < n; i++) { const u = i / n; half.push(a === -1 ? lerp(a, b, 1 - (1 - u * u * 0.4 - u * 0.6)) : b === 1 ? lerp(a, b, 1 - (1 - u) * (1 - u) * 0.4 - (1 - u) * 0.6) : lerp(a, b, u)); }
  half.push(1);
  const nt = half.length - 1, loop = [...half.map((q) => [q, 1]), ...half.slice(1, -1).reverse().filter((q, i) => i % 3 === 1 || Math.abs(q) > 0.93).map((q) => [q, -1])];
  const S = []; for (let i = 0; i <= ns; i++) { const u = i / ns; S.push(u < 0.12 ? s0 * (u / 0.12) ** 1.6 : u > 0.88 ? 1 - (1 - s1) * ((1 - u) / 0.12) ** 1.6 : lerp(s0, s1, (u - 0.12) / 0.76)); }
  const e = (s) => { const d = Math.min(s, 1 - s) / end; return d >= 1 ? 1 : Math.sqrt(Math.max(0, 1 - (1 - d) ** 2)); };
  const p = (s, q, side) => {
    const k = e(s), W = w(s) * (0.82 + 0.18 * k), T = t(s) * 0.5, r = Math.pow(Math.max(0, 1 - Math.pow(Math.abs(q), sq)), 1 / 2.2);
    return [s * len, side > 0 ? T * k * r + top(s, q) * k : -T * k * r + top(s, q) * k * 0.15 * (1 - r), W * q];
  };
  const parts = sheet(ns, loop.length, (i, j) => p(S[i], ...loop[j]), { closedJ: true, flip: true,
    pick: (i, j) => (j < nt && half[j] > -q0 - 1e-6 && half[j + 1] < q0 + 1e-6 && S[i] > s0 * 0.99 && S[i + 1] < s1 * 1.01 ? 'insert' : 'main') });
  return { ...parts, at: (s, q, off = 0) => { const a = p(s, q, 1); return [a[0], a[1] + off, a[2]]; } };
}

/** Loft of a profile (list of [x, y]) along z, or any f(u, v) grid with a spline in u. */
function profileSheet(profile, z0, z1, nz, warp = (p) => p, k = 6) {
  const c = new THREE.CatmullRomCurve3(profile.map(([x, y]) => new THREE.Vector3(x, y, 0)), false, 'centripetal'), n = (profile.length - 1) * k;
  const pts = []; for (let i = 0; i <= n; i++) { const v = c.getPoint(i / n); pts.push([v.x, v.y]); }
  return sheet(nz, n, (i, j) => warp([pts[j][0], pts[j][1], lerp(z0, z1, i / nz)])).all;
}

/** Thread stitches along a polyline: short raised rods with a gap. */
function stitches(pts, { step = 0.0095, len = 0.0062, r = 0.00085 } = {}) {
  const c = curve(pts), L = c.getLength(), n = Math.max(2, Math.round(L / step)), pos = [], idx = [], up = new THREE.Vector3(), a = new THREE.Vector3(), b = new THREE.Vector3();
  for (let i = 0; i < n; i++) {
    const m = c.getPointAt((i + 0.5) / n), d = c.getTangentAt((i + 0.5) / n); a.set(0.31, 0.87, 0.38).cross(d).normalize(); b.crossVectors(d, a);
    const o = pos.length / 3;
    for (const e of [-0.5, 0.5]) for (let q = 0; q < 4; q++) { const g = q * Math.PI / 2; up.copy(m).addScaledVector(d, e * len).addScaledVector(a, Math.cos(g) * r).addScaledVector(b, Math.sin(g) * r); pos.push(up.x, up.y, up.z); }
    for (let q = 0; q < 4; q++) { const s = (q + 1) % 4; idx.push(o + q, o + s, o + q + 4, o + s, o + s + 4, o + q + 4); }
  }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); g.computeVertexNormals(); return g;
}
const extrude = (sh, depth, bevel = 0.002, seg = 2, cs = 16) => new THREE.ExtrudeGeometry(sh, { depth, bevelEnabled: bevel > 0, bevelThickness: bevel, bevelSize: bevel, bevelSegments: seg, curveSegments: cs });
const ringXY = (r0, r1, d, b = 0.0015, cs = 40) => { const s = new THREE.Shape().absarc(0, 0, r1, 0, 7, false), h = new THREE.Path().absarc(0, 0, r0, 0, 7, true); s.holes.push(h); return extrude(s, d, b, 2, cs); };
/** Knurled knob, axis = +y. */
const knob = (r, h) => { const sh = new THREE.Shape(), n = 48; for (let i = 0; i <= n * 2; i++) { const a = i / (n * 2) * Math.PI * 2, q = r * (i % 2 ? 0.965 : 1); i ? sh.lineTo(Math.cos(a) * q, Math.sin(a) * q) : sh.moveTo(q, 0); } return extrude(sh, h - 0.003, 0.0015, 2).rotateX(-Math.PI / 2); };

/** add(zone, geometry, kind, x, y, z, rot, parent, meta) of car.js; hinges = { lv, rv, la, ra } groups; returns the anchors of the live screens. */
export function buildInterior(add, hinges, DOORS) {
  const grp = (zone, x, y, z, rot = [0, 0, 0], order = 'XYZ', scale = null) => { const g = new THREE.Group(); g.position.set(x, y, z); g.rotation.set(rot[0], rot[1], rot[2], order); if (scale) g.scale.set(...scale); return { g, add: (geo, kind, px = 0, py = 0, pz = 0, r = null) => { const m = add(zone, geo, kind, px, py, pz, r, g); return m; } }; };
  const I = (geo, kind, x = 0, y = 0, z = 0, rot = null, parent = null) => add('interieur', geo, kind, x, y, z, rot, parent);
  const both = (fn) => { fn(1); fn(-1); };
  const groups = [];
  const G = (...a) => { const g = grp(...a); groups.push(g.g); return g; };

  // ------------------------------------------------------------------ dashboard: soft top pad, a metal strip with a line of light, a leather face, a lower panel
  const wrap = ([x, y, z]) => { const a = Math.abs(z) / 0.79; return [x - 0.075 * a ** 5 * (x < 0.9 ? 1 : 0.3), y - 0.02 * a ** 4, z]; };
  I(profileSheet([[1.0, 0.94], [0.9, 0.972], [0.78, 0.982], [0.67, 0.977], [0.612, 0.962], [0.588, 0.938], [0.594, 0.914], [0.612, 0.904]], -0.79, 0.79, 72, wrap), 'pad');
  I(profileSheet([[0.612, 0.906], [0.606, 0.902], [0.603, 0.89], [0.604, 0.876], [0.612, 0.872]], -0.79, 0.79, 72, wrap, 4), 'brushed');
  I(profileSheet([[0.614, 0.874], [0.6, 0.868], [0.588, 0.84], [0.584, 0.8], [0.59, 0.765], [0.606, 0.75]], -0.79, 0.79, 72, wrap), 'leather');
  I(profileSheet([[0.606, 0.752], [0.6, 0.742], [0.612, 0.69], [0.65, 0.62], [0.73, 0.565], [0.86, 0.55]], -0.79, 0.79, 48, wrap), 'soft');
  const along = (x, y, z0, z1, n = 40) => Array.from({ length: n + 1 }, (_, i) => wrap([x, y, lerp(z0, z1, i / n)]));
  I(tube(along(0.605, 0.8705, -0.785, 0.785), 0.0021, 90, false, 6), 'glow');
  for (const [x, y] of [[0.6065, 0.9665], [0.5985, 0.9595]]) I(stitches(along(x, y + 0.0012, -0.77, 0.77)), 'thread');
  both((s) => I(stitches(along(0.5865, 0.853, s * 0.14, s * 0.77, 24)), 'thread'));
  // passenger side: the lid of the glove box, with a slim latch
  { const y0 = 0.735, y1 = 0.63, P = []; for (const [y, z] of [[y0, 0.2], [y0, 0.66], [y1, 0.66], [y1, 0.2]]) P.push([y > 0.7 ? 0.6 : 0.641, y, z]);
    I(tube([...P.flatMap((p, i) => { const q = P[(i + 1) % 4]; return [0.06, 0.35, 0.65, 0.94].map((t) => [lerp(p[0], q[0], t) - 0.0005, lerp(p[1], q[1], t), lerp(p[2], q[2], t)]); })], 0.0022, 120, true, 5), 'gap');
    I(RB(0.012, 0.012, 0.07, 0.004), 'alu', 0.602, 0.715, 0.43, [0, 0, 0.2]); }
  // speaker grilles on top of the dash, near the windscreen
  both((s) => { const g = G('interieur', 0.86, 0.973, s * 0.62, [0, 0, 0.07]); g.add(CYL(0.052, 0.008, 40), 'mesh', 0, 0.004, 0); g.add(new THREE.TorusGeometry(0.053, 0.0028, 8, 48).rotateX(Math.PI / 2), 'alu', 0, 0.007, 0); });
  I(RB(0.05, 0.004, 1.2, 0.002), 'gap', 0.945, 0.966, 0, [0, 0, 0.3]);                  // defroster slot

  // ------------------------------------------------------------------ binnacle: two deep round dials under one hood
  const tilt = 0.24, bin = G('interieur', 0.585, 0.985, DRIVER, [0, -Math.PI / 2, 0]);   // local: x = +z car, y up, z = towards the driver (-x car)
  {
    const face = new THREE.Group(); face.rotation.x = -tilt; bin.g.add(face);
    const F = (geo, kind, x = 0, y = 0, z = 0, r = null) => add('interieur', geo, kind, x, y, z, r, face);
    const hood = (o, q = 40) => Array.from({ length: q + 1 }, (_, i) => { const a = Math.PI * (1 - i / q), c = Math.cos(a), s = Math.sin(a), dip = 0.016 * bump(c, 0, 0.3); return [(0.158 + o) * Math.sign(c) * Math.abs(c) ** 0.72, (0.072 + o) * s ** 0.62 - dip * (o + 0.05) / 0.05 * 0.9]; });
    const O = hood(0.012), N = hood(0), n = O.length - 1;
    // outside, front lip and inside of the hood
    const row = [[N, -0.03, 0], [N, 0.045, 0], [N.map((p, i) => [(p[0] + O[i][0]) / 2, (p[1] + O[i][1]) / 2]), 0.052, 0], [O, 0.045, 0], [O, 0.0, 0], [O.map(([x, y]) => [x * 1.06, y * 0.8]), -0.09, -0.012], [O.map(([x, y]) => [x * 1.1, y * 0.35]), -0.18, -0.03]];
    const hoodGeo = sheet(row.length - 1, n, (i, j) => { const [a, z, dy] = row[i]; return [a[j][0], a[j][1] - 0.012 + dy, z]; }).all;
    F(hoodGeo, 'pad');
    F(stitches(O.slice(1, -1).map(([x, y]) => [x * 1.004, y - 0.0105, 0.034])), 'thread');
    F(RB(0.33, 0.14, 0.01, 0.02), 'gloss', 0, 0.0, -0.022);
    for (const x of [-0.079, 0.079]) {
      F(new THREE.LatheGeometry([[0.0585, -0.016], [0.0585, 0.012], [0.0605, 0.02], [0.0635, 0.022], [0.066, 0.018], [0.0665, -0.016]].map((p) => new THREE.Vector2(...p)), 64).rotateX(Math.PI / 2), 'alu', x, 0.0, 0);
    }
    F(RB(0.3, 0.03, 0.05, 0.01), 'soft', 0, -0.082, -0.01);
  }
  // ------------------------------------------------------------------ centre screen, tilted to the driver, on a slim stand
  const scr = G('interieur', 0.604, 1.0, 0.03, [0, -Math.PI / 2, 0]);
  { const f = new THREE.Group(); f.rotation.set(-0.16, -0.09, 0); scr.g.add(f);
    const F = (geo, kind, x = 0, y = 0, z = 0, r = null) => add('interieur', geo, kind, x, y, z, r, f);
    F(RB(0.274, 0.128, 0.012, 0.006, 4), 'alu', 0, 0, -0.003); F(RB(0.27, 0.124, 0.012, 0.0058, 4), 'gloss', 0, 0, 0); F(RB(0.12, 0.05, 0.05, 0.012), 'soft', 0, -0.05, -0.03); }

  // ------------------------------------------------------------------ air vents: metal frame, slats, vanes and a thumb wheel
  const vent = (z, w, h, y, yaw = 0) => {
    const x = wrap([0.574, y, z])[0], g = G('klimaat', x, y, z, [0, -Math.PI / 2 + yaw, 0]);
    const f = new THREE.Shape(), rr = (s, W, H, r) => { s.moveTo(-W + r, -H); s.lineTo(W - r, -H); s.quadraticCurveTo(W, -H, W, -H + r); s.lineTo(W, H - r); s.quadraticCurveTo(W, H, W - r, H); s.lineTo(-W + r, H); s.quadraticCurveTo(-W, H, -W, H - r); s.lineTo(-W, -H + r); s.quadraticCurveTo(-W, -H, -W + r, -H); };
    rr(f, w / 2 + 0.005, h / 2 + 0.005, 0.01); const hole = new THREE.Path(); rr(hole, w / 2, h / 2, 0.007); f.holes.push(hole);
    g.add(extrude(f, 0.006, 0.0014, 2, 8), 'alu', 0, 0, 0.004); g.add(RB(w, h, 0.004, 0.001), 'gap', 0, 0, -0.012);
    const n = Math.max(3, Math.round(h / 0.0115)); for (let i = 0; i < n; i++) g.add(RB(w, 0.0022, 0.014, 0.0008, 1), 'gloss', 0, -h / 2 + h * (i + 0.5) / n, 0.0, [0.28, 0, 0]);
    const m = Math.round(w / 0.022); for (let i = 1; i < m; i++) g.add(RB(0.0014, h, 0.006, 0.0005, 1), 'soft', -w / 2 + w * i / m, 0, -0.007);
    g.add(RB(0.014, 0.012, 0.01, 0.002), 'alu', 0, 0, 0.006);
  };
  vent(-0.045, 0.135, 0.038, 0.838); vent(0.105, 0.135, 0.038, 0.838); vent(-0.665, 0.12, 0.05, 0.828, -0.1); vent(0.665, 0.12, 0.05, 0.828, 0.1);

  // ------------------------------------------------------------------ climate panel: three knurled knobs with a lit ring, a row of keys
  { const g = G('klimaat', 0.588, 0.773, 0.03, [0, 0, 0]); const P = new THREE.Group(); P.rotation.z = Math.PI / 2 - 0.12; g.g.add(P);
    const F = (geo, kind, x = 0, y = 0, z = 0, r = null) => add('klimaat', geo, kind, x, y, z, r, P);
    F(RB(0.062, 0.012, 0.31, 0.005), 'gloss');
    for (const z of [-0.11, 0, 0.11]) { F(CYL(0.0245, 0.004, 48), 'gap', 0.004, 0.006, z); F(new THREE.TorusGeometry(0.0235, 0.0011, 6, 48).rotateX(Math.PI / 2), 'glow', 0.004, 0.0085, z); F(knob(0.02, 0.02), 'alu', 0.004, 0.007, z); F(CYL(0.0165, 0.001, 40), 'gloss', 0.004, 0.0275, z); F(RB(0.012, 0.0008, 0.0018, 0.0003, 1), 'white', 0.012, 0.0283, z); }
    for (const z of [-0.069, -0.041, 0.041, 0.069]) for (const x of [-0.008, 0.016]) { F(RB(0.018, 0.005, 0.024, 0.002), 'soft', x, 0.0075, z); F(RB(0.0014, 0.0006, 0.009, 0.0002, 1), 'white', x, 0.0102, z); } }

  // ------------------------------------------------------------------ centre console from the dash to the armrest
  const cy = (x) => lerp(0.555, 0.735, smooth(0.28, 0.62, x)) + 0.02 * smooth(0, -0.2, x), cw = (x) => 0.108 + 0.03 * smooth(0.35, 0.62, x);
  { const nx = 48, prof = [[-1, -0.24], [-1.0, -0.1], [-0.99, -0.03], [-0.93, -0.004], [-0.8, 0], [0, 0.002], [0.8, 0], [0.93, -0.004], [0.99, -0.03], [1.0, -0.1], [1, -0.24]];
    const c = new THREE.CatmullRomCurve3(prof.map(([a, b]) => new THREE.Vector3(a, b, 0)), false, 'centripetal'), n = 60, pts = Array.from({ length: n + 1 }, (_, i) => c.getPoint(i / n));
    const f = (i, j) => { const x = lerp(-0.47, 0.64, i / nx); return [x, cy(x) + pts[j].y, pts[j].x * cw(x)]; };
    const p = sheet(nx, n, f, { pick: (i, j) => (Math.abs(pts[j].x) < 0.9 && Math.abs(pts[j + 1].x) < 0.9 && pts[j].y > -0.02 ? 'top' : 'side') });
    I(p.side, 'soft'); I(p.top, 'gloss');
    both((s) => { const L = (dy, o) => Array.from({ length: 25 }, (_, i) => { const x = lerp(-0.45, 0.58, i / 24); return [x, cy(x) + dy, s * (cw(x) * o)]; }); I(tube(L(0.0005, 0.905), 0.0024, 70, false, 6), 'alu'); I(tube(L(-0.055, 1.003), 0.0016, 70, false, 6), 'glow'); I(stitches(L(-0.028, 1.0)), 'thread'); }); }
  { // selector: metal gate, stitched leather boot, metal and leather grip
    const y = cy(0.24), g = G('interieur', 0.235, y, 0);
    g.add(RB(0.15, 0.006, 0.098, 0.003), 'brushed', 0, 0.003, 0); g.add(RB(0.122, 0.004, 0.07, 0.002), 'gap', 0, 0.0055, 0);
    g.add(new THREE.LatheGeometry([[0.036, 0], [0.034, 0.008], [0.03, 0.014], [0.029, 0.02], [0.024, 0.026], [0.0225, 0.032], [0.017, 0.038], [0.013, 0.046]].map((p) => new THREE.Vector2(...p)), 40).scale(1.45, 1, 0.95), 'pad', 0, 0.006, 0);
    g.add(CYL(0.0075, 0.03, 20), 'alu', 0, 0.06, 0);
    g.add(new THREE.LatheGeometry([[0.0, 0.0], [0.012, 0.0], [0.0165, 0.006], [0.0175, 0.02], [0.021, 0.04], [0.0235, 0.056], [0.0215, 0.069], [0.0135, 0.0765], [0, 0.078]].map((p) => new THREE.Vector2(...p)), 40).scale(1.2, 1, 0.92), 'pad', 0, 0.07, 0, [0, 0, 0.1]);
    g.add(CYL(0.013, 0.003, 32).scale(1.2, 1, 0.92), 'alu', -0.0085, 0.1475, 0, [0, 0, 0.1]);
    g.add(stitches([[-0.02, 0.078, 0], [-0.0235, 0.095, 0], [-0.03, 0.118, 0], [-0.033, 0.134, 0]]), 'thread');
    for (let i = 0; i < 4; i++) g.add(RB(0.0045, 0.0006, 0.0016, 0.0002, 1), i === 3 ? 'glow' : 'white', 0.035 - i * 0.023, 0.0078, 0.0415); }
  { // rotary controller, keys and the start button
    const g = G('interieur', 0.085, cy(0.085), 0); g.add(CYL(0.031, 0.004, 48), 'gap', 0, 0.002, 0); g.add(knob(0.025, 0.02), 'alu', 0, 0.003, 0); g.add(CYL(0.0205, 0.001, 40), 'gloss', 0, 0.0235, 0); g.add(new THREE.TorusGeometry(0.0285, 0.001, 6, 48).rotateX(Math.PI / 2), 'glow', 0, 0.0045, 0);
    both((s) => [-0.028, 0, 0.028].forEach((x) => { g.add(RB(0.022, 0.006, 0.024, 0.0025), 'soft', x, 0.003, s * 0.058); g.add(RB(0.0014, 0.0006, 0.01, 0.0002, 1), 'white', x, 0.0064, s * 0.058); }));
    const s = G('interieur', 0.375, cy(0.375) + 0.001, -0.05, [0, 0, 0.42]); s.add(CYL(0.02, 0.006, 48), 'alu', 0, 0.003, 0); s.add(CYL(0.0165, 0.004, 40), 'red', 0, 0.0065, 0); s.add(new THREE.TorusGeometry(0.0055, 0.0008, 6, 24, 5).rotateX(Math.PI / 2).rotateY(1.9), 'white', 0, 0.0088, 0); s.add(RB(0.005, 0.0006, 0.0014, 0.0002, 1), 'white', 0.0045, 0.0088, 0);
    const c = G('interieur', 0.375, cy(0.375) + 0.001, 0.035, [0, 0, 0.42]); c.add(RB(0.08, 0.004, 0.09, 0.002), 'gap', 0, 0.002, 0); for (let i = -4; i <= 4; i++) c.add(RB(0.07, 0.0016, 0.0022, 0.0007, 1), 'soft', 0, 0.0046, i * 0.0092); }
  { // two cup holders
    const y = cy(-0.03); for (const x of [-0.005, -0.09]) { const g = G('interieur', x, y, x > -0.05 ? 0.035 : -0.035); g.add(ringXY(0.0375, 0.0425, 0.004).rotateX(-Math.PI / 2), 'alu'); g.add(new THREE.LatheGeometry([[0.0, 0.0035], [0.03, 0.0035], [0.0375, 0.004]].map((p) => new THREE.Vector2(...p)), 40), 'gap'); g.add(ringXY(0.022, 0.024, 0.0006, 0.0003).rotateX(-Math.PI / 2), 'soft', 0, 0.0036, 0); } }
  { // stitched armrest
    const c = cushion({ len: 0.34, w: () => 0.098, t: () => 0.075, top: (s, q) => 0.006 * (1 - q * q), ns: 24, q0: 0.72, end: 0.12 }), g = G('interieur', -0.14, 0.61, 0, [0, Math.PI, 0]);
    g.add(c.main, 'leather'); g.add(c.insert, 'leather'); for (const q of [-0.72, 0.72]) g.add(stitches(Array.from({ length: 20 }, (_, i) => c.at(lerp(0.06, 0.94, i / 19), q, 0.0008))), 'thread');
    g.add(RB(0.3, 0.08, 0.19, 0.02), 'soft', 0.17, -0.055, 0); }
  // rear end of the console: vents for the back row
  { const g = G('klimaat', -0.482, 0.53, 0, [0, -Math.PI / 2, 0]); g.add(RB(0.17, 0.13, 0.03, 0.012), 'gloss', 0, 0, -0.012); both((s) => { for (let i = 0; i < 4; i++) g.add(RB(0.062, 0.002, 0.01, 0.0007, 1), 'soft', s * 0.037, 0.02 + i * 0.0095, 0.004, [0.3, 0, 0]); g.add(RB(0.066, 0.0015, 0.004, 0.0005, 1), 'alu', s * 0.037, 0.058, 0.003); g.add(RB(0.012, 0.008, 0.004, 0.001), 'gap', s * 0.02, -0.03, 0.004); }); }

  // ------------------------------------------------------------------ steering wheel
  const axis = new THREE.Vector3(-0.92, 0.38, 0).normalize(), sw = new THREE.Group(); sw.position.set(0.405, 0.945, DRIVER);
  { const z = axis, x = new THREE.Vector3(0, 0, 1), y = new THREE.Vector3().crossVectors(z, x); sw.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(x, y, z)); }
  groups.push(sw);
  {
    const S = (geo, kind, x = 0, y = 0, z = 0, r = null) => add('stuur', geo, kind, x, y, z, r, sw);
    const R = 0.178, rim = (a, o = 0) => { const s = Math.sin(a), flat = -0.146; let y = (R + o) * s; if (y < flat - o) y = flat - o - (y - flat + o) * -0.12; return [(R + o) * Math.cos(a), y]; };
    const N = 150, M = 14, rad = (a) => 0.0158 + 0.0022 * (bump(a, 0.5, 0.2) + bump(a, Math.PI - 0.5, 0.2)) + 0.0012 * (bump(a, -0.35, 0.25) + bump(a, Math.PI + 0.35, 0.25));
    const rimSheet = sheet(N, M, (i, j) => { const a = -Math.PI / 2 + i / N * Math.PI * 2, [x, y] = rim(a), l = Math.hypot(x, y), b = j / M * Math.PI * 2, r = rad(a > Math.PI ? a - Math.PI * 2 + (a > Math.PI * 1.5 ? 0 : Math.PI * 2) : a); return [x + x / l * Math.cos(b) * r, y + y / l * Math.cos(b) * r, Math.sin(b) * r * 1.12]; }, { closedJ: true, flip: false,
      pick: (i) => { const a = -Math.PI / 2 + (i + 0.5) / N * Math.PI * 2; return Math.abs(a - Math.PI / 2) < 0.035 ? 'mark' : (Math.abs(Math.cos(a)) > 0.72 ? 'perf' : 'pad'); } });
    S(rimSheet.pad, 'pad'); S(rimSheet.perf, 'grip'); S(rimSheet.mark, 'leather');
    S(stitches(Array.from({ length: 90 }, (_, i) => { const [x, y] = rim(-Math.PI / 2 + 0.02 + i / 89 * (Math.PI * 2 - 0.04), -0.0163); return [x, y, 0.001]; }), { step: 0.008 }), 'thread');
    // the boss: a soft trapezium pad with a plain round badge
    const pad = new THREE.Shape(); pad.moveTo(-0.062, 0.036); pad.quadraticCurveTo(0, 0.05, 0.062, 0.036); pad.quadraticCurveTo(0.074, 0.03, 0.07, 0.012); pad.quadraticCurveTo(0.06, -0.03, 0.036, -0.05); pad.quadraticCurveTo(0, -0.06, -0.036, -0.05); pad.quadraticCurveTo(-0.06, -0.03, -0.07, 0.012); pad.quadraticCurveTo(-0.074, 0.03, -0.062, 0.036);
    S(extrude(pad, 0.026, 0.011, 6, 20), 'pad', 0, 0, -0.012); S(new THREE.TorusGeometry(0.0155, 0.0016, 8, 40), 'alu', 0, 0.002, 0.0255); S(CYL(0.0148, 0.002, 40).rotateX(Math.PI / 2), 'gloss', 0, 0.002, 0.0252);
    // spokes: metal blades left and right with key pods, a double blade below
    both((s) => {
      const sp = new THREE.Shape(); sp.moveTo(s * 0.058, 0.03); sp.quadraticCurveTo(s * 0.11, 0.034, s * 0.166, 0.03); sp.lineTo(s * 0.168, -0.004); sp.quadraticCurveTo(s * 0.11, -0.022, s * 0.05, -0.03); sp.closePath();
      S(extrude(sp, 0.009, 0.003, 3, 14), 'brushed', 0, 0, -0.012);
      const pod = new THREE.Shape(); pod.moveTo(s * 0.078, 0.024); pod.quadraticCurveTo(s * 0.11, 0.027, s * 0.138, 0.023); pod.lineTo(s * 0.138, -0.002); pod.quadraticCurveTo(s * 0.11, -0.013, s * 0.078, -0.016); pod.closePath(); S(extrude(pod, 0.008, 0.002, 2, 12), 'gloss', 0, 0, -0.004);
      for (const [x, y] of [[0.092, 0.013], [0.112, 0.014], [0.092, -0.004], [0.112, -0.001]]) { S(RB(0.0155, 0.0125, 0.005, 0.002), 'soft', s * x, y, 0.0068); S(RB(0.006, 0.0012, 0.0006, 0.0002, 1), 'white', s * x, y, 0.0095); }
      S(CYL(0.005, 0.013, 20).rotateZ(Math.PI / 2), 'alu', s * 0.129, 0.009, 0.0062);
      const lo = new THREE.Shape(); lo.moveTo(s * 0.012, -0.04); lo.lineTo(s * 0.034, -0.044); lo.quadraticCurveTo(s * 0.03, -0.09, s * 0.036, -0.148); lo.lineTo(s * 0.021, -0.15); lo.quadraticCurveTo(s * 0.016, -0.09, s * 0.012, -0.04); S(extrude(lo, 0.009, 0.003, 3, 12), 'brushed', 0, 0, -0.012);
      // shift paddle behind the rim
      const pd = new THREE.Shape(); pd.moveTo(s * 0.085, 0.035); pd.quadraticCurveTo(s * 0.12, 0.085, s * 0.142, 0.088); pd.quadraticCurveTo(s * 0.156, 0.05, s * 0.15, -0.01); pd.quadraticCurveTo(s * 0.13, -0.04, s * 0.108, -0.045); pd.quadraticCurveTo(s * 0.1, 0.0, s * 0.085, 0.035); S(extrude(pd, 0.003, 0.0012, 2, 14), 'alu', 0, 0, -0.045);
      // stalk
      S(CYL(0.0062, 0.1, 16, 0.0052).rotateZ(-s * Math.PI / 2), 'soft', s * 0.115, 0.022, -0.075, [0, s * 0.12, s * 0.1]); S(CYL(0.0085, 0.03, 20).rotateZ(Math.PI / 2), 'gloss', s * 0.17, 0.0275, -0.081, [0, s * 0.12, s * 0.1]);
    });
    S(RB(0.115, 0.1, 0.13, 0.025, 4), 'soft', 0, -0.012, -0.115); S(CYL(0.045, 0.05, 40).rotateX(Math.PI / 2), 'soft', 0, 0, -0.04);
  }

  // ------------------------------------------------------------------ front seats
  const LUM = 0.27;                                                                      // backrest angle
  const seat = (z, seed) => {
    const g = G('interieur', 0, 0, z), add2 = g.add, inn = z < 0 ? 1 : -1;
    const flute = (s, a, b, n) => (s > a && s < b ? -0.0052 * Math.pow(Math.abs(Math.cos(Math.PI * n * (s - a) / (b - a))), 14) : 0);
    // base cushion: from the front edge (s = 0) back
    const base = cushion({ len: 0.55, w: (s) => 0.236 + 0.012 * smooth(0, 0.5, s), t: () => 0.115, q0: 0.58, ns: 60, end: 0.09,
      top: (s, q) => { const a = Math.abs(q), bl = smooth(0.56, 0.8, a) * (1 - smooth(0.93, 1.02, a)); return 0.036 * bl * (0.55 + 0.45 * smooth(0, 0.35, s)) - 0.006 * bump(a, 0.58, 0.028) + (a < 0.58 ? flute(s, 0.14, 0.86, 7) * (1 - (a / 0.58) ** 10) : 0) + 0.006 * (1 - (a / 0.6) ** 2) * (a < 0.6 ? 1 : 0); } });
    const cb = new THREE.Group(); cb.position.set(0.305, 0.522, 0); cb.rotation.set(0, Math.PI, -0.1); g.g.add(cb);
    const C = (geo, kind, x = 0, y = 0, zz = 0, r = null, p = cb) => add('interieur', geo, kind, x, y, zz, r, p);
    C(base.main, 'leather'); C(base.insert, 'perf');
    for (const q of [-0.58, 0.58]) { const L = (o, h, n = 40) => Array.from({ length: n }, (_, i) => base.at(lerp(0.05, 0.93, i / (n - 1)), q + o, h)); C(tube(L(0, 0.0012), 0.0024, 80, false, 6), 'pad'); C(stitches(L(Math.sign(q) * 0.032, 0.0011)), 'thread'); }
    // backrest: from the hips up
    const LB = 0.62, back = cushion({ len: LB, w: (s) => lerp(0.232, 0.25, smooth(0, 0.35, s)) - 0.055 * smooth(0.62, 1, s), t: (s) => lerp(0.13, 0.09, s), q0: 0.56, ns: 66, end: 0.08,
      top: (s, q) => { const a = Math.abs(q), bl = smooth(0.55, 0.82, a) * (1 - smooth(0.93, 1.02, a)); return 0.05 * bl * (0.45 + 0.55 * bump(s, 0.38, 0.3)) - 0.006 * bump(a, 0.56, 0.028) + (a < 0.56 ? flute(s, 0.1, 0.74, 8) * (1 - (a / 0.56) ** 10) : 0) + 0.012 * bump(s, 0.28, 0.2) * (1 - Math.min(1, a / 0.56) ** 2); } });
    const bb = new THREE.Group(); bb.position.set(-0.205, 0.52, 0); bb.rotation.z = Math.PI / 2 + LUM; bb.scale.y = -1; g.g.add(bb);
    C(back.main, 'leather', 0, 0, 0, null, bb); C(back.insert, 'perf', 0, 0, 0, null, bb);
    for (const q of [-0.56, 0.56]) { const L = (o, h, n = 44) => Array.from({ length: n }, (_, i) => back.at(lerp(0.05, 0.94, i / (n - 1)), q + o, h)); C(tube(L(0, 0.0012), 0.0024, 90, false, 6), 'pad', 0, 0, 0, null, bb); C(stitches(L(Math.sign(q) * 0.034, 0.0011)), 'thread', 0, 0, 0, null, bb); }
    C(tube(Array.from({ length: 15 }, (_, i) => back.at(0.79, lerp(-0.55, 0.55, i / 14), 0.0008)), 0.0022, 30, false, 6), 'pad', 0, 0, 0, null, bb);
    // hard shell and map pocket at the back
    const shell = cushion({ len: 0.56, w: (s) => 0.218 - 0.045 * smooth(0.6, 1, s), t: () => 0.05, ns: 20, q0: 0.7, end: 0.09 });
    C(shell.main, 'soft', 0.03, -0.058, 0, null, bb); C(shell.insert, 'soft', 0.03, -0.058, 0, null, bb);
    C(RB(0.24, 0.012, 0.33, 0.006), 'pad', 0.18, -0.09, 0, null, bb); C(tube([[0.3, -0.094, -0.16], [0.302, -0.098, 0], [0.3, -0.094, 0.16]], 0.004, 20, false, 6), 'thread', 0, 0, 0, null, bb);
    // head restraint on two polished posts
    const head = cushion({ len: 0.17, w: (s) => 0.128 - 0.018 * s, t: () => 0.095, ns: 26, q0: 0.62, end: 0.3, sq: 2.8, top: (s, q) => -0.008 * bump(Math.abs(q), 0.62, 0.05) - 0.006 * (1 - q * q) });
    C(head.main, 'leather', LB + 0.032, 0.014, 0, [0, 0, 0.1], bb); C(head.insert, 'perf', LB + 0.032, 0.014, 0, [0, 0, 0.1], bb);
    for (const q of [-0.62, 0.62]) C(stitches(Array.from({ length: 12 }, (_, i) => head.at(lerp(0.12, 0.88, i / 11), q * 1.05, 0.001))), 'thread', LB + 0.032, 0.014, 0, [0, 0, 0.1], bb);
    both((s) => { C(CYL(0.0058, 0.1, 16).rotateZ(Math.PI / 2), 'alu', LB + 0.025, 0, s * 0.055, null, bb); C(CYL(0.011, 0.012, 20).rotateZ(Math.PI / 2), 'gloss', LB - 0.002, 0, s * 0.055, null, bb); });
    // side valance with the adjusters, recliner cover, rails
    both((s) => { add2(RB(0.44, 0.075, 0.018, 0.009), 'soft', 0.03, 0.475, s * 0.226, [0, 0, 0.06]); add2(CYL(0.05, 0.02, 32).rotateX(Math.PI / 2), 'soft', -0.2, 0.505, s * 0.226); add2(RB(0.56, 0.022, 0.034, 0.005), 'steel', 0.03, 0.368, s * 0.17); for (const x of [-0.16, 0.2]) add2(RB(0.03, 0.1, 0.02, 0.005), 'steel', x, 0.42, s * 0.17); });
    add2(RB(0.09, 0.013, 0.01, 0.005), 'alu', 0.1, 0.482, -inn * 0.238, [0, 0, 0.06]); add2(RB(0.013, 0.05, 0.01, 0.005), 'alu', 0.018, 0.487, -inn * 0.238, [0, 0, -0.1]);
    // buckle at the tunnel side
    add2(RB(0.02, 0.1, 0.012, 0.004), 'soft', -0.15, 0.52, inn * 0.24, [0, 0, 0.18]); add2(RB(0.03, 0.045, 0.02, 0.005), 'gloss', -0.162, 0.585, inn * 0.24, [0, 0, 0.18]); add2(RB(0.02, 0.006, 0.013, 0.002), 'red', -0.166, 0.608, inn * 0.24, [0, 0, 0.18]);
  };
  seat(DRIVER); seat(-DRIVER);

  // ------------------------------------------------------------------ belts: flat webbing along a path
  const strap = (pts, w, dir) => { const c = curve(pts), n = 50, d = V(dir).normalize(); return sheet(n, 7, (i, j) => { const p = c.getPoint(i / n), t = c.getTangent(i / n), s = d.clone().addScaledVector(t, -d.dot(t)).normalize(), k = new THREE.Vector3().crossVectors(t, s), a = [[-1, 0.5], [0, 0.7], [1, 0.5], [1.02, 0], [1, -0.5], [0, -0.7], [-1, -0.5]][j]; p.addScaledVector(s, a[0] * w / 2).addScaledVector(k, a[1] * 0.0022); return [p.x, p.y, p.z]; }, { closedJ: true }).all; };
  both((s) => {
    const zw = (y, o = 0) => s * (B.surfaceZ(-0.1, y) - 0.068 - o);
    I(RB(0.03, 0.075, 0.016, 0.006), 'soft', -0.1, 1.17, zw(1.17, 0.004), [s * -0.35, 0, 0]);
    I(strap([[-0.1, 1.17, zw(1.17, 0.016)], [-0.105, 1.0, zw(1.0, 0.014)], [-0.105, 0.8, zw(0.8, 0.012)], [-0.1, 0.5, zw(0.5, 0.016)], [-0.1, 0.4, zw(0.42, 0.018)]], 0.046, [1, 0, 0]), 'belt');
    I(RB(0.03, 0.055, 0.004, 0.0018), 'alu', -0.105, 0.86, zw(0.86, 0.018)); I(RB(0.034, 0.022, 0.008, 0.003), 'gloss', -0.105, 0.893, zw(0.893, 0.018));
    // B pillar cover
    const pil = sheet(24, 10, (i, j) => { const y = lerp(0.36, 1.24, i / 24), q = j / 10 * 2 - 1, x = -0.045 + q * lerp(0.085, 0.05, smooth(0.7, 1.1, y)); return [x, y, s * (B.surfaceZ(x, y) - 0.056 - 0.012 * Math.sqrt(Math.max(0, 1 - q ** 4)))]; }, { face: [0, 0, 0], pick: (i) => (i < 15 ? 'soft' : 'liner2') }); I(pil.soft, 'soft'); I(pil.liner2, 'liner2');
  });

  // ------------------------------------------------------------------ rear bench: two shaped places and a middle one
  {
    const place = (z, hw, mid) => {
      const fl = (s, a, b, n) => (s > a && s < b ? -0.005 * Math.pow(Math.abs(Math.cos(Math.PI * n * (s - a) / (b - a))), 14) : 0), q0 = mid ? 0.8 : 0.62;
      const b1 = cushion({ len: 0.5, w: () => hw, t: () => 0.13, q0, ns: 46, end: 0.1, top: (s, q) => { const a = Math.abs(q); return (mid ? 0.012 : 0.02 * smooth(q0, 0.85, a) * (1 - smooth(0.93, 1.02, a))) - 0.005 * bump(a, q0, 0.03) + (a < q0 ? fl(s, 0.14, 0.86, 6) * (1 - (a / q0) ** (mid ? 3 : 10)) : 0); } });
      const b2 = cushion({ len: 0.56, w: () => hw, t: () => 0.12, q0, ns: 54, end: 0.09, top: (s, q) => { const a = Math.abs(q); return (mid ? 0.016 : 0.028 * smooth(q0, 0.85, a) * (1 - smooth(0.93, 1.02, a))) - 0.005 * bump(a, q0, 0.03) + (a < q0 ? fl(s, 0.1, 0.84, 8) * (1 - (a / q0) ** (mid ? 3 : 10)) : 0); } });
      const a = G('interieur', -0.7, 0.505, z, [0, Math.PI, -0.13]), k = G('interieur', -1.1, 0.5, z, [0, 0, Math.PI / 2 + 0.36], 'XYZ', [1, -1, 1]);
      for (const [g, c] of [[a, b1], [k, b2]]) { g.add(c.main, 'leather'); g.add(c.insert, 'perf'); for (const q of [-q0, q0]) { g.add(tube(Array.from({ length: 30 }, (_, i) => c.at(lerp(0.05, 0.94, i / 29), q, 0.0012)), 0.0022, 60, false, 6), 'pad'); if (!mid) g.add(stitches(Array.from({ length: 30 }, (_, i) => c.at(lerp(0.06, 0.93, i / 29), q * 1.06, 0.0011))), 'thread'); } }
      const hd = cushion({ len: mid ? 0.1 : 0.13, w: () => (mid ? 0.1 : 0.12), t: () => 0.08, ns: 22, q0: 0.62, end: 0.3, sq: 2.8 }); k.add(hd.main, 'leather', 0.585, 0.0, 0); k.add(hd.insert, 'perf', 0.585, 0.0, 0);
      both((s) => k.add(CYL(0.0055, 0.07, 14).rotateZ(Math.PI / 2), 'alu', 0.575, -0.004, s * 0.05));
    };
    place(-0.37, 0.225, false); place(0.37, 0.225, false); place(0, 0.137, true);
    for (const z of [-0.12, 0.05, 0.14]) { I(RB(0.02, 0.05, 0.028, 0.005), 'gloss', -1.045, 0.615, z, [0, 0, 0.5]); I(RB(0.012, 0.005, 0.02, 0.002), 'red', -1.033, 0.64, z, [0, 0, 0.5]); }
    I(RB(0.05, 0.24, 1.2, 0.02), 'carpet', -0.745, 0.37, 0);
    both((s) => { I(strap([[-1.3, 1.045, s * 0.5], [-1.262, 1.03, s * 0.49], [-1.2, 0.9, s * 0.46], [-1.115, 0.72, s * 0.4], [-1.03, 0.6, s * 0.3]], 0.044, [0, 0.2, 1]), 'belt');
      // side trim over the wheel arch
      I(sheet(20, 16, (i, j) => { const x = lerp(-1.62, -0.95, i / 20), y = lerp(0.42, 0.99, j / 16); return [x, y, s * (Math.min(B.surfaceZ(x, y) - 0.06, lerp(0.6, 0.84, smooth(0.72, 0.98, y))))]; }, { face: [0, 0, 0] }).all, 'soft'); });
    // parcel shelf with two speakers
    I(sheet(12, 24, (i, j) => { const x = lerp(-1.3, -1.86, i / 12), z = lerp(-0.62, 0.62, j / 24); return [x, 1.005 + 0.012 * (1 - (z / 0.62) ** 4) - 0.02 * i / 12, z]; }, { face: [0, 9, 0] }).all, 'carpet');
    both((s) => { I(CYL(0.07, 0.008, 40).scale(1, 1, 1.35), 'mesh', -1.52, 1.017, s * 0.4); I(new THREE.TorusGeometry(0.071, 0.003, 8, 48).rotateX(Math.PI / 2).scale(1, 1, 1.35), 'soft', -1.52, 1.02, s * 0.4); });
    I(RB(0.012, 0.6, 1.2, 0.005), 'carpet', -1.36, 0.72, 0, [0, 0, 0.3]);
  }

  // ------------------------------------------------------------------ floor: carpet with a tunnel, mats, sills, pedals
  const fy = (x, z) => 0.332 + 0.115 * (1 - smooth(0.1, 0.19, Math.abs(z))) + 0.3 * smooth(0.72, 1.0, x) ** 1.3 + 0.05 * smooth(0.66, 0.74, Math.abs(z));
  I(sheet(48, 60, (i, j) => { const x = lerp(-0.78, 1.0, i / 48), z = lerp(-0.74, 0.74, j / 60); return [x, fy(x, z), z]; }, { face: [0, 0, 0] }).all, 'carpet');
  const mat = (x0, x1, z0, z1) => { const f = (u, v, h) => { const x = lerp(x0, x1, u), z = lerp(z0, z1, v); return [x, fy(x, z) + h, z]; };
    I(sheet(24, 20, (i, j) => { const u = i / 24, v = j / 20, e = Math.min(u, 1 - u, v, 1 - v); return f(u, v, 0.002 + 0.007 * smooth(0, 0.05, e)); }).all, 'mat');
    const L = []; for (const [a, b] of [[[0, 0], [1, 0]], [[1, 0], [1, 1]], [[1, 1], [0, 1]], [[0, 1], [0, 0]]]) for (const t of [0.04, 0.2, 0.4, 0.6, 0.8, 0.96]) L.push(f(lerp(a[0], b[0], t), lerp(a[1], b[1], t), 0.007)); I(tube(L, 0.0038, 160, true, 6), 'leather'); };
  both((s) => { const o = s > 0 ? [0.2, 0.62] : [-0.62, -0.2]; mat(0.3, 0.82, ...o); mat(-0.7, -0.4, ...o); });
  both((s) => { const o = (x) => Math.min(0.8, B.surfaceZ(x, 0.4) - 0.06);
    I(sheet(40, 8, (i, j) => { const x = lerp(-0.92, 0.9, i / 40), q = [[0, -0.06], [0, -0.008], [0.006, 0], [0.02, 0.002], [0.05, 0.002], [0.064, 0], [0.07, -0.008], [0.072, -0.03], [0.072, -0.06]][j]; return [x, 0.415 + q[1], s * (o(x) - 0.068 + q[0])]; }, { face: [0, 0, 0] }).all, 'soft');
    for (const [a, b] of [[0.12, 0.72], [-0.72, -0.2]]) { const x = (a + b) / 2, z = s * (o(x) - 0.034); I(RB(b - a, 0.003, 0.036, 0.0014), 'brushed', x, 0.4185, z); for (let i = 0; i < 5; i++) I(RB((b - a) * 0.6, 0.001, 0.0018, 0.0004, 1), 'gap', x, 0.4202, z + (i - 2) * 0.006); } });
  { const ped = (z, w, h, y, x, tiltP) => { const g = G('interieur', x, y, z, [0, 0, tiltP]); g.add(RB(0.01, h, w, 0.004), 'brushed'); const nz = Math.max(1, Math.round(w / 0.024)), ny = Math.max(2, Math.round(h / 0.024)); for (let a = 0; a < nz; a++) for (let b = 0; b < ny; b++) g.add(RB(0.006, 0.012, 0.014, 0.003, 2), 'gap', -0.0055, (b + 0.5 - ny / 2) * h / ny * 0.9, (a + 0.5 - nz / 2) * w / nz * 0.9); g.add(RB(0.014, 0.16, 0.014, 0.004), 'steel', 0.045, h / 2 + 0.05, 0, [0, 0, -0.45]); };
    ped(DRIVER + 0.0, 0.1, 0.06, 0.5, 0.765, -0.5); ped(DRIVER + 0.125, 0.05, 0.135, 0.47, 0.79, -0.62);
    const g = G('interieur', 0.85, 0.475, DRIVER - 0.17, [0, 0, -0.75]); g.add(RB(0.012, 0.2, 0.075, 0.005), 'brushed'); for (let i = 0; i < 5; i++) g.add(RB(0.006, 0.009, 0.055, 0.003, 2), 'gap', -0.006, -0.07 + i * 0.035, 0); }

  // ------------------------------------------------------------------ roof: visors, mirror, console with lamps, grab handles
  const roof = (x, z, d = 0) => B.surfaceY(x, Math.abs(z)) - 0.058 - d, slope = (x) => Math.atan2(B.yTop(x + 0.03) - B.yTop(x - 0.03), 0.06);
  both((s) => { const x = 0.265, z = s * 0.34, c = cushion({ len: 0.15, w: () => 0.17, t: () => 0.016, ns: 14, end: 0.1, sq: 9 }), g = G('interieur', x - 0.07, roof(x, 0.34, 0.014), z, [s * 0.09, 0, slope(x)]); g.add(c.main, 'suede', 0, 0.03, 0); g.add(c.insert, 'suede', 0, 0.03, 0); g.add(RB(0.07, 0.003, 0.13, 0.002), 'soft', 0.075, 0.0215, 0); });
  { const x = 0.13, g = G('interieur', x, roof(x, 0, 0.006), 0, [0, 0, slope(x)]); g.add(RB(0.2, 0.022, 0.15, 0.01, 4), 'liner2'); both((s) => { g.add(RB(0.06, 0.006, 0.05, 0.004), 'lampc', -0.05, -0.0105, s * 0.036); g.add(RB(0.022, 0.005, 0.03, 0.002), 'gloss', 0.035, -0.0115, s * 0.022); }); g.add(CYL(0.012, 0.005, 32), 'red', 0.07, -0.0115, 0); }
  { const g = G('interieur', 0.452, 1.178, 0, [0, -Math.PI / 2, 0]), f = new THREE.Group(); f.rotation.set(-0.12, -0.2, 0); g.g.add(f);
    const o = (w, h) => { const s = new THREE.Shape(), n = 60; for (let i = 0; i <= n; i++) { const a = i / n * Math.PI * 2, c = Math.cos(a), q = Math.sin(a), x = w * Math.sign(c) * Math.abs(c) ** 0.45, y = h * Math.sign(q) * Math.abs(q) ** 0.55; i ? s.lineTo(x, y) : s.moveTo(x, y); } return s; };
    add('interieur', extrude(o(0.112, 0.029), 0.016, 0.005, 4), 'gloss', 0, 0, -0.02, null, f); add('interieur', extrude(o(0.111, 0.0285), 0.0006, 0.0006, 1), 'mirror', 0, 0, 0.0014, null, f); I(tube([[0.475, 1.18, 0], [0.5, 1.2, 0], [0.505, roof(0.5, 0, 0)]].map((p) => (p.length === 2 ? [p[0], p[1], 0] : p)), 0.007, 16), 'soft'); }
  both((s) => { for (const x of [0.12, -0.62]) { const z = 0.6, p = (dx, d) => [x + dx, roof(x + dx, z, d), s * (z - d * 0.35)]; I(tube([p(-0.1, 0), p(-0.092, 0.018), p(-0.07, 0.032), p(0, 0.037), p(0.07, 0.032), p(0.092, 0.018), p(0.1, 0)], 0.0085, 48, false, 10), 'liner2'); } });

  // ------------------------------------------------------------------ door cards: on the hinge of their door, so they swing with it
  const card = (key, shape, side, x0, x1, front) => {
    const H = hinges[key], hp = H.position, W = (x, y, d) => [x - hp.x, y - hp.y, side * (B.surfaceZ(x, y) - 0.054 - d) - hp.z];
    const D = (geo, kind, zone = 'interieur') => add(zone, geo, kind, 0, 0, 0, null, H);
    const at = (x, y, d) => { const g = new THREE.Group(); g.position.set(...W(x, y, d)); H.add(g); return (geo, kind, a = 0, b = 0, c = 0, r = null) => add('interieur', geo, kind, a, b, side * c, r, g); };
    const belt = (x) => B.ySh(x) + 0.012, lo = 0.315;
    const xl = (y) => Math.max(x0, front ? -9 : shape.xr(clamp((y - shape.y0) / 0.9, 0, 1)) + 0.02, front ? -9 : (y < 0.74 ? -1.34 + Math.sqrt(Math.max(0, 0.4 ** 2 - (y - 0.35) ** 2)) + 0.015 : -9));
    const depth = (u, y, x) => { const t = (y - lo) / (belt(x) - lo), e = Math.min(u, 1 - u); return (0.012 + 0.022 * smooth(0.62, 0.8, t) - 0.012 * smooth(0.8, 0.93, t) * 0.4 - 0.03 * smooth(0.95, 1, t) + 0.012 * bump(t, 0.12, 0.12)) * smooth(0, 0.03, e + 0.004); };
    const nx = 44, ny = 60, T = Array.from({ length: ny + 1 }, (_, j) => j / ny), b1 = 0.44, b2 = 0.74;
    const f = (i, j) => { const x0b = lerp(x0, x1, i / nx), y = lerp(lo, belt(x0b), T[j]), x = lerp(xl(y), x1, i / nx); return W(x, y, depth(i / nx, y, x)); };
    const p = sheet(nx, ny, f, { face: hp.toArray(), pick: (i, j) => (T[j] < b1 - 0.01 ? 'soft' : T[j] < b2 - 0.01 ? 'leather' : 'pad') });
    for (const [k, g] of Object.entries(p)) D(g, k);
    const row = (t, d, a = 0.05, b = 0.95) => Array.from({ length: 24 }, (_, i) => { const u = lerp(a, b, i / 23), y0 = lerp(lo, belt(lerp(x0, x1, u)), t), x = lerp(xl(y0), x1, u); return W(x, y0, depth(u, y0, x) + d); });
    D(tube(row(b2 - 0.012, 0.001), 0.0042, 60, false, 8), 'alu'); D(tube(row(b2 - 0.03, 0.0008), 0.0019, 60, false, 6), 'glow'); D(stitches(row(b2 + 0.03, 0.0014)), 'thread');
    D(tube(row(b1 - 0.006, 0.0004), 0.0022, 60, false, 6), 'pad');
    // armrest with the window keys, a pull grip, the opener and a door pocket
    const ax0 = front ? 0.0 : -0.66, ax1 = front ? 0.5 : -0.24, ay = 0.665, c = cushion({ len: ax1 - ax0, w: () => 0.036, t: () => 0.05, ns: 22, q0: 0.7, end: 0.1, sq: 5 }), a = at(ax0, ay, 0.04);
    a(c.main, 'pad'); a(c.insert, 'leather'); a(stitches(Array.from({ length: 16 }, (_, i) => c.at(lerp(0.07, 0.93, i / 15), -side * 0.7, 0.0008))), 'thread');
    const L = ax1 - ax0, kx = L * 0.74; a(RB(front ? 0.13 : 0.06, 0.006, 0.046, 0.003), 'gloss', kx, 0.0255, -0.004);
    for (const [dx, dz] of front ? [[-0.03, -0.012], [-0.03, 0.011], [0.0, -0.012], [0.0, 0.011]] : [[0, 0]]) { a(RB(0.02, 0.008, 0.016, 0.003), 'soft', kx + dx, 0.031, dz - 0.004, [0, 0, 0.12]); }
    if (front) a(CYL(0.0085, 0.008, 24), 'alu', kx + 0.04, 0.031, -0.004);
    const hx = front ? 0.62 : -0.2, hb = at(hx, 0.79, 0.032); hb(RB(0.12, 0.034, 0.008, 0.004), 'gap', 0, 0, 0); hb(RB(0.095, 0.016, 0.01, 0.005), 'alu', 0.004, 0.001, -0.009, [0, 0, 0.05]);
    const sx = front ? 0.66 : -0.3, sp = at(sx, front ? 0.47 : 0.52, 0.036), r = front ? 0.082 : 0.062; sp(CYL(r, 0.01, 56).rotateX(Math.PI / 2), 'mesh'); sp(new THREE.TorusGeometry(r + 0.001, 0.0034, 8, 64), 'alu', 0, 0, -0.005);
    const px0 = front ? 0.0 : -0.7, px1 = front ? 0.54 : -0.4, pk = sheet(24, 10, (i, j) => { const u = i / 24, v = j / 10, x = lerp(px0, px1, u), y = lerp(0.335, 0.455, v), e = smooth(0, 0.12, Math.min(u, 1 - u)); return W(x, y, 0.012 + e * (0.03 + 0.022 * v)); }, { face: hp.toArray() }).all; D(pk, 'soft'); D(tube(Array.from({ length: 16 }, (_, i) => { const u = i / 15, x = lerp(px0, px1, u); return W(x, 0.456, 0.012 + smooth(0, 0.12, Math.min(u, 1 - u)) * 0.052); }), 0.0032, 40, false, 6), 'alu');
  };
  card('lv', DOORS.front, -1, -0.02, 0.885, true); card('rv', DOORS.front, 1, -0.02, 0.885, true); card('la', DOORS.rear, -1, -1.08, -0.075, false); card('ra', DOORS.rear, 1, -1.08, -0.075, false);

  // where the live screens go (drawn at run time): position, rotation and size of flat planes in the car frame
  const planeOf = (parent, x, y, z, w, h) => { const o = new THREE.Object3D(); o.position.set(x, y, z); parent.add(o); let r = o; while (r.parent) r = r.parent; r.updateMatrixWorld(true); const q = new THREE.Quaternion(), p = new THREE.Vector3(); o.matrixWorld.decompose(p, q, new THREE.Vector3()); parent.remove(o); return { p: p.toArray(), q: q.toArray(), w, h }; };
  return { groups, screens: () => ({ rpm: planeOf(bin.g.children[0], -0.079, 0, 0.001, 0.12, 0.12), speed: planeOf(bin.g.children[0], 0.079, 0, 0.001, 0.12, 0.12), centre: planeOf(scr.g.children[0], 0, 0, 0.0064, 0.256, 0.11) }) };
}
