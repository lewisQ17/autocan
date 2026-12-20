// Car3D, part 4: the whole car as a scene graph. Body shell + glass + doors + boot from car3d-body.js, wheels with tyres, rims, brake
// discs and callipers, and the technical parts inside (engine, gearbox, exhaust, tank, battery, steering, dashboard, HVAC, airbag
// markers, driver-assist sensors, data bus, OBD port). Every zone id of carviz.js owns one group of meshes (zones[id]).
// All procedural: no model files. Generic modern 5-door hatchback, no brand shapes.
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
  rim: { color: 0x3a3f48, metalness: 1.0, roughness: 0.3 },
  chrome: { color: 0xdfe3e8, metalness: 1.0, roughness: 0.1 },
  dark: { color: 0x1b1e24, metalness: 0.2, roughness: 0.55 },
  rubber: { color: 0x0e0f11, metalness: 0.0, roughness: 0.92 },
  cloth: { color: 0x22252b, metalness: 0.0, roughness: 0.95 },
  plastic: { color: 0x30343b, metalness: 0.1, roughness: 0.5 },
  screen: { color: 0x05070a, metalness: 0.3, roughness: 0.12, emissive: 0x0b1a24 },
  glass: { color: 0x10151b, metalness: 1.0, roughness: 0.06 },
  lamp: { color: 0xcfd6de, metalness: 0.6, roughness: 0.15, emissive: 0x000000 },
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
  const R = B.DIM.wheelR, RS = 1.08;   // the rim parts below are drawn for a 0.225 m rim radius; RS scales them to the 19 inch look
  const tyreProfile = new THREE.SplineCurve([[0.222, -0.088], [0.25, -0.108], [0.305, -0.113], [0.327, -0.096], [0.3355, -0.06], [0.3365, 0], [0.3355, 0.06], [0.327, 0.096], [0.305, 0.113], [0.25, 0.108], [0.222, 0.088]].map((p) => new THREE.Vector2(p[0], p[1]))).getPoints(48);
  const tyreGeo = alongZ(new THREE.LatheGeometry(tyreProfile, 72)).scale(R / 0.3365, R / 0.3365, 1);
  const lip = alongZ(new THREE.LatheGeometry([[0.186, 0.092], [0.2, 0.1], [0.223, 0.1], [0.226, 0.085], [0.222, 0.07], [0.205, 0.062], [0.205, -0.07], [0.222, -0.09]].map((p) => new THREE.Vector2(p[0], p[1])), 56));
  // five twin spokes: ten slim tapered arms, each pair with a gap between, over a darker dished face
  const spokeShape = new THREE.Shape(); spokeShape.moveTo(0.045, -0.011); spokeShape.lineTo(0.2, -0.019); spokeShape.lineTo(0.2, 0.019); spokeShape.lineTo(0.045, 0.011); spokeShape.closePath();
  const spokes = [];
  for (let i = 0; i < 5; i++) for (const sg of [-1, 1]) {
    const g = new THREE.ExtrudeGeometry(spokeShape, { depth: 0.022, bevelEnabled: true, bevelThickness: 0.006, bevelSize: 0.005, bevelSegments: 2, curveSegments: 4 });
    g.translate(0, sg * 0.0, 0); g.rotateZ(i * Math.PI * 2 / 5 + sg * 0.19); g.translate(0, 0, 0.05); spokes.push(g);
  }
  const rimFace = mergeGeometries(spokes);
  const hubGeo = alongZ(CYL(0.058, 0.04, 32)).translate(0, 0, 0.065);
  const nutGeo = mergeGeometries([0, 1, 2, 3, 4].map((i) => { const a = i * Math.PI * 2 / 5; return alongZ(CYL(0.0105, 0.02, 12)).translate(Math.cos(a) * 0.04, Math.sin(a) * 0.04, 0.088); }));
  const discGeo = mergeGeometries([alongZ(CYL(0.158, 0.022, 48)).translate(0, 0, -0.012), alongZ(CYL(0.085, 0.06, 32)).translate(0, 0, 0.004)]);
  const calGeo = RB(0.1, 0.085, 0.075, 0.016);
  for (let i = 0; i < 4; i++) {
    const front = i < 2, left = i % 2 === 1;
    const wr = new THREE.Group(); wr.name = `wheel-${front ? 'v' : 'a'}${left ? 'l' : 'r'}`;
    wr.position.set(B.DIM.wheelX[front ? 0 : 1], R, (left ? -1 : 1) * B.DIM.wheelZ);
    if (left) wr.rotation.y = Math.PI;
    root.add(wr);
    const spin = new THREE.Group(); wr.add(spin);
    add('wielen', tyreGeo, 'rubber', 0, 0, 0, null, spin);
    for (const [geo, kind] of [[lip, 'alu'], [rimFace, 'rim'], [hubGeo, 'rim'], [nutGeo, 'chrome']]) add('wielen', geo, kind, 0, 0, 0, null, spin).scale.set(RS, RS, 1);
    add('remmen', discGeo, 'metal', 0, 0, 0, null, spin).scale.set(RS, RS, 1);
    const cal = add('remmen', calGeo, 'plastic', -0.115, 0.082, 0.0, [0, 0, -0.6], wr);
    cal.scale.set(front ? 1 : 0.85, front ? 1 : 0.85, 1);
    wheels.push({ root: wr, spin, left, front });
  }
  // wheel-arch liners: the dark half-pipe behind each arch opening
  const linerGeo = alongZ(new THREE.CylinderGeometry(B.DIM.archR + 0.004, B.DIM.archR + 0.004, 0.5, 48, 1, true, Math.PI * 0.42, Math.PI * 1.16));
  disposables.push(linerGeo);
  for (const xw of B.DIM.wheelX) mirrorZ((sd) => add('wielen', linerGeo, 'liner', xw, R, sd * 0.7));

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
  { const ty = 0.56, tz = 0.46, tx = tailFace(ty, tz);
    add('uitlaat', tube([[-1.85, 0.3, 0.3], [-1.95, 0.42, 0.4], [tx + 0.03, ty, tz]], 0.028, 24), 'metal');
    add('uitlaat', new THREE.TorusGeometry(0.04, 0.0065, 10, 28).rotateY(Math.PI / 2).scale(1, 0.8, 1), 'chrome', tx - 0.001, ty, tz);
    add('uitlaat', alongX(CYL(0.037, 0.02, 24)).scale(1, 0.8, 1), 'rubber', tx + 0.012, ty, tz); }

  // ================================================================== fuel tank (brandstof)
  add('brandstof', RB(0.95, 0.2, 0.7, 0.08), 'plastic', -0.9, 0.32, 0.0);
  add('brandstof', tube([[-1.2, 0.34, -0.3], [-1.5, 0.5, -0.6], [-1.58, 0.8, -0.82]], 0.03), 'dark');
  add('brandstof', alongZ(CYL(0.04, 0.02, 20)), 'alu', -1.58, 0.84, -0.86);
  add('brandstof', tube([[-0.5, 0.3, -0.2], [0.4, 0.24, -0.38], [1.2, 0.3, -0.4]], 0.01), 'dark');

  // ================================================================== battery (accu)
  add('accu', RB(0.27, 0.2, 0.19, 0.015), 'dark', 1.86, 0.7, -0.55);
  add('accu', CYL(0.016, 0.03, 12), 'chrome', 1.8, 0.82, -0.5); add('accu', CYL(0.016, 0.03, 12), 'chrome', 1.92, 0.82, -0.5);
  add('accu', tube([[1.8, 0.83, -0.5], [1.5, 0.84, -0.4], [1.3, 0.75, -0.25]], 0.009), 'dark');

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
    add('interieur', RB(0.1, 0.5, 0.34, 0.05), 'cloth', -0.24, 0.78, s * 0.37, [0, 0, -0.22]);
    add('interieur', RB(0.06, 0.12, 0.16, 0.03), 'cloth', -0.31, 1.1, s * 0.37, [0, 0, -0.22]);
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
  add('rijhulp', RB(0.07, 0.06, 0.15, 0.015), 'plastic', 0.5, 1.3, 0, [0, 0, -0.52]);
  add('rijhulp', alongX(CYL(0.02, 0.03, 14)), 'glass', 0.54, 1.27, 0, [0, 0, -0.52]);
  const sensorGeo = alongX(CYL(0.015, 0.012, 14));
  for (const z of [0.3, 0.62]) mirrorZ((s) => add('rijhulp', sensorGeo, 'dark', B.noseX(z) - 0.004, 0.4, s * z));
  for (const z of [0.2, 0.46]) mirrorZ((s) => add('rijhulp', sensorGeo, 'dark', B.tailX(z) + 0.004, 0.56, s * z));

  // ================================================================== airbags (airbags): markers, not the airbags themselves
  add('airbags', alongZ(new THREE.TorusGeometry(0.06, 0.009, 8, 28)).rotateY(0.0), 'chrome', 0.46, 0.99, -0.38, [0, 1.2, 0]);
  add('airbags', alongZ(new THREE.TorusGeometry(0.075, 0.009, 8, 28)), 'chrome', 0.62, 1.0, 0.38, [0.0, 0.0, 0.2]);
  mirrorZ((s) => {
    add('airbags', tube([[0.4, 1.28, s * 0.62], [-0.3, 1.36, s * 0.65], [-0.9, 1.3, s * 0.64], [-1.15, 1.18, s * 0.6]], 0.012), 'chrome');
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
    add('verlichting', RB(0.04, 0.025, 0.2, 0.008), 'lamp', 2.04, 0.69, s * 0.5);
    add('verlichting', RB(0.04, 0.06, 0.22, 0.015), 'lamp', B.tailX(0.7) + 0.09, 0.9, s * 0.52);
  });

  // ================================================================== mirrors (spiegels)
  mirrorZ((s) => {
    const hinge = doorHinge[s > 0 ? 'rv' : 'lv'], hp = hinge.position;
    const wx = 0.8, wy = 1.0, wz = s * (B.surfaceZ(wx, 0.97) + 0.085);
    const hm = paintMaterial(U, decals, { holes: false, useDecals: false }); zones.spiegels.paints.push(hm); disposables.push(hm);
    // the mirror sits on the door (parent = its hinge group), so it swings with it
    const L = (X, Y, Z) => [X - hp.x, Y - hp.y, Z - hp.z];
    const mh = add('spiegels', RB(0.16, 0.105, 0.08, 0.04, 4), hm, ...L(wx, wy, wz), null, hinge); mh.renderOrder = 10; mh.userData.shell = true;
    add('spiegels', RB(0.012, 0.085, 0.066, 0.006), 'glass', ...L(wx - 0.082, wy, wz), null, hinge);
    add('spiegels', RB(0.07, 0.03, 0.1, 0.012), 'plastic', ...L(wx + 0.01, wy - 0.065, wz - s * 0.06), [0, s * 0.5, 0], hinge);
  });

  // ================================================================== anchors (badges, camera targets)
  const A = (id, x, y, z) => { anchors[id] = V(x, y, z); };
  A('motor', 1.5, 0.9, 0); A('versnellingsbak', 1.45, 0.55, -0.55); A('uitlaat', -1.8, 0.5, 0.3); A('brandstof', -0.9, 0.46, 0);
  A('accu', 1.84, 0.84, -0.55); A('wielen', 1.34, 0.66, 0.86); A('remmen', 1.26, 0.34, 0.74); A('stuur', 0.44, 1.17, -0.38); A('verlichting', B.noseX(0.66) - 0.01, 0.7, 0.66);
  A('spiegels', 0.8, 1.1, 1.0); A('deuren', -0.4, 0.9, 0.92); A('interieur', 0.5, 1.12, 0.1); A('klimaat', 0.8, 0.76, 0.1);
  A('rijhulp', 2.2, 0.5, 0); A('airbags', 0.62, 1.1, 0.38); A('netwerk', 0.0, 0.4, -0.55); A('obd', 0.76, 0.66, -0.42);

  return { root, zones, hinges, anchors, wheels, pick, body, tub, paint, doorPaints, disposables };
}
