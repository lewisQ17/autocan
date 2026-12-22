// Car3D, part 4: the whole car as a scene graph. Body shell + glass + doors + boot from car3d-body.js, wheels with tyres, rims, brake
// discs and callipers, and the technical parts inside (engine, gearbox, exhaust, tank, battery, steering, dashboard, HVAC, airbag
// markers, driver-assist sensors, data bus, OBD port). Every zone id of carviz.js owns one group of meshes (zones[id]).
// All procedural: no model files. Generic modern sports saloon, no brand shapes.
import * as THREE from '../vendor/three/three.module.min.js';
import { RoundedBoxGeometry } from '../vendor/three/RoundedBoxGeometry.js';
import { mergeGeometries } from '../vendor/three/BufferGeometryUtils.js';
import * as B from './car3d-body.js';
import { DOORS, BOOT } from './car3d-decals.js';
import { paintMaterial } from './car3d-materials.js';

export const ZONE_IDS = ['motor', 'versnellingsbak', 'uitlaat', 'brandstof', 'accu', 'wielen', 'remmen', 'stuur', 'verlichting',
  'spiegels', 'deuren', 'interieur', 'klimaat', 'rijhulp', 'airbags', 'netwerk', 'obd'];

const V = (x, y, z) => new THREE.Vector3(x, y, z);
const RB = (w, h, d, r = 0.02, s = 3) => new RoundedBoxGeometry(w, h, d, s, r);
const CYL = (r, l, seg = 28) => new THREE.CylinderGeometry(r, r, l, seg);
const alongX = (g) => g.rotateZ(Math.PI / 2);   // cylinder axis y -> x
const alongZ = (g) => g.rotateX(Math.PI / 2);   // cylinder axis y -> z

// look of the parts when nothing is selected (x-ray restyles them per zone, see car3d.js)
const KINDS = {
  metal: { color: 0x8a919b, metalness: 0.85, roughness: 0.38 },
  alu: { color: 0xb9bfc8, metalness: 1.0, roughness: 0.26 },
  rim: { color: 0x17191d, metalness: 0.85, roughness: 0.3 },
  barrel: { color: 0x0f1013, metalness: 0.6, roughness: 0.5, side: THREE.DoubleSide },
  disc: { color: 0x6d737b, metalness: 1.0, roughness: 0.34 },
  caliper: { color: 0xa4aab3, metalness: 0.6, roughness: 0.32 },
  chrome: { color: 0xdfe3e8, metalness: 1.0, roughness: 0.1 },
  dark: { color: 0x1b1e24, metalness: 0.2, roughness: 0.55 },
  rubber: { color: 0x101114, metalness: 0.0, roughness: 0.8 },
  cloth: { color: 0x4a4038, metalness: 0.0, roughness: 0.95 },
  plastic: { color: 0x30343b, metalness: 0.1, roughness: 0.5 },
  screen: { color: 0x05070a, metalness: 0.3, roughness: 0.12, emissive: 0x0b1a24 },
  glass: { color: 0x10151b, metalness: 1.0, roughness: 0.06 },
  lamp: { color: 0xcfd6de, metalness: 0.6, roughness: 0.15, emissive: 0x000000 },
  plate: { color: 0xd5d8dc, metalness: 0.0, roughness: 0.45 },
  liner: { color: 0x0b0c0e, metalness: 0.0, roughness: 0.95, side: THREE.DoubleSide },
};

export function buildCar(U, decals) {
  const root = new THREE.Group(); root.name = 'car';
  const zones = {}, disposables = [], hinges = {}, anchors = {}, pick = [], wheels = [];
  const kindCache = new Map();
  for (const id of ZONE_IDS) { const g = new THREE.Group(); g.name = id; root.add(g); zones[id] = { id, group: g, mats: new Set(), meshes: [], paints: [] }; }

  const kindMat = (zone, kind) => {
    const key = `${zone}/${kind}`;
    if (kindCache.has(key)) return kindCache.get(key);
    const k = KINDS[kind] || KINDS.metal;
    const m = new THREE.MeshStandardMaterial({ color: k.color, metalness: k.metalness, roughness: k.roughness, emissive: k.emissive || 0x000000, envMapIntensity: 1, side: k.side || THREE.FrontSide });
    m.userData.base = { color: new THREE.Color(k.color), metalness: k.metalness, roughness: k.roughness, emissive: new THREE.Color(k.emissive || 0x000000), kind };
    kindCache.set(key, m); zones[zone].mats.add(m); disposables.push(m);
    return m;
  };
  /** add a mesh to a zone; parent defaults to the zone group. */
  const add = (zone, geo, kind, x = 0, y = 0, z = 0, rot = null, parent = null) => {
    const m = new THREE.Mesh(geo, typeof kind === 'string' ? kindMat(zone, kind) : kind);
    m.position.set(x, y, z);
    if (rot) m.rotation.set(rot[0] || 0, rot[1] || 0, rot[2] || 0);
    (parent || zones[zone].group).add(m);
    m.userData.zone = zone;
    zones[zone].meshes.push(m); disposables.push(geo); pick.push(m);
    return m;
  };
  const tube = (pts, r, seg = 80, closed = false) => new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts.map((p) => V(...p)), closed, 'centripetal'), seg, r, 10, false);
  const mirrorZ = (fn) => { fn(1); fn(-1); };

  // ================================================================== body shell, tub, glass-less inside
  const bodyGeo = B.buildBodyGeometry();
  const paint = paintMaterial(U, decals, { holes: true });
  const body = new THREE.Mesh(bodyGeo, paint); body.name = 'body'; body.renderOrder = 10; root.add(body);
  disposables.push(bodyGeo, paint);
  const tubMat = new THREE.MeshStandardMaterial({ color: 0x15181d, roughness: 0.95, metalness: 0, side: THREE.BackSide });
  const tub = new THREE.Mesh(B.buildTubGeometry(bodyGeo, 0.055), tubMat); tub.name = 'tub'; root.add(tub);
  disposables.push(tub.geometry, tubMat);

  // ================================================================== doors and boot lid (deuren)
  const doorShapes = { lv: [DOORS.front, -1], rv: [DOORS.front, 1], la: [DOORS.rear, -1], ra: [DOORS.rear, 1] };
  const paintPlain = paintMaterial(U, decals, { holes: false });
  disposables.push(paintPlain);
  const doorPaints = [], doorHinge = {};
  for (const [key, [shape, side]] of Object.entries(doorShapes)) {
    const parts = B.buildDoor(shape, side);
    const hx = shape.xf(0.5), hy = 0.62, hz = B.surfaceZ(hx, hy) * side;
    const hinge = new THREE.Group(); hinge.name = `hinge-${key}`; hinge.position.set(hx, hy, hz);
    zones.deuren.group.add(hinge);
    const skin = paintMaterial(U, decals, { holes: false }); doorPaints.push(skin); disposables.push(skin);
    const outer = new THREE.Mesh(parts.outer, skin); outer.position.set(-hx, -hy, -hz); outer.renderOrder = 10; hinge.add(outer);
    outer.userData.zone = 'deuren'; outer.userData.shell = true; zones.deuren.meshes.push(outer); pick.push(outer); disposables.push(parts.outer);
    const inner = add('deuren', parts.inner, 'dark', -hx, -hy, -hz, null, hinge);
    const rim = add('deuren', parts.rim, 'liner', -hx, -hy, -hz, null, hinge);
    inner.material.side = THREE.DoubleSide; rim.material.side = THREE.DoubleSide;
    doorHinge[key] = hinge;
    hinges[key] = { group: hinge, axis: 'y', open: side * (shape === DOORS.front ? 1.12 : 1.02), angle: 0, target: 0 };
  }
  zones.deuren.paints = doorPaints;
  {
    const parts = B.buildBoot({ xf: BOOT.xf, xr: BOOT.xr, half: BOOT.half });
    const hx = BOOT.xf, hy = B.surfaceY(hx, 0), hinge = new THREE.Group(); hinge.position.set(hx, hy, 0); zones.deuren.group.add(hinge);
    const skin = paintMaterial(U, decals, { holes: false }); doorPaints.push(skin); disposables.push(skin);
    const outer = new THREE.Mesh(parts.outer, skin); outer.position.set(-hx, -hy, 0); outer.renderOrder = 10; hinge.add(outer);
    outer.userData.zone = 'deuren'; outer.userData.shell = true; zones.deuren.meshes.push(outer); pick.push(outer); disposables.push(parts.outer);
    const inner = add('deuren', parts.inner, 'dark', -hx, -hy, 0, null, hinge); inner.material.side = THREE.DoubleSide;
    hinges.boot = { group: hinge, axis: 'z', open: -0.95, angle: 0, target: 0 };
    // load floor, seen when the tailgate is open
    add('deuren', RB(0.8, 0.05, 1.18, 0.02), 'cloth', -1.58, 0.72, 0);
  }

  // ================================================================== wheels (wielen) + brakes (remmen)
  const R = B.DIM.wheelR, lathe = (pts, seg = 60) => alongZ(new THREE.LatheGeometry(pts.map((p) => new THREE.Vector2(p[0], p[1])), seg));
  // low-profile tyre: square shoulders, a rim protector and three grooves in the tread
  const half = [[0.262, 0.096], [0.268, 0.108], [0.285, 0.1135], [0.312, 0.1125], [0.334, 0.106], [0.3455, 0.094], [0.3488, 0.078], [0.3492, 0.062], [0.342, 0.059], [0.342, 0.051], [0.3498, 0.048], [0.35, 0.03], [0.35, 0.008], [0.343, 0.005]];
  const tyreGeo = lathe([...half.map(([a, z]) => [a, -z]), ...half.slice().reverse()]);
  // rim: a dark barrel with a machined outer edge
  const barrelGeo = lathe([[0.262, -0.09], [0.24, -0.07], [0.236, 0.05], [0.246, 0.082], [0.254, 0.094]]);
  const lip = lathe([[0.25, 0.084], [0.252, 0.0965], [0.257, 0.1015], [0.2645, 0.1015], [0.267, 0.097], [0.264, 0.088]]);
  /** A spoke: an eight-sided bar from the hub to the rim edge that dishes inwards; w0 / w1 half width at hub and rim. */
  const spoke = (a0, a1, w0, w1, depth, zOff, r0 = 0.04, r1 = 0.253) => {
    const n = 7, pos = [], idx = [], p0 = [Math.cos(a0) * r0, Math.sin(a0) * r0], p1 = [Math.cos(a1) * r1, Math.sin(a1) * r1];
    const dx = p1[0] - p0[0], dy = p1[1] - p0[1], l = Math.hypot(dx, dy), nx = -dy / l, ny = dx / l;
    for (let i = 0; i <= n; i++) {
      const t = i / n, cx = p0[0] + dx * t, cy = p0[1] + dy * t, w = w0 + (w1 - w0) * t, zf = 0.07 + 0.026 * Math.pow(t, 2.2) + zOff;
      for (const [q, z] of [[-0.72, 0], [0.72, 0], [1, -0.005], [0.8, -depth], [-0.8, -depth], [-1, -0.005]]) pos.push(cx + nx * w * q, cy + ny * w * q, zf + z);
    }
    for (let i = 0; i < n; i++) for (let j = 0; j < 6; j++) { const a = i * 6 + j, b2 = i * 6 + (j + 1) % 6; idx.push(a, a + 6, b2, b2, a + 6, b2 + 6); }
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx);
    const f = g.toNonIndexed(); f.computeVertexNormals(); g.dispose(); return f;                          // hard edges: machined metal
  };
  // five pairs of arms that open into a V; a dark body with a bright machined face on top
  const arms = [], faces = [];
  for (let i = 0; i < 5; i++) for (const sg of [-1, 1]) {
    const c = Math.PI / 2 + i * Math.PI * 2 / 5, a0 = c + sg * 0.3, a1 = c + sg * 0.235;
    arms.push(spoke(a0, a1, 0.0165, 0.0125, 0.03, 0)); faces.push(spoke(a0, a1, 0.0112, 0.0082, 0.002, 0.0016, 0.062, 0.252));
  }
  const rimFace = mergeGeometries(arms), rimCut = mergeGeometries(faces);
  const hubGeo = lathe([[0.0001, 0.078], [0.024, 0.078], [0.027, 0.075], [0.03, 0.072], [0.055, 0.07], [0.064, 0.062], [0.066, 0.03]], 48);
  const backGeo = new THREE.CircleGeometry(0.262, 64).translate(0, 0, -0.045);   // hides the parts behind the wheel
  const nutGeo = mergeGeometries([0, 1, 2, 3, 4].map((i) => { const a = Math.PI / 2 + (i + 0.5) * Math.PI * 2 / 5; return alongZ(new THREE.CylinderGeometry(0.0072, 0.0085, 0.012, 6)).translate(Math.cos(a) * 0.045, Math.sin(a) * 0.045, 0.072); }));
  // ventilated, drilled disc: two faces with a gap, the holes are small dark studs
  const discGeo = mergeGeometries([lathe([[0.1, 0.012], [0.186, 0.012], [0.188, 0.01], [0.188, 0.003], [0.18, 0.003], [0.18, -0.003], [0.188, -0.003], [0.188, -0.012], [0.1, -0.012]]), lathe([[0.02, 0.03], [0.088, 0.03], [0.094, 0.024], [0.1, 0.011]], 48)]);
  const holes = []; for (let i = 0; i < 40; i++) { const a = i * Math.PI * 2 / 40, q = 0.118 + (i % 4) * 0.018; holes.push(new THREE.CircleGeometry(0.0034, 8).translate(Math.cos(a) * q, Math.sin(a) * q, 0.0126)); }
  const holeGeo = mergeGeometries(holes);
  // calliper: an arc over the edge of the disc
  const calShape = new THREE.Shape(); calShape.absarc(0, 0, 0.212, -0.46, 0.46, false); calShape.absarc(0, 0, 0.128, 0.38, -0.38, true); calShape.closePath();
  const calGeo = new THREE.ExtrudeGeometry(calShape, { depth: 0.058, bevelEnabled: true, bevelThickness: 0.007, bevelSize: 0.006, bevelSegments: 3, curveSegments: 18 }).translate(0, 0, -0.03);
  for (let i = 0; i < 4; i++) {
    const front = i < 2, left = i % 2 === 1;
    const wr = new THREE.Group(); wr.name = `wheel-${front ? 'v' : 'a'}${left ? 'l' : 'r'}`;
    wr.position.set(B.DIM.wheelX[front ? 0 : 1], R, (left ? -1 : 1) * B.DIM.wheelZ);
    if (left) wr.rotation.y = Math.PI;
    root.add(wr);
    const spin = new THREE.Group(); wr.add(spin);
    add('wielen', tyreGeo, 'rubber', 0, 0, 0, null, spin);
    for (const [geo, kind] of [[backGeo, 'rubber'], [barrelGeo, 'barrel'], [lip, 'alu'], [rimFace, 'rim'], [rimCut, 'alu'], [hubGeo, 'rim'], [nutGeo, 'chrome']]) add('wielen', geo, kind, 0, 0, 0, null, spin);
    add('remmen', discGeo, 'disc', 0, 0, 0.012, null, spin); add('remmen', holeGeo, 'rubber', 0, 0, 0.012, null, spin);
    // behind the axle in front, ahead of it at the rear; the group of a left wheel is turned round, so its x is mirrored
    add('remmen', calGeo, 'caliper', 0, 0, 0.012, [0, 0, front !== left ? Math.PI - 0.35 : 0.35], wr);
    wheels.push({ root: wr, spin, left, front });
  }
  // wheel-arch liners: the dark half-pipe behind each arch opening
  // its outer edge follows the skin of the car, so there is no gap to look through and nothing sticks out below
  const linerR = B.DIM.archR - 0.003;
  for (const xw of B.DIM.wheelX) mirrorZ((sd) => {
    const g = alongZ(new THREE.CylinderGeometry(linerR, linerR, 0.42, 64, 1, true, Math.PI * 0.42, Math.PI * 1.16)), p = g.getAttribute('position');
    for (let i = 0; i < p.count; i++) p.setZ(i, sd * (p.getZ(i) > 0 ? Math.max(0.6, B.surfaceZ(xw + p.getX(i), R + p.getY(i)) - 0.003) : 0.45));
    g.computeVertexNormals(); add('wielen', g, 'liner', xw, R, 0);
  });

  // ================================================================== engine bay (motor)
  add('motor', RB(0.5, 0.4, 0.58, 0.04), 'metal', 1.56, 0.52, 0);
  add('motor', RB(0.4, 0.1, 0.5, 0.03), 'dark', 1.56, 0.76, 0);
  for (let i = 0; i < 4; i++) {
    add('motor', alongX(CYL(0.012, 0.09, 10)), 'chrome', 1.56, 0.83, -0.18 + i * 0.12);
    add('motor', RB(0.3, 0.03, 0.05, 0.01), 'metal', 1.56, 0.8, -0.18 + i * 0.12);
    add('motor', tube([[1.36, 0.7, -0.18 + i * 0.12], [1.38, 0.84, -0.18 + i * 0.12], [1.5, 0.9, -0.18 + i * 0.12]], 0.02, 20), 'alu');
  }
  add('motor', alongZ(CYL(0.055, 0.14, 20)), 'dark', 1.82, 0.5, 0.25);
  add('motor', alongZ(CYL(0.04, 0.1, 18)), 'metal', 1.4, 0.34, -0.2);
  add('motor', RB(0.36, 0.34, 0.05, 0.015), 'plastic', 1.56, 0.56, 0.32);
  add('motor', RB(0.18, 0.12, 0.5, 0.03), 'alu', 1.27, 0.66, 0);
  add('motor', tube([[1.3, 0.7, -0.25], [1.4, 0.88, -0.2], [1.75, 0.9, -0.05], [1.8, 0.8, 0.22]], 0.035), 'alu');
  add('motor', alongZ(CYL(0.07, 0.04, 28)), 'dark', 1.57, 0.48, 0.32);
  add('motor', RB(0.06, 0.4, 0.88, 0.015), 'metal', 2.1, 0.54, 0);
  add('motor', alongX(CYL(0.19, 0.03, 28)), 'dark', 2.02, 0.5, 0);
  add('motor', RB(0.14, 0.1, 0.2, 0.03), 'plastic', 1.3, 0.78, -0.28);
  zones.motor.group.position.y = -0.075;   // the bonnet is lower than it used to be

  // ================================================================== gearbox + tunnel (versnellingsbak)
  add('versnellingsbak', alongZ(CYL(0.165, 0.32, 36)), 'alu', 1.52, 0.42, -0.5);
  add('versnellingsbak', RB(0.26, 0.28, 0.2, 0.04), 'metal', 1.4, 0.38, -0.66);
  add('versnellingsbak', alongX(CYL(0.1, 2.5, 28)).scale(1, 0.75, 1), 'metal', -0.15, 0.3, 0);
  add('versnellingsbak', alongX(CYL(0.032, 2.0, 16)), 'dark', -0.35, 0.31, 0);
  add('versnellingsbak', RB(0.34, 0.22, 0.4, 0.05), 'alu', -1.38, 0.34, 0);
  add('versnellingsbak', CYL(0.014, 0.16, 10), 'dark', 0.28, 0.6, 0.0);

  // ================================================================== exhaust (uitlaat)
  add('uitlaat', tube([[1.3, 0.5, 0.3], [1.18, 0.4, 0.3], [1.05, 0.3, 0.26], [0.3, 0.26, 0.24], [-0.4, 0.26, 0.24]], 0.03), 'metal');
  add('uitlaat', alongX(CYL(0.07, 0.4, 24)), 'alu', 0.98, 0.28, 0.26);
  add('uitlaat', alongX(new THREE.CapsuleGeometry(0.1, 0.42, 6, 18)).scale(1, 1, 1.25), 'metal', -0.75, 0.28, 0.26);
  add('uitlaat', tube([[-1.05, 0.26, 0.26], [-1.4, 0.27, 0.28]], 0.027), 'metal');
  add('uitlaat', alongX(new THREE.CapsuleGeometry(0.1, 0.34, 6, 18)).scale(1, 0.85, 1.4), 'metal', -1.6, 0.3, 0.3);
  // the tail pipe ends flush in the bumper: x of the rear face at (y, z) by bisection on the body surface, a slim chrome ring round a dark opening
  const tailFace = (y, z) => { let lo = -2.08, hi = -1.6; for (let i = 0; i < 30; i++) { const mid = (lo + hi) / 2; if (B.surfaceZ(mid, y) < z) lo = mid; else hi = mid; } return hi; };
  mirrorZ((sd) => { const ty = 0.355, tz = 0.56, tx = tailFace(ty, tz);
    if (sd > 0) add('uitlaat', tube([[-1.75, 0.3, 0.36], [-1.85, 0.32, 0.5], [tx + 0.05, ty, tz]], 0.028, 24), 'metal');
    else add('uitlaat', tube([[-1.75, 0.3, 0.2], [-1.82, 0.31, -0.2], [-1.85, 0.32, -0.45], [tx + 0.05, ty, -tz]], 0.024, 40), 'metal');
    const turn = [0, sd * 0.32, 0];
    add('uitlaat', new THREE.TorusGeometry(0.046, 0.0055, 12, 40).rotateY(Math.PI / 2).scale(9, 0.78, 1.3), 'chrome', tx + 0.03, ty, sd * tz, turn);
    add('uitlaat', alongX(CYL(0.043, 0.01, 32)).scale(1, 0.78, 1.3), 'rubber', tx + 0.034, ty, sd * tz, turn); });

  // ================================================================== fuel tank (brandstof)
  add('brandstof', RB(0.95, 0.2, 0.7, 0.08), 'plastic', -0.9, 0.32, 0.0);
  add('brandstof', tube([[-1.2, 0.34, -0.3], [-1.5, 0.5, -0.6], [-1.58, 0.8, -0.82]], 0.03), 'dark');
  add('brandstof', alongZ(CYL(0.04, 0.02, 20)), 'alu', -1.58, 0.84, -0.86);
  add('brandstof', tube([[-0.5, 0.3, -0.2], [0.4, 0.24, -0.38], [1.2, 0.3, -0.4]], 0.01), 'dark');

  // ================================================================== battery (accu)
  add('accu', RB(0.27, 0.2, 0.19, 0.015), 'dark', 1.8, 0.575, -0.52);
  add('accu', CYL(0.016, 0.03, 12), 'chrome', 1.74, 0.69, -0.47); add('accu', CYL(0.016, 0.03, 12), 'chrome', 1.86, 0.69, -0.47);
  add('accu', tube([[1.74, 0.7, -0.47], [1.5, 0.74, -0.4], [1.3, 0.7, -0.25]], 0.009), 'dark');

  // ================================================================== steering (stuur)
  const wheelAxis = V(-0.92, 0.38, 0).normalize();
  const sw = new THREE.Group(); sw.position.set(0.44, 0.99, -0.38); sw.quaternion.setFromUnitVectors(V(0, 0, 1), wheelAxis); zones.stuur.group.add(sw);
  add('stuur', new THREE.TorusGeometry(0.16, 0.018, 12, 48), 'dark', 0, 0, 0, null, sw);
  add('stuur', RB(0.3, 0.035, 0.03, 0.01), 'dark', 0, 0, 0, null, sw);
  add('stuur', RB(0.03, 0.15, 0.03, 0.01), 'dark', 0, -0.08, 0, null, sw);
  add('stuur', alongZ(CYL(0.05, 0.04, 24)), 'plastic', 0, 0, 0.01, null, sw);
  add('stuur', CYL(0.02, 0.4, 14), 'metal', 0.66, 0.85, -0.38, [0, 0, 1.2]);
  add('stuur', alongZ(CYL(0.018, 1.0, 12)), 'metal', 1.14, 0.3, 0);
  mirrorZ((s) => add('stuur', tube([[1.14, 0.3, s * 0.42], [1.26, 0.31, s * 0.62], [1.36, 0.33, s * 0.7]], 0.011), 'metal'));

  // ================================================================== dashboard + seats (interieur)
  add('interieur', RB(0.34, 0.2, 1.62, 0.07), 'plastic', 0.64, 0.87, 0, [0, 0, -0.18]);
  add('interieur', RB(0.12, 0.12, 0.42, 0.03), 'dark', 0.5, 1.0, -0.38);
  add('interieur', RB(0.012, 0.1, 0.34, 0.006), 'screen', 0.47, 1.0, -0.38, [0, 0, 0.35]);
  add('interieur', RB(0.03, 0.14, 0.24, 0.01), 'screen', 0.67, 0.97, 0.0, [0, 0, -0.25]);
  add('interieur', RB(0.8, 0.14, 0.2, 0.04), 'plastic', 0.12, 0.5, 0);
  mirrorZ((s) => {
    add('interieur', RB(0.3, 0.1, 0.34, 0.05), 'cloth', 0.0, 0.5, s * 0.37);
    add('interieur', RB(0.1, 0.5, 0.34, 0.05), 'cloth', -0.24, 0.76, s * 0.37, [0, 0, -0.22]);
    add('interieur', RB(0.06, 0.12, 0.16, 0.03), 'cloth', -0.31, 1.07, s * 0.37, [0, 0, -0.22]);
  });
  add('interieur', RB(0.3, 0.1, 1.3, 0.05), 'cloth', -0.98, 0.5, 0);
  add('interieur', RB(0.1, 0.46, 1.3, 0.05), 'cloth', -1.18, 0.74, 0, [0, 0, -0.2]);

  // ================================================================== HVAC (klimaat)
  add('klimaat', RB(0.22, 0.2, 0.5, 0.04), 'plastic', 0.8, 0.62, 0.04);
  add('klimaat', tube([[0.8, 0.7, 0.2], [0.72, 0.85, 0.3], [0.66, 0.93, 0.42]], 0.03), 'dark');
  add('klimaat', tube([[0.8, 0.7, -0.2], [0.72, 0.85, -0.1], [0.66, 0.93, 0.0]], 0.03), 'dark');
  for (let i = 0; i < 3; i++) add('klimaat', RB(0.02, 0.05, 0.1, 0.008), 'chrome', 0.59, 0.96, 0.06 + i * 0.16);
  add('klimaat', RB(0.03, 0.36, 0.78, 0.01), 'alu', 2.06, 0.5, 0);
  add('klimaat', alongZ(CYL(0.065, 0.1, 20)), 'metal', 1.7, 0.36, 0.38);

  // ================================================================== driver assist (rijhulp)
  add('rijhulp', RB(0.04, 0.1, 0.17, 0.015), 'plastic', 2.185, 0.5, 0);
  add('rijhulp', alongX(CYL(0.035, 0.02, 20)), 'dark', 2.205, 0.5, 0);
  add('rijhulp', RB(0.07, 0.06, 0.15, 0.015), 'plastic', 0.44, 1.27, 0, [0, 0, -0.52]);
  add('rijhulp', alongX(CYL(0.02, 0.03, 14)), 'glass', 0.48, 1.24, 0, [0, 0, -0.52]);
  const sensorGeo = alongX(CYL(0.015, 0.012, 14));
  for (const z of [0.3, 0.62]) mirrorZ((s) => add('rijhulp', sensorGeo, 'dark', B.noseX(z) - 0.004, 0.4, s * z));
  for (const z of [0.2, 0.46]) mirrorZ((s) => add('rijhulp', sensorGeo, 'dark', B.tailX(z) + 0.004, 0.56, s * z));

  // ================================================================== airbags (airbags): markers, not the airbags themselves
  add('airbags', alongZ(new THREE.TorusGeometry(0.06, 0.009, 8, 28)).rotateY(0.0), 'chrome', 0.46, 0.99, -0.38, [0, 1.2, 0]);
  add('airbags', alongZ(new THREE.TorusGeometry(0.075, 0.009, 8, 28)), 'chrome', 0.62, 1.0, 0.38, [0.0, 0.0, 0.2]);
  mirrorZ((s) => {
    add('airbags', tube([[0.36, 1.26, s * 0.6], [-0.3, 1.33, s * 0.63], [-0.9, 1.28, s * 0.62], [-1.15, 1.16, s * 0.58]], 0.012), 'chrome');
    add('airbags', new THREE.SphereGeometry(0.035, 14, 12), 'chrome', -0.28, 0.82, s * 0.66);
    add('airbags', new THREE.SphereGeometry(0.035, 14, 12), 'chrome', -1.0, 0.82, s * 0.66);
  });

  // ================================================================== data bus (netwerk)
  add('netwerk', tube([[1.95, 0.4, -0.5], [1.5, 0.36, -0.55], [0.7, 0.34, -0.55], [0.0, 0.34, -0.55], [-0.9, 0.34, -0.55], [-1.9, 0.38, -0.5]], 0.009), 'chrome');
  for (const [x, y, z, w] of [[1.4, 0.74, -0.34, 0.1], [1.15, 0.38, -0.5, 0.07], [0.72, 0.7, -0.3, 0.09], [0.76, 0.5, -0.42, 0.07], [0.0, 0.34, -0.3, 0.09], [-1.0, 0.36, 0.3, 0.07], [-1.9, 0.5, -0.4, 0.08]]) {
    add('netwerk', RB(w, w * 0.6, w, 0.012), 'alu', x, y, z);
    add('netwerk', tube([[x, y - w * 0.3, z], [x, 0.345, -0.55]], 0.006), 'chrome');
  }

  // ================================================================== OBD port (obd)
  const obdShape = new THREE.Shape(); obdShape.moveTo(-0.056, 0.019); obdShape.lineTo(0.056, 0.019); obdShape.lineTo(0.046, -0.019); obdShape.lineTo(-0.046, -0.019); obdShape.closePath();
  const obdG = new THREE.ExtrudeGeometry(obdShape, { depth: 0.04, bevelEnabled: true, bevelThickness: 0.004, bevelSize: 0.004, bevelSegments: 2 });
  const obd = add('obd', obdG, 'plastic', 0.76, 0.62, -0.42, [Math.PI / 2 + 0.5, 0.0, Math.PI / 2]);
  for (let i = 0; i < 8; i++) { add('obd', CYL(0.0035, 0.02, 6), 'chrome', 0, 0, 0, null, obd).position.set(-0.04 + i * 0.0115, 0.008, 0.044); add('obd', CYL(0.0035, 0.02, 6), 'chrome', 0, 0, 0, null, obd).position.set(-0.04 + i * 0.0115, -0.008, 0.044); }
  obd.rotation.order = 'YXZ';

  // ================================================================== lights (verlichting): the units behind the lenses
  mirrorZ((s) => {
    add('verlichting', new THREE.SphereGeometry(0.07, 20, 14, 0, Math.PI), 'alu', 1.97, 0.67, s * 0.6, [0, -Math.PI / 2, 0]);
    add('verlichting', alongX(CYL(0.03, 0.06, 20)), 'lamp', 2.02, 0.67, s * 0.6);
    add('verlichting', RB(0.04, 0.025, 0.2, 0.008), 'lamp', 2.02, 0.665, s * 0.5);
    add('verlichting', RB(0.04, 0.06, 0.22, 0.015), 'lamp', B.tailX(0.7) + 0.09, 0.875, s * 0.52);
  });

  // ================================================================== mirrors (spiegels)
  mirrorZ((s) => {
    const hinge = doorHinge[s > 0 ? 'rv' : 'lv'], hp = hinge.position;
    const wx = 0.78, wy = 1.012, z0 = B.surfaceZ(wx, 0.955), wz = s * (z0 + 0.135);
    const hm = paintMaterial(U, decals, { holes: false, useDecals: false }); zones.spiegels.paints.push(hm); disposables.push(hm);
    // the mirror sits on the door (parent = its hinge group), so it swings with it
    const L = (X, Y, Z) => [X - hp.x, Y - hp.y, Z - hp.z];
    // housing: an egg cut flat at the back, thinner and lower towards the tip
    const eg = new THREE.SphereGeometry(1, 28, 18), ep = eg.getAttribute('position');
    for (let i = 0; i < ep.count; i++) {
      const X = ep.getX(i), Y = ep.getY(i), Z = ep.getZ(i), sq = (v) => Math.sign(v) * Math.pow(Math.abs(v), 0.72), tip = 1 - 0.16 * (Z * s + 1) / 2;
      ep.setXYZ(i, (X > 0 ? 0.082 * X * (1 - 0.25 * Y) : 0.034 * sq(X)) * tip, 0.057 * sq(Y) * tip, 0.108 * sq(Z));
    }
    eg.computeVertexNormals();
    const mh = add('spiegels', eg, hm, ...L(wx, wy, wz), [0, s * 0.1, 0], hinge); mh.renderOrder = 10; mh.userData.shell = true;
    add('spiegels', RB(0.004, 0.07, 0.15, 0.002), 'glass', ...L(wx - 0.0345, wy, wz), [0, s * 0.1, 0], hinge);
    add('spiegels', RB(0.055, 0.014, 0.1, 0.006), 'dark', ...L(wx + 0.012, wy - 0.05, wz - s * 0.09), [s * 0.28, 0, 0], hinge);
  });

  // ================================================================== small outside parts that belong to no zone: a click goes through to the body
  const trimMat = paintMaterial(U, decals, { useDecals: false, trim: true }), finMat = paintMaterial(U, decals, { useDecals: false });
  doorPaints.push(trimMat, finMat); disposables.push(trimMat, finMat);
  const trim = (geo, mat, x = 0, y = 0, z = 0, rot = null, parent = root) => {
    const m = new THREE.Mesh(geo, mat); m.position.set(x, y, z); if (rot) m.rotation.set(...rot); m.renderOrder = 10; parent.add(m); disposables.push(geo); return m;
  };
  /** A flat blade that follows the nose or the tail in plan: from |z| = half to half, sticking out by `out`. */
  const blade = (edge, sign, halfW, out, deep, thick) => {
    const sh = new THREE.Shape(), n = 40, at = (i) => { const z = -halfW + 2 * halfW * i / n; return [edge(Math.abs(z)), z]; };
    for (let i = 0; i <= n; i++) { const [x, z] = at(i); if (i) sh.lineTo(x + sign * out, z); else sh.moveTo(x + sign * out, z); }
    for (let i = n; i >= 0; i--) { const [x, z] = at(i); sh.lineTo(x - sign * deep, z); }
    return new THREE.ExtrudeGeometry(sh, { depth: thick, bevelEnabled: true, bevelThickness: 0.003, bevelSize: 0.003, bevelSegments: 2 }).rotateX(Math.PI / 2);
  };
  trim(blade(B.noseX, 1, 0.8, 0.004, 0.2, 0.012), trimMat, -0.055, 0.222, 0);                            // front splitter
  for (const z of [-0.3, -0.15, 0, 0.15, 0.3]) trim(RB(0.2, 0.055, 0.01, 0.004), trimMat, B.tailX(Math.abs(z)) + 0.115, 0.335, z, [0, 0, 0.12]);   // diffuser fins
  { const fin = new THREE.Shape(); fin.moveTo(-0.075, 0); fin.quadraticCurveTo(-0.07, 0.04, -0.056, 0.05); fin.quadraticCurveTo(0.0, 0.03, 0.085, 0); fin.closePath();   // aerial
    trim(new THREE.ExtrudeGeometry(fin, { depth: 0.01, bevelEnabled: true, bevelThickness: 0.014, bevelSize: 0.006, bevelSegments: 5, curveSegments: 14 }).translate(0, 0, -0.005).scale(1.2, 1.1, 1), finMat, -0.98, B.yTop(-0.98) - 0.014, 0, [0, 0, 0.24]); }
  // flush door handles: a slim bright bar in a shadow gap, on the hinge of their door
  for (const [key, x, sd] of [['lv', 0.12, -1], ['rv', 0.12, 1], ['la', -0.78, -1], ['ra', -0.78, 1]]) {
    const hp = doorHinge[key].position, y = 0.872, z = B.surfaceZ(x, y);
    trim(RB(0.196, 0.026, 0.012, 0.006), trimMat, x - hp.x, y - hp.y, sd * (z - 0.002) - hp.z, [sd * 0.12, 0, 0], doorHinge[key]);
    add('deuren', RB(0.184, 0.0165, 0.014, 0.006), 'alu', x - hp.x, y - hp.y, sd * (z + 0.002) - hp.z, [sd * 0.12, 0, 0], doorHinge[key]);
  }
  // number plate at the back, without a number
  { const px = B.DIM.X0 - 0.036, py = 0.535; trim(RB(0.05, 0.128, 0.548, 0.006), trimMat, px + 0.02, py, 0); add('verlichting', RB(0.008, 0.108, 0.52, 0.003), 'plate', px - 0.006, py, 0); }
  // wipers, parked at the foot of the windscreen
  for (const [za, zb] of [[-0.48, 0.02], [0.08, 0.56]]) {
    const pt = (x, z) => [x + 0.004, B.surfaceY(x, Math.abs(z)) + 0.009, z];
    trim(tube([pt(0.985, za), pt(0.955, (za + zb) / 2), pt(0.935, zb)], 0.0055, 24), trimMat);
  }

  // ================================================================== anchors (badges, camera targets)
  const A = (id, x, y, z) => { anchors[id] = V(x, y, z); };
  A('motor', 1.5, 0.9, 0); A('versnellingsbak', 1.45, 0.55, -0.55); A('uitlaat', -1.8, 0.5, 0.3); A('brandstof', -0.9, 0.46, 0);
  A('accu', 1.8, 0.71, -0.52); A('wielen', 1.34, 0.66, 0.86); A('remmen', 1.26, 0.34, 0.74); A('stuur', 0.44, 1.17, -0.38); A('verlichting', B.noseX(0.66) - 0.01, 0.7, 0.66);
  A('spiegels', 0.8, 1.1, 1.0); A('deuren', -0.4, 0.9, 0.92); A('interieur', 0.5, 1.12, 0.1); A('klimaat', 0.8, 0.76, 0.1);
  A('rijhulp', 2.2, 0.5, 0); A('airbags', 0.62, 1.1, 0.38); A('netwerk', 0.0, 0.4, -0.55); A('obd', 0.76, 0.66, -0.42);

  return { root, zones, hinges, anchors, wheels, pick, body, tub, paint, doorPaints, disposables };
}
