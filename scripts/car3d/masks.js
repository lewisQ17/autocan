// Car3D, part 2: the decal masks. Windows, trim, lamps, door seams and holes are not geometry but four small data textures
// (side / top / front / rear), painted once on a canvas in car coordinates and read by the body shader (car3d-materials.js).
// Texture rows are in canvas order (top first); the shader reads v = 1 - y / ymax.
// Channels (all four masks):  R glass or lens   G black trim   B seam line   A hole (doors, arches, boot) or lamp detail (front / rear)
import * as THREE from '../../autocan/web/vendor/three/three.module.min.js';
import { DIM, MASK, yTop, ySh, planW } from './body.js';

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
  const lowF = (x) => beltAt(x) + 0.05 * smooth(-1.2, -1.5, x);   // a small kick-up at the end of the side glass
  while (a < b && topF(a) - lowF(a) < 0.055) a += 0.005;
  while (b > a && topF(b) - lowF(b) < 0.07) b -= 0.005;
  for (let i = 0; i <= n; i++) { const x = lerp(a, b, i / n); pts.push([x, lowF(x)]); }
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
  const w = 3072, h = 1048, sx = w / (MASK.sx1 - MASK.sx0);
  const m = (x, y) => [(x - MASK.sx0) * sx, (1 - y / MASK.sy1) * h]; m.s = sx;
  const [R, G, B, A] = [plane(w, h), plane(w, h), plane(w, h), plane(w, h)];
  const fd = outline(DOORS.front), rd = outline(DOORS.rear);
  // R glass
  for (const k of ['front', 'rear']) poly(R, m, WINDOWS[k](), { width: 0.01 });
  // G trim: window frames, B pillar, side skirts, a thin arch edge, the bars in the side glass
  for (const k of ['front', 'rear']) poly(G, m, WINDOWS[k](), { width: 0.03 });
    rrect(G, m, -0.93, 0.18, 0.93, 0.25, 0.02);
    rrect(G, m, 1.7, 0.0, 2.4, 0.262, 0.02); rrect(G, m, -2.3, 0.0, -1.7, 0.36, 0.03);
  // the bar between the rear door glass and the fixed quarter light, on the edge of the door
  { const e = []; for (let i = 0; i <= 12; i++) { const t = 0.5 + i / 24, x = DOORS.rear.xr(t); e.push([x, lerp(DOORS.rear.y0, doorTop(x), t)]); } G.save(); G.beginPath(); WINDOWS.rear().forEach((p, i) => { const q = m(p[0], p[1]); i ? G.lineTo(q[0], q[1]) : G.moveTo(q[0], q[1]); }); G.clip(); line(G, m, e, 0.034); G.restore(); }
  // B pillar between the door windows: gloss black, like the window frames
  poly(G, m, [[-0.09, beltAt(-0.09)], [0.02, beltAt(0.02)], [0.02, doorTop(0.02)], [-0.09, doorTop(-0.09)]], { width: 0.0 });
  // B seams: door outlines
  poly(B, m, fd, { fill: false, width: 0.0072 }); poly(B, m, rd, { fill: false, width: 0.0072 });
  // A hole: doors and arches
  poly(A, m, grow(fd, -0.003)); poly(A, m, grow(rd, -0.003));   // a hair smaller than the doors: the door skin covers the rim, no aliased gap
  for (const xw of DIM.wheelX) {
    disc(A, m, xw, DIM.wheelR, DIM.archR);
    // a thin black lip round the arch: it frames the opening and hides the pixel edge of the cut-out
    const q = m(xw, DIM.wheelR); G.save(); G.lineWidth = 0.012 * m.s; G.beginPath(); G.arc(q[0], q[1], (DIM.archR + 0.004) * m.s, 0, Math.PI * 2); G.stroke(); G.restore();
  }
  return pack(w, h, [R, G, B, A]);
}

const mirrored = (half) => [...half, ...half.slice().reverse().map(([x, z]) => [x, -z])];
function paintTop() {
  const w = 2048, h = 960, sx = w / (MASK.sx1 - MASK.sx0);
  const m = (x, z) => [(x - MASK.sx0) * sx, (1 - (z + MASK.tz) / (2 * MASK.tz)) * h]; m.s = sx;
  const [R, G, B, A] = [plane(w, h), plane(w, h), plane(w, h), plane(w, h)];
  // windscreen and rear window as plan-view outlines (the surface slopes under them)
  const ws = mirrored([[0.985, 0.0], [0.98, 0.3], [0.955, 0.6], [0.93, 0.69], [0.8, 0.69], [0.62, 0.66], [0.44, 0.615], [0.27, 0.565], [0.245, 0.52], [0.232, 0.3], [0.23, 0.0]]);
  poly(G, m, ws, { width: 0.04 }); poly(R, m, ws, { width: 0.01 });
  const rw = mirrored([[-1.2, 0.0], [-1.202, 0.3], [-1.215, 0.5], [-1.26, 0.545], [-1.45, 0.56], [-1.65, 0.565], [-1.735, 0.54], [-1.762, 0.3], [-1.77, 0.0]]);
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
  const w = 1536, h = 1232, sx = w / (2 * MASK.fz);
  const m = (z, y) => [(z + MASK.fz) * sx, (1 - y / MASK.fy1) * h]; m.s = sx;
  const [R, G, B, A] = [plane(w, h), plane(w, h), plane(w, h), plane(w, h)];
  const both = (ctx, half, o) => poly(ctx, m, mirrored(half.map(([z, y]) => [y, z])).map(([y, z]) => [z, y]), o);
  // the lower intake: wide and low, its ends drawn down towards the splitter
  both(G, [[0, 0.5], [0.3, 0.498], [0.47, 0.486], [0.55, 0.44], [0.6, 0.35], [0.585, 0.318], [0.4, 0.306], [0, 0.302]]);
  rrect(G, m, -1, 0, 1, 0.262, 0);                                        // valance
  // a slim gloss band joins the lamps
  both(G, [[0, 0.668], [0.2, 0.67], [0.5, 0.688], [0.5, 0.632], [0.2, 0.612], [0, 0.606]]);
  for (const s of [1, -1]) {
    // a slim wedge of a head lamp that sweeps up into the wing: three lenses and a daylight line that turns down at the inner end
    const Z = (pts) => pts.map(([z, y]) => [z * s, y]);
    const lamp = Z([[0.47, 0.676], [0.6, 0.694], [0.72, 0.717], [0.79, 0.738], [0.805, 0.736], [0.79, 0.71], [0.73, 0.668], [0.62, 0.636], [0.5, 0.626]]);
    poly(R, m, lamp, { width: 0.006 }); poly(G, m, lamp, { width: 0.02 });
    line(A, m, Z([[0.505, 0.64], [0.494, 0.672], [0.6, 0.6855], [0.72, 0.7085], [0.785, 0.7285]]), 0.0075);
    // upright air curtains at the corners
    poly(G, m, Z([[0.72, 0.5], [0.785, 0.515], [0.8, 0.43], [0.785, 0.33], [0.7, 0.318], [0.71, 0.41]]), { width: 0.01 });
  }
  // one thin line of light across the band ties the lamps together, like the bar at the back
  { const l = [[-0.5, 0.659], [-0.2, 0.642], [0, 0.638], [0.2, 0.642], [0.5, 0.659]]; line(R, m, l, 0.0075); line(A, m, l, 0.0075); }
  line(B, m, [[-0.8, 0.775], [-0.5, 0.744], [0, 0.732], [0.5, 0.744], [0.8, 0.775]], 0.006);   // the bonnet's leading edge
  return pack(w, h, [R, G, B, A]);
}

function paintRear() {
  const w = 1536, h = 1232, sx = w / (2 * MASK.fz);
  const m = (z, y) => [(z + MASK.fz) * sx, (1 - y / MASK.fy1) * h]; m.s = sx;
  const [R, G, B, A] = [plane(w, h), plane(w, h), plane(w, h), plane(w, h)];
  const both = (ctx, half, o) => poly(ctx, m, mirrored(half.map(([z, y]) => [y, z])).map(([y, z]) => [z, y]), o);
  // the diffuser, stepped up in the middle, and the bumper seam above it
  both(G, [[0, 0.452], [0.34, 0.45], [0.42, 0.425], [0.74, 0.415], [1, 0.4], [1, 0], [0, 0]]);
  line(B, m, [[-0.86, 0.655], [-0.6, 0.64], [0, 0.636], [0.6, 0.64], [0.86, 0.655]], 0.006);
  // one slim light line across the tail that opens into a blade at each corner
  const bar = [[0, 0.888], [0.36, 0.89], [0.6, 0.906], [0.8, 0.928], [0.88, 0.925], [0.885, 0.885], [0.82, 0.836], [0.66, 0.822], [0.5, 0.846], [0.36, 0.868], [0, 0.87]];
  both(G, bar, { width: 0.022 }); both(R, bar, { width: 0.002 });
  for (const s of [1, -1]) rrect(A, m, Math.min(0.6 * s, 0.68 * s), 0.84, Math.max(0.6 * s, 0.68 * s), 0.862, 0.008);
  return pack(w, h, [R, G, B, A]);
}

export function makeDecals() {
  return { side: paintSide(), top: paintTop(), front: paintFront(), rear: paintRear() };
}
