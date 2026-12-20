// Car3D, part 5: the studio. A dark, neutral room with a soft horizon glow and a few long soft boxes, baked to a PMREM environment (no HDR
// file, offline). Long strips above and beside the car draw long, clean highlights along the bonnet, roof, shoulder and doors; a dark
// ceiling keeps the glass dark and the paint rich instead of milky.
import * as THREE from '../vendor/three/three.module.min.js';

export function studioEnv(renderer, { dark = true } = {}) {
  const sc = new THREE.Scene();
  const dome = new THREE.SphereGeometry(40, 64, 32);
  const col = new Float32Array(dome.getAttribute('position').count * 3), p = dome.getAttribute('position');
  // brightness by elevation: a soft glow band at the horizon, a dim ceiling, a dark floor
  const top = dark ? 0.1 : 0.3, glow = dark ? 0.46 : 0.8, low = dark ? 0.13 : 0.26;
  for (let i = 0; i < p.count; i++) {
    const t = p.getY(i) / 40, e = Math.asin(Math.max(-1, Math.min(1, t)));   // -pi/2 .. pi/2
    const band = Math.exp(-Math.pow((e - 0.12) / 0.3, 2));
    const v = e > 0 ? top + (glow - top) * band : low + (glow * 0.62 - low) * Math.exp(-Math.pow(e / 0.3, 2));
    col[i * 3] = v * 0.97; col[i * 3 + 1] = v; col[i * 3 + 2] = v * 1.04;
  }
  dome.setAttribute('color', new THREE.BufferAttribute(col, 3));
  sc.add(new THREE.Mesh(dome, new THREE.MeshBasicMaterial({ vertexColors: true, side: THREE.BackSide, toneMapped: false })));
  const k = dark ? 1 : 0.9;
  // a soft box: w x h plane facing the origin; tint = [r, g, b] multiplier
  const box = (w, h, power, pos, tint = [1, 1, 1]) => {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ color: new THREE.Color(tint[0], tint[1], tint[2]).multiplyScalar(power * k), side: THREE.DoubleSide, toneMapped: false }));
    m.position.set(...pos); m.lookAt(0, 0, 0); sc.add(m);
  };
  // overhead: two long strips along the car (bonnet, roof and shoulder get long highlights) and a weak fill between them
  box(24, 1.7, 7.0, [0, 9, 2.4]); box(24, 1.7, 7.0, [0, 9, -2.4]); box(18, 3.2, 1.6, [0, 10, 0]);
  // the sides: one tall long strip per side (a long line down the doors) and a low one for the sill
  box(22, 2.2, 5.4, [0, 3.2, 9], [1, 1, 1.04]); box(22, 2.2, 4.8, [0, 3.2, -9], [1.03, 1, 0.97]);
  box(22, 0.5, 3.0, [0, 1.0, 9]); box(22, 0.5, 2.6, [0, 1.0, -9]);
  // nose and tail: vertical strips, so the bumpers and the tailgate catch a line too
  box(2.0, 4.0, 3.2, [10, 3.0, 0]); box(2.0, 4.0, 3.2, [-10, 3.0, 0]);
  box(2.0, 3.0, 2.2, [8, 2.2, 7]); box(2.0, 3.0, 2.2, [-8, 2.2, -7]);
  const pm = new THREE.PMREMGenerator(renderer);
  const rt = pm.fromScene(sc, 0.03);
  pm.dispose();
  sc.traverse((o) => { if (o.geometry) o.geometry.dispose(); if (o.material) o.material.dispose(); });
  return rt;
}
