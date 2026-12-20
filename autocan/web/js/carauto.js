// CarAuto: the car on Thuis and in the Cockpit. Same props as CarView / Car3D. It is the 3D car (car3d.js, loaded on demand) when the owner
// has not switched it off in Instellingen > Weergave and the browser has WebGL; otherwise, and until the 3D car is ready, the 2D drawing.
// The 2D car sits in a box of exactly the 3D size, so nothing jumps when the 3D car takes over.
import { html, useState, useEffect } from './lib.js';
import { createStore, useStore, loadPref, savePref } from './store.js';
import { CarView } from './carviz.js';
import { webglAvailable } from './webgl.js';

/** "Auto in 3D" (Instellingen > Weergave). On by default; per browser, like the other display preferences. */
export const car3dPref = createStore(loadPref('car3d', true) !== false, 'car3d');
export function setCar3d(on) { savePref('car3d', !!on); car3dPref.set(!!on); }

// Making a WebGL context for the feature test can take a moment (the GPU process starts), so it never runs during the first render of a screen:
// until it has run the answer is "probably" (null), the 2D car is shown in the 3D box, and a browser without WebGL flips to the plain 2D car.
const glKnown = createStore(null, 'webgl');
export function useGl() {
  const gl = useStore(glKnown);
  useEffect(() => {
    if (glKnown.get() !== null) return undefined;
    // Making a WebGL context blocks the page for ~80 ms, and the 3D car builds for a few hundred more: both wait until the screen's own data
    // has been drawn (the 2D car is shown in the meantime), and then run when the browser is idle.
    const run = () => { if (glKnown.get() === null) glKnown.set(webglAvailable()); };
    let h = 0, idle = 0;
    h = setTimeout(() => { idle = typeof requestIdleCallback === 'function' ? requestIdleCallback(run, { timeout: 900 }) : setTimeout(run, 100); }, 600);
    return () => { clearTimeout(h); if (idle && typeof cancelIdleCallback === 'function') cancelIdleCallback(idle); };
  }, []);
  return gl;
}
/** Should the car be drawn in 3D here? (the setting, and a browser that can do WebGL; true while that is not known yet) */
export function useWant3d() {
  const on = useStore(car3dPref);
  return on && useGl() !== false;
}

let loading = null;
/** The car3d.js module once it is loaded (null before), and the promise that loads it (a failed load is remembered as null). */
let loaded = null;
function loadCar3d() {
  if (!loading) loading = import('./car3d.js').then((m) => { loaded = m; return m; }).catch((e) => { console.warn('3D-auto laden mislukt, de tekening blijft', e); loaded = false; return null; });
  return loading;
}

export function CarAuto(props = {}) {
  const want = useWant3d();
  const gl = useStore(glKnown);                    // true / false / null (not tested yet)
  const [mod, setMod] = useState(loaded || null);
  // the module itself is small and loads at once; three.js and the scene only load when the car is built, after the WebGL test said yes
  useEffect(() => {
    if (!want || mod) return undefined;
    let alive = true;
    loadCar3d().then((m) => { if (alive && m) setMod(m); });
    return () => { alive = false; };
  }, [want, mod]);

  const compact = props.size === 'compact';
  if (!want || loaded === false) return html`<${CarView} ...${props} />`;
  const flat = html`<${CarView} ...${props} />`;
  if (mod) return html`<${mod.Car3D} ...${props} placeholder=${flat} pickList=${compact} gl=${gl} />`;
  // the module is still on its way: the 2D car in the 3D box
  return html`<div class=${`c3 c3--${compact ? 'compact' : 'full'}`}><div class="c3-stage"><div class="c3-ph">${flat}</div></div></div>`;
}
