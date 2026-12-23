// Car3D, part 2: from data to a scene graph. Every part of the car arrives merged per material (scripts/car3d/); this file makes the real
// materials, hangs the parts on their hinges and wheels, and sorts them into the zones of carviz.js (zones[id]).
import * as THREE from '../vendor/three/three.module.min.js';
import { paintMaterial, depthMaterial, partMaterial, cabinMaterial, liningMaterial } from './car3d-materials.js';

export const ZONE_IDS = ['motor', 'versnellingsbak', 'uitlaat', 'brandstof', 'accu', 'wielen', 'remmen', 'stuur', 'verlichting',
  'spiegels', 'deuren', 'interieur', 'klimaat', 'rijhulp', 'airbags', 'netwerk', 'obd'];

// look of the technical parts when nothing is selected (x-ray restyles them per zone, see car3d-scene.js)
const KINDS = {
  metal: { color: 0x8a919b, metalness: 0.85, roughness: 0.38 },
  alu: { color: 0xb9bfc8, metalness: 1.0, roughness: 0.26 },
  rim: { color: 0x17191d, metalness: 0.85, roughness: 0.3 },
  barrel: { color: 0x0f1013, metalness: 0.6, roughness: 0.5 },
  disc: { color: 0x6d737b, metalness: 1.0, roughness: 0.34 },
  caliper: { color: 0xa4aab3, metalness: 0.6, roughness: 0.32 },
  chrome: { color: 0xdfe3e8, metalness: 1.0, roughness: 0.1 },
  dark: { color: 0x1b1e24, metalness: 0.2, roughness: 0.55 },
  rubber: { color: 0x101114, metalness: 0.0, roughness: 0.8 },
  cloth: { color: 0x26241f, metalness: 0.0, roughness: 0.95 },
  plastic: { color: 0x30343b, metalness: 0.1, roughness: 0.5 },
  glass: { color: 0x8d99a6, metalness: 1.0, roughness: 0.08 },
  lamp: { color: 0xcfd6de, metalness: 0.6, roughness: 0.15, emissive: 0x000000 },
  plate: { color: 0xd5d8dc, metalness: 0.0, roughness: 0.45 },
  liner: { color: 0x0b0c0e, metalness: 0.0, roughness: 0.95 },
};
// the cabin: cognac leather, dark upper parts, brushed metal and a line of light
const CABIN = {
  leather: { color: 0x7c4324, metalness: 0, roughness: 0.5, tex: 'leather', grain: 0.5 },
  perf: { color: 0x7c4324, metalness: 0, roughness: 0.55, tex: 'perf', grain: 0.4 },
  pad: { color: 0x1d1e22, metalness: 0, roughness: 0.55, tex: 'leather', grain: 0.55 },
  grip: { color: 0x1d1e22, metalness: 0, roughness: 0.55, tex: 'perf', grain: 0.4 },
  soft: { color: 0x202227, metalness: 0, roughness: 0.68, tex: 'leather', grain: 0.22 },
  liner2: { color: 0x74726e, metalness: 0, roughness: 0.9 },
  suede: { color: 0x74726e, metalness: 0, roughness: 0.95, tex: 'cloth', grain: 9 },
  carpet: { color: 0x25262b, metalness: 0, roughness: 1, tex: 'cloth', grain: 7 },
  mat: { color: 0x303238, metalness: 0, roughness: 1, tex: 'cloth', grain: 5 },
  belt: { color: 0x2b2d33, metalness: 0, roughness: 0.75 },
  brushed: { color: 0xa6acb5, metalness: 1, roughness: 0.34, tex: 'brushed', grain: 0.12 },
  alu: { color: 0xc6cbd2, metalness: 1, roughness: 0.24 },
  steel: { color: 0x5b6068, metalness: 0.9, roughness: 0.45 },
  mesh: { color: 0x4a4e55, metalness: 0.7, roughness: 0.45, tex: 'mesh' },
  gloss: { color: 0x08090b, metalness: 0.1, roughness: 0.12 },
  gap: { color: 0x050506, metalness: 0, roughness: 0.9 },
  thread: { color: 0xd8bf98, metalness: 0, roughness: 0.8 },
  mirror: { color: 0xb9c0c8, metalness: 1, roughness: 0.3 },
  red: { color: 0x8a1512, metalness: 0, roughness: 0.4 },
  white: { color: 0xdfe6ee, metalness: 0, roughness: 0.6, emissive: 0x4a5058 },
  glow: { color: 0x9fdcff, metalness: 0, roughness: 0.5, emissive: 0x74c8ff },
  lampc: { color: 0xfff1dc, metalness: 0, roughness: 0.4, emissive: 0x8a7f6c },
};
const CABIN_ZONES = new Set(['interieur', 'stuur', 'klimaat']);

/** Undo the difference coding of the packer, in place. A second car from the same download finds the numbers ready (head.plain). */
let plain = false;
function sum(a, step) { if (!plain) for (let i = step; i < a.length; i++) a[i] += a[i - step]; return a; }

/** The four mask textures (windows, trim, lamps, seams, holes), straight from the file. */
export function maskTextures({ head, buf, base }) {
  const out = {};
  for (const { k, w, h, off } of head.masks) {
    const t = new THREE.DataTexture(new Uint8Array(buf, base + off, w * h * 4), w, h, THREE.RGBAFormat);
    t.colorSpace = THREE.NoColorSpace; t.magFilter = THREE.LinearFilter; t.minFilter = THREE.LinearMipmapLinearFilter; t.generateMipmaps = true; t.anisotropy = 8; t.needsUpdate = true;
    out[k] = t;
  }
  return out;
}

/** One empty triangle for every shader of the car, with the same point layout as the real parts: enough to compile everything ahead (see prepare). */
export function standIns(U) {
  const g = new THREE.Group(), none = { side: null, top: null, front: null, rear: null }, layout = (flt) => {
    const geo = new THREE.BufferGeometry(), n = new THREE.InterleavedBuffer(new Int16Array(12), 4);
    geo.setAttribute('position', flt ? new THREE.BufferAttribute(new Float32Array(9), 3) : new THREE.InterleavedBufferAttribute(new THREE.InterleavedBuffer(new Int16Array(12), 4), 3, 0, true));
    geo.setAttribute('normal', new THREE.InterleavedBufferAttribute(n, 3, 0, true)); geo.setAttribute('sky', new THREE.InterleavedBufferAttribute(n, 1, 3, true)); geo.setIndex([0, 1, 2]); return geo;
  };
  const flat = layout(false), full = layout(true), mats = [];
  for (const [geo, m] of [[full, depthMaterial(U, none)], [full, paintMaterial(U, none, {})], [full, liningMaterial(U, none)], [flat, cabinMaterial(U, CABIN.pad, null)], [flat, partMaterial(KINDS.metal)]]) { const o = new THREE.Mesh(geo, m); o.frustumCulled = false; g.add(o); mats.push(m); }
  g.userData.free = () => { for (const m of mats) m.dispose(); for (const x of [flat, full]) x.dispose(); };
  return g;
}

/** plain: leave out the finest detail of the cabin (a computer without a graphics card). out.cabin lists the meshes of the cabin. */
export function buildCar(U, decals, { head, buf, base }, { plain: simple = false } = {}) {
  const root = new THREE.Group(); root.name = 'car';
  const zones = {}, nodes = { root }, hinges = {}, anchors = {}, wheels = [], doorPaints = [], cache = new Map(), out = { root, zones, hinges, anchors, wheels, doorPaints, pre: [], cabin: [] };
  for (const id of ZONE_IDS) zones[id] = { id, group: new THREE.Group(), mats: new Set(), meshes: [], paints: id === 'deuren' ? doorPaints : [] };
  for (const [k, h] of Object.entries(head.hinges)) { const group = new THREE.Group(); group.position.set(...h.p); root.add(group); nodes[`hinge:${k}`] = group; hinges[k] = { group, axis: h.axis, open: h.open, angle: 0, target: 0 }; }
  head.wheels.forEach((w, i) => { const g = new THREE.Group(), spin = new THREE.Group(); g.position.set(...w.p); if (w.left) g.rotation.y = Math.PI; g.add(spin); root.add(g); nodes[`wheel:${i}`] = g; nodes[`spin:${i}`] = spin; wheels.push({ root: g, spin, left: w.left, front: w.front }); });
  for (const [k, p] of Object.entries(head.anchors)) anchors[k] = new THREE.Vector3(...p);

  const g0 = head.grain, grain = new THREE.DataTexture(new Uint8Array(buf, base + g0.off, g0.w * g0.h * 4), g0.w, g0.h, THREE.RGBAFormat);
  grain.wrapS = grain.wrapT = THREE.RepeatWrapping; grain.magFilter = THREE.LinearFilter; grain.minFilter = THREE.LinearMipmapLinearFilter; grain.generateMipmaps = true; grain.anisotropy = 4; grain.needsUpdate = true; out.grain = grain;

  const material = (m) => {
    const key = m.paint ? `paint:${m.paint}` : `${m.zone}/${m.kind}`;
    if (cache.has(key)) return cache.get(key);
    let mat;
    if (m.paint) {
      mat = paintMaterial(U, decals, { holes: m.paint === 'body', useDecals: m.paint === 'body' || m.paint === 'door', trim: m.paint === 'trim' });
      if (m.paint === 'mirror') zones.spiegels.paints.push(mat); else if (m.paint === 'body') out.paint = mat; else doorPaints.push(mat);
    } else if (m.kind === 'tub') mat = liningMaterial(U, decals, { holes: true });
    else {
      const cabin = CABIN[m.kind] && (CABIN_ZONES.has(m.zone) || !KINDS[m.kind]), k = cabin ? CABIN[m.kind] : KINDS[m.kind] || KINDS.dark;
      mat = m.kind === 'inner' ? liningMaterial(U, decals) : cabin ? cabinMaterial(U, k, grain) : partMaterial(k);
      mat.userData.base = { color: mat.color.clone(), metalness: mat.metalness, roughness: mat.roughness, emissive: mat.emissive.clone(), kind: m.kind, cabin: !!cabin };
      zones[m.zone].mats.add(mat);
    }
    cache.set(key, mat); return mat;
  };
  plain = !!head.plain;
  for (const m of head.meshes) {
    const geo = new THREE.BufferGeometry(), q = sum(new Int16Array(buf, base + m.p, m.n * 4), 4), N = new THREE.InterleavedBuffer(sum(new Int16Array(buf, base + m.q, m.n * 4), 4), 4);
    if (m.flt) { const f = new Float32Array(m.n * 3); for (let i = 0, o = 0; i < q.length; i += 4) { f[o++] = q[i] * 1e-4; f[o++] = q[i + 1] * 1e-4; f[o++] = q[i + 2] * 1e-4; } geo.setAttribute('position', new THREE.BufferAttribute(f, 3)); }
    else geo.setAttribute('position', new THREE.InterleavedBufferAttribute(new THREE.InterleavedBuffer(q, 4), 3, 0, true));
    geo.setAttribute('normal', new THREE.InterleavedBufferAttribute(N, 3, 0, true)); geo.setAttribute('sky', new THREE.InterleavedBufferAttribute(N, 1, 3, true));
    geo.setIndex(new THREE.BufferAttribute(sum(m.wide ? new Uint32Array(buf, base + m.x, m.i) : new Uint16Array(buf, base + m.x, m.i), 1), 1));
    if (!m.flt) geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(), Math.sqrt(3));
    const mat = material(m);
    // what turns is stored once and hung on all four wheels
    for (const node of m.node === 'spin:0' ? ['spin:0', 'spin:1', 'spin:2', 'spin:3'] : [m.node]) {
      if (simple && ['thread', 'white', 'gap', 'steel', 'glow'].includes(m.kind)) continue;
      const mesh = new THREE.Mesh(geo, mat); if (mat.userData.base && mat.userData.base.cabin) out.cabin.push(mesh);
      mesh.position.set(...m.c); mesh.scale.setScalar(m.s); nodes[node].add(mesh);
      if (m.paint) mesh.renderOrder = 10;
      if (m.paint === 'body' || m.paint === 'door') {
        const key = `pre:${m.paint}`; if (!cache.has(key)) cache.set(key, depthMaterial(U, decals, { holes: m.paint === 'body' }));
        const pre = new THREE.Mesh(geo, cache.get(key)); pre.position.copy(mesh.position); pre.renderOrder = -20; nodes[node].add(pre); out.pre.push(pre);
      }
      if (m.paint === 'body') out.body = mesh; else if (m.kind === 'tub') out.tub = mesh;
      if (m.zone) { mesh.userData.zone = m.zone; if (m.shell) mesh.userData.shell = true; zones[m.zone].meshes.push(mesh); }
    }
  }
  head.plain = true;
  out.screens = head.screens;
  return out;
}
