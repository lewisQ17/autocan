// Status marks of direction B: colour is never alone, every state has its own shape and a word for screen readers.
// ok = circle with a check, warn = triangle, err = octagon, lock = padlock, unknown = dashed circle, run = filled square.
import { html } from '../lib.js';
import { t } from '../i18n.js';

export const MARK_TEXT = { ok: 'In orde', warn: 'Let op', err: 'Fout', lock: 'Vergrendeld', unknown: 'Onbekend', run: 'Loopt' };

const SHAPES = {
  ok: html`<circle cx="12" cy="12" r="9" /><path d="m8 12.4 2.8 2.8L16.4 9.3" />`,
  warn: html`<path d="M12 3.6 21.4 20H2.6z" /><path d="M12 10v4.2" /><path d="M12 17.1v.2" />`,
  err: html`<path d="M8.2 2.8h7.6l5.4 5.4v7.6l-5.4 5.4H8.2l-5.4-5.4V8.2z" /><path d="M12 7.6v5.4" /><path d="M12 16.1v.2" />`,
  lock: html`<rect x="5" y="10.5" width="14" height="10" rx="1.5" /><path d="M8.5 10.5v-3a3.5 3.5 0 0 1 7 0v3" />`,
  unknown: html`<circle cx="12" cy="12" r="8.5" stroke-dasharray="3.2 2.6" />`,
  run: html`<rect x="6" y="6" width="12" height="12" rx="1" fill="currentColor" stroke="none" />`,
};

export const markKind = (k) => (Object.prototype.hasOwnProperty.call(SHAPES, k) ? k : 'unknown');

/** A functional status mark: the shape says the state, `label` (or the default word) is read out by screen readers. */
export function StatusMark({ kind, label, size = 12 }) {
  const k = markKind(kind);
  const text = t(label || MARK_TEXT[k]);
  return html`<span class=${`b-mark ${k}`} title=${text}>
    <svg width=${size} height=${size} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${SHAPES[k]}</svg>
    <span class="b-sr">${text}</span>
  </span>`;
}
