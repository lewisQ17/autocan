// One cheap, cached test: can this browser make a WebGL context? Kept apart from car3d.js so Thuis can ask without loading the 3D car.
let glCache = null;
/** Feature test (cached; pass true to test again). */
export function webglAvailable(force = false) {
  if (glCache !== null && !force) return glCache;
  try {
    const c = document.createElement('canvas');
    const gl = c.getContext('webgl2') || c.getContext('webgl');
    glCache = !!gl;
    if (gl && gl.getExtension) { const x = gl.getExtension('WEBGL_lose_context'); if (x) x.loseContext(); }
  } catch { glCache = false; }
  return glCache;
}
