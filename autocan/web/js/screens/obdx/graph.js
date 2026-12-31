// Graph of several values with pause, zoom (window length and scrolling back), longer window and a cursor read-out.
import { html, useState, useRef, useEffect } from '../../lib.js';
import { Btn, Seg } from '../../ui.js';
import { autoNum, DASH } from '../../format.js';
import { t } from '../../i18n.js';
import { liveSeries, liveTick } from '../../api.js';
import { WINDOWS, extend, viewOf, sampleAt, pathOf } from './pure.js';

const history = new Map();   // key -> [[t, v]], kept up to 15 minutes
export function historyOf(key) {
  if (!history.has(key)) history.set(key, []);
  return history.get(key);
}
liveTick.subscribe(() => { for (const [key, s] of liveSeries) extend(historyOf(key), s.pts.slice(-50)); });

const W = 600, H = 70;
const winLabel = (s) => (s < 60 ? t('{n} s', { n: s }) : t('{n} min', { n: s / 60 }));

export function ValueGraph({ series }) {
  const [win, setWin] = useState(60);
  const [back, setBack] = useState(0);
  const [frozen, setFrozen] = useState(null);     // copy of the data while paused
  const [cursor, setCursor] = useState(null);     // fraction of the width
  const box = useRef(null);
  const data = frozen || series.map((s) => ({ ...s, pts: (!s.own && history.get(s.key)) || s.pts || [] }));
  useEffect(() => { for (const s of series) if (!s.own) extend(historyOf(s.key), s.pts); });
  const end = data.reduce((m, s) => (s.pts.length ? Math.max(m, s.pts[s.pts.length - 1][0]) : m), 0);
  const start = data.reduce((m, s) => (s.pts.length ? Math.min(m, s.pts[0][0]) : m), end);
  const maxBack = Math.max(0, Math.floor(end - start - win));
  const [x0, x1] = viewOf(end, win, Math.min(back, maxBack));
  const at = cursor == null ? x1 : x0 + cursor * win;
  const move = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    setCursor(Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)));
  };
  const key = (e) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    setCursor(Math.max(0, Math.min(1, (cursor == null ? 1 : cursor) + (e.key === 'ArrowLeft' ? -0.02 : 0.02))));
  };
  const pause = () => { setFrozen(frozen ? null : data.map((s) => ({ ...s, pts: s.pts.slice() }))); setBack(0); };
  return html`<div class="col" style="gap:8px" ref=${box}>
    <div class="row wrap" style="gap:8px">
      <${Btn} sm icon=${frozen ? 'play' : 'pause'} onClick=${pause}>${frozen ? t('Verder') : t('Pauze')}<//>
      <${Seg} label=${t('Tijdvenster')} value=${String(win)} onChange=${(v) => setWin(Number(v))} options=${WINDOWS.map((s) => ({ value: String(s), label: winLabel(s) }))} />
      <span class="grow"></span>
      <span class="small muted num">${cursor == null ? '' : t('{n} s terug', { n: autoNum(Math.round((end - at) * 10) / 10) })}</span>
    </div>
    ${data.map((s) => {
      const p = pathOf(s.pts, x0, x1, W, H);
      const hit = sampleAt(s.pts, at);
      return html`<div key=${s.key}>
        <div class="row small" style="gap:8px"><i style=${`width:10px;height:3px;background:${s.colour}`}></i><span class="grow ellipsis">${s.label}</span>
          <b class="num">${hit ? autoNum(hit[1]) : DASH}</b><span class="muted">${s.unit || ''}</span></div>
        <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style=${`width:100%;height:${H}px;touch-action:pan-y`} role="img" tabindex="0"
          aria-label=${t('{label}: grafiek, laagste {lo}, hoogste {hi}', { label: s.label, lo: p.lo == null ? DASH : autoNum(p.lo), hi: p.hi == null ? DASH : autoNum(p.hi) })}
          onPointerMove=${move} onPointerDown=${move} onKeyDown=${key}>
          <path d=${p.d} fill="none" stroke=${s.colour} stroke-width="1.6" vector-effect="non-scaling-stroke" />
          ${cursor != null && html`<line x1=${cursor * W} x2=${cursor * W} y1="0" y2=${H} stroke="var(--text-3)" vector-effect="non-scaling-stroke" />`}
        </svg>
        <div class="row tiny faint num"><span>${p.lo == null ? '' : autoNum(p.lo)}</span><span class="grow"></span><span>${p.hi == null ? '' : autoNum(p.hi)}</span></div>
      </div>`;
    })}
    ${maxBack > 0 && html`<input type="range" min="0" max=${maxBack} value=${maxBack - Math.min(back, maxBack)} aria-label=${t('Terugbladeren in de tijd')}
      onInput=${(e) => setBack(maxBack - Number(e.currentTarget.value))} />`}
  </div>`;
}
