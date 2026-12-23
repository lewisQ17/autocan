// Car3D: the 3D car, a drop-in for CarView (carviz.js) with exactly the same props.
//   Props: { zones, selected, onSelect, live, size, names }
//     zones: zoneId -> { state: 'ok'|'warn'|'crit'|'info'|'none', count? }     live: { connected, moving, speed, rpm, gear, doors {lv,rv,la,ra,boot}, lights, reverse }
//     size: 'full' | 'compact'                                                   names: optional zoneId -> Dutch name
//     placeholder: optional vnode shown in the stage while the 3D scene loads (Thuis passes the 2D car)   pickList: compact only, a visible folded list of zone buttons
// Solid, glossy car by default. With a part selected (or the Röntgen button) the body turns into an x-ray ghost and the selected part
// lights up inside in its state colour. three.js (vendor/three, offline) is loaded on first use; without WebGL this renders CarView.
// A real button list stays the accessible way to every zone. Nothing here talks to a car; it claims nothing about a real one.
import { html, useRef, useEffect, useState, useMemo } from './lib.js';
import { CarView } from './carviz.js';
import { webglAvailable as glTest } from './webgl.js';
import { loadCarData, canUnpack } from './car3d-data.js';
import { t, tn } from './i18n.js';
import { tx } from './i18n-data.js';

const ZONE_IDS = ['motor', 'versnellingsbak', 'uitlaat', 'brandstof', 'accu', 'wielen', 'remmen', 'stuur', 'verlichting',
  'spiegels', 'deuren', 'interieur', 'klimaat', 'rijhulp', 'airbags', 'netwerk', 'obd'];
const NAMES = tx({
  motor: 'Motor', versnellingsbak: 'Versnellingsbak', uitlaat: 'Uitlaat', brandstof: 'Brandstof', accu: 'Accu', wielen: 'Wielen',
  remmen: 'Remmen', stuur: 'Stuur', verlichting: 'Verlichting', spiegels: 'Spiegels', deuren: 'Deuren', interieur: 'Dashboard',
  klimaat: 'Klimaat', rijhulp: 'Rijhulp', airbags: 'Airbags', netwerk: 'Netwerk', obd: 'OBD-poort',
});
const STATE_WORD = tx({ ok: 'In orde', warn: 'Let op', crit: 'Aandacht nodig', info: 'Info', none: 'Nog onbekend' });
const STATES = ['ok', 'warn', 'crit', 'info', 'none'];

/** Feature test: can this browser make a WebGL context? (cached; pass true to test again) */
export function webglAvailable(force = false) { return glTest(force); }

const scenes = new WeakMap();
/** For tests only: the running scene behind a Car3D root element ({ frames, project, ... }), or null. */
export function car3dTestApi(el) {
  const s = el && scenes.get(el);
  if (!s) return null;
  return {
    frames: () => s.frames,
    project: (id) => s.zoneScreenPoint(id),
    zoneAt: (x, y) => s.zoneAt(x, y),
    autoRotate: () => !!(s.autoRotate && s.controls.autoRotate),
    stopAutoRotate: () => s.stopAutoRotate(),
    resumeTurn: () => { s.autoRotate = s.controls.autoRotate = true; },
    endTurn: () => { s.arUntil = 0; s.invalidate(1); }, azimuth: () => Math.round(s.sph().az * 180 / Math.PI),
    view: (az, el, d, t) => s.debugView(az, el, d, t),
    col: (k) => s.col[k].getHexString(),
    dark: () => s.dark, inside: () => s.inside, fov: () => s.camera.fov, look: (e, l, f) => { s.camera.position.set(...e); s.controls.target.set(...l); s.camera.fov = f || 64; s.camera.near = 0.03; s.fit(); s.controls.minDistance = 0.001; s.controls.maxDistance = 99; s.controls.minPolarAngle = 0; s.U.uCabin.value = s.cabinLight(); s.controls.maxPolarAngle = 3; s.interrupt(); s.controls.update(); s.invalidate(3); },
    xray: () => s.U.uX.value,
    reduced: () => s.reduced,
    flying: () => !!s.fly,
    cameraDistance: () => s.camera.position.distanceTo(s.controls.target),
    cameraTarget: () => s.controls.target.toArray(),
    doorAngle: (k) => s.car.hinges[k].angle,
    wheelSpin: () => s.car.wheels[0].spin.rotation.z,
    uniforms: () => ({ head: s.U.uHead.value, tail: s.U.uTail.value, rev: s.U.uRev.value, off: s.U.uOff.value }),
    renderer: () => s.renderer.info.render.frame,
    disposed: () => s.disposed,
    view: (az, el, d, t) => s.debugView(az, el, d, t),
  };
}

/** Fetch and unpack everything ahead (off the main thread), so the car can start as soon as the screen around it is done. */
export function preloadCar3d() { if (!canUnpack()) return; loadCarData(); import('./car3d-scene.js').catch(() => { /* reported when the car is built */ }); }

export function Car3D(props = {}) {
  const { zones = {}, selected = null, onSelect = null, live = null, size = 'full', names = null, placeholder = null, pickList = false, gl: glProp } = props || {};
  const compact = size === 'compact', interactive = typeof onSelect === 'function';
  const rootRef = useRef(null), stageRef = useRef(null), overlayRef = useRef(null), engRef = useRef(null), propsRef = useRef(null);
  const [phase, setPhase] = useState('loading');            // loading | ready | failed
  const [inside, setInside] = useState(false);              // the view from the seats
  const [xrayUser, setXrayUser] = useState(null);           // null = automatic (on while a part is selected)
  // `gl` prop (CarAuto): true / false once known, null while it still has to be tested (the stage waits, showing the placeholder); without it the test runs here
  const glOwn = useMemo(() => (glProp === undefined ? webglAvailable() : null), []);
  const known = glProp === undefined ? glOwn : glProp;
  const gl = known === true && canUnpack();
  const sel = ZONE_IDS.includes(selected) ? selected : null;
  const xray = xrayUser !== null ? xrayUser : !!sel;
  const label = (id) => t((names && names[id]) || NAMES[id]);
  const zs = (id) => { const z = (zones && zones[id]) || {}; return { state: STATES.includes(z.state) ? z.state : 'none', count: Number(z.count) > 0 ? Number(z.count) : 0 }; };
  propsRef.current = { onSelect, live, names: Object.fromEntries(ZONE_IDS.map((id) => [id, label(id)])) };

  // every new selection switches back to the automatic x-ray
  useEffect(() => { setXrayUser(null); setInside(false); }, [sel]);

  // the scene, once per mount (and again when the size class changes)
  useEffect(() => {
    if (!gl) return undefined;
    let dead = false, eng = null;
    (async () => {
      try {
        const files = loadCarData(), mod = await import('./car3d-scene.js');
        if (dead || !stageRef.current) return;
        eng = new mod.Car3DScene({
          stage: stageRef.current, overlay: overlayRef.current, compact, names: propsRef.current.names,
          onSelect: (id) => { const f = propsRef.current.onSelect; if (typeof f === 'function') f(id); },
          onLost: () => { if (!dead) setPhase('failed'); },
        });
        engRef.current = eng; scenes.set(rootRef.current, eng);
        await eng.prepare(files, propsRef.current.live);
        if (!dead) setPhase('ready');
      } catch (e) { console.warn('Car3D: 3D niet beschikbaar', e); if (!dead) setPhase('failed'); }
    })();
    return () => { dead = true; if (rootRef.current) scenes.delete(rootRef.current); engRef.current = null; if (eng) eng.dispose(); };
  }, [gl, compact]);

  // props -> scene, only when something that matters changed (a ticking `live` object must not redraw the car every second)
  const sig = JSON.stringify([
    ZONE_IDS.map((id) => { const z = zs(id); return `${z.state}${z.count}`; }), sel, interactive, xray, inside, ZONE_IDS.map(label),
    live ? [live.connected !== false, !!live.moving, Math.round(Number(live.speed) || 0), Math.round((Number(live.rpm) || 0) / 100), live.doors || null, !!live.lights, !!live.reverse] : null,
  ]);
  useEffect(() => {
    const e = engRef.current;
    if (e && phase === 'ready') e.apply({ zones, selected: sel, live, xray, inside, interactive, names: propsRef.current.names });
  }, [sig, phase]);

  if (known === false || !canUnpack() || phase === 'failed') return html`<${CarView} zones=${zones} selected=${selected} onSelect=${onSelect} live=${live} size=${size} names=${names} />`;

  const connected = live ? live.connected !== false : true;
  const summary = ZONE_IDS.map((id) => `${label(id)}: ${STATE_WORD[zs(id).state].toLowerCase()}`).join(', ');
  const aria = interactive ? { role: 'group', 'aria-label': t('3D-auto met onderdelen. Kies een onderdeel uit de lijst of tik op de auto.') }
    : { role: 'img', 'aria-label': t('3D-auto. {samenvatting}.', { samenvatting: summary }) };
  const cls = `c3 c3--${compact ? 'compact' : 'full'}${connected ? '' : ' c3--off'}${xray ? ' c3--xray' : ''}${phase === 'ready' ? ' is-ready' : ''}`;

  // the real button list: with a placeholder in the stage the 2D car does the picking until the scene is ready, so the list waits for it
  const list = interactive && !(placeholder && phase === 'loading') && html`<ul class=${`c3-list${compact && pickList ? ' is-shown' : ''}`} aria-label=${t('Lijst van onderdelen')}>
      ${ZONE_IDS.map((id) => { const z = zs(id); return html`<li key=${id}><button type="button" class="c3-zone" data-zone=${id} data-state=${z.state} aria-pressed=${sel === id ? 'true' : 'false'}
        onClick=${() => onSelect(id)}>${label(id)}: ${STATE_WORD[z.state]}${z.count ? `, ${tn('{n} foutcode', '{n} foutcodes', z.count)}` : ''}</button></li>`; })}
    </ul>`;

  return html`<div class=${cls} ref=${rootRef} data-mode=${inside ? 'inside' : xray ? 'xray' : 'solid'} data-ready=${phase === 'ready' ? 'true' : 'false'}
      data-selected=${sel || ''} data-connected=${connected ? 'true' : 'false'} ...${aria}>
    <div class="c3-stage" ref=${stageRef}>
      <div class="c3-overlay" ref=${overlayRef}></div>
      ${phase === 'loading' && (placeholder ? html`<div class="c3-ph">${placeholder}</div>` : html`<div class="c3-loading" aria-hidden="true">${t('3D-auto laden…')}</div>`)}
      ${interactive && !compact && !(placeholder && phase === 'loading') && html`<div class="c3-tools" role="group" aria-label=${t('Weergave')}>
        <button type="button" class="c3-btn" aria-pressed=${inside ? 'true' : 'false'} title=${t('Ga in de auto zitten en kijk rond')} onClick=${() => setInside(!inside)}>${t('Binnen')}</button>
        <button type="button" class="c3-btn" aria-pressed=${xray ? 'true' : 'false'} title=${t('Kijk door de auto heen')} onClick=${() => { setInside(false); setXrayUser(!xray); }}>${t('Röntgen')}</button>
        <button type="button" class="c3-btn" title=${t('Terug naar de standaardweergave')} onClick=${() => { if (engRef.current) engRef.current.resetView(); }}>${t('Recht')}</button>
      </div>`}
    </div>
    ${interactive && (compact && pickList && list
      ? html`<details class="c3-more"><summary>${t('Onderdeel kiezen')}</summary>${list}</details>`
      : list)}
  </div>`;
}
