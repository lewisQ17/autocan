// Car3D, part 3: materials. The paint is a MeshPhysicalMaterial (metallic + clearcoat) patched with a decal and x-ray block:
//  * decals: window glass, black trim, lamp lenses and door seams come from the mask textures of car3d-decals.js,
//  * holes: the wheel arches, the door openings and the boot opening are discarded from the body (the doors are separate meshes),
//  * x-ray: fresnel + outline ghost in the accent colour (uniform uX 0..1), selected doors drawn solid in their state colour (uSel).
import * as THREE from '../vendor/three/three.module.min.js';
import { MASK } from './car3d-body.js';

/** Uniforms shared by every patched material, so one assignment changes the whole car. */
export function makeUniforms() {
  return {
    uX: { value: 0 }, uHead: { value: 0 }, uTail: { value: 0 }, uRev: { value: 0 }, uOff: { value: 0 },
    uAccent: { value: new THREE.Color('#52d0c3') }, uGhost: { value: new THREE.Color('#8592aa') },
  };
}

const VERT_DECL = 'varying vec3 vBP; varying vec3 vBN;';
const FRAG_DECL = `
uniform sampler2D uTSide; uniform sampler2D uTTop; uniform sampler2D uTFront; uniform sampler2D uTRear;
uniform float uX; uniform float uHoles; uniform float uHead; uniform float uTail; uniform float uRev; uniform float uOff; uniform float uSel; uniform float uDecals;
uniform vec3 uAccent; uniform vec3 uGhost; uniform vec3 uSelCol;
varying vec3 vBP; varying vec3 vBN;
vec2 c3line = vec2(0.0);   // the outline of glass and trim, about one screen pixel wide: drawn in x-ray
vec4 c3Decal(vec3 p, vec3 n, out int kind) {
  // front and rear faces are chosen by position (a lamp must not move when the normal bends) and cross-fade into the side / top masks over a few cm,
  // so the change over has no stair-stepped edge; in between the side and the top mask are blended by the normal
  float ws = smoothstep(0.34, 0.58, abs(n.z));
  kind = ws > 0.5 ? 0 : 3;
  float wf = smoothstep(${(MASK.fx - 0.05).toFixed(3)}, ${(MASK.fx + 0.05).toFixed(3)}, p.x), wr = 1.0 - smoothstep(${(MASK.rx - 0.05).toFixed(3)}, ${(MASK.rx + 0.05).toFixed(3)}, p.x);
  vec4 top = vec4(0.0), side = vec4(0.0), res;
  {
    top = texture2D(uTTop, vec2((p.x - ${MASK.sx0.toFixed(3)}) / ${(MASK.sx1 - MASK.sx0).toFixed(3)}, 1.0 - (p.z + ${MASK.tz.toFixed(3)}) / ${(2 * MASK.tz).toFixed(3)}));
    side = texture2D(uTSide, vec2((p.x - ${MASK.sx0.toFixed(3)}) / ${(MASK.sx1 - MASK.sx0).toFixed(3)}, 1.0 - p.y / ${MASK.sy1.toFixed(3)}));
  }
  res = mix(top, side, ws);
  vec2 fuv = vec2((p.z + ${MASK.fz.toFixed(3)}) / ${(2 * MASK.fz).toFixed(3)}, 1.0 - p.y / ${MASK.fy1.toFixed(3)});
  res = mix(res, texture2D(uTFront, fuv), wf); res = mix(res, texture2D(uTRear, fuv), wr);
  if (wf > 0.5) kind = 1; if (wr > 0.5) kind = 2;
  // the masks are painted with soft one-pixel edges: re-cut them at half height, so an edge is one screen pixel wide at any zoom
  vec3 fw = max(fwidth(res.rgb), vec3(1e-4));
  c3line = 1.0 - smoothstep(vec2(0.6), vec2(1.5), abs(res.rg - 0.5) / fw.rg);
  res.rgb = mix(res.rgb, clamp((res.rgb - 0.5) / fw + 0.5, 0.0, 1.0), vec3(1.0, 1.0, 0.0));
  return res;
}`;

const COLOR_BLOCK = `
  vec3 c3n = normalize(vBN);
  int c3k = 0; vec4 c3d = vec4(0.0);
  if (uDecals > 0.5) c3d = c3Decal(vBP, c3n, c3k);
  float c3hole = (c3k == 0 || (c3k == 3 && vBP.y > 0.86)) ? c3d.a : 0.0;
  if (uHoles > 0.5 && c3hole > 0.5) discard;
  float c3gl = c3d.r, c3tr = c3d.g, c3sm = c3d.b;
  float c3lf = 0.0, c3lr = 0.0, c3drl = 0.0, c3rev = 0.0;
  if (c3k == 1) { c3lf = c3d.r; c3drl = c3d.a; c3gl = 0.0; }
  if (c3k == 2) { c3lr = c3d.r; c3rev = c3d.a; c3gl = 0.0; }
  c3tr = max(c3tr, smoothstep(-0.12, -0.45, c3n.y));
  c3tr = c3tr * (1.0 - max(c3gl, max(c3lf, c3lr)));
  // front: a gloss band between the lamps, a honeycomb mesh in the intakes; lamps with three projector lenses above the daylight line
  float c3grm = 0.0, c3band = 0.0, c3lens = 0.0, c3ring = 0.0;
  if (c3k == 1) {
    if (c3tr > 0.5 && c3lf < 0.1) {
      c3band = smoothstep(0.575, 0.585, vBP.y);
      vec2 hp = vec2(vBP.z, vBP.y) * 30.0; hp.x *= 1.1547; hp.y += mod(floor(hp.x), 2.0) * 0.5; hp = abs(fract(hp) - 0.5);
      float hx = abs(max(hp.x * 1.5 + hp.y, hp.y * 2.0) - 1.0), haa = fwidth(vBP.z) * 45.0 + fwidth(vBP.y) * 45.0;
      c3grm = (1.0 - c3band) * smoothstep(0.285, 0.295, vBP.y) * mix(1.0 - smoothstep(0.07, 0.07 + haa + 0.04, hx), 0.35, smoothstep(0.5, 1.4, haa));
    }
    for (int i = 0; i < 3; i++) {
      float fi = float(i); vec2 q = vec2(abs(vBP.z) - (0.55 + 0.083 * fi), vBP.y - (0.655 + 0.0125 * fi)); float l = length(q), aa = fwidth(l) + 0.0006;
      c3lens = max(c3lens, 1.0 - smoothstep(0.0145 - aa, 0.0145 + aa, l));
      c3ring = max(c3ring, 1.0 - smoothstep(0.0018, 0.0018 + aa, abs(l - 0.0165)));
    }
  }
  // tail lamps: fine vertical light-guide ribs
  float c3rib = c3k == 2 ? mix(0.72, 0.45 + 0.55 * smoothstep(0.2, 0.8, abs(fract(vBP.z * 70.0) - 0.5) * 2.0), 1.0 - smoothstep(0.3, 0.9, fwidth(vBP.z * 70.0))) : 0.0;
  float c3ndv = clamp(abs(dot(normalize(vNormal), normalize(vViewPosition))), 0.0, 1.0);
  // metallic flop: rich and bright where the paint faces you, deep towards the edges; a little occlusion near the ground
  diffuseColor.rgb *= mix(0.42, 1.18, pow(c3ndv, 0.8)) * mix(0.62, 1.0, smoothstep(0.2, 0.52, vBP.y));
  float c3lum = dot(diffuseColor.rgb, vec3(0.3, 0.59, 0.11));
  diffuseColor.rgb = mix(diffuseColor.rgb, vec3(c3lum) * 1.15 + 0.03, uOff * 0.22);
  diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.011, 0.012, 0.014), c3tr);
  diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.07, 0.076, 0.088), c3grm * c3tr);
  diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.012, 0.014, 0.018), c3gl);
  diffuseColor.rgb = mix(diffuseColor.rgb, mix(vec3(0.02, 0.023, 0.028), vec3(0.5, 0.54, 0.6), c3ring) + c3lens * vec3(0.05, 0.07, 0.1), c3lf);
  diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.34, 0.008, 0.014) * c3rib, c3lr);
  diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.8, 0.84, 0.9), c3drl * c3lf * 0.55);
  diffuseColor.rgb *= 1.0 - 0.92 * c3sm;
  diffuseColor.a = mix(diffuseColor.a, mix(0.9, 0.62, c3ndv), c3gl);   // you can look in, less so at a flat angle
  totalEmissiveRadiance += vec3(0.93, 0.97, 1.0) * c3lf * c3drl * (0.32 - 0.2 * uOff + uHead * 2.4) + vec3(1.0, 0.95, 0.86) * c3lf * (c3lens * 2.6 + 0.05) * uHead
    + vec3(1.0, 0.04, 0.03) * c3lr * c3rib * (0.10 * (1.0 - uOff) + uTail * 2.2) + vec3(1.0, 0.97, 0.92) * c3rev * c3lr * uRev * 2.4;
`;
const ROUGH_BLOCK = `
  roughnessFactor = mix(roughnessFactor, mix(0.5, 0.3, c3band), c3tr);
  roughnessFactor = mix(roughnessFactor, 0.3, c3grm * c3tr);
  roughnessFactor = mix(roughnessFactor, 0.09, max(c3lf, c3lr));
  roughnessFactor = mix(roughnessFactor, 0.07, c3gl);   // glass: dark, with crisp reflections of the studio strips
  metalnessFactor = mix(metalnessFactor, 0.0, c3tr);
  metalnessFactor = mix(metalnessFactor, 0.0, max(c3gl, max(c3lf, c3lr)));
  metalnessFactor = mix(metalnessFactor, 0.9, c3lf * c3ring);
`;
const END_BLOCK = `
  {
    float ndv = clamp(abs(dot(normalize(normal), normalize(vViewPosition))), 0.0, 1.0);
    float fres = pow(1.0 - ndv, 2.2);
    float edge = clamp(max(c3line.x * 0.7, c3line.y * 0.45) + c3sm * 0.7, 0.0, 1.0);
    vec3 gcol = mix(uGhost * 0.55, uAccent, clamp(fres * 1.25 + edge, 0.0, 1.0));
    float ga = clamp(0.028 + 0.46 * fres + 0.85 * edge, 0.0, 0.92) * (1.0 - 0.6 * c3gl);
    float sel = uSel * (1.0 - max(c3gl, c3tr * 0.8));
    vec3 scol = uSelCol * (0.42 + 0.58 * ndv) + uSelCol * 0.22;
    gcol = mix(gcol, scol, sel); ga = mix(ga, 0.94, sel);
    gl_FragColor.rgb = mix(gl_FragColor.rgb, gcol, uX);
    gl_FragColor.a = mix(gl_FragColor.a, ga, uX);
  }
`;

/**
 * The car paint (body, doors, boot lid). opts: holes (body only), decals (false = plain paint, e.g. mirrors).
 * Returns the material; material.userData.u holds the per-material uniforms (uSel, uSelCol, uHoles).
 */
export function paintMaterial(U, decals, { holes = false, useDecals = true, trim = false } = {}) {
  const m = new THREE.MeshPhysicalMaterial({
    color: trim ? 0x0c0d0f : 0x2f5f9e, metalness: trim ? 0 : 0.72, roughness: trim ? 0.42 : 0.34, clearcoat: trim ? 0 : 1, clearcoatRoughness: 0.03, specularIntensity: trim ? 0.35 : 1, envMapIntensity: 1.0,
    transparent: true, side: THREE.FrontSide,
  });
  const own = { uHoles: { value: holes ? 1 : 0 }, uSel: { value: 0 }, uSelCol: { value: new THREE.Color('#55d095') }, uDecals: { value: useDecals ? 1 : 0 } };
  m.userData.u = own;
  m.customProgramCacheKey = () => 'c3paint';
  m.onBeforeCompile = (sh) => {
    Object.assign(sh.uniforms, U, own, { uTSide: { value: decals.side }, uTTop: { value: decals.top }, uTFront: { value: decals.front }, uTRear: { value: decals.rear } });
    sh.vertexShader = sh.vertexShader.replace('#include <common>', `#include <common>\n${VERT_DECL}`)
      .replace('#include <begin_vertex>', '#include <begin_vertex>\n vBP = position; vBN = normal;');
    sh.fragmentShader = sh.fragmentShader.replace('#include <common>', `#include <common>\n${FRAG_DECL}`)
      .replace('#include <color_fragment>', `#include <color_fragment>\n${COLOR_BLOCK}`)
      .replace('#include <metalnessmap_fragment>', `#include <metalnessmap_fragment>\n${ROUGH_BLOCK}`)
      .replace('#include <lights_physical_fragment>', '#include <lights_physical_fragment>\n#ifdef USE_CLEARCOAT\n material.clearcoat *= (1.0 - c3tr * (1.0 - c3band)) * (1.0 - c3gl);\n#endif\n material.specularColor *= (1.0 - 0.8 * c3gl) * (1.0 - 0.45 * c3tr); material.specularF90 *= (1.0 - 0.8 * c3gl) * (1.0 - 0.45 * c3tr);')
      .replace('#include <dithering_fragment>', `#include <dithering_fragment>\n${END_BLOCK}`);
  };
  return m;
}

// ------------------------------------------------------------------ the floor: polished, in the colour of the page. The mirrored car is drawn
// first (car3d-scene.js); this plane covers it with the page colour, thinly near the car and fully further out, under a soft pool of light.
export function floorMaterial() {
  return new THREE.ShaderMaterial({
    transparent: true, depthWrite: false,
    uniforms: { uCol: { value: new THREE.Color('#aab6ca') }, uBg: { value: new THREE.Color('#111418') }, uAlpha: { value: 0.5 }, uRes: { value: new THREE.Vector2(1, 1) } },
    vertexShader: 'varying vec3 vP; void main() { vP = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: `uniform vec3 uCol; uniform vec3 uBg; uniform float uAlpha; uniform vec2 uRes; varying vec3 vP;
      void main() {
        // light, ring and reflection die out before the edge of the picture, so the stage has no visible frame
        vec2 e = gl_FragCoord.xy / uRes; float edge = smoothstep(0.0, 0.2, e.x) * smoothstep(1.0, 0.8, e.x) * smoothstep(0.0, 0.16, e.y);
        vec2 p = vP.xz; float d = length(p * vec2(0.62, 1.0));
        float pool = pow(smoothstep(4.2, 0.4, d), 1.6) * uAlpha;
        // one thin turntable ring, so the floor has a scale and an edge
        float r = length(p), w = fwidth(r), ring = (1.0 - smoothstep(0.004, 0.004 + w * 1.5, abs(r - 2.75))) * 0.22 * smoothstep(0.0, 1.0, 1.0 - w * 12.0);
        float cover = mix(0.60, 1.0, smoothstep(0.9, 2.7, d));
        gl_FragColor = vec4(mix(uBg, uCol, (pool * 0.16 + ring) * edge), mix(1.0, cover, edge) * smoothstep(5.6, 4.0, length(p)));
        #include <colorspace_fragment>
      }`,
  });
}

/** World size (m) of the shadow plane and where the car sits on it: the texture below is painted in the same frame. */
export const SHADOW = { w: 7.2, d: 4.5, cx: -0.05 };   // roomy enough for the blur to reach zero: a cut-off shadow shows as a straight edge on a light page
/** Baked contact shadow: a wide soft falloff, a darker core under the floor of the car, and tight dark patches where the tyres touch. */
export function shadowTexture() {
  const W = 864, H = 540, c = document.createElement('canvas'); c.width = W; c.height = H;
  const g = c.getContext('2d'), px = W / SHADOW.w;
  const X = (x) => (x - SHADOW.cx + SHADOW.w / 2) * px, Z = (z) => (z + SHADOW.d / 2) * px;
  // draw a shape far outside the canvas and let its blurred shadow fall into it (shadowBlur works in every browser, ctx.filter does not)
  const OFF = 4000;
  const blob = (x0, x1, z0, z1, r, blur, alpha) => {
    g.save(); g.shadowColor = `rgba(0,0,0,${alpha})`; g.shadowBlur = blur * px; g.shadowOffsetX = OFF; g.fillStyle = '#000';
    g.beginPath(); g.roundRect(X(x0) - OFF, Z(z0), X(x1) - X(x0), Z(z1) - Z(z0), r * px); g.fill(); g.restore();
  };
  blob(-2.3, 2.4, -1.12, 1.12, 0.6, 0.55, 0.5);
  blob(-2.0, 2.1, -0.86, 0.86, 0.4, 0.28, 0.75);
  blob(-1.75, 1.8, -0.7, 0.7, 0.3, 0.12, 0.8);
  for (const xw of [1.34, -1.34]) for (const zw of [0.78, -0.78]) blob(xw - 0.3, xw + 0.3, zw - 0.14, zw + 0.14, 0.12, 0.07, 0.95);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4;
  return t;
}
