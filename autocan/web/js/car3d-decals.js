// Car3D, part 2: the decal masks. Windows, trim, lamps, door seams and holes are not geometry but four small data textures
// (side / top / front / rear), painted once on a canvas in car coordinates and read by the body shader (car3d-materials.js).
// Texture rows are in canvas order (top first); the shader reads v = 1 - y / ymax.
// Channels (all four masks):  R glass or lens   G black trim   B seam line   A hole (doors, arches, boot) or lamp detail (front / rear)
import * as THREE from '../vendor/three/three.module.min.js';
import { DIM, MASK, yTop, ySh, planW } from './car3d-body.js';

const lerp = (a, b, t) => a + (b - a) * t;
const smooth = (a, b, v) => { const t = Math.min(1, Math.max(0, (v - a) / (b - a))); return t * t * (3 - 2 * t); };

// ------------------------------------------------------------------ panel shapes (shared with the 3D doors)
const doorTop = (x) => yTop(x) - 0.07;
export const DOORS = {
  front: { y0: 0.27, xr: () => -0.04, xf: () => 0.915, top: doorTop },
  rear: { y0: 0.27, xr: (t) => -0.9 - 0.22 * smooth(0.5, 1, t), xf: () => -0.05, top: doorTop },
};
/** The tailgate: from the rear edge of the roof over the rear window and the spoiler lip. */
export const BOOT = { xf: -1.14, xr: -2.055, half: (x) => Math.min(lerp(0.62, 0.74, smooth(-1.14, -1.95, x)), planW(x) * 0.84 - 0.02) };   // follows the rounding of the tail
const beltAt = (x) => ySh(x) + DIM.belt;

/** Glass of a side window between two x limits: bottom on the belt line, top inside the door frame. */
function windowPoly(xa, xb, frame = 0.024) {
  const pts = [], n = 36;
  const topF = (x) => yTop(x) - 0.07 - frame;
  // trim the front/back to where the glass is at least 7 cm high
  let a = xa, b = xb;
  while (a < b && topF(a) - beltAt(a) < 0.07) a += 0.005;
  while (b > a && topF(b) - beltAt(b) < 0.07) b -= 0.005;
  for (let i = 0; i <= n; i++) { const x = lerp(a, b, i / n); pts.push([x, beltAt(x)]); }
  for (let i = n; i >= 0; i--) { const x = lerp(a, b, i / n); pts.push([x, topF(x)]); }
  return pts;
}
export const WINDOWS = {
  front: () => windowPoly(0.01, 0.95),
  rear: () => windowPoly(-1.56, -0.085),
};

// ------------------------------------------------------------------ painting
function plane(w, h) {
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  const ctx = c.getContext('2d', { willReadFrequently: true });
  ctx.fillStyle = '#000'; ctx.fillRect(0, 0, w, h);
  ctx.fillStyle = '#fff'; ctx.strokeStyle = '#fff'; ctx.lineJoin = 'round'; ctx.lineCap = 'round';
  return ctx;
}
function poly(ctx, m, pts, { fill = true, width = 0, close = true } = {}) {
  ctx.beginPath();
  pts.forEach((p, i) => { const q = m(p[0], p[1]); if (i === 0) ctx.moveTo(q[0], q[1]); else ctx.lineTo(q[0], q[1]); });
  if (close) ctx.closePath();
  if (fill) ctx.fill();
  if (width > 0) { ctx.lineWidth = width * m.s; ctx.stroke(); }
}
function disc(ctx, m, cx, cy, r) { const q = m(cx, cy); ctx.beginPath(); ctx.arc(q[0], q[1], r * m.s, 0, Math.PI * 2); ctx.fill(); }
function rrect(ctx, m, x0, y0, x1, y1, r) {
  const a = m(x0, y1), b = m(x1, y0); const rr = r * m.s;
  ctx.beginPath(); ctx.roundRect(a[0], a[1], b[0] - a[0], b[1] - a[1], rr); ctx.fill();
}
function line(ctx, m, pts, width) { ctx.lineWidth = width * m.s; poly(ctx, m, pts, { fill: false, close: false }); ctx.stroke(); }

function pack(w, h, ctxs) {
  // rows stay in canvas order (row 0 = top), so the shader samples with v = 1 - y / ymax: no per-pixel flip needed here
  const data = new Uint8Array(w * h * 4), n = w * h;
  ctxs.forEach((ctx, c) => {
    const src = ctx.getImageData(0, 0, w, h).data;
    for (let i = 0, p = c, q = 0; i < n; i++, p += 4, q += 4) data[p] = src[q];
  });
  const t = new THREE.DataTexture(data, w, h, THREE.RGBAFormat);
  t.colorSpace = THREE.NoColorSpace; t.magFilter = THREE.LinearFilter; t.minFilter = THREE.LinearMipmapLinearFilter;
  t.generateMipmaps = true; t.anisotropy = 8; t.wrapS = t.wrapT = THREE.ClampToEdgeWrapping; t.needsUpdate = true;
  return t;
}

const outline = (shape, n = 40) => {
  const pts = [], at = (s, t) => { const x = lerp(shape.xr(t), shape.xf(t), s); return [x, lerp(shape.y0, shape.top(x), t)]; };
  for (let i = 0; i <= n; i++) pts.push(at(i / n, 0));
  for (let i = 1; i <= n; i++) pts.push(at(1, i / n));
  for (let i = 1; i <= n; i++) pts.push(at(1 - i / n, 1));
  for (let i = 1; i < n; i++) pts.push(at(0, 1 - i / n));
  return pts;
};
const grow = (pts, d) => { const cx = pts.reduce((s, p) => s + p[0], 0) / pts.length, cy = pts.reduce((s, p) => s + p[1], 0) / pts.length;
  return pts.map((p) => { const dx = p[0] - cx, dy = p[1] - cy, l = Math.hypot(dx, dy) || 1; return [p[0] + dx / l * d, p[1] + dy / l * d]; }); };

function paintSide() {
  const w = 2048, h = 640, sx = w / (MASK.sx1 - MASK.sx0);
  const m = (x, y) => [(x - MASK.sx0) * sx, (1 - y / MASK.sy1) * h]; m.s = sx;
  const [R, G, B, A] = [plane(w, h), plane(w, h), plane(w, h), plane(w, h)];
  const fd = outline(DOORS.front), rd = outline(DOORS.rear);
  // R glass
  for (const k of ['front', 'rear']) poly(R, m, WINDOWS[k](), { width: 0.01 });
  // G trim: window frames, B pillar, side skirts, wheel-arch rings, door handles, bumper corners
  for (const k of ['front', 'rear']) poly(G, m, WINDOWS[k](), { width: 0.03 });
    rrect(G, m, -0.9, 0.2, 0.9, 0.262, 0.028);
    rrect(G, m, 1.7, 0.0, 2.4, 0.29, 0.03); rrect(G, m, -2.3, 0.0, -1.7, 0.36, 0.03);
  rrect(G, m, 0.085, 0.936, 0.225, 0.956, 0.01); rrect(G, m, -0.8, 0.936, -0.66, 0.956, 0.01);
  // B pillar between the door windows: gloss black, like the window frames
  poly(G, m, [[-0.09, beltAt(-0.09)], [0.02, beltAt(0.02)], [0.02, doorTop(0.02)], [-0.09, doorTop(-0.09)]], { width: 0.0 });
  // B seams: door outlines
  poly(B, m, fd, { fill: false, width: 0.0072 }); poly(B, m, rd, { fill: false, width: 0.0072 });
  // A hole: doors and arches
  poly(A, m, grow(fd, -0.003)); poly(A, m, grow(rd, -0.003));   // a hair smaller than the doors: the door skin covers the rim, no aliased gap
  for (const xw of DIM.wheelX) {
    disc(A, m, xw, DIM.wheelR, DIM.archR);
    // a satin black flare round the arch: it frames the opening and hides the pixel edge of the cut-out
    const q = m(xw, DIM.wheelR); G.save(); G.lineWidth = 0.034 * m.s; G.beginPath(); G.arc(q[0], q[1], (DIM.archR + 0.017) * m.s, 0, Math.PI * 2); G.stroke(); G.restore();
  }
  return pack(w, h, [R, G, B, A]);
}

const mirrored = (half) => [...half, ...half.slice().reverse().map(([x, z]) => [x, -z])];
function paintTop() {
  const w = 2048, h = 560, sx = w / (MASK.sx1 - MASK.sx0);
  const m = (x, z) => [(x - MASK.sx0) * sx, (1 - (z + MASK.tz) / (2 * MASK.tz)) * h]; m.s = sx;
  const [R, G, B, A] = [plane(w, h), plane(w, h), plane(w, h), plane(w, h)];
  // windscreen and rear window as plan-view outlines (the surface slopes under them)
  const ws = mirrored([[1.03, 0.69], [0.9, 0.7], [0.7, 0.68], [0.5, 0.64], [0.34, 0.6], [0.3, 0.58]]);
  poly(G, m, ws, { width: 0.04 }); poly(R, m, ws, { width: 0.01 });
  const rw = mirrored([[-1.17, 0.54], [-1.35, 0.57], [-1.55, 0.59], [-1.79, 0.62]]);
  poly(G, m, rw, { width: 0.04 }); poly(R, m, rw, { width: 0.01 });
  // seams: tailgate (cut out of the body so it can open) and bonnet (a soft U round the nose)
  const b = BOOT, bp = [];
  for (let i = 0; i <= 14; i++) bp.push([lerp(b.xf, b.xr, i / 14), b.half(lerp(b.xf, b.xr, i / 14))]);
  for (let i = 14; i >= 0; i--) bp.push([lerp(b.xf, b.xr, i / 14), -b.half(lerp(b.xf, b.xr, i / 14))]);
  poly(B, m, bp, { fill: false, width: 0.0072 }); poly(A, m, grow(bp, -0.003));
  line(B, m, [[1.06, 0.8], [1.5, 0.8], [1.88, 0.775]], 0.0072); line(B, m, [[1.06, -0.8], [1.5, -0.8], [1.88, -0.775]], 0.0072);
  line(B, m, [[1.06, 0.8], [1.06, -0.8]], 0.0072);
  return pack(w, h, [R, G, B, A]);
}

function paintFront() {
  const w = 1024, h = 512, sx = w / (2 * MASK.fz);
  const m = (z, y) => [(z + MASK.fz) * sx, (1 - y / MASK.fy1) * h]; m.s = sx;
  const [R, G, B, A] = [plane(w, h), plane(w, h), plane(w, h), plane(w, h)];
  const fill = (pts) => { G.beginPath(); pts.forEach((q, i) => { const c = m(q[0], q[1]); i ? G.lineTo(c[0], c[1]) : G.moveTo(c[0], c[1]); }); G.closePath(); G.fill(); };
  // black lower valance with the wide air intake, a splitter lip, and the narrow upper grille
  fill([[-1, 0], [1, 0], [1, 0.3], [0.8, 0.325], [0.7, 0.36], [0.64, 0.44], [0.55, 0.452], [-0.55, 0.452], [-0.64, 0.44], [-0.7, 0.36], [-0.8, 0.325], [-1, 0.3]]);
  // one trapezoid grille panel between the head lights, running down into the intake (it also covers the flat end cap of the loft)
  fill([[-0.58, 0.3], [0.58, 0.3], [0.5, 0.46], [0.4, 0.62], [0.3, 0.7], [0.16, 0.726], [0, 0.73], [-0.16, 0.726], [-0.3, 0.7], [-0.4, 0.62], [-0.5, 0.46]]);
  for (const s of [1, -1]) {
    // slim LED head light strip: a long wedge, swept up towards the wing, with a thin day-light line
    const lamp = [[0.44, 0.665], [0.58, 0.68], [0.7, 0.706], [0.79, 0.73], [0.83, 0.706], [0.8, 0.68], [0.7, 0.655], [0.58, 0.64], [0.44, 0.634]].map(([z, y]) => [z * s, y]);
    poly(R, m, lamp, { width: 0.008 });
    poly(G, m, lamp, { width: 0.03 });
    line(A, m, [[0.49, 0.652], [0.62, 0.664], [0.74, 0.686], [0.8, 0.706]].map(([z, y]) => [z * s, y]), 0.01);
    // corner air curtains
    G.beginPath(); { const p = [[0.66, 0.36], [0.82, 0.37], [0.84, 0.46], [0.7, 0.45]].map(([z, y]) => [z * s, y]); p.forEach((q, i) => { const c = m(q[0], q[1]); i ? G.lineTo(c[0], c[1]) : G.moveTo(c[0], c[1]); }); G.closePath(); G.fill(); }
  }
  line(B, m, [[-0.78, 0.79], [-0.5, 0.775], [0, 0.77], [0.5, 0.775], [0.78, 0.79]], 0.006);   // the bonnet's leading edge
  line(B, m, [[-0.62, 0.44], [-0.43, 0.44]], 0.004); line(B, m, [[0.43, 0.44], [0.62, 0.44]], 0.004);
  return pack(w, h, [R, G, B, A]);
}

function paintRear() {
  const w = 1024, h = 512, sx = w / (2 * MASK.fz);
  const m = (z, y) => [(z + MASK.fz) * sx, (1 - y / MASK.fy1) * h]; m.s = sx;
  const [R, G, B, A] = [plane(w, h), plane(w, h), plane(w, h), plane(w, h)];
  const fill = (pts) => { G.beginPath(); pts.forEach((q, i) => { const c = m(q[0], q[1]); i ? G.lineTo(c[0], c[1]) : G.moveTo(c[0], c[1]); }); G.closePath(); G.fill(); };
  // black diffuser, the plate recess
  fill([[-1, 0], [1, 0], [1, 0.46], [0.74, 0.485], [0.44, 0.5], [-0.44, 0.5], [-0.74, 0.485], [-1, 0.46]]);
  rrect(G, m, -0.26, 0.6, 0.26, 0.69, 0.012);
  // full-width tail light bar: tall clusters at the corners, one slim line between them
  const bar = [[-0.84, 0.9], [-0.81, 0.965], [-0.64, 0.972], [-0.3, 0.953], [0.3, 0.953], [0.64, 0.972], [0.81, 0.965], [0.84, 0.9], [0.7, 0.882], [0.46, 0.918], [0.3, 0.925], [-0.3, 0.925], [-0.46, 0.918], [-0.7, 0.882]];
  poly(R, m, bar, { width: 0.008 });
  poly(G, m, bar, { width: 0.03 });
  for (const s of [1, -1]) disc(A, m, 0.7 * s, 0.926, 0.02);
  return pack(w, h, [R, G, B, A]);
}

export function makeDecals() {
  return { side: paintSide(), top: paintTop(), front: paintFront(), rear: paintRear() };
}
