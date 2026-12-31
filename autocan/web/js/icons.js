// Inline SVG icons (24x24, stroke = currentColor). No icon font, no network.
import { html } from './lib.js';

const P = {
  plug: '<path d="M9 2v5M15 2v5M6 7h12v4a6 6 0 0 1-12 0zM12 17v5"/>',
  usb: '<path d="M12 21V4M9 6.5 12 3l3 3.5M12 15l-5-2.5V9.5M12 12.5l5-2.5V7"/><circle cx="7" cy="8.5" r="1.4"/><rect x="15.6" y="5.2" width="2.8" height="2.6" rx=".5"/><circle cx="12" cy="20" r="1.6"/>',
  bluetooth: '<path d="m7 7 10 10-5 5V2l5 5L7 17"/>',
  ble: '<path d="m6 7.5 8 8-4 4v-15l4 4-8 8"/><path d="M17.5 9.5a4 4 0 0 1 0 5M20 7a7.5 7.5 0 0 1 0 10"/>',
  wifi: '<path d="M2.5 9a14 14 0 0 1 19 0M5.5 12.3a9.5 9.5 0 0 1 13 0M8.7 15.5a5 5 0 0 1 6.6 0"/><circle cx="12" cy="19" r="1.1"/>',
  can: '<path d="M3 8h18M3 16h18"/><circle cx="7" cy="8" r="1.6"/><circle cx="12" cy="16" r="1.6"/><circle cx="17" cy="8" r="1.6"/><path d="M7 9.6V16M17 9.6V16M12 8v6.4"/>',
  flask: '<path d="M9 3h6M10 3v6.2L4.8 18.4A1.8 1.8 0 0 0 6.4 21h11.2a1.8 1.8 0 0 0 1.6-2.6L14 9.2V3"/><path d="M7.5 15h9"/>',
  chip: '<rect x="7" y="7" width="10" height="10" rx="2"/><path d="M10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4"/>',
  car: '<path d="M4 16.5V13l1.7-4.5A2 2 0 0 1 7.6 7h8.8a2 2 0 0 1 1.9 1.5L20 13v3.5"/><path d="M4 13h16v3.5H4z"/><circle cx="7.5" cy="16.5" r="1.8"/><circle cx="16.5" cy="16.5" r="1.8"/>',
  gauge: '<path d="M4.6 18.5a9 9 0 1 1 14.8 0"/><path d="m12 13.5 4.2-4.2"/><circle cx="12" cy="13.5" r="1.3"/>',
  home: '<path d="M4 11 12 4l8 7v9h-5v-6H9v6H4z"/>',
  alert: '<path d="M12 3.5 2.5 20h19z"/><path d="M12 10v4.5M12 17.2v.3"/>',
  checkCircle: '<circle cx="12" cy="12" r="9"/><path d="m8 12.4 2.7 2.6L16 9.6"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  xCircle: '<circle cx="12" cy="12" r="9"/><path d="m9 9 6 6M15 9l-6 6"/>',
  octagon: '<path d="M8 3h8l5 5v8l-5 5H8l-5-5V8z"/><path d="M12 7.5v5.5M12 16.2v.3"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5M12 7.6v.3"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/>',
  minusCircle: '<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>',
  activity: '<path d="M3 12h4l3-7.5 4 15 3-7.5h4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  undo: '<path d="M4 9h10.5a5 5 0 0 1 0 10H9"/><path d="M8 5 4 9l4 4"/>',
  redo: '<path d="M20 9H9.5a5 5 0 0 0 0 10H15"/><path d="m16 5 4 4-4 4"/>',
  user: '<circle cx="12" cy="8" r="3.6"/><path d="M5 20c.6-3.7 3.4-5.8 7-5.8s6.4 2.1 7 5.8"/>',
  share: '<path d="M12 15V4M8 7.5 12 3.5l4 4"/><path d="M6 11H5v9h14v-9h-1"/>',
  list: '<path d="M8.5 6H21M8.5 12H21M8.5 18H21"/><path d="M3.5 6h.5M3.5 12h.5M3.5 18h.5" stroke-width="2.6"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 12.5 9 5 9-5"/><path d="m3 16.5 9 5 9-5"/>',
  record: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="3.6" fill="currentColor" stroke="none"/>',
  settings: '<path d="M4 6.5h9M17 6.5h3M4 12h3M11 12h9M4 17.5h11M19 17.5h1"/><circle cx="15" cy="6.5" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="17.5" r="2"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>',
  star: '<path d="m12 3.5 2.6 5.4 5.9.8-4.3 4.1 1 5.9L12 16.9l-5.2 2.8 1-5.9-4.3-4.1 5.9-.8z"/>',
  play: '<path d="M7.5 5v14l11-7z"/>',
  pause: '<path d="M9 5.5v13M15 5.5v13"/>',
  stop: '<rect x="6.5" y="6.5" width="11" height="11" rx="2"/>',
  download: '<path d="M12 3.5v11.5M7.5 10.5 12 15l4.5-4.5M4.5 20h15"/>',
  upload: '<path d="M12 20V8.5M7.5 13 12 8.5l4.5 4.5M4.5 4h15"/>',
  trash: '<path d="M4.5 7h15M10 11v6M14 11v6M6.5 7l.8 13h9.4l.8-13M9.5 7V4h5v3"/>',
  flag: '<path d="M5.5 21V4M5.5 4.5h11l-2.2 4 2.2 4h-11"/>',
  battery: '<rect x="3" y="7.5" width="15.5" height="9" rx="2"/><path d="M21 10.5v3"/><path d="M6.5 10.5v3M9.5 10.5v3M12.5 10.5v3"/>',
  engine: '<path d="M3.5 10.5v5h2l2 2.5h8v-2.5h2v1.5h2.5v-7H18.5v2h-2v-3H13V7.5h2.5v-2H8v2h2.5V9H7.5l-2 1.5z"/>',
  refresh: '<path d="M20 11.5A8 8 0 0 0 5.6 7M4 4v3.8h3.8M4 12.5A8 8 0 0 0 18.4 17M20 20v-3.8h-3.8"/>',
  chevRight: '<path d="m9.5 6 6 6-6 6"/>',
  chevDown: '<path d="m6 9.5 6 6 6-6"/>',
  lock: '<rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8.5 10.5V7a3.5 3.5 0 0 1 7 0v3.5"/>',
  unlock: '<rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8.5 10.5V7a3.5 3.5 0 0 1 6.8-1.2"/>',
  send: '<path d="M21 3 10 14M21 3l-6.5 18-4.5-7-7-4.5z"/>',
  terminal: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="m7 9.5 3 2.5-3 2.5M12.5 15h4.5"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  more: '<circle cx="5.5" cy="12" r="1.4" fill="currentColor"/><circle cx="12" cy="12" r="1.4" fill="currentColor"/><circle cx="18.5" cy="12" r="1.4" fill="currentColor"/>',
  doc: '<path d="M6 3h8.5L19 7.5V21H6z"/><path d="M14 3v5h5M9 12.5h7M9 16.5h7"/>',
  bulb: '<path d="M9.5 18h5M10.5 21h3M12 3a6 6 0 0 0-3.6 10.8c.7.5 1.1 1.3 1.1 2.2h5c0-.9.4-1.7 1.1-2.2A6 6 0 0 0 12 3z"/>',
  filter: '<path d="M3.5 5h17l-6.5 7.5V19l-4 2v-8.5z"/>',
  power: '<path d="M12 3v8.5M6.6 6.6a7.5 7.5 0 1 0 10.8 0"/>',
  shield: '<path d="M12 3 19.5 6v6c0 4.8-3.3 7.8-7.5 9-4.2-1.2-7.5-4.2-7.5-9V6z"/>',
  snow: '<path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9"/>',
  thermo: '<path d="M10 4.5a2 2 0 0 1 4 0v9.3a4 4 0 1 1-4 0z"/><path d="M12 10v6"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="m11 12 9-9M16.5 6.5l2.5 2.5M14 9l2 2"/>',
  wave: '<path d="M2 12c2-5 4-5 6 0s4 5 6 0 4-5 6 0"/>',
  pin: '<path d="M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.3"/>',
  sparkle: '<path d="M12 4v4M12 16v4M4 12h4M16 12h4"/>',
  route: '<circle cx="6" cy="18.5" r="2.2"/><circle cx="18" cy="5.5" r="2.2"/><path d="M8.2 18.5H15a3.3 3.3 0 0 0 0-6.6H9a3.2 3.2 0 0 1 0-6.4h6.8"/>',
  code: '<path d="m8.5 7-5 5 5 5M15.5 7l5 5-5 5M13.5 4.5l-3 15"/>',
  grad: '<path d="m2.5 9.5 9.5-5 9.5 5-9.5 5z"/><path d="M6.5 12v4.6c1.6 1.5 3.4 2.2 5.5 2.2s3.9-.7 5.5-2.2V12M21.5 9.5v5.5"/>',
  wrench: '<path d="M14.8 5.4a4.7 4.7 0 0 1 5.8 5.7l-2.8-2.8-2.5.6-.6 2.5 2.8 2.8a4.7 4.7 0 0 1-5.7-5.8l-7.6 7.6a1.9 1.9 0 0 0 2.7 2.7z"/>',
  chat: '<path d="M4 5.5h16v11.2H9.8L5.5 20v-3.3H4z"/><path d="M8 9.5h8M8 12.8h5"/>',
  flame: '<path d="M12 3c.6 3.4 5.5 5.6 5.5 10.6A5.6 5.6 0 0 1 12 19.5a5.6 5.6 0 0 1-5.5-5.9c0-1.9 1-3.6 2.4-4.6.1 1.6.8 2.5 1.8 2.9C11.4 9 11 6 12 3z"/>',
  fuel: '<path d="M5 20.5V5a1.5 1.5 0 0 1 1.5-1.5h6.5A1.5 1.5 0 0 1 14.5 5v15.5M3.5 20.5h12.5M5 10.5h9.5"/><path d="m14.5 8 3 2.5v6.2a1.5 1.5 0 0 0 3 0V9.2l-3-3"/>',
  turbo: '<circle cx="12" cy="12" r="8.5"/><path d="M12 12c0-3.5 1.6-5.8 3.8-6.8M12 12c3 1.8 4.2 4.4 3.9 6.8M12 12c-3 1.8-5.8 1.6-7.7.2"/><circle cx="12" cy="12" r="1.3"/>',
  timer: '<circle cx="12" cy="13.5" r="7.5"/><path d="M12 9.5v4l2.6 1.6M9.5 3h5M12 3v2.5M18.5 6l1.6 1.6"/>',
  backup: '<path d="M4.5 12a7.5 7.5 0 1 0 2.4-5.5L4 9"/><path d="M4 4.5V9h4.5M12 8v4.5l3 1.7"/>',
  focus: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
};

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

// Only the constant path strings above (plus an escaped title) are injected as markup.
export function Icon({ name, size, cls = '', title }) {
  const body = P[name] || P.info;
  title = title ? esc(title) : '';
  const style = size ? `width:${size}px;height:${size}px` : undefined;
  return html`<svg class=${'ic ' + cls} viewBox="0 0 24 24" style=${style} aria-hidden=${title ? undefined : 'true'}
    role=${title ? 'img' : undefined} dangerouslySetInnerHTML=${{ __html: (title ? `<title>${title}</title>` : '') + body }}></svg>`;
}
export const ICON_NAMES = Object.keys(P);
