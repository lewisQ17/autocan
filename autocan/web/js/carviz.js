// CarView: the digital car. A top-down technical blueprint (inline SVG, nose up), drawn from paths and rects, no images.
// Every part of the car is a zone: a focusable button that lights up in its state colour (ok / warn / crit / info, grey = unknown)
// and calls onSelect(zoneId). `live` animates the car (wheels, doors, lights). Colours come from the CSS tokens only (css/carviz.css).
//
// Props: { zones, selected, onSelect, live, size, names }
//   zones: zoneId -> { state: 'ok'|'warn'|'crit'|'info'|'none', count? }   (missing id = 'none')
//   live:  { connected, moving, speed, rpm, gear, doors: {lv,rv,la,ra,boot}, lights, reverse }
//   size:  'full' (Thuis) | 'compact' (small, Rijden)     names: optional zoneId -> Dutch name (default below)
// Nothing here talks to a car or the API. The drawing is generic (every make); it claims nothing about a real car.
import { html, useRef } from './lib.js';
import { t, tn } from './i18n.js';
import { tx } from './i18n-data.js';

export const ZONE_IDS = ['motor', 'versnellingsbak', 'uitlaat', 'brandstof', 'accu', 'wielen', 'remmen', 'stuur', 'verlichting',
  'spiegels', 'deuren', 'interieur', 'klimaat', 'rijhulp', 'airbags', 'netwerk', 'obd'];

const NAMES = tx({
  motor: 'Motor', versnellingsbak: 'Versnellingsbak', uitlaat: 'Uitlaat', brandstof: 'Brandstof', accu: 'Accu', wielen: 'Wielen',
  remmen: 'Remmen', stuur: 'Stuur', verlichting: 'Verlichting', spiegels: 'Spiegels', deuren: 'Deuren', interieur: 'Dashboard',
  klimaat: 'Klimaat', rijhulp: 'Rijhulp', airbags: 'Airbags', netwerk: 'Netwerk', obd: 'OBD-poort',
});
const STATE_WORD = tx({ ok: 'In orde', warn: 'Let op', crit: 'Aandacht nodig', info: 'Info', none: 'Nog onbekend' });
const STATES = ['ok', 'warn', 'crit', 'info', 'none'];

let uidCounter = 0;
const CX = 180;

// ---- drawing helpers. Parts are authored as dx (distance from the centre line) + y, then moved to absolute x.
/** "M0,86 C40,86 ..." with x relative to the centre line -> absolute path (only M L C Q Z with coordinate pairs). */
function ab(d) {
  const tok = d.match(/[A-Za-z]|-?\d+(?:\.\d+)?/g) || [];
  let out = '', cmd = '', n = 0;
  for (const t of tok) {
    if (/[A-Za-z]/.test(t)) { out += t; cmd = t; n = 0; continue; }
    const v = Number(t);
    if (cmd === 'H') { out += (CX + v) + ' '; continue; }
    if (cmd === 'V') { out += v + ' '; continue; }
    out += n % 2 === 0 ? (CX + v) + ',' : v + ' ';
    n++;
  }
  return out.trim();
}
const X = (dx) => CX + dx;
/** The same shape on both sides of the car: the right half as drawn, the left half mirrored. */
const sym = (fn) => [html`<g>${fn()}</g>`, html`<g transform="translate(360 0) scale(-1 1)">${fn()}</g>`];

// ---- the non-interactive base: grid, rulers, body shell, glass, bonnet lines, seats
const BODY = 'M0,86 C40,86 74,92 92,112 C104,126 109,150 111,176 C112,230 113,330 113,420 C113,480 112,520 110,552 C108,590 104,616 94,632 C84,646 50,648 0,648';
const HOUSE = 'M0,260 C42,259 80,264 98,276 C94,300 88,320 86,334 C88,390 90,440 88,484 C87,510 84,530 78,552 C56,556 28,558 0,558';
const ROOF = 'M0,334 C28,333 58,334 80,340 C82,390 83,440 81,482 C56,487 28,488 0,488';

function Base(uid, full) {
  return html`
    <g class="cv-base" aria-hidden="true">
      ${full && html`
        <rect class="cv-grid" x="0" y="0" width="360" height="720" fill=${`url(#${uid}-grid)`} mask=${`url(#${uid}-fade)`} />
        <path class="cv-axis" d="M180,64 V672" />
        <path class="cv-axis" d="M40,418 H320" />
        <g class="cv-ruler">${rulerTicks()}</g>
      `}
      <path class="cv-shell cv-fill-soft" d=${ab(BODY)} />
      <path class="cv-shell cv-fill-soft" d=${ab(BODY)} transform="translate(360 0) scale(-1 1)" />
      <path class="cv-line" d=${ab(BODY)} />
      <path class="cv-line" d=${ab(BODY)} transform="translate(360 0) scale(-1 1)" />
      ${sym(() => html`
        <path class="cv-glass" d=${ab(HOUSE)} />
        <path class="cv-line cv-roof" d=${ab(ROOF)} />
        <path class="cv-hair" d=${ab('M86,262 C92,200 84,150 70,122 C56,106 30,98 0,98')} />
        <path class="cv-hair" d=${ab('M30,262 C34,204 38,152 30,108')} />
        <path class="cv-hair" d=${ab('M111,150 C90,150 76,168 76,190 C76,212 90,230 111,230')} />
        <path class="cv-hair" d=${ab('M110,490 C90,490 76,508 76,530 C76,552 90,570 109,570')} />
        <path class="cv-hair" d=${ab('M104,150 C108,260 108,420 104,540')} />
        <rect class="cv-hair" x=${X(14)} y="414" width="50" height="58" rx="14" />
        <rect class="cv-hair" x=${X(22)} y="406" width="34" height="8" rx="3" />
        <path class="cv-hair" d=${ab('M0,490 L0,500')} />
      `)}
      <path class="cv-hair cv-dash" d=${ab('M0,292 V504')} />
      <rect class="cv-hair" x=${X(-16)} y="504" width="32" height="16" rx="5" />
      <path class="cv-hair" d=${ab('M-56,566 C-30,570 30,570 56,566')} />
    </g>`;
}

function rulerTicks() {
  const t = [];
  for (let y = 86, i = 0; y <= 648; y += 20, i++) t.push(html`<path d=${`M${i % 5 === 0 ? 8 : 12},${y} H16`} />`);
  for (let x = 60, i = 0; x <= 300; x += 20, i++) t.push(html`<path d=${`M${x},${i % 5 === 0 ? 712 : 710} V716`} />`);
  return t;
}

// ---- zones. art(): the drawing in its state colour. hit: invisible touch shapes (stroke widths are screen px, see carviz.css).
//   a: [dx, y] where the leader line and the count badge attach; side: which margin the leader runs along.
const hr = (x, y, w, h, p = 14) => ({ k: 'rect', x: X(x), y, w, h, p });
const hp = (x, y, p = 44) => ({ k: 'pt', x: X(x), y, p });
const hl = (d, p = 36) => ({ k: 'path', d: ab(d), p });
const hc = (x, y, r, p = 16) => ({ k: 'circ', x: X(x), y, r, p });

const FRONT_WY = 190, REAR_WY = 530;

const ZDEF = {
  netwerk: {
    a: [70, 450], side: 'r', hit: [hl('M70,112 V600', 46), hl('M70,384 H-66', 24)],
    art: () => html`
      <path class="cv-stroke" d=${ab('M70,112 V600')} />
      <path class="cv-stroke" d=${ab('M70,150 H46 M70,384 H-62')} />
      <path class="cv-flow" d=${ab('M70,112 V600')} />
      ${[150, 300, 420, 590].map((y) => html`<rect class="cv-stroke cv-fill" x=${X(66)} y=${y - 4} width="8" height="8" rx="1.5" />`)}`,
  },
  interieur: {
    a: [0, 306], side: 'l', hit: [hr(-84, 290, 168, 34, 10)],
    art: () => html`
      <path class="cv-stroke cv-fill" d=${ab('M-84,298 Q0,282 84,298 L82,328 Q0,314 -82,328 Z')} />
      <rect class="cv-stroke" x=${X(-66)} y="300" width="40" height="11" rx="3" />
      <path class="cv-stroke" d=${ab('M-60,309 Q-52,299 -44,309')} />
      <path class="cv-stroke" d=${ab('M-40,309 Q-34,301 -29,309')} />`,
  },
  deuren: {
    a: [100, 372], side: 'r', hit: [hr(84, 280, 30, 92, 14), hr(84, 376, 30, 98, 14), hr(-114, 280, 30, 92, 14), hr(-114, 376, 30, 98, 14), hr(-66, 566, 80, 64, 8)],
    art: (ctx) => {
      const d = ctx.doors || {};
      const leaf = (side, y0, y1, open, key) => {
        const hx = side === 'r' ? X(113) : X(-113);
        const x0 = side === 'r' ? 86 : -113, x1 = side === 'r' ? 113 : -86;
        return html`<g class=${`cv-door${open ? ' is-open' : ''}`} data-door=${key}
            style=${{ transformOrigin: `${hx}px ${y0}px`, transform: open ? `rotate(${side === 'r' ? -40 : 40}deg)` : 'none' }}>
          <rect class="cv-stroke cv-fill" x=${X(x0)} y=${y0} width=${x1 - x0} height=${y1 - y0} rx="5" />
          <path class="cv-stroke" d=${side === 'r' ? ab(`M${x0 + 5},${y0 + 8} V${y1 - 8}`) : ab(`M${x1 - 5},${y0 + 8} V${y1 - 8}`)} stroke-opacity=".6" />
        </g>`;
      };
      return html`
        ${leaf('r', 280, 372, d.rv, 'rv')}${leaf('r', 376, 474, d.ra, 'ra')}${leaf('l', 280, 372, d.lv, 'lv')}${leaf('l', 376, 474, d.la, 'la')}
        <rect class="cv-stroke" x=${X(-52)} y="566" width="104" height="62" rx="14" />
        <path class="cv-stroke" d=${ab('M-40,576 H40')} stroke-opacity=".55" />
        ${d.boot && html`<g class="cv-boot-open"><path class="cv-stroke cv-fill" d=${ab('M-54,632 L-58,692 Q0,702 58,692 L54,632')} stroke-dasharray="4 3" /></g>`}`;
    },
  },
  wielen: {
    a: [114, FRONT_WY], side: 'r', hit: [hr(94, FRONT_WY - 36, 34, 72, 10), hr(94, REAR_WY - 36, 34, 72, 10), hr(-128, FRONT_WY - 36, 34, 72, 10), hr(-128, REAR_WY - 36, 34, 72, 10)],
    art: () => [FRONT_WY, REAR_WY].flatMap((y) => [
      html`<g><rect class="cv-stroke cv-fill" x=${X(96)} y=${y - 32} width="24" height="64" rx="7" /><path class="cv-tread" d=${ab(`M108,${y - 28} V${y + 28}`)} /></g>`,
      html`<g><rect class="cv-stroke cv-fill" x=${X(-120)} y=${y - 32} width="24" height="64" rx="7" /><path class="cv-tread" d=${ab(`M-108,${y - 28} V${y + 28}`)} /></g>`,
    ]),
  },
  remmen: {
    a: [88, FRONT_WY], side: 'r', hit: [hr(62, FRONT_WY - 24, 34, 48, 10), hr(62, REAR_WY - 24, 34, 48, 10), hr(-96, FRONT_WY - 24, 34, 48, 10), hr(-96, REAR_WY - 24, 34, 48, 10)],
    art: () => [FRONT_WY, REAR_WY].flatMap((y) => [1, -1].map((s) => html`<g>
        <path class="cv-stroke" d=${ab(`M${s * 91},${y - 22} V${y + 22}`)} stroke-width="3" />
        <path class="cv-stroke" d=${ab(`M${s * 94},${y - 11} H${s * 83} V${y + 11} H${s * 94}`)} />
      </g>`)),
  },
  motor: {
    a: [30, 128], side: 'r', hit: [hr(-46, 126, 92, 92, 8)],
    art: () => html`
      <rect class="cv-stroke cv-fill" x=${X(-46)} y="128" width="92" height="86" rx="10" />
      ${[-31.5, -10.5, 10.5, 31.5].map((x) => html`<circle class="cv-stroke" cx=${X(x)} cy="150" r="9" />`)}
      <rect class="cv-stroke" x=${X(-40)} y="170" width="80" height="12" rx="4" />
      <path class="cv-stroke" d=${ab('M-34,194 H34 M-26,204 H26')} stroke-opacity=".6" />`,
  },
  versnellingsbak: {
    a: [0, 288], side: 'l', hit: [hr(-26, 218, 52, 76, 8)],
    art: () => html`<path class="cv-stroke cv-fill" d=${ab('M-30,222 Q0,212 30,222 L22,254 L16,292 Q0,297 -16,292 L-22,254 Z')} />
      <path class="cv-stroke" d=${ab('M-12,244 H12 M-10,262 H10')} stroke-opacity=".6" />`,
  },
  uitlaat: {
    a: [36, 590], side: 'r', hit: [hl('M30,296 V470 Q30,490 40,500 L40,556', 34), hr(22, 554, 36, 76, 6)],
    art: () => html`
      <path class="cv-stroke" d=${ab('M30,296 V470 Q30,490 40,500 L40,556')} />
      <rect class="cv-stroke cv-fill" x=${X(24)} y="556" width="32" height="62" rx="10" />
      <path class="cv-stroke" d=${ab('M32,566 H48 M32,580 H48 M32,594 H48')} stroke-opacity=".6" />
      <ellipse class="cv-stroke" cx=${X(40)} cy="640" rx="8" ry="3.5" />
      <path class="cv-stroke" d=${ab('M40,618 V636')} />`,
  },
  brandstof: {
    a: [-56, 494], side: 'l', hit: [hr(-88, 444, 64, 100, 6)],
    art: () => html`
      <path class="cv-stroke cv-fill" d=${ab('M-84,454 Q-84,446 -76,446 L-34,446 Q-26,446 -26,454 L-26,534 Q-26,542 -34,542 L-76,542 Q-84,542 -84,534 Z')} />
      <path class="cv-stroke" d=${ab('M-84,480 H-111')} />
      <circle class="cv-stroke" cx=${X(-111)} cy="480" r="3.5" />`,
  },
  klimaat: {
    a: [14, 344], side: 'r', hit: [hr(-8, 330, 44, 24, 22)],
    art: () => html`
      <rect class="cv-stroke cv-fill" x=${X(-8)} y="332" width="44" height="20" rx="6" />
      <path class="cv-stroke" d=${ab('M0,338 H28 M0,342 H28 M0,346 H28')} stroke-opacity=".7" />`,
  },
  stuur: {
    a: [-46, 340], side: 'l', hit: [hc(-46, 340, 16, 14)],
    art: () => html`
      <circle class="cv-stroke cv-fill" cx=${X(-46)} cy="340" r="17" />
      <circle class="cv-stroke" cx=${X(-46)} cy="340" r="5" />
      <path class="cv-stroke" d=${ab('M-63,340 H-51 M-41,340 H-29 M-46,345 V357')} />
      <path class="cv-stroke" d=${ab('M-46,323 V312')} stroke-opacity=".6" />`,
  },
  airbags: {
    a: [50, 308], side: 'r', hit: [{ ...hc(-46, 340, 29, 16), ring: true }, hp(50, 308)],
    art: () => html`
      <circle class="cv-stroke" cx=${X(-46)} cy="340" r="27" stroke-dasharray="2.5 3.5" />
      <circle class="cv-stroke cv-fill" cx=${X(50)} cy="308" r="8" />
      <path class="cv-stroke" d=${ab('M50,296 V299 M50,317 V320 M38,308 H41 M59,308 H62 M41.5,299.5 L43.7,301.7 M56.3,314.3 L58.5,316.5 M41.5,316.5 L43.7,314.3 M56.3,301.7 L58.5,299.5')} />`,
  },
  rijhulp: {
    a: [0, 318], side: 'l', hit: [hp(0, 312), hr(-20, 82, 40, 28, 10)],
    art: () => html`
      <rect class="cv-stroke cv-fill" x=${X(-9)} y="310" width="18" height="10" rx="3" />
      <circle class="cv-stroke" cx=${X(0)} cy="315" r="3" />
      <path class="cv-stroke" d=${ab('M-12,303 Q0,297 12,303')} stroke-opacity=".6" />
      <rect class="cv-stroke cv-fill" x=${X(-17)} y="90" width="34" height="13" rx="4" />
      <path class="cv-stroke" d=${ab('M-10,86 Q0,81 10,86 M-16,82 Q0,74 16,82')} stroke-opacity=".6" />`,
  },
  verlichting: {
    a: [78, 104], side: 'r', hit: [hr(46, 88, 54, 34, 12), hr(-100, 88, 54, 34, 12), hr(54, 614, 46, 32, 14), hr(-100, 614, 46, 32, 14)],
    art: (ctx) => {
      const head = (s) => html`<g><path class="cv-stroke cv-fill cv-lamp" d=${ab(`M${s * 98},114 C${s * 96},102 ${s * 80},95 ${s * 54},93 L${s * 52},101 C${s * 70},105 ${s * 84},111 ${s * 90},124 Z`)} />
          <path class="cv-stroke" d=${ab(`M${s * 84},104 L${s * 70},101`)} stroke-opacity=".6" /></g>`;
      const tail = (s) => html`<g><path class="cv-stroke cv-fill cv-lamp" d=${ab(`M${s * 99},620 C${s * 97},632 ${s * 86},640 ${s * 62},642 L${s * 60},634 C${s * 76},632 ${s * 86},628 ${s * 90},614 Z`)} /></g>`;
      return html`${head(1)}${head(-1)}${tail(1)}${tail(-1)}`;
    },
  },
  accu: {
    a: [-67, 128], side: 'l', hit: [hp(-67, 140, 46)],
    art: () => html`
      <rect class="cv-stroke cv-fill" x=${X(-80)} y="128" width="26" height="22" rx="3" />
      <rect class="cv-stroke" x=${X(-76)} y="124" width="5" height="4" /><rect class="cv-stroke" x=${X(-62)} y="124" width="5" height="4" />
      <path class="cv-stroke" d=${ab('M-72,139 H-66 M-60,139 H-56 M-58,137 V141')} stroke-opacity=".7" />`,
  },
  spiegels: {
    a: [128, 272], side: 'r', hit: [hp(126, 272, 44), hp(-126, 272, 44)],
    art: () => [1, -1].map((s) => html`<path class="cv-stroke cv-fill" d=${ab(`M${s * 111},268 L${s * 126},262 Q${s * 136},262 ${s * 136},270 L${s * 133},281 Q${s * 128},286 ${s * 119},283 L${s * 111},281`)} />`),
  },
  obd: {
    a: [-74, 383], side: 'l', hit: [hp(-74, 384, 44)],
    art: () => html`
      <path class="cv-stroke cv-fill" d=${ab('M-86,375 H-62 L-65,391 H-83 Z')} />
      ${[0, 1, 2, 3, 4].flatMap((i) => [html`<circle class="cv-pin" cx=${X(-81 + i * 4.5)} cy="380" r=".9" />`, html`<circle class="cv-pin" cx=${X(-79 + i * 4.5)} cy="386" r=".9" />`])}`,
  },
};

// z-order, lowest first (small parts above large ones so they stay tappable)
const ORDER = ['netwerk', 'interieur', 'deuren', 'wielen', 'motor', 'versnellingsbak', 'uitlaat', 'brandstof', 'klimaat', 'stuur', 'airbags', 'rijhulp', 'verlichting', 'accu', 'remmen', 'spiegels', 'obd'];

function Hit({ k, x, y, w, h, d, r, p, ring }) {
  const c = ring ? 'cv-h cv-h-ring' : 'cv-h', s = { strokeWidth: p };
  if (k === 'rect') return html`<rect class=${c} x=${x} y=${y} width=${w} height=${h} style=${s} />`;
  if (k === 'pt') return html`<circle class=${c} cx=${x} cy=${y} r="1" style=${s} />`;
  if (k === 'circ') return html`<circle class=${c} cx=${x} cy=${y} r=${r} style=${s} />`;
  return html`<path class=${c} d=${d} style=${s} />`;
}

/** Hit shapes are authored for the right half where they come in pairs; the explicit ones above already list both sides. */
function Badge({ x, y, n, state }) {
  const txt = n > 9 ? '9+' : String(n);
  return html`<g class="cv-badge" aria-hidden="true"><circle cx=${x} cy=${y} r="9" /><text x=${x} y=${y + 3.6} text-anchor="middle">${txt}</text></g>`;
}

function Leader({ def, name, word, state }) {
  const [dx, y] = def.a, ax = X(dx), side = def.side || (dx < 0 ? 'l' : 'r');
  const w = Math.round(name.length * 7.6 + word.length * 6 + 58), x0 = CX - w / 2, x1 = CX + w / 2;
  const edge = side === 'l' ? 40 : 320;
  const path = `M${ax},${y} H${edge} V20 H${side === 'l' ? x0 : x1}`;
  return html`<g class="cv-leader" aria-hidden="true" data-state=${state}>
    <path d=${path} /><circle class="cv-anchor" cx=${ax} cy=${y} r="3.2" />
    <rect class="cv-chip" x=${x0} y="6" width=${w} height="28" rx="8" />
    <circle class="cv-chip-dot" cx=${x0 + 14} cy="20" r="3.4" />
    <text class="cv-chip-name" x=${x0 + 24} y="24.2">${name}</text>
    <text class="cv-chip-state" x=${x1 - 12} y="24.2" text-anchor="end">${word}</text>
  </g>`;
}

function Beams(uid, kind) {
  if (kind === 'head') return html`<g class="cv-beams cv-beams-head" aria-hidden="true">
      <path d=${`M${X(-96)},106 L${X(-110)},30 L${X(-40)},30 L${X(-54)},96 Z`} fill=${`url(#${uid}-bf)`} />
      <path d=${`M${X(96)},106 L${X(110)},30 L${X(40)},30 L${X(54)},96 Z`} fill=${`url(#${uid}-bf)`} />
    </g>`;
  return html`<g class="cv-beams cv-beams-rev" aria-hidden="true">
      <path d=${`M${X(-84)},640 L${X(-96)},696 L${X(-56)},696 L${X(-64)},640 Z`} fill=${`url(#${uid}-br)`} />
      <path d=${`M${X(84)},640 L${X(96)},696 L${X(56)},696 L${X(64)},640 Z`} fill=${`url(#${uid}-br)`} />
    </g>`;
}

function Readout({ live }) {
  const sp = Number.isFinite(live.speed) ? Math.round(live.speed) : null;
  const bits = [];
  if (live.gear != null && live.gear !== '') bits.push(t('Versn. {gear}', { gear: live.gear }));
  if (Number.isFinite(live.rpm)) bits.push(t('{rpm} tpm', { rpm: Math.round(live.rpm) }));
  return html`<g class="cv-readout" aria-hidden="true">
    <rect x=${X(-58)} y="388" width="116" height="70" rx="10" />
    <text class="cv-speed" x=${CX} y="425" text-anchor="middle">${sp == null ? '–' : sp}</text>
    <text class="cv-unit" x=${CX} y="438" text-anchor="middle">${t('km/u')}</text>
    ${bits.length > 0 && html`<text class="cv-sub" x=${CX} y="452" text-anchor="middle">${bits.join(' · ')}</text>`}
  </g>`;
}

export function CarView({ zones = {}, selected = null, onSelect = null, live = null, size = 'full', names = null } = {}) {
  const uid = useUid();
  const full = size !== 'compact';
  const interactive = typeof onSelect === 'function';
  const L = live || {};
  const connected = live ? L.connected !== false : true;
  const label = (id) => t((names && names[id]) || NAMES[id]);
  const zs = (id) => {
    const z = (zones && zones[id]) || {};
    return { state: STATES.includes(z.state) ? z.state : 'none', count: Number(z.count) > 0 ? Number(z.count) : 0 };
  };
  const speed = Number.isFinite(L.speed) ? L.speed : 0;
  const spin = Math.max(0.22, 1.25 - speed / 110).toFixed(2);
  const moving = !!(live && connected && L.moving);
  const doors = (live && L.doors) || null;
  const sel = ORDER.includes(selected) ? selected : null;
  const viewBox = full ? '0 0 360 720' : '34 16 292 690';

  const summary = ZONE_IDS.map((id) => `${label(id)}: ${STATE_WORD[zs(id).state].toLowerCase()}`).join(', ');
  const aria = interactive ? { role: 'group', 'aria-label': t('Auto met onderdelen. Kies een onderdeel om te zien wat er speelt.') }
    : { role: 'img', 'aria-label': t('Auto. {samenvatting}.', { samenvatting: summary }) };

  return html`<div class=${`cv cv--${full ? 'full' : 'compact'}${connected ? '' : ' cv--off'}${moving ? ' cv--moving' : ''}${live && L.lights ? ' cv--lights' : ''}${sel ? ' cv--sel' : ''}`}
      data-connected=${connected ? 'true' : 'false'} data-moving=${moving ? 'true' : 'false'}>
    <svg class="cv-svg" viewBox=${viewBox} xmlns="http://www.w3.org/2000/svg" preserveAspectRatio="xMidYMid meet" style=${{ '--cv-spin': `${spin}s` }} ...${aria}>
      <defs>
        <pattern id=${`${uid}-grid`} width="100" height="100" patternUnits="userSpaceOnUse">
          <path class="cv-gl" d="M20,0 V100 M40,0 V100 M60,0 V100 M80,0 V100 M0,20 H100 M0,40 H100 M0,60 H100 M0,80 H100" />
          <path class="cv-gm" d="M0,0 H100 M0,0 V100" />
        </pattern>
        <radialGradient id=${`${uid}-vig`} cx="50%" cy="50%" r="62%"><stop offset="0.3" stop-color="#fff" /><stop offset="1" stop-color="#000" /></radialGradient>
        <mask id=${`${uid}-fade`}><rect width="360" height="720" fill=${`url(#${uid}-vig)`} /></mask>
        <linearGradient id=${`${uid}-bf`} gradientUnits="userSpaceOnUse" x1="0" y1="100" x2="0" y2="30"><stop class="cv-bs" offset="0" /><stop class="cv-bs cv-bs-end" offset="1" /></linearGradient>
        <linearGradient id=${`${uid}-br`} gradientUnits="userSpaceOnUse" x1="0" y1="640" x2="0" y2="696"><stop class="cv-bs" offset="0" /><stop class="cv-bs cv-bs-end" offset="1" /></linearGradient>
      </defs>
      ${Base(uid, full)}
      ${live && connected && L.lights && Beams(uid, 'head')}
      ${live && connected && L.reverse && Beams(uid, 'rev')}
      <g class="cv-car">
        ${ORDER.map((id) => {
          const def = ZDEF[id], z = zs(id), isSel = sel === id;
          const nm = label(id);
          const al = t('{naam}. {status}{aantal}.', { naam: nm, status: STATE_WORD[z.state], aantal: z.count ? `, ${tn('{n} foutcode', '{n} foutcodes', z.count)}` : '' });
          const ctx = { doors: doors || {} };
          const art = def.art(ctx);
          const cls = `cv-zone${isSel ? ' is-sel' : ''}${id === 'wielen' && moving ? ' is-rolling' : ''}${id === 'verlichting' && live && L.lights ? ' is-on' : ''}${interactive ? '' : ' is-static'}`;
          const props = interactive
            ? { role: 'button', tabindex: 0, 'aria-label': al, 'aria-pressed': isSel ? 'true' : 'false',
                onClick: () => onSelect(id),
                onKeyDown: (e) => { if (e.key === 'Enter' || e.key === ' ' || e.key === 'Spacebar') { e.preventDefault(); onSelect(id); } } }
            : { 'aria-hidden': 'true' };
          return html`<g class=${cls} data-zone=${id} data-state=${z.state} ...${props}>
            <g class="cv-art">${art}</g>
            ${interactive && html`<g class="cv-hits">${def.hit.map((s) => Hit(s))}</g>`}
            ${z.count > 0 && full && html`<${Badge} x=${X(def.a[0]) + (def.a[0] < 0 ? -14 : 14)} y=${def.a[1] - 10} n=${z.count} state=${z.state} />`}
            ${z.count > 0 && !full && html`<${Badge} x=${X(def.a[0])} y=${def.a[1]} n=${z.count} state=${z.state} />`}
          </g>`;
        })}
      </g>
      ${live && connected && Readout({ live: L })}
      ${!connected && html`<text class="cv-off-note" x=${X(-80)} y="403" aria-hidden="true">${t('Niet verbonden')}</text>`}
      ${full && sel && html`<${Leader} def=${ZDEF[sel]} name=${label(sel)} word=${STATE_WORD[zs(sel).state]} state=${zs(sel).state} />`}
      ${full && !sel && interactive && !(doors && doors.boot) && html`<text class="cv-hint" x=${CX} y="700" text-anchor="middle" aria-hidden="true">${t('Tik op een onderdeel')}</text>`}
    </svg>
    ${interactive && html`<ul class="cv-sr" aria-label=${t('Lijst van onderdelen')}>
      ${ZONE_IDS.map((id) => { const z = zs(id); return html`<li key=${id}><button type="button" tabindex="-1" aria-pressed=${sel === id ? 'true' : 'false'} onClick=${() => onSelect(id)}>${label(id)}: ${STATE_WORD[z.state]}${z.count ? `, ${tn('{n} foutcode', '{n} foutcodes', z.count)}` : ''}</button></li>`; })}
    </ul>`}
  </div>`;
}

// One id prefix per CarView instance (gradients / masks / patterns are referenced by id, two cars on one page must not share them).
function useUid() {
  const r = useRef(null);
  if (r.current == null) r.current = `cv${++uidCounter}`;
  return r.current;
}
