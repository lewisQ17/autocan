// Car3D, part 5: the scene controller. One instance per mounted Car3D: renderer, camera, orbit controls, picking, x-ray styling, live
// animation and the HTML badges. Render on demand: a frame is drawn only while something moves (camera, fly-to, doors, wheels,
// light fade, auto-rotate), and never while the tab is hidden or the canvas is off screen. dispose() frees everything.
import * as THREE from '../vendor/three/three.module.min.js';
import { OrbitControls } from '../vendor/three/OrbitControls.js';
import { buildCar, maskTextures, standIns, ZONE_IDS } from './car3d-model.js';
import { makeScreens } from './car3d-screens.js';
import { makeUniforms, floorMaterial, shadowTexture, SHADOW } from './car3d-materials.js';
import { studioEnv, envStandIn, softwareGl } from './car3d-env.js';
import { t } from './i18n.js';

/** The seat of the viewer in the cabin view: between the front seats, looking at the dashboard. */
const INSIDE = { eye: [-0.4, 1.15, 0], look: [0.6, 0.86, -0.02], fov: 66 };
const CABIN_ZONES = ['interieur', 'stuur', 'klimaat'];
const STATES = ['ok', 'warn', 'crit', 'info', 'none'];
const D2R = Math.PI / 180;
const AUTO_MS = 24000, RESUME_MS = 8000, FLY_MS = 700;

// camera presets per zone: az (degrees from +x, towards +z = right side), el, d (x base distance), target
const VIEW_HOME = { az: -38, el: 13, d: 1.0, t: [0, 0.5, 0], home: true };
const VIEW_COMPACT = { az: -40, el: 14, d: 1.0, t: [0, 0.6, 0], home: true };
const VIEWS = {  // d: x the base fit distance
  motor: { az: -35, el: 34, d: 0.58, t: [1.35, 0.55, 0] }, versnellingsbak: { az: -52, el: 30, d: 0.50, t: [1.2, 0.4, -0.3] },
  uitlaat: { az: 128, el: 16, d: 0.90, t: [-0.5, 0.3, 0.2] }, brandstof: { az: 218, el: 30, d: 0.76, t: [-1.0, 0.42, 0] },
  accu: { az: -48, el: 34, d: 0.36, t: [1.8, 0.75, -0.5] }, wielen: { az: 42, el: 14, d: 0.46, t: [1.38, 0.4, 0.7] },
  remmen: { az: 44, el: 12, d: 0.40, t: [1.38, 0.38, 0.7] }, stuur: { az: 150, el: 32, d: 0.36, t: [0.44, 0.96, -0.38] },
  verlichting: { az: -48, el: 14, d: 0.40, t: [2.1, 0.7, 0] }, spiegels: { az: -75, el: 18, d: 0.30, t: [0.8, 1.03, -0.95] },
  deuren: { az: -85, el: 14, d: 0.78, t: [-0.2, 0.8, -0.8] }, interieur: { az: 200, el: 44, d: 0.67, t: [0.0, 0.9, 0] },
  klimaat: { az: 215, el: 40, d: 0.36, t: [0.8, 0.72, 0] }, rijhulp: { az: -22, el: 20, d: 0.40, t: [2.2, 0.55, 0] },
  airbags: { az: 160, el: 46, d: 0.50, t: [0.3, 1.0, 0] }, netwerk: { az: -80, el: 42, d: 1.04, t: [0, 0.4, -0.2] },
  obd: { az: 205, el: 26, d: 0.26, t: [0.76, 0.65, -0.42] },
};

const lerp = (a, b, t) => a + (b - a) * t;
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
const dampTo = (cur, tgt, dt, rate = 9) => cur + (tgt - cur) * (1 - Math.exp(-rate * dt));
const wrapPi = (a) => { while (a > Math.PI) a -= 2 * Math.PI; while (a < -Math.PI) a += 2 * Math.PI; return a; };

/** Read a CSS token as a THREE.Color. The browser does the conversion (one canvas pixel), so every CSS notation works: the theme uses oklch(). */
let pixel = null;
const tokenColor = (cs, name, fallback) => cssColor((cs.getPropertyValue(name) || '').trim(), fallback);
function cssColor(v, fallback) {
  const c = new THREE.Color(fallback);
  if (!v) return c;
  if (!pixel) { const k = document.createElement('canvas'); k.width = k.height = 1; pixel = k.getContext('2d', { willReadFrequently: true }); }
  pixel.fillStyle = fallback; pixel.fillStyle = v;                 // an unknown notation leaves the fallback in place
  pixel.clearRect(0, 0, 1, 1); pixel.fillRect(0, 0, 1, 1);
  const d = pixel.getImageData(0, 0, 1, 1).data;
  return d[3] ? c.setRGB(d[0] / 255, d[1] / 255, d[2] / 255, THREE.SRGBColorSpace) : c;
}

/** Which zone a hit on the closed body counts for (hood = engine, tail = tank / exhaust, roof = interior ...). */
function bodyZone(p) {
  if (p.x > 2.0 && p.y < 0.6 && Math.abs(p.z) < 0.5) return 'rijhulp';
  if (p.x > 1.9 && p.y > 0.58 && Math.abs(p.z) > 0.4) return 'verlichting';
  if (p.x > 1.05) return 'motor';
  if (p.x < -1.95 && p.y > 0.8 && Math.abs(p.z) > 0.38) return 'verlichting';
  if (p.x < -1.7) return p.y < 0.55 ? 'uitlaat' : 'brandstof';
  if (p.y < 0.32) return 'netwerk';
  if (Math.abs(p.z) > 0.55 && p.y < 1.0) return 'deuren';
  return 'interieur';
}

export class Car3DScene {
  /** host: { stage, overlay, onSelect, onHover, compact, names }. Builds everything that does not need the car's data; prepare() does the rest. */
  constructor(host) {
    this.host = host;
    this.stage = host.stage; this.overlay = host.overlay;
    this.zonesIn = {}; this.selected = null; this.live = null; this.xrayTarget = false; this.interactive = true; this.compact = !!host.compact;
    this.frames = 0; this.cost = 0; this.samples = 0; this.need = 2; this.raf = 0; this.disposed = false;
    this.hover = null; this.visible = true; this.last = 0; this.lastRender = 0;
    this.names = host.names || {};
    this.mq = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
    this.reduced = !!(this.mq && this.mq.matches);

    const canvas = document.createElement('canvas');
    canvas.className = 'c3-canvas'; canvas.setAttribute('aria-hidden', 'true');
    this.canvas = canvas; this.stage.appendChild(canvas);
    const r = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'high-performance' });
    this.soft = softwareGl(r.getContext());                                 // no graphics card: start with few pixels, sample() raises it when a frame proves quick
    r.setPixelRatio(this.soft ? 0.5 : Math.min(window.devicePixelRatio || 1, 2));
    r.toneMapping = THREE.ACESFilmicToneMapping; r.toneMappingExposure = 1.05;
    r.setClearColor(0x000000, 0);
    this.renderer = r;
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(30, 4 / 3, 0.2, 90);
    this.U = makeUniforms();
    this.car = null; this.inside = false; this.hold = true;

    // light: the studio environment does the work, one soft key adds shape
    this.key = new THREE.DirectionalLight(0xffffff, 0.55); this.key.position.set(4, 9, -5); this.scene.add(this.key);

    // polished floor + contact shadow
    this.floor = new THREE.Mesh(new THREE.PlaneGeometry(24, 24).rotateX(-Math.PI / 2), floorMaterial()); this.floor.renderOrder = -6; this.scene.add(this.floor);
    this.shadowTex = shadowTexture();
    this.shadow = new THREE.Mesh(new THREE.PlaneGeometry(SHADOW.w, SHADOW.d).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({ map: this.shadowTex, transparent: true, depthWrite: false, opacity: 0.8 }));
    this.shadow.position.set(SHADOW.cx, 0.004, 0); this.shadow.renderOrder = -5; this.scene.add(this.shadow);

    // controls
    const c = new OrbitControls(this.camera, canvas);
    c.enableDamping = true; c.dampingFactor = 0.09; c.enablePan = false; c.minDistance = 1.7; c.maxDistance = 15;
    c.minPolarAngle = 0.1; c.maxPolarAngle = Math.PI / 2 - 0.03; c.rotateSpeed = 0.7; c.zoomSpeed = 0.7; c.autoRotateSpeed = 0.9;
    c.touches = { ONE: THREE.TOUCH.ROTATE, TWO: THREE.TOUCH.DOLLY_ROTATE };
    this.controls = c;
    c.addEventListener('start', () => { this.fly = null; this.interrupt(); });
    c.addEventListener('end', () => { this.scheduleResume(); this.invalidate(40); });
    c.addEventListener('change', () => this.invalidate(1));

    this.badgeEls = new Map(); this.tagEl = null; this.offEl = null;
    // the shaders need neither the car nor the finished light: compile them now, on stand-ins of one empty triangle, side by side with all that follows
    this.warm = standIns(this.U); this.scene.add(this.warm); this.scene.environment = envStandIn(r);
    this.compiled = r.compileAsync(this.scene, this.camera);
    this.theme(); this.fit();
    this.applyView(this.compact ? VIEW_COMPACT : VIEW_HOME);
    this.autoRotate = !this.reduced; this.arUntil = performance.now() + AUTO_MS;
    c.autoRotate = this.autoRotate;
    this.setupListeners();
  }

  /** Get everything onto the graphics card without holding up the page: the driver compiles the shaders side by side while the masks upload. Then draw. */
  async prepare(files, live) {
    const warm = this.warm, ready = this.compiled.then(() => { if (!this.disposed && !this.soft) this.renderer.render(this.scene, this.camera); });
    const [model, masks] = await Promise.all([files.model, files.masks]);
    if (this.disposed) return;
    this.decals = maskTextures(masks); this.car = buildCar(this.U, this.decals, model, { plain: this.soft }); this.screens = makeScreens(this.car);
    this.screens.draw(live); this.restyle();
    for (const t of [...Object.values(this.decals), this.car.grain]) this.renderer.initTexture(t);
    await ready;
    if (this.disposed) return;
    this.scene.remove(warm); this.scene.add(this.car.root);
    if (this.soft) {                                                          // the processor draws: first the car, the cabin a moment later
      for (const m of this.car.cabin) m.visible = false;
      setTimeout(() => { if (this.disposed) return; for (const m of this.car.cabin) m.visible = true; this.invalidate(1); }, 400);
    }
    this.draw(); warm.userData.free();
    this.hold = false; this.arUntil = performance.now() + AUTO_MS; this.invalidate(3);
  }

  // ------------------------------------------------------------------ theme
  theme() {
    const cs = getComputedStyle(this.stage);
    const bg = tokenColor(cs, '--bg', '#070c17'), lum = bg.r * 0.3 + bg.g * 0.59 + bg.b * 0.11;
    this.dark = lum < 0.5;
    // the floor has to disappear into whatever is behind the canvas: the first element up the tree that paints a background
    let back = bg;
    for (let el = this.stage; el; el = el.parentElement) { const c = getComputedStyle(el).backgroundColor; if (c && !/^(transparent|rgba\(0, 0, 0, 0\))$/.test(c)) { back = cssColor(c, '#070c17'); break; } }
    const sig = ['--ok', '--warn', '--crit', '--info', '--text-3', '--accent', '--bg'].map((n) => (cs.getPropertyValue(n) || '').trim()).join('|') + back.getHexString();
    if (sig === this.themeSig) return;                 // an attribute changed, but not a colour: nothing to rebuild
    this.themeSig = sig;
    this.col = { ok: tokenColor(cs, '--ok', '#55d095'), warn: tokenColor(cs, '--warn', '#f3b544'), crit: tokenColor(cs, '--crit', '#ff7070'),
      info: tokenColor(cs, '--info', '#72b3ff'), none: tokenColor(cs, '--text-3', '#8592aa'), accent: tokenColor(cs, '--accent', '#52d0c3'), bg, line: tokenColor(cs, '--text-3', '#8592aa') };
    this.U.uAccent.value.copy(this.col.accent);
    this.U.uGhost.value.copy(this.col.none);
    this.floor.material.uniforms.uCol.value.copy(this.col.line);
    this.floor.material.uniforms.uBg.value.copy(back);
    this.floor.material.uniforms.uAlpha.value = this.dark ? 1.0 : 0.25;
    this.shadow.material.opacity = this.dark ? 0.9 : 0.75;
    if (this.envRT) this.envRT.dispose();
    this.envRT = studioEnv(this.renderer, { dark: this.dark });
    this.scene.environment = this.envRT.texture;
    this.U.uCabin.value = this.cabinLight();
    this.key.intensity = this.dark ? 0.5 : 0.7;
    this.renderer.toneMappingExposure = this.dark ? 1.08 : 1.0;
    this.restyle();
    this.invalidate(2);
  }

  /** How bright the cabin is lit: from outside a little, from the seats as eyes get used to it. */
  cabinLight() { return (this.dark ? 2.1 : 1.4) * (this.inside ? 1.25 : 1); }

  // ------------------------------------------------------------------ props
  apply({ zones, selected, live, xray, interactive, names, inside = false }) {
    const selChanged = selected !== this.selected;
    this.zonesIn = zones || {}; this.live = live || null; this.interactive = interactive; this.names = names || this.names;
    this.selected = ZONE_IDS.includes(selected) ? selected : null;
    this.xrayTarget = !!xray && !inside;
    this.restyle(); this.syncLive(); this.syncBadges(); this.screens.draw(live);
    if (!!inside !== this.inside) this.setInside(!!inside);
    if (selChanged && this.selected && !this.compact && !this.inside) this.flyTo(VIEWS[this.selected]);
    this.canvas.style.cursor = interactive ? 'grab' : 'default';
    this.invalidate(2);
  }
  stateOf(id) { const z = this.zonesIn[id] || {}; return STATES.includes(z.state) ? z.state : 'none'; }
  countOf(id) { const z = this.zonesIn[id] || {}; return Number(z.count) > 0 ? Number(z.count) : 0; }

  // ------------------------------------------------------------------ styling of the zones (solid / x-ray / hover / selected)
  restyle() {
    if (!this.car) return;
    const x = this.xrayTarget;
    this.U.uX.target = x ? 1 : 0;
    this.car.tub.visible = !x;
    for (const m of this.car.pre) m.visible = !x;
    // markers and wires are for the x-ray view: behind the glass of the closed car they only look like loose balls
    this.screens.show(!x || CABIN_ZONES.includes(this.selected));
    for (const id of ['airbags', 'netwerk']) for (const m of this.car.zones[id].meshes) m.visible = x;
    for (const id of ZONE_IDS) {
      const z = this.car.zones[id], st = this.stateOf(id), col = this.col[st], sel = this.selected === id, hov = this.hover === id;
      for (const m of z.mats) {
        const b = m.userData.base;
        m.transparent = false; m.opacity = 1; m.depthWrite = true; m.depthTest = true; m.emissiveIntensity = 1; m.envMapIntensity = 1;
        const cabin = b.cabin && this.selected === 'interieur';       // the cabin keeps its own materials when it is the chosen part
        if (x && cabin) {
          m.color.copy(b.color); m.metalness = b.metalness; m.roughness = b.roughness; m.emissive.copy(b.emissive).lerp(col, 0.008);
          if (['suede', 'liner2', 'lampc'].includes(b.kind)) { m.transparent = true; m.opacity = 0; m.depthWrite = false; }   // the roof parts would hang in front
        } else if (x && b.cabin && !sel && ['thread', 'white', 'glow', 'gap', 'mesh'].includes(b.kind)) {
          m.transparent = true; m.opacity = 0; m.depthWrite = false;  // small detail only clutters the ghost
        } else if (x && sel) {
          m.color.copy(b.color).lerp(col, 0.78); m.metalness = Math.min(b.metalness, 0.35); m.roughness = Math.max(b.roughness, 0.45);
          m.emissive.copy(col); m.emissiveIntensity = this.dark ? 0.55 : 0.4;
        } else if (x) {
          const tint = st === 'warn' || st === 'crit';
          m.color.copy(b.color).lerp(tint ? col : this.col.none, tint ? 0.5 : 0.55); if (!tint && this.dark) m.color.multiplyScalar(0.6); m.metalness = 0.2; m.roughness = 0.7; m.emissive.set(0x000000);
          m.transparent = true; m.opacity = (tint ? 0.24 : (this.dark ? 0.2 : 0.18)) * (b.cabin ? 0.6 : 1); m.depthWrite = false; m.envMapIntensity = 0.4;
        } else {
          m.color.copy(b.color); m.metalness = b.metalness; m.roughness = b.roughness; m.emissive.copy(b.emissive);
        }
        if (hov && !sel && b.cabin && !x) { m.emissive.lerp(this.col.accent, 0.12); } else if (hov && !sel) { m.emissive.copy(this.col.accent); m.emissiveIntensity = 0.5; m.transparent = true; m.opacity = Math.max(m.opacity, 0.78); m.depthTest = false; m.depthWrite = false; }
        m.needsUpdate = false;
      }
      for (const p of z.paints) { p.userData.u.uSel.value = x && sel ? 1 : 0; p.userData.u.uSelCol.value.copy(col); }
      z.group.renderOrder = hov ? 20 : 0;
      for (const mesh of z.meshes) mesh.renderOrder = hov && !sel && !(mesh.material.userData.base && mesh.material.userData.base.cabin && !x) ? 20 : (mesh.userData.shell ? 10 : 0);
    }
    // the paint shell: depth is written in solid mode only, so the parts inside stay visible when ghosted
    this.car.paint.depthWrite = !x;
    for (const p of this.car.doorPaints) p.depthWrite = !x;
    this.invalidate(2);
  }

  // ------------------------------------------------------------------ live state
  syncLive() {
    const L = this.live || {}, conn = this.live ? L.connected !== false : true;
    this.conn = conn;
    this.speed = conn && Number.isFinite(L.speed) ? L.speed : 0;
    this.moving = !!(this.live && conn && L.moving && this.speed > 0.3);
    const d = (this.live && conn && L.doors) || {};
    const map = { lv: 'lv', rv: 'rv', la: 'la', ra: 'ra', boot: 'boot' };
    for (const k of Object.keys(map)) { const h = this.car.hinges[k]; h.target = d[k] ? h.open : 0; if (this.reduced) h.angle = h.target; }
    this.tgt = { head: conn && this.live && L.lights ? 1 : 0, tail: conn && this.live && L.lights ? 0.5 : 0, rev: conn && this.live && L.reverse ? 1 : 0, off: conn ? 0 : 1 };
    if (this.reduced) { this.U.uHead.value = this.tgt.head; this.U.uTail.value = this.tgt.tail; this.U.uRev.value = this.tgt.rev; this.U.uOff.value = this.tgt.off; }
    if (this.tgt.head && !this.beamHead) this.buildBeams();                 // made when the lights first go on
    this.invalidate(2);
  }

  buildBeams() {
    const mk = (len, rad, col, op) => {
      const g = new THREE.ConeGeometry(rad, len, 28, 1, true); g.rotateZ(Math.PI / 2); g.translate(len / 2, 0, 0);   // apex at the lamp, opening forwards
      const alpha = new Float32Array(g.getAttribute('position').count);
      for (let i = 0; i < alpha.length; i++) alpha[i] = Math.pow(1 - g.getAttribute('position').getX(i) / len, 1.5);
      g.setAttribute('alpha', new THREE.BufferAttribute(alpha, 1));
      const m = new THREE.ShaderMaterial({ transparent: true, depthWrite: false, side: THREE.DoubleSide,
        uniforms: { uCol: { value: new THREE.Color(col) }, uOp: { value: op } },
        vertexShader: 'attribute float alpha; varying float vA; varying vec3 vN; varying vec3 vV; void main(){ vA = alpha; vN = normalize(normalMatrix * normal); vec4 mv = modelViewMatrix * vec4(position,1.0); vV = normalize(-mv.xyz); gl_Position = projectionMatrix * mv; }',
        fragmentShader: 'uniform vec3 uCol; uniform float uOp; varying float vA; varying vec3 vN; varying vec3 vV; void main(){ float f = pow(abs(dot(normalize(vN), normalize(vV))), 1.6); gl_FragColor = vec4(uCol, uOp * vA * f); }' });
      return { g, m };
    };
    this.beamHead = new THREE.Group(); this.beamHead.visible = false; this.beamHead.renderOrder = 30;
    const b = mk(3.0, 0.85, 0xffe9b0, 0.34);
    for (const s of [1, -1]) { const mesh = new THREE.Mesh(b.g, b.m); mesh.position.set(2.05, 0.665, s * 0.6); mesh.rotation.z = -0.1; mesh.scale.set(1, 0.5, 1); mesh.renderOrder = 30; this.beamHead.add(mesh); }
    this.scene.add(this.beamHead);
    this.beamMat = b.m; this.beamGeo = b.g;
  }

  // ------------------------------------------------------------------ camera
  fit() {
    const w = Math.max(1, this.stage.clientWidth), h = Math.max(1, this.stage.clientHeight);
    this.size = { w, h };
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h; this.camera.updateProjectionMatrix();
    const vf = this.camera.fov * D2R, hf = 2 * Math.atan(Math.tan(vf / 2) * this.camera.aspect);
    const dist = (R) => R / Math.sin(Math.min(vf, hf) / 2);
    this.refDist = dist(2.3);                       // close-ups are multiples of this
    this.baseDist = dist(this.compact ? 1.8 : (this.camera.aspect > 1.7 ? 1.47 : this.camera.aspect > 1.4 ? 1.64 : 1.78));   // a wide stage has room to spare sideways, so the car can be bigger   // the home view fills the stage
  }
  sph() {
    const off = this.camera.position.clone().sub(this.controls.target), d = off.length();
    return { az: Math.atan2(off.z, off.x), el: Math.asin(off.y / d), d, t: this.controls.target.clone() };
  }
  setSph(s) {
    const c = Math.cos(s.el);
    this.controls.target.copy(s.t);
    this.camera.position.set(s.t.x + s.d * c * Math.cos(s.az), s.t.y + s.d * Math.sin(s.el), s.t.z + s.d * c * Math.sin(s.az));
    this.camera.lookAt(s.t);
  }
  viewToSph(v) { return { az: v.az * D2R, el: Math.max(0.04, v.el * D2R), d: Math.max(this.controls.minDistance, v.d * (v.home ? this.baseDist : this.refDist)), t: new THREE.Vector3(...v.t) }; }
  applyView(v) { this.setSph(this.viewToSph(v)); this.controls.update(); this.invalidate(2); }
  flyTo(v) {
    if (!v) return;
    this.interrupt(); this.scheduleResume();
    const to = this.viewToSph(v);
    if (this.reduced) { this.fly = null; this.setSph(to); this.controls.update(); this.invalidate(2); return; }
    this.fly = { t0: performance.now(), from: this.sph(), to };
    this.invalidate(2);
  }
  /** Step into the cabin or out of it: a short fade instead of a flight through the roof. Inside, dragging turns your head. */
  setInside(on) {
    this.inside = on; this.interrupt(); this.fly = null; clearTimeout(this.fadeT);
    const go = () => {
      if (this.disposed) return;
      const c = this.controls, cam = this.camera;
      this.U.uCabin.value = this.cabinLight(); this.scene.background = on ? this.envRT.texture : null; this.scene.backgroundBlurriness = 0.4; this.scene.backgroundIntensity = 0.7;
      cam.fov = on ? INSIDE.fov : 30; cam.near = on ? 0.03 : 0.2;
      c.minDistance = on ? 0.01 : 1.7; c.maxDistance = on ? 0.01 : 15; c.rotateSpeed = on ? -0.32 : 0.7; c.enableZoom = !on;
      c.minPolarAngle = on ? 0.75 : 0.1; c.maxPolarAngle = on ? 2.35 : Math.PI / 2 - 0.03;
      this.fit();
      if (on) { const e = new THREE.Vector3(...INSIDE.eye), d = new THREE.Vector3(...INSIDE.look).sub(e).normalize(); c.target.copy(e).addScaledVector(d, 0.01); cam.position.copy(e); cam.lookAt(c.target); c.update(); }
      else { this.applyView(this.selected && !this.compact ? VIEWS[this.selected] : this.compact ? VIEW_COMPACT : VIEW_HOME); this.scheduleResume(); }
      this.canvas.style.opacity = ''; this.invalidate(3);
    };
    if (this.reduced) go(); else { this.canvas.style.opacity = '0'; this.fadeT = setTimeout(go, 170); }
  }
  resetView() { if (this.inside) { this.setInside(true); return; } this.flyTo(this.compact ? VIEW_COMPACT : VIEW_HOME); this.scheduleResume(); }

  interrupt() {
    this.autoRotate = false; this.controls.autoRotate = false;
    clearTimeout(this.resumeT);
  }
  scheduleResume() {
    clearTimeout(this.resumeT);
    if (this.inside || this.reduced || this.disposed) return;
    this.resumeT = setTimeout(() => { if (this.disposed || this.reduced) return; this.autoRotate = true; this.controls.autoRotate = true; this.arUntil = performance.now() + AUTO_MS; this.invalidate(2); }, RESUME_MS);
  }
  stopAutoRotate() { this.interrupt(); this.invalidate(1); }

  // ------------------------------------------------------------------ the loop
  invalidate(n = 1) {
    this.need = Math.max(this.need, n);
    if (!this.raf && !this.disposed && this.running()) this.raf = requestAnimationFrame((t) => this.tick(t));
  }
  running() { return !this.hold && this.visible && !document.hidden; }

  tick(now) {
    this.raf = 0;
    if (this.disposed || !this.running()) return;
    const dt = Math.min(0.1, this.last ? (now - this.last) / 1000 : 0.016); this.last = now;
    let busy = false;
    const U = this.U;

    // x-ray fade
    if (U.uX.target !== undefined) {
      const tx = U.uX.target, nx = this.reduced ? tx : dampTo(U.uX.value, tx, dt, 8);
      if (Math.abs(nx - tx) < 0.004) U.uX.value = tx; else { U.uX.value = nx; busy = true; }
    }
    // lights, desaturation
    if (this.tgt) {
      for (const [k, u] of [['head', U.uHead], ['tail', U.uTail], ['rev', U.uRev], ['off', U.uOff]]) {
        const t = this.tgt[k], n = this.reduced ? t : dampTo(u.value, t, dt, 7);
        if (Math.abs(n - t) < 0.01) u.value = t; else { u.value = n; busy = true; }
      }
      if (this.beamHead) { this.beamHead.visible = U.uHead.value > 0.02; this.beamMat.uniforms.uOp.value = (this.dark ? 0.55 : 0.6) * U.uHead.value; }
      this.updateOffBadge();
    }
    // doors
    for (const h of Object.values(this.car.hinges)) {
      const n = this.reduced ? h.target : dampTo(h.angle, h.target, dt, 6.5);
      if (Math.abs(n - h.target) < 0.002) h.angle = h.target; else { h.angle = n; busy = true; }
      h.group.rotation[h.axis] = h.angle;
    }
    // wheels
    if (this.moving) {
      const w = Math.min(16, (this.speed / 3.6) / 0.35);
      for (const wh of this.car.wheels) wh.spin.rotation.z += (wh.left ? 1 : -1) * w * dt;
      busy = true;
    }
    // camera fly-to
    if (this.fly) {
      const f = this.fly, t = Math.min(1, Math.max(0, now - f.t0) / (f.ms || FLY_MS)), e = ease(t);
      const s = { az: f.from.az + wrapPi(f.to.az - f.from.az) * e, el: lerp(f.from.el, f.to.el, e), d: lerp(f.from.d, f.to.d, e), t: f.from.t.clone().lerp(f.to.t, e) };
      this.setSph(s);
      if (t >= 1) this.fly = null;
      busy = true;
    }
    // auto-rotate runs for a limited time, then the loop can stop
    if (this.autoRotate && (this.reduced || performance.now() > this.arUntil)) {
      this.autoRotate = false; this.controls.autoRotate = false;
      // the turn is over: glide back to the three-quarter view instead of stopping side-on (no new turn is planned, so the picture then rests)
      if (!this.reduced && !this.selected) { this.fly = { t0: performance.now(), ms: 2600, from: this.sph(), to: this.viewToSph(this.compact ? VIEW_COMPACT : VIEW_HOME) }; busy = true; }
    }
    const moved = this.controls.update(dt);
    if (moved || this.autoRotate) busy = true;

    const continuous = this.moving || this.autoRotate;
    const draw = this.need > 0 || busy;
    if (busy && this.crisp && this.workRatio) { this.setRatio(this.workRatio); this.workRatio = 0; }   // moving again: back to the quick resolution
    if (draw) this.crisp = false;
    // never draw faster than the GPU can finish (a slow or software GPU would queue frames and freeze the page); 30 fps for continuous motion
    const gap = Math.max(this.cost > 30 ? Math.min(700, this.cost * 1.15) : 0, continuous && !this.fly ? 30 : 0);
    if (draw && now - this.lastRender >= gap) {
      const t0 = performance.now();
      this.draw();
      this.frames++; this.lastRender = now;
      this.updateOverlay();
      this.need = Math.max(0, this.need - 1);
      this.sample(t0);
    }
    // moving the camera fires 'change', which may already have asked for the next frame: never start a second chain next to it
    // at rest: if the resolution was lowered to keep the motion smooth, draw one last picture at full sharpness
    if (!busy && this.need <= 0 && !this.crisp) {
      this.crisp = true; const max = Math.min(window.devicePixelRatio || 1, 2), pr = this.renderer.getPixelRatio();
      if (pr < max - 0.01 && this.cost < 400) { this.setRatio(max); this.draw(); this.frames++; this.workRatio = pr; }
    }
    if (busy || this.need > 0) { if (!this.raf) this.raf = requestAnimationFrame((t) => this.tick(t)); }
    else this.last = 0;
  }

  /** One frame: first the car upside down (its reflection), then the floor and the car itself. Slow GPUs and the x-ray view skip the reflection. */
  draw() {
    const r = this.renderer, root = this.car.root;
    r.getDrawingBufferSize(this.floor.material.uniforms.uRes.value);
    r.autoClear = false; r.clear();
    if (this.mirror && !this.inside && this.U.uX.value < 0.5 && this.camera.position.y > 0.05) {
      const rest = [this.floor, this.shadow, this.beamHead].filter(Boolean), was = rest.map((o) => o.visible);
      for (const o of rest) o.visible = false;
      root.scale.y = -1; r.render(this.scene, this.camera);
      root.scale.y = 1; rest.forEach((o, i) => { o.visible = was[i]; }); r.clearDepth();
    }
    r.render(this.scene, this.camera);
    r.autoClear = true;
  }

  setRatio(n) { this.renderer.setPixelRatio(n); this.renderer.setSize(this.size.w, this.size.h, false); }

  /** Measure what a frame really costs (now and then, with a finish) and trade resolution for speed on slow GPUs. */
  sample(t0) {
    this.samples = (this.samples || 0) + 1;
    if (this.samples > 3 && this.samples % (this.mirror ? 40 : 8) !== 0) return;
    const gl = this.renderer.getContext();
    gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, this.px || (this.px = new Uint8Array(4)));   // waits until the GPU is done with the frame
    const c = performance.now() - t0;
    // the floor reflection costs a second pass: only on when a frame has proved to be quick (the first ones compile the shaders)
    if (this.samples >= 3) { if (c > 34) this.mirror = false; else if (c < 20 && !this.mirror) { this.mirror = true; this.need = Math.max(this.need, 1); } }
    this.cost = this.cost ? this.cost * 0.4 + c * 0.6 : c;
    const max = Math.min(window.devicePixelRatio || 1, 2), pr = this.renderer.getPixelRatio();
    let n = pr;
    if (this.cost > 60 && pr > 0.55) n = Math.max(0.5, pr * 0.72);
    else if (this.cost < 14 && pr < max) n = Math.min(max, pr * 1.25);
    if (Math.abs(n - pr) > 0.01) { this.setRatio(n); this.cost = 0; this.samples = 0; this.need = Math.max(this.need, 1); }
  }

  // ------------------------------------------------------------------ badges (HTML anchored to 3D points)
  syncBadges() {
    const want = new Set(ZONE_IDS.filter((id) => ['warn', 'crit'].includes(this.stateOf(id))));
    for (const [id, el] of this.badgeEls) if (!want.has(id)) { el.remove(); this.badgeEls.delete(id); }
    for (const id of want) {
      let el = this.badgeEls.get(id);
      if (!el) {
        el = document.createElement('button'); el.type = 'button'; el.tabIndex = -1; el.setAttribute('aria-hidden', 'true'); el.className = 'c3-badge'; el.dataset.zone = id;
        el.addEventListener('click', (e) => { e.stopPropagation(); if (this.interactive && this.host.onSelect) this.host.onSelect(id); });
        this.overlay.appendChild(el); this.badgeEls.set(id, el);
      }
      el.dataset.state = this.stateOf(id);
      const n = this.countOf(id); el.textContent = n > 9 ? '9+' : n > 0 ? String(n) : '!';
      el.style.pointerEvents = this.interactive ? 'auto' : 'none';
    }
    // tag with the name of the selected zone
    if (this.selected && !this.compact) {
      if (!this.tagEl) { this.tagEl = document.createElement('div'); this.tagEl.className = 'c3-tag'; this.tagEl.setAttribute('aria-hidden', 'true'); this.overlay.appendChild(this.tagEl); }
      this.tagEl.dataset.state = this.stateOf(this.selected);
      this.tagEl.textContent = this.names[this.selected] || this.selected;
    } else if (this.tagEl) { this.tagEl.remove(); this.tagEl = null; }
    this.updateOffBadge();
    this.invalidate(2);
  }
  updateOffBadge() {
    const off = !this.conn;
    if (off && !this.offEl) { this.offEl = document.createElement('div'); this.offEl.className = 'c3-off'; this.offEl.setAttribute('aria-hidden', 'true'); this.offEl.textContent = t('Niet verbonden'); this.overlay.appendChild(this.offEl); this.invalidate(2); }
    else if (!off && this.offEl) { this.offEl.remove(); this.offEl = null; }
  }
  project(p, out = new THREE.Vector3()) {
    out.copy(p).project(this.camera);
    return { x: (out.x * 0.5 + 0.5) * this.size.w, y: (-out.y * 0.5 + 0.5) * this.size.h, behind: out.z > 1 || out.z < -1 };
  }
  updateOverlay() {
    const tmp = new THREE.Vector3(), place = (el, id, dx = 0, dy = 0) => {
      const a = this.car.anchors[id]; if (!a || !el) return;
      const q = this.project(a, tmp);
      el.style.transform = `translate(${(q.x + dx).toFixed(1)}px, ${(q.y + dy).toFixed(1)}px) translate(-50%, -50%)`;
      el.style.visibility = q.behind || (this.inside && !CABIN_ZONES.includes(id)) ? 'hidden' : 'visible';
    };
    for (const [id, el] of this.badgeEls) place(el, id);
    if (this.tagEl && this.selected) place(this.tagEl, this.selected, 0, -26);
  }

  // ------------------------------------------------------------------ picking and hover
  pickable() {
    if (!this.car) return [];
    const out = [], x = this.xrayTarget;
    for (const id of ZONE_IDS) {
      for (const m of this.car.zones[id].meshes) {
        if (!m.visible) continue;
        if (x && m.material.userData.u && this.selected !== id) continue;           // ghost shells never catch the ray
        out.push(m);
      }
    }
    if (!x && !this.inside) out.push(this.car.body);
    return out;
  }
  zoneAt(clientX, clientY) {
    const rect = this.canvas.getBoundingClientRect();
    if (!rect.width) return null;
    const ndc = new THREE.Vector2(((clientX - rect.left) / rect.width) * 2 - 1, -((clientY - rect.top) / rect.height) * 2 + 1);
    const ray = this.raycaster || (this.raycaster = new THREE.Raycaster());
    ray.setFromCamera(ndc, this.camera);
    if (this.car) this.car.root.updateMatrixWorld(true);
    const hits = ray.intersectObjects(this.pickable(), false);
    for (const h of hits) {
      if (h.object === this.car.body) return bodyZone(h.point);
      const z = h.object.userData.zone;
      if (z) return z;
    }
    return null;
  }
  setHover(id) {
    if (id === this.hover) return;
    this.hover = id; this.restyle();
    this.canvas.style.cursor = id ? 'pointer' : (this.interactive ? 'grab' : 'default');
    if (this.host.onHover) this.host.onHover(id);
  }

  setupListeners() {
    const cv = this.canvas;
    let down = null;
    this.on = (t, fn, o, target = cv) => { target.addEventListener(t, fn, o); (this.offs || (this.offs = [])).push(() => target.removeEventListener(t, fn, o)); };
    this.on('pointerdown', (e) => { down = { x: e.clientX, y: e.clientY, t: performance.now() }; });
    this.on('pointerup', (e) => {
      if (!down || !this.interactive) { down = null; return; }
      const moved = Math.hypot(e.clientX - down.x, e.clientY - down.y), dur = performance.now() - down.t; down = null;
      if (moved > 7 || dur > 600) return;
      const id = this.zoneAt(e.clientX, e.clientY);
      if (id && this.host.onSelect) this.host.onSelect(id);
    });
    let ht = 0;
    this.on('pointermove', (e) => {
      if (e.pointerType !== 'mouse' || e.buttons || !this.interactive) return;
      const now = performance.now(); if (now - ht < 70) return; ht = now;
      this.setHover(this.zoneAt(e.clientX, e.clientY));
    });
    this.on('pointerleave', () => this.setHover(null));
    // plain wheel scrolls the page; Ctrl / pinch zooms the car
    this.on('wheel', (e) => { if (!e.ctrlKey && !e.metaKey) e.stopImmediatePropagation(); }, { capture: true });
    this.on('webglcontextlost', (e) => { e.preventDefault(); if (this.host.onLost) this.host.onLost(); });

    this.ro = new ResizeObserver(() => {
      const old = this.size, ratioD = this.camera.position.distanceTo(this.controls.target) / (this.refDist || 1);
      this.fit();
      if (!this.inside && old && (old.w !== this.size.w || old.h !== this.size.h)) {
        const s = this.sph(); s.d = Math.max(this.controls.minDistance, ratioD * this.refDist); this.setSph(s);
      }
      this.invalidate(2);
    });
    this.ro.observe(this.stage);
    this.io = typeof IntersectionObserver !== 'undefined' ? new IntersectionObserver((es) => { this.visible = es.some((e) => e.isIntersecting); if (this.visible) this.invalidate(2); }) : null;
    if (this.io) this.io.observe(this.stage);
    this.on('visibilitychange', () => { if (!document.hidden) { this.last = 0; this.invalidate(2); } }, false, document);
    if (this.mq) {
      const fn = () => { this.reduced = this.mq.matches; if (this.reduced) { this.interrupt(); this.fly = null; } this.syncLive(); this.invalidate(2); };
      if (this.mq.addEventListener) { this.mq.addEventListener('change', fn); this.offs.push(() => this.mq.removeEventListener('change', fn)); }
    }
    const rethemed = () => { if (!this.disposed) this.theme(); };
    this.mo = new MutationObserver(rethemed);
    this.mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class', 'style'] });
    const dq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
    if (dq && dq.addEventListener) { dq.addEventListener('change', rethemed); this.offs.push(() => dq.removeEventListener('change', rethemed)); }
  }

  // ------------------------------------------------------------------ test hooks (not used by the app)
  zoneScreenPoint(id) {
    const a = this.car.anchors[id]; if (!a) return null;
    this.camera.updateMatrixWorld(); const q = this.project(a);
    const r = this.canvas.getBoundingClientRect();
    return { x: r.left + q.x, y: r.top + q.y, behind: q.behind };
  }

  /** test hook: put the camera at azimuth/elevation (degrees) and distance (x base), looking at t. */
  debugView(az, el, d, t) { this.stopAutoRotate(); this.fly = null; this.applyView({ az, el, d, t: t || [0, 0.6, 0], home: true }); this.invalidate(3); }

  // ------------------------------------------------------------------ teardown
  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    cancelAnimationFrame(this.raf); clearTimeout(this.resumeT); clearTimeout(this.fadeT);
    for (const f of this.offs || []) { try { f(); } catch { /* gone already */ } }
    if (this.ro) this.ro.disconnect(); if (this.io) this.io.disconnect(); if (this.mo) this.mo.disconnect();
    this.controls.dispose();
    this.canvas.remove();
    for (const el of this.badgeEls.values()) el.remove();
    if (this.tagEl) this.tagEl.remove(); if (this.offEl) this.offEl.remove();
    // three.js keeps asking every 10 ms whether the shaders are ready, and trips over a material that is gone: let it finish first, unless the card itself is gone
    const free = () => this.free();
    if (this.renderer.getContext().isContextLost()) free(); else this.compiled.then(free, free);
  }

  free() {
    const seen = new Set();
    this.scene.traverse((o) => {
      if (o.geometry && !seen.has(o.geometry)) { seen.add(o.geometry); o.geometry.dispose(); }
      const ms = Array.isArray(o.material) ? o.material : (o.material ? [o.material] : []);
      for (const m of ms) if (!seen.has(m)) { seen.add(m); m.dispose(); }
    });
    for (const t of Object.values(this.decals || {})) t.dispose();
    this.shadowTex.dispose(); if (this.car) this.car.grain.dispose(); if (this.screens) this.screens.dispose();
    if (this.envRT) this.envRT.dispose();
    this.renderer.dispose();
    try { this.renderer.forceContextLoss(); } catch { /* already lost */ }
  }
}
