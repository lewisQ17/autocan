// Car3D: the live screens in the cabin (rev counter, speedometer, centre screen), drawn on small canvases. They show what the car reports and
// nothing else: without a value the needle rests and the number is a dash.
import * as THREE from '../vendor/three/three.module.min.js';

const INK = '#eef3f8', DIM = '#8b98a6', LINE = '#9fdcff', HOT = '#ff5a4f', FONT = '"Inter", "Helvetica Neue", Arial, sans-serif';

function dial(g, S, { max, step, minor, red, value, text, unit, scale = 1 }) {
  const c = S / 2, a0 = Math.PI * 0.75, span = Math.PI * 1.5, ang = (v) => a0 + span * Math.min(1, Math.max(0, v / max)), at = (a, r) => [c + Math.cos(a) * r, c + Math.sin(a) * r];
  const bg = g.createRadialGradient(c, c, S * 0.08, c, c, S * 0.5); bg.addColorStop(0, '#1a2027'); bg.addColorStop(0.75, '#0b0e12'); bg.addColorStop(1, '#050608');
  g.clearRect(0, 0, S, S); g.fillStyle = bg; g.beginPath(); g.arc(c, c, S * 0.497, 0, 7); g.fill();
  if (red) { g.strokeStyle = HOT; g.lineWidth = S * 0.012; g.beginPath(); g.arc(c, c, S * 0.455, ang(red), ang(max)); g.stroke(); }
  for (let v = 0; v <= max + 1e-6; v += minor) {
    const big = Math.abs(v / step - Math.round(v / step)) < 1e-6, a = ang(v), p = at(a, S * 0.468), q = at(a, S * (big ? 0.415 : 0.442));
    g.strokeStyle = red && v >= red ? HOT : big ? INK : DIM; g.lineWidth = S * (big ? 0.01 : 0.005); g.beginPath(); g.moveTo(...p); g.lineTo(...q); g.stroke();
    if (big) { g.fillStyle = INK; g.font = `500 ${S * 0.064}px ${FONT}`; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(String(Math.round(v * scale)), ...at(a, S * 0.352)); }
  }
  g.strokeStyle = LINE; g.globalAlpha = 0.9; g.lineWidth = S * 0.008; g.beginPath(); g.arc(c, c, S * 0.27, a0, ang(value || 0)); g.stroke(); g.globalAlpha = 1;
  g.fillStyle = INK; g.font = `600 ${S * 0.15}px ${FONT}`; g.fillText(text, c, c + S * 0.005); g.fillStyle = DIM; g.font = `500 ${S * 0.05}px ${FONT}`; g.fillText(unit, c, c + S * 0.115);
  const a = ang(value || 0); g.strokeStyle = HOT; g.lineCap = 'round'; g.lineWidth = S * 0.016; g.beginPath(); g.moveTo(...at(a, S * 0.2)); g.lineTo(...at(a, S * 0.435)); g.stroke();
}

/** The car from above with its real door states. */
function centre(g, W, H, live) {
  const on = live && live.connected !== false, d = (on && live.doors) || {};
  const bg = g.createLinearGradient(0, 0, W, H); bg.addColorStop(0, '#0d141b'); bg.addColorStop(1, '#070a0e'); g.fillStyle = bg; g.fillRect(0, 0, W, H);
  g.fillStyle = INK; g.textAlign = 'left'; g.textBaseline = 'alphabetic'; g.font = `600 ${H * 0.13}px ${FONT}`; g.fillText('AutoCAN', H * 0.16, H * 0.27);
  g.fillStyle = on ? LINE : DIM; g.beginPath(); g.arc(H * 0.2, H * 0.42, H * 0.026, 0, 7); g.fill();
  g.strokeStyle = 'rgba(159,220,255,.25)'; g.lineWidth = 2; for (const y of [0.56, 0.72, 0.88]) { g.beginPath(); g.moveTo(H * 0.16, H * y); g.lineTo(W * 0.4, H * y); g.stroke(); }
  // front of the car to the left
  const cx = W * 0.7, cy = H * 0.5, L = W * 0.24, B = H * 0.21; g.strokeStyle = INK; g.lineWidth = 4; g.lineJoin = 'round';
  g.beginPath(); g.roundRect(cx - L, cy - B, 2 * L, 2 * B, [H * 0.17, H * 0.11, H * 0.11, H * 0.17]); g.stroke();
  g.strokeStyle = DIM; g.lineWidth = 3; g.beginPath(); g.moveTo(cx - L * 0.36, cy - B * 0.82); g.quadraticCurveTo(cx - L * 0.5, cy, cx - L * 0.36, cy + B * 0.82); g.lineTo(cx - L * 0.06, cy + B * 0.66); g.quadraticCurveTo(cx - L * 0.14, cy, cx - L * 0.06, cy - B * 0.66); g.closePath(); g.stroke();
  g.beginPath(); g.moveTo(cx + L * 0.72, cy - B * 0.76); g.quadraticCurveTo(cx + L * 0.8, cy, cx + L * 0.72, cy + B * 0.76); g.lineTo(cx + L * 0.46, cy + B * 0.64); g.lineTo(cx + L * 0.46, cy - B * 0.64); g.closePath(); g.stroke();
  // open doors and boot stick out in red
  g.strokeStyle = HOT; g.lineWidth = 6; g.lineCap = 'round';
  for (const [k, x, s] of [['lv', -0.3, 1], ['la', 0.18, 1], ['rv', -0.3, -1], ['ra', 0.18, -1]]) if (d[k]) { g.beginPath(); g.moveTo(cx + L * x, cy + s * B); g.lineTo(cx + L * (x + 0.3), cy + s * (B + H * 0.15)); g.stroke(); }
  if (d.boot) { g.beginPath(); g.moveTo(cx + L * 1.1, cy - B * 0.7); g.lineTo(cx + L * 1.1, cy + B * 0.7); g.stroke(); }
}

export function makeScreens(car) {
  const S = 512, items = {}, group = new THREE.Group(); let sig = '';
  for (const [k, s] of Object.entries(car.screens)) {
    const c = document.createElement('canvas'); c.width = k === 'centre' ? 1024 : S; c.height = k === 'centre' ? Math.round(1024 * s.h / s.w) : S;
    const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 8;
    const geo = k === 'centre' ? new THREE.PlaneGeometry(s.w, s.h) : new THREE.CircleGeometry(s.w / 2, 48);
    const m = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ map: tex, color: 0xd8d8d8, transparent: true })); m.position.set(...s.p); m.quaternion.set(...s.q); group.add(m);
    items[k] = { c, g: c.getContext('2d'), tex };
  }
  car.root.add(group);
  const num = (v) => (v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);
  const api = {
    show(on) { group.visible = on; },
    draw(live) {
      const on = !!live && live.connected !== false, rpm = on ? num(live.rpm) : null, v = on ? num(live.speed) : null;
      const now = JSON.stringify([on, rpm === null ? null : Math.round(rpm / 50), v === null ? null : Math.round(v), on ? live.doors : null]); if (now === sig) return; sig = now;
      dial(items.rpm.g, S, { max: 8, step: 1, minor: 0.25, red: 6.5, value: rpm === null ? 0 : rpm / 1000, text: rpm === null ? '–' : String(Math.round(rpm / 50) * 50), unit: 'rpm' });
      dial(items.speed.g, S, { max: 260, step: 20, minor: 10, value: v || 0, text: v === null ? '–' : String(Math.round(v)), unit: 'km/h' });
      centre(items.centre.g, items.centre.c.width, items.centre.c.height, live);
      for (const i of Object.values(items)) i.tex.needsUpdate = true;
    },
    dispose() { for (const i of Object.values(items)) i.tex.dispose(); },
  };
  return api;
}
