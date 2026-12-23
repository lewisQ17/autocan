// Car3D, part 4: the studio. A dark, neutral room with a soft horizon glow and a few long soft boxes, baked to a PMREM environment (no HDR
// file, offline). Long strips above and beside the car draw long, clean highlights along the bonnet, roof, shoulder and doors; a dark
// ceiling keeps the glass dark and the paint rich instead of milky.
import * as THREE from '../vendor/three/three.module.min.js';

/** True when there is no graphics card behind this context (SwiftShader, llvmpipe, Microsoft Basic Render). */
export function softwareGl(gl) {
  const x = gl.getExtension('WEBGL_debug_renderer_info');
  return /swiftshader|llvmpipe|softpipe|software|basic render/i.test(String(gl.getParameter(x ? x.UNMASKED_RENDERER_WEBGL : gl.RENDERER)));
}

/** A stand-in with the measures of the studio light: shaders depend on those, not on the picture, so they can be compiled before the light is made. */
export function envStandIn(renderer) {
  const s = softwareGl(renderer.getContext()) ? 256 : 512, t = new THREE.Texture(); t.isRenderTargetTexture = true; t.mapping = THREE.CubeUVReflectionMapping; t.image = { width: 3 * s, height: 4 * s }; return t;
}

export function studioEnv(renderer, { dark = true } = {}) {
  const sc = new THREE.Scene();
  const dome = new THREE.SphereGeometry(40, 64, 32);
  const col = new Float32Array(dome.getAttribute('position').count * 3), p = dome.getAttribute('position');
  // brightness by elevation: a soft glow band at the horizon, a dim ceiling, a dark floor
  const top = dark ? 0.1 : 0.3, glow = dark ? 0.34 : 0.55, low = dark ? 0.13 : 0.26;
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
  box(24, 1.5, 4.6, [0, 9, 2.6]); box(24, 1.5, 4.6, [0, 9, -2.6]); box(18, 3.0, 0.7, [0, 10, 0]);
  // the sides: one tall long strip per side (a long line down the doors) and a low one for the sill
  box(13, 1.8, 4.6, [-1, 3.2, 9], [1, 1, 1.04]); box(13, 1.8, 4.2, [-1, 3.2, -9], [1.03, 1, 0.97]);
  box(26, 0.35, 2.0, [0, 1.0, 9]); box(26, 0.35, 1.8, [0, 1.0, -9]);
  // nose and tail: vertical strips, so the bumpers and the tailgate catch a line too
  box(5.0, 0.9, 2.4, [10, 3.4, 0]); box(5.0, 0.9, 2.4, [-10, 3.4, 0]);
  box(0.7, 3.0, 2.2, [9, 2.2, 7]); box(0.7, 3.0, 2.2, [-9, 2.2, -7]);
  const pm = new THREE.PMREMGenerator(renderer);
  // twice the default resolution (three r160 has no option for it): the soft boxes get straight, crisp edges in the clear coat.
  // Not when the processor has to do the drawing: four times the pixels would hold up the first frame.
  if (!softwareGl(renderer.getContext()) && typeof pm._setSize === 'function') { const set = pm._setSize; pm._setSize = function (n) { set.call(this, n * 2); }; }
  const rt = pm.fromScene(sc, 0.012);
  pm.dispose();
  sc.traverse((o) => { if (o.geometry) o.geometry.dispose(); if (o.material) o.material.dispose(); });
  return rt;
}
