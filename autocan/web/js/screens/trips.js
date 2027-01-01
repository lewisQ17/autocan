// Ritten: list of trips, then score, sub-scores, events as a timeline, tips.
import { html, useState, useEffect, Fragment } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore, createStore } from '../store.js';
import { appState, get, post, del, attempt, tripStatus, toast, errText } from '../api.js';
import { Card, Btn, AsyncBtn, Empty, Note, ErrorNote, Status, Disclosure, Toggle, Seg, useConfirm } from '../ui.js';
import { LiveChart } from '../charts.js';
import { num, durText, dateTime, levelClass, LEVEL_ICON, DASH, CHART_COLORS } from '../format.js';
import { saveBlob, ExportButton } from '../widgets.js';
import { t } from '../i18n.js';
import { RouteFiles } from './v9/files-laps.js';
import { TripTag, TRIP_KIND, tripsCsv } from './v9/garage-costs.js';

/** One place that knows the shape of a trip (session/drive.py). */
function tripFields(t) {
  const s = (t && t.summary) || {};
  const sc = s.score;
  const parts = (sc && sc.onderdelen) || {};
  const sub = (k) => (parts[k] && typeof parts[k].score === 'number' ? parts[k].score : null);
  const fuel = s.fuel || null;
  return {
    id: t.id, started: t.started, name: t.name || null, reason: t.reason, open: !!t.open,
    distance: s.distance_km ?? null, duration: s.duration_s ?? null, avg: s.avg_speed_kmh ?? null, max: s.max_speed_kmh ?? null,
    liters: fuel ? fuel.liters ?? null : null, l100: fuel ? fuel.l100 ?? null : null, cost: fuel ? fuel.kosten_eur ?? null : null,
    score: typeof sc === 'number' ? sc : sc && typeof sc.totaal === 'number' ? sc.totaal : null,
    rustig: sub('rustig'), motor: sub('motor_zorg'), zuinig: sub('zuinig'), parts,
    limited: !!(parts.zuinig && parts.zuinig.beperkt), tips: s.tips || [],
  };
}
function scoreInfo(score) {
  if (score == null) return { lvl: 'off', txt: t('Geen score'), icon: 'minusCircle' };
  if (score >= 80) return { lvl: 'ok', txt: t('Mooi gereden'), icon: 'checkCircle' };
  if (score >= 55) return { lvl: 'warn', txt: t('Kan rustiger'), icon: 'alert' };
  return { lvl: 'crit', txt: t('Motor zwaar belast'), icon: 'octagon' };
}

function ScoreRing({ score, size = 112 }) {
  const has = typeof score === 'number';
  const f = has ? Math.max(0, Math.min(100, score)) / 100 : 0;
  const r = 44, c = 2 * Math.PI * r;
  const { lvl } = scoreInfo(score);
  const stroke = lvl === 'off' ? 'var(--text-3)' : `var(--${lvl})`;
  return html`<svg width=${size} height=${size} viewBox="0 0 110 110" role="img" aria-label=${has ? t('Score {score} op 100', { score }) : t('Geen score')}>
    <circle cx="55" cy="55" r=${r} fill="none" stroke="var(--track)" stroke-width="9" />
    ${has && html`<circle cx="55" cy="55" r=${r} fill="none" stroke=${stroke} stroke-width="9" stroke-linecap="round" stroke-dasharray=${`${f * c} ${c}`} transform="rotate(-90 55 55)" />`}
    <text x="55" y="60" text-anchor="middle" fill="var(--text)" style="font: 300 32px var(--display); font-variant-numeric: tabular-nums">${has ? Math.round(score) : DASH}</text>
    <text x="55" y="76" text-anchor="middle" fill="var(--text-3)" style="font: 400 10px var(--sans)">${t('van 100')}</text>
  </svg>`;
}

function SubScore({ label, value }) {
  const has = typeof value === 'number';
  const { lvl } = scoreInfo(has ? value : null);
  return html`<div class="sub-score">
    <span class="row small"><span class="grow muted">${label}</span><b class="num">${has ? Math.round(value) : DASH}</b></span>
    <div class="bar" style="height:6px"><i style=${`width:${has ? Math.max(0, Math.min(100, value)) : 0}%;background:var(--${lvl === 'off' ? 'text-3' : lvl})`}></i></div>
  </div>`;
}

const clampF = (f) => Math.max(0, Math.min(1, f));
function evOffset(ev, t0) {
  if (typeof ev.t !== 'number') return null;
  return ev.t > 1e9 ? ev.t - (t0 || ev.t) : ev.t;
}

// Event values arrive under internal names; the timeline shows them in plain Dutch with units.
const VAL_LABEL = () => ({
  accel: ['versnelling', 'm/s²'], speed: ['snelheid', 'km/u'], rpm: ['toerental', 'tpm'], coolant: ['koelvloeistof', '°C'], oil: ['olie', '°C'],
  load: ['motorbelasting', '%'], pedal: ['gaspedaal', '%'], map: ['inlaatdruk', 'kPa'], knock: ['klop-indicatie', ''], retard: ['ontstekingsterugname', '°'],
  volts: ['spanning', 'V'], stft: [t('brandstofcorrectie kort'), '%'], ltft: [t('brandstofcorrectie lang'), '%'], trim: [t('brandstofcorrectie totaal'), '%'],
  seconds: ['duur', 's'], max_coolant: [t('hoogste koelvloeistof'), '°C'], max_rpm: [t('hoogste toerental'), 'tpm'], boost: ['turbodruk', 'kPa'],
});
const valText = ([k, v]) => {
  const [label, unit] = (VAL_LABEL()[k] || [k.replace(/_/g, ' '), '']).map((x) => (x ? t(x) : x));
  return `${label}: ${typeof v === 'number' ? num(v, Number.isInteger(v) ? 0 : 1) : v}${unit ? ` ${unit}` : ''}`;
};

function Timeline({ events, duration, t0 }) {
  if (!events.length) return html`<p class="small muted" style="margin:0">${t('Geen bijzondere gebeurtenissen tijdens deze rit.')}</p>`;
  const dur = duration || Math.max(...events.map((e) => evOffset(e, t0) || 0)) || 1;
  return html`<div class="col" style="gap:14px">
    <div class="tl-track" role="img" aria-label=${t('{length} gebeurtenissen langs de rit', { length: events.length })}>
      ${events.map((ev, i) => {
        const off = evOffset(ev, t0);
        if (off == null) return null;
        const c = levelClass(ev.severity);
        return html`<i key=${i} class=${`tl-dot c-bg-${c}`} style=${`left:${clampF(off / dur) * 100}%`} title=${ev.title_nl || ev.kind}></i>`;
      })}
      <span class="tl-a">${t('Start')}</span><span class="tl-b">${t('Einde')}</span>
    </div>
    <ol class="tl">
      ${events.map((ev, i) => {
        const c = levelClass(ev.severity);
        const off = evOffset(ev, t0);
        const vals = ev.values && typeof ev.values === 'object' ? Object.entries(ev.values) : [];
        return html`<li key=${i}>
          <span class=${`tl-ic c-${c === 'off' ? 'info' : c}`}><${Icon} name=${LEVEL_ICON[c === 'off' ? 'info' : c]} size=${17} /></span>
          <div class="grow col" style="gap:2px">
            <div class="row" style="gap:8px"><b class="grow">${ev.title_nl || ev.kind}</b><span class="tiny faint num nowrap">${off == null ? '' : `+${durText(off)}`}</span></div>
            ${ev.advice_nl && html`<span class="small muted">${ev.advice_nl}</span>`}
            ${vals.length > 0 && html`<span class="tiny faint num">${vals.map(valText).join(' · ')}</span>`}
          </div>
        </li>`;
      })}
    </ol>
  </div>`;
}

/** samples: [{t (seconds since start), v (km/u), n (tpm), ...}], fields missing when unknown. */
function sampleSeries(trip, key) {
  const s = trip.samples;
  if (!Array.isArray(s)) return [];
  return s.filter((r) => typeof r[key] === 'number' && typeof r.t === 'number').map((r) => [r.t, r[key]]);
}

function TripChart({ trip, duration }) {
  const speed = sampleSeries(trip, 'v');
  const rpm = sampleSeries(trip, 'n');
  if (speed.length < 2 && rpm.length < 2) return html`<p class="small muted" style="margin:0">${t('Geen meetpunten bewaard.')}</p>`;
  const series = [
    speed.length > 1 && { key: 'speed', label: t('Snelheid'), unit: t('km/u'), colour: '#52d0c3', pts: speed },
    rpm.length > 1 && { key: 'rpm', label: t('Toerental'), unit: t('tpm'), colour: '#72b3ff', pts: rpm },
  ].filter(Boolean);
  const ts = series.flatMap((s) => [s.pts[0][0], s.pts[s.pts.length - 1][0]]);
  return html`<div>
    <${LiveChart} series=${series} window=${duration || (Math.max(...ts) - Math.min(...ts)) || 1} now=${Math.max(...ts)} height=${200} />
    <div class="legend-row" style="margin-top:8px">${series.map((x) => html`<span key=${x.key}><i style=${`background:${x.colour}`}></i>${x.label}</span>`)}</div>
  </div>`;
}

// ---------------------------------------------------------------- GPS route
/** [{lat, lon, t?}] from whatever the trip stores; points outside the globe are dropped, never drawn. */
export function gpsPoints(trip) {
  const raw = (trip && (trip.gps || trip.track || trip.path)) || [];
  if (!Array.isArray(raw)) return [];
  return raw.map((p) => (Array.isArray(p) ? { lat: p[0], lon: p[1], t: p[2] } : { lat: p.lat, lon: p.lon ?? p.lng, t: p.t }))
    .filter((p) => Number.isFinite(p.lat) && Number.isFinite(p.lon) && Math.abs(p.lat) <= 90 && Math.abs(p.lon) <= 180);
}

/** Fit points in a w x h box, keeping real proportions (a degree of longitude shrinks with latitude). */
export function routePath(points, w, h, pad = 10) {
  const lat0 = points.reduce((a, p) => a + p.lat, 0) / points.length;
  const k = Math.cos((lat0 * Math.PI) / 180) || 1;
  const xs = points.map((p) => p.lon * k);
  const ys = points.map((p) => p.lat);
  const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
  const spanX = maxX - minX || 1e-6, spanY = maxY - minY || 1e-6;
  const scale = Math.min((w - 2 * pad) / spanX, (h - 2 * pad) / spanY);
  const offX = (w - spanX * scale) / 2, offY = (h - spanY * scale) / 2;
  return points.map((p, i) => [offX + (xs[i] - minX) * scale, h - offY - (ys[i] - minY) * scale]);
}

const xmlEsc = (s) => String(s).replace(/[<>&'"]/g, (c) => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', "'": '&apos;', '"': '&quot;' }[c]));

/** GPX 1.1 track; t is seconds since the trip start, or epoch seconds. A point without a usable time simply has no <time>. */
export function gpxText(points, name, t0) {
  const stamp = (t) => {
    if (typeof t !== 'number') return '';
    const ms = (t > 1e9 ? t : (t0 || 0) + t) * 1000;
    return ms > 1e12 ? `<time>${new Date(ms).toISOString()}</time>` : '';
  };
  const segs = points.map((p) => `      <trkpt lat="${p.lat}" lon="${p.lon}">${stamp(p.t)}</trkpt>`).join('\n');
  return `<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="AutoCAN" xmlns="http://www.topografix.com/GPX/1/1">\n  <trk><name>${xmlEsc(name)}</name>\n    <trkseg>\n${segs}\n    </trkseg>\n  </trk>\n</gpx>\n`;
}

// ---- speed-coloured route: slow = blue, mid = teal, fast = amber (a plain ramp; colour only means speed)
const RAMP = [[91, 141, 239], [82, 208, 195], [240, 184, 74]];
const STEPS = 24;
export function rampColour(f) {
  const x = Math.max(0, Math.min(1, f)) * (RAMP.length - 1);
  const i = Math.min(RAMP.length - 2, Math.floor(x));
  const a = RAMP[i], b = RAMP[i + 1], u = x - i;
  return `rgb(${a.map((v, k) => Math.round(v + (b[k] - v) * u)).join(',')})`;
}
/** Consecutive segments with the same speed step become one path; a segment with an unknown speed is drawn grey, never coloured. */
export function speedRuns(xy, kmh, lo, hi) {
  const coloured = Number.isFinite(lo) && Number.isFinite(hi) && hi > lo;
  const runs = [];
  for (let i = 1; i < xy.length; i++) {
    const v = kmh[i] ?? kmh[i - 1];
    const step = !coloured ? 'plain' : v == null ? 'unknown' : Math.min(STEPS - 1, Math.floor(((v - lo) / (hi - lo)) * STEPS));
    let r = runs[runs.length - 1];
    if (!r || r.step !== step) { r = { step, d: `M${xy[i - 1][0].toFixed(1)} ${xy[i - 1][1].toFixed(1)}` }; runs.push(r); }
    r.d += `L${xy[i][0].toFixed(1)} ${xy[i][1].toFixed(1)}`;
  }
  return runs.map((r) => ({ d: r.d, stroke: r.step === 'plain' ? 'var(--accent)' : r.step === 'unknown' ? 'var(--text-3)' : rampColour((r.step + 0.5) / STEPS) }));
}

/**
 * The shape of a drive or a lap session: [lat, lon, seconds, km/h|null] points from the server, north up, no map tiles, drawn offline.
 * `data.line` ({a, b}) marks a start/finish line. The colour is the speed when it is known (data.min_kmh/max_kmh).
 */
export function RouteMap({ data, label }) {
  const pts = ((data && data.points) || []).filter((p) => Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1]));
  if (pts.length < 2) return null;
  const W = 640, H = 300;
  const line = data.line && data.line.a && data.line.b ? [data.line.a, data.line.b] : null;
  const all = pts.map((p) => ({ lat: p[0], lon: p[1] })).concat(line || []);
  const xy = routePath(all, W, H);
  const path = xy.slice(0, pts.length);
  const runs = speedRuns(path, pts.map((p) => (Number.isFinite(p[3]) ? p[3] : null)), data.min_kmh, data.max_kmh);
  const coloured = Number.isFinite(data.min_kmh) && Number.isFinite(data.max_kmh) && data.max_kmh > data.min_kmh;
  const [sx, sy] = path[0];
  const [ex, ey] = path[path.length - 1];
  const fin = line ? xy.slice(pts.length) : null;
  return html`<div class="col" style="gap:6px">
    <svg viewBox=${`0 0 ${W} ${H}`} style="width:100%;height:auto;display:block" role="img" aria-label=${label || t('Route, {length} punten', { length: pts.length })} data-route-points=${pts.length} data-route-coloured=${coloured ? 'ja' : 'nee'}>
      ${runs.map((r, i) => html`<path key=${i} d=${r.d} fill="none" stroke=${r.stroke} stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" />`)}
      ${fin && html`<line x1=${fin[0][0]} y1=${fin[0][1]} x2=${fin[1][0]} y2=${fin[1][1]} stroke="var(--text)" stroke-width="3" stroke-linecap="butt" />
        <text x=${Math.max(fin[0][0], fin[1][0]) + 8} y=${(fin[0][1] + fin[1][1]) / 2 + 4} fill="var(--text-2)" style="font: 12px var(--sans)">${t('Start/finish')}</text>`}
      <circle cx=${sx} cy=${sy} r="6" fill="var(--ok)" />${!fin && html`<text x=${sx + 10} y=${sy + 4} fill="var(--text-2)" style="font: 12px var(--sans)">${t('Begin')}</text>`}
      <circle cx=${ex} cy=${ey} r="6" fill="var(--crit)" /><text x=${ex + 10} y=${ey + 4} fill="var(--text-2)" style="font: 12px var(--sans)">${t('Einde')}</text>
    </svg>
    ${coloured && html`<div class="row" style="gap:8px;align-items:center" aria-label=${t('Kleur van de lijn is de snelheid')}>
      <span class="small muted num">${num(data.min_kmh, 0)} ${t('km/u')}</span>
      <span class="row" style="gap:0;flex:none" aria-hidden="true">${[0, 0.25, 0.5, 0.75, 1].map((f) => html`<i key=${f} style=${`display:block;width:26px;height:8px;background:${rampColour(f)}`}></i>`)}</span>
      <span class="small muted num">${num(data.max_kmh, 0)} ${t('km/u')}</span></div>`}
    <p class="tiny faint" style="margin:0">${data.note_nl || t('Geen kaart: alleen de vorm van je route. Noord is boven.')}</p>
  </div>`;
}

/** Downloads a file the server makes (the server's own error text is shown when it refuses). */
export async function downloadFile(url, filename, type) {
  try {
    const res = await fetch(url, { cache: 'no-store' });
    if (!res.ok) {
      let msg = t('Downloaden lukte niet (fout {status}).', { status: res.status });
      try { const j = JSON.parse(await res.text()); if (typeof j.error === 'string' && j.error.length < 300) msg = j.error; } catch { /* generic text */ }
      throw new Error(msg);
    }
    const blob = await res.blob();
    saveBlob(type ? new Blob([blob], { type }) : blob, filename);
    toast('ok', t('Bestand gedownload. Kijk bij je downloads.'));
  } catch (e) { toast('error', errText(e) || e.message); }
}

let motecInfo = null;
/** What the MoTeC file is, that it was not opened in MoTeC i2, and where its layout comes from (all text from the server, shown plain). */
export function MotecNote() {
  const [info, setInfo] = useState(motecInfo);
  useEffect(() => { if (!motecInfo) get('/api/motec').then((r) => { motecInfo = r; setInfo(r); }).catch(() => setInfo(null)); }, []);
  return html`<div class="col" style="gap:6px" data-motec-note>
    <p class="small muted" style="margin:0"><b>${t('MoTeC-bestand:')}</b> ${t('een tabel voor het programma MoTeC i2, dat racers gebruiken om rondes en metingen te vergelijken')}. ${info ? info.note_nl : t('Niet geprobeerd in MoTeC i2.')}</p>
    ${info && html`<${Disclosure} summary=${html`<span class="small">${t('Waar komt dit formaat vandaan?')}</span>`}>
      <ul class="tiny faint" style="margin:0;padding-left:18px">${(info.limits_nl || []).map((t, i) => html`<li key=${`l${i}`} style="margin:4px 0">${t}</li>`)}
        ${(info.sources || []).map((x, i) => html`<li key=${i} style="margin:4px 0;word-break:break-all">${x.title}: <span class="mono">${x.url}</span></li>`)}</ul><//>`}
  </div>`;
}

export function useRoute(path) {
  const [route, setRoute] = useState(undefined);       // undefined = loading, null = could not be read
  useEffect(() => {
    let gone = false;
    if (!path) { setRoute(null); return undefined; }
    setRoute(undefined);
    get(path).then((r) => { if (!gone) setRoute(r); }).catch(() => { if (!gone) setRoute(null); });
    return () => { gone = true; };
  }, [path]);
  return route;
}

function RouteCard({ trip, id, name, t0 }) {
  const route = useRoute(`/api/trips/${encodeURIComponent(id)}/route`);
  const legacy = gpsPoints(trip);                       // a trip that carries its own points (older files)
  const data = route && route.points && route.points.length >= 2 ? route
    : legacy.length >= 2 ? { points: legacy.map((p) => [p.lat, p.lon, p.t, null]), min_kmh: null, max_kmh: null } : null;
  if (route === undefined && !data) return html`<${Card} title=${t('Route')} icon="pin"><div class="prog ind"><i></i></div><//>`;
  if (!data) {
    return html`<${Card} title=${t('Route')} icon="pin"><p class="small muted" style="margin:0">${t('Geen plaatsgegevens bij deze rit. Zet “Plaats meegeven” aan tijdens een rit om de route te bewaren.')}</p><//>`;
  }
  const safeId = String(id || 'route').replace(/[^\w-]/g, '_');
  return html`<${Card} title=${t('Route')} icon="pin" sub=${t('{v} plaatsen bewaard{v2}', { v: route && route.count ? route.count : data.points.length, v2: route && route.distance_km != null ? t(' · {num} km volgens GPS', { num: num(route.distance_km, 1) }) : '' })}
      actions=${html`<${Btn} sm kind="ghost" icon="download" onClick=${() => downloadFile(`/api/trips/${encodeURIComponent(id)}/export.gpx`, t('autocan-rit-{safeId}.gpx', { safeId }), 'application/gpx+xml')}>GPX<//><${RouteFiles} kind="trips" id=${id} />`}>
    <${RouteMap} data=${data} label=${t('Route van deze rit ({name}), {length} punten', { name, length: data.points.length })} />
  <//>`;
}

function TripFiles({ id }) {
  const safeId = String(id || 'rit').replace(/[^\w-]/g, '_');
  return html`<${Card} title=${t('Voor racesoftware')} icon="download" sub=${t('Een tabel met de metingen van deze rit')}>
    <div class="col" style="gap:10px">
      <div class="row wrap"><${AsyncBtn} sm icon="download" onClick=${() => downloadFile(`/api/trips/${encodeURIComponent(id)}/export.motec.csv`, t('autocan-rit-{safeId}-motec.csv', { safeId }))}>${t('MoTeC-bestand')}<//></div>
      <${MotecNote} />
    </div>
  <//>`;
}

function Detail({ id, onBack, onDelete }) {
  const [trip, setTrip] = useState(null);
  const [error, setError] = useState(null);
  const [ask, dlg] = useConfirm();
  const load = async () => {
    setError(null);
    try { setTrip(await get(`/api/trips/${encodeURIComponent(id)}`)); } catch (e) { setError(e); }
  };
  useEffect(() => { load(); }, [id]);
  const remove = async () => {
    const ok = await ask({ title: t('Rit verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p style="margin:0">${t('Deze rit met score en meetpunten wordt verwijderd.')}</p>` });
    if (!ok) return;
    const r = await attempt(() => del(`/api/trips/${encodeURIComponent(id)}`), t('Rit verwijderd.'));
    if (r !== undefined) onDelete();
  };
  if (error) return html`<div class="stack"><${Btn} sm kind="ghost" icon="chevRight" cls="back" onClick=${onBack}>${t('Terug')}<//><${ErrorNote} error=${error} onRetry=${load} /></div>`;
  if (!trip) return html`<${Card}><div class="prog ind"><i></i></div><//>`;
  const f = tripFields(trip);
  const events = trip.events || [];
  const info = scoreInfo(f.score);
  return html`<div class="stack">
    <div class="row">
      <${Btn} sm kind="ghost" cls="back" icon="chevRight" onClick=${onBack}>${t('Terug naar ritten')}<//>
      <span class="spacer"></span>
      <${AsyncBtn} sm kind="ghost" icon="trash" onClick=${remove}>${t('Verwijder')}<//>
    </div>
    <div class="grid g2">
      <${Card} title=${f.name || dateTime(f.started)} icon="route" sub=${f.open ? t('Niet netjes afgesloten') : f.reason === 'handmatig' ? t('Handmatig gestart') : t('Automatisch opgenomen')}>
        <div class="row" style="gap:18px;align-items:center">
          <${ScoreRing} score=${f.score} />
          <div class="col grow" style="gap:8px">
            <${Status} level=${info.lvl} icon=${info.icon}>${info.txt}<//>
            <${SubScore} label=${t('Rustig rijden')} value=${f.rustig} />
            <${SubScore} label=${t('Motor-zorg')} value=${f.motor} />
            <${SubScore} label=${t('Zuinig')} value=${f.zuinig} />
          </div>
        </div>
        ${Object.keys(f.parts).length > 0 && html`<div style="margin-top:12px"><${Disclosure} summary=${html`<span class="small">${t('Waarom deze score?')}</span>`}>
          <div class="col" style="gap:8px">${Object.entries(f.parts).map(([k, part]) => html`<div class="small" key=${k}><b>${part.naam || k}: ${part.score}</b><div class="muted">${part.uitleg_nl}</div></div>`)}</div>
          ${f.limited && html`<p class="tiny faint" style="margin:8px 0 0">${t('Zuinig: geen verbruiksmeting, dus beperkt betrouwbaar.')}</p>`}
        <//></div>`}
      <//>
      <${Card} title=${t('Cijfers')} icon="list">
        <dl class="kv">
          <dt>${t('Afstand')}</dt><dd class="num">${f.distance == null ? DASH : `${num(f.distance, 1)} km`}</dd>
          <dt>${t('Duur')}</dt><dd class="num">${durText(f.duration)}</dd>
          <dt>${t('Gemiddeld')}</dt><dd class="num">${f.avg == null ? DASH : `${num(f.avg)} km/u`}</dd>
          <dt>${t('Hoogste')}</dt><dd class="num">${f.max == null ? DASH : `${num(f.max)} km/u`}</dd>
          <dt>${t('Brandstof (schatting)')}</dt><dd class="num">${f.liters == null ? DASH : `${num(f.liters, 1)} L${f.l100 != null ? ` · ${num(f.l100, 1)} L/100` : ''}${f.cost != null ? ` · € ${num(f.cost, 2)}` : ''}`}</dd>
        </dl>
        <div style="margin-top:12px"><${TripTag} id=${id} /></div>
      <//>
    </div>
    <${Card} title=${t('Tips')} icon="bulb">
      ${f.tips.length ? html`<ul class="small" style="margin:0;padding-left:18px">${f.tips.map((t, i) => html`<li key=${i} style="margin:5px 0">${t}</li>`)}</ul>`
        : html`<p class="small muted" style="margin:0">${t('Geen tips voor deze rit.')}</p>`}
    <//>
    <${RouteCard} trip=${trip} id=${id} name=${f.name || dateTime(f.started)} t0=${f.started} />
    <${TripFiles} id=${id} />
    <${Card} title=${t('Tijdlijn')} icon="clock" sub=${`${events.length} ${events.length === 1 ? 'gebeurtenis' : 'gebeurtenissen'}`}>
      <${Timeline} events=${events} duration=${f.duration} t0=${f.started} />
    <//>
    <${Card} title=${t('Verloop')} icon="activity" sub=${t('Snelheid en toerental')}><${TripChart} trip=${trip} duration=${f.duration} /><//>
    ${dlg}
  </div>`;
}

/** Sends this device's position to the running trip (POST /api/gps). Off by default; browsers only allow it on https or localhost. */
export function useGpsShare(on, onError) {
  useEffect(() => {
    if (!on) return undefined;
    if (!('geolocation' in navigator) || !window.isSecureContext) { onError(t('Dit toestel of deze verbinding laat plaatsbepaling niet toe.')); return undefined; }
    let last = 0;
    let sending = false;
    const id = navigator.geolocation.watchPosition(async (p) => {
      const t = Date.now();
      if (t - last < 2000 || sending) return;
      last = t;
      sending = true;
      // The field names are the ones POST /api/gps reads (extras/gps.py clean_fix): metres, metres per second, degrees.
      const c = p.coords;
      try { await post('/api/gps', { lat: c.latitude, lon: c.longitude, accuracy_m: c.accuracy, speed_ms: c.speed, heading: c.heading, altitude_m: c.altitude, t: t / 1000 }, { timeout: 8000 }); }
      catch (e) { console.warn('gps doorgeven mislukt', e.message); }
      finally { sending = false; }
    }, (e) => { console.warn('gps fout', e.message); onError(t('Plaatsbepaling lukte niet. Geef de browser toestemming.')); }, { enableHighAccuracy: true, maximumAge: 2000, timeout: 15000 });
    return () => navigator.geolocation.clearWatch(id);
  }, [on]);
}

/** "Plaats meegeven" during a running trip. A store, not component state: the strip is drawn again on every tab of Rijden. */
export const tripGps = createStore(false, 'tripGps');

/** Mounted once by the Rijden hub: keeps sending this device's place while the switch is on and a trip runs, whichever tab is open. */
export function TripGpsKeeper() {
  const tp = useStore(tripStatus);
  const gps = useStore(tripGps);
  useGpsShare(gps && !!(tp && tp.running), (msg) => { toast('warn', msg); tripGps.set(false); });
  return null;
}

/**
 * The one strip of a running trip, right under the tabs of Rijden (hubs/drive.js): a dot, time and distance, Stop rit. The switch that
 * lets this device give its place is folded under "Plaats". Cockpit, Ritten and Meten all show this and nothing of their own about it.
 */
export function TripBanner() {
  const tp = useStore(tripStatus);
  const gps = useStore(tripGps);
  const [more, setMore] = useState(false);
  if (!tp || !tp.running) return null;
  const stop = async () => { const r = await attempt(() => post('/api/trip/stop', {}), t('Rit gestopt. Je vindt de score bij Rijden › Ritten.')); if (r) tripStatus.set(r.running === undefined ? { running: false } : r); };
  const facts = [tp.duration_s != null ? durText(tp.duration_s) : null, tp.distance_km != null ? `${num(tp.distance_km, 1)} km` : null].filter(Boolean).join(' · ');
  return html`<div id="trip-banner" class="trip-strip" role="status" aria-label=${t('Rit loopt')}>
    <div class="ts-row">
      <span class="ts-dot" aria-hidden="true"></span>
      <b class="ts-tp">${t('Rit loopt')}</b>
      <span class="num muted ts-facts">${facts}</span>
      ${tp.save_error && html`<span class="small c-warn">${t('bewaren mislukt')}</span>`}
      <span class="spacer"></span>
      <button type="button" class=${`disc-b ts-more ${gps ? 'on' : ''}`} aria-expanded=${more} aria-label=${t('Plaats meegeven')} title=${t('Plaats meegeven')} onClick=${() => setMore(!more)}>
        <${Icon} name="pin" size=${15} /><span class="ts-more-tp">${t('Plaats')}${gps ? t(' aan') : ''}</span>
      </button>
      <${AsyncBtn} sm icon="stop" onClick=${stop}>${t('Stop rit')}<//>
    </div>
    ${more && html`<div class="ts-gps"><${Toggle} checked=${gps} onChange=${(v) => tripGps.set(v)} title=${t('Plaats meegeven')} sub=${t('Dit toestel stuurt zijn plaats mee, zodat de route van deze rit bewaard wordt.')} /></div>`}
  </div>`;
}

// ---------------------------------------------------------------- compare two trips
const COL_A = CHART_COLORS[0];
const COL_B = CHART_COLORS[1];
const tripName = (t) => (t && (t.name || dateTime(t.started))) || DASH;

function CompareRoute({ route }) {
  const a = (route.a || []).filter((p) => Number.isFinite(p.lat) && Number.isFinite(p.lon));
  const b = (route.b || []).filter((p) => Number.isFinite(p.lat) && Number.isFinite(p.lon));
  if (a.length < 2 && b.length < 2) return html`<p class="small muted" style="margin:0">${route.note_nl}</p>`;
  const W = 640, H = 300;
  const xy = routePath([...a, ...b], W, H);        // one projection for both, so the shapes lie over each other as they did on the road
  const pa = xy.slice(0, a.length), pb = xy.slice(a.length);
  const d = (pts) => pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join('');
  return html`<div class="col" style="gap:8px">
    <svg viewBox=${`0 0 ${W} ${H}`} style="width:100%;height:auto;display:block" role="img" aria-label=${t('De routes van beide ritten over elkaar')}>
      ${pa.length > 1 && html`<path d=${d(pa)} fill="none" stroke=${COL_A} stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" />`}
      ${pb.length > 1 && html`<path d=${d(pb)} fill="none" stroke=${COL_B} stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" stroke-dasharray="9 6" />`}
    </svg>
    <div class="legend-row"><span><i style=${`background:${COL_A}`}></i>${t('Rit A')}</span><span><i style=${`background:${COL_B}`}></i>${t('Rit B (gestreept)')}</span></div>
    <p class="tiny faint" style="margin:0">${route.note_nl} ${t('Geen kaart: alleen de vorm van de routes. Noord is boven')}.</p>
  </div>`;
}

function CompareOverlay({ overlay }) {
  const [key, setKey] = useState(() => (overlay[0] && overlay[0].key) || '');
  if (!overlay.length) return html`<p class="small muted" style="margin:0">${t('Geen meetpunten om over elkaar te leggen.')}</p>`;
  const o = overlay.find((x) => x.key === key) || overlay[0];
  const series = [
    o.a.length > 1 && { key: `${o.key}-a`, label: t('Rit A {label_nl}', { label_nl: o.label_nl }), unit: o.unit, colour: COL_A, pts: o.a },
    o.b.length > 1 && { key: `${o.key}-b`, label: t('Rit B {label_nl}', { label_nl: o.label_nl }), unit: o.unit, colour: COL_B, pts: o.b },
  ].filter(Boolean);
  const end = Math.max(...series.flatMap((x) => x.pts.map((p) => p[0])), 1);
  return html`<div class="col" style="gap:10px">
    <${Seg} label=${t('Wat vergelijken')} value=${o.key} onChange=${setKey} options=${overlay.map((x) => ({ value: x.key, label: x.label_nl }))} />
    ${series.length ? html`<${LiveChart} series=${series} window=${end} now=${end} height=${220} />` : html`<p class="small muted" style="margin:0">${t('Van deze waarde is te weinig bewaard.')}</p>`}
    <div class="legend-row"><span><i style=${`background:${COL_A}`}></i>${t('Rit A')}</span><span><i style=${`background:${COL_B}`}></i>${t('Rit B')}</span><span class="faint">${o.unit} · ${t('tijd sinds de start van elke rit')}</span></div>
  </div>`;
}

function Compare({ a, b, onBack }) {
  const [r, setR] = useState(null);
  const [error, setError] = useState(null);
  const load = async () => {
    setError(null); setR(null);
    try { setR(await get(`/api/trip-compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`)); } catch (e) { setError(e); }
  };
  useEffect(() => { load(); }, [a, b]);
  const back = html`<div class="row"><${Btn} sm kind="ghost" cls="back" icon="chevRight" onClick=${onBack}>${t('Terug naar ritten')}<//></div>`;
  if (error) return html`<div class="stack">${back}<${ErrorNote} error=${error} onRetry=${load} /></div>`;
  if (!r) return html`<div class="stack">${back}<${Card}><div class="prog ind"><i></i></div><//></div>`;
  const cell = (v, row) => (v == null ? DASH : row.id === 'duration_s' ? t('{num} min', { num: num(v, 0) }) : `${num(v, row.id === 'distance_km' || row.id === 'l100' ? 1 : 0)}${row.unit && row.id !== 'duration_s' ? ` ${row.unit}` : ''}`);
  const exportRows = () => r.rows.map((x) => ({ onderdeel: x.label_nl, 'rit A': x.a, 'rit B': x.b, verschil: x.diff, eenheid: x.unit }));
  return html`<div class="stack">
    <div class="row wrap">${back}<span class="spacer"></span><${ExportButton} rows=${exportRows} filename="autocan-ritten-vergelijken" label=${t('Exporteren')} /></div>
    <div class="grid g2">
      <${Card}><div class="row" style="gap:10px"><i style=${`width:12px;height:12px;border-radius:3px;background:${COL_A};flex:none`}></i><div class="col" style="gap:0;min-width:0"><b>${t('Rit A')}</b><span class="small muted ellipsis">${tripName(r.a)}</span></div></div><//>
      <${Card}><div class="row" style="gap:10px"><i style=${`width:12px;height:12px;border-radius:3px;background:${COL_B};flex:none`}></i><div class="col" style="gap:0;min-width:0"><b>${t('Rit B')}</b><span class="small muted ellipsis">${tripName(r.b)}</span></div></div><//>
    </div>
    <${Card} title=${t('Wat valt op?')} icon="bulb">
      <div class="col" style="gap:8px">${(r.verdict_nl || []).map((t, i) => html`<p style="margin:0" key=${i}>${t}</p>`)}
        ${(r.caveats_nl || []).map((t, i) => html`<p class="small muted" style="margin:0" key=${`c${i}`}>${t}</p>`)}</div>
    <//>
    <${Card} title=${t('De cijfers')} icon="list" sub=${t('Groen = beter')}>
      <div role="table" aria-label=${t('Vergelijking van de twee ritten')} style="display:grid;grid-template-columns:minmax(0,1.5fr) minmax(0,1fr) minmax(0,1fr) minmax(0,1fr);gap:8px 10px;font-size:14px;align-items:baseline">
        <span class="tiny faint" role="columnheader">${t('Onderdeel')}</span><span class="tiny faint" role="columnheader" style=${`color:${COL_A}`}>${t('Rit A')}</span><span class="tiny faint" role="columnheader" style=${`color:${COL_B}`}>${t('Rit B')}</span><span class="tiny faint" role="columnheader">${t('Verschil (B − A)')}</span>
        ${r.rows.map((row) => html`<${Fragment} key=${row.id}>
          <span class="muted" role="cell">${row.label_nl}</span>
          <b class=${`num ${row.better === 'a' ? 'c-ok' : ''}`} role="cell">${cell(row.a, row)}${row.better === 'a' ? html`<span class="sr"> ${t('(beter)')}</span>` : ''}</b>
          <b class=${`num ${row.better === 'b' ? 'c-ok' : ''}`} role="cell">${cell(row.b, row)}${row.better === 'b' ? html`<span class="sr"> ${t('(beter)')}</span>` : ''}</b>
          <span class="num small muted" role="cell">${row.diff_nl || DASH}</span>
        <//>`)}
      </div>
    <//>
    <${Card} title=${t('Over elkaar gelegd')} icon="activity" sub=${t('Hetzelfde moment van de rit onder elkaar')}><${CompareOverlay} overlay=${r.overlay || []} /><//>
    <${Card} title=${t('Route')} icon="pin"><${CompareRoute} route=${r.route} /><//>
    ${(r.event_rows || []).length > 0 && html`<${Card} title=${t('Gebeurtenissen')} icon="clock"><div class="list">${r.event_rows.map((e, i) => html`<div class="li" key=${i} style="padding-left:0;padding-right:0;min-height:44px">
      <span class="grow">${e.title_nl}</span><b class="num" style=${`color:${COL_A};min-width:2em;text-align:right`}>${e.a}</b><b class="num" style=${`color:${COL_B};min-width:2em;text-align:right`}>${e.b}</b></div>`)}</div><//>`}
  </div>`;
}

/** What really starts a trip: with "Ritten automatisch bijhouden" on, driving does (needs a connected adapter); otherwise only Start rit on the Cockpit tab. */
function NoTripsText() {
  const s = useStore(appState);
  const connected = !!(s && s.conn && s.conn.state === 'connected');
  const auto = !!(s && s.settings && s.settings.auto_trip);
  return html`${connected ? '' : html`${t('Verbind eerst een adapter: zonder verbinding wordt er geen rit bijgehouden.')} `}${auto
    ? html`${t('Een rit start vanzelf zodra de auto rijdt en stopt 2 minuten nadat de motor uit is. Zelf starten kan ook met Start rit op het tabblad')} <a href="#drive?tab=cockpit">${t('Cockpit')}</a>.`
    : html`${t('Ritten automatisch bijhouden staat uit (')}<a href="#settings">${t('Instellingen')}</a>${t('). Start een rit zelf met Start rit op het tabblad')} <a href="#drive?tab=cockpit">${t('Cockpit')}</a>.`}`;
}

export function TripsScreen() {
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  const [sel, setSel] = useState(null);
  const [cmp, setCmp] = useState(false);
  const [picked, setPicked] = useState([]);
  const [pair, setPair] = useState(null);
  const [tags, setTags] = useState({});
  const load = async () => {
    setError(null);
    get('/api/v9/garage/trips').then((r) => setTags(r.tags)).catch((e) => console.debug('ritsoorten', e.message));
    try { const r = await get('/api/trips'); setItems(r.items || r.trips || (Array.isArray(r) ? r : [])); } catch (e) { setError(e); }
  };
  useEffect(() => { load(); }, []);
  const trip = useStore(tripStatus, (t) => !!(t && t.running));
  useEffect(() => { load(); }, [trip]);   // a trip that just ended belongs in the list
  const pick = (id) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id].slice(-2)));
  const stopCmp = () => { setCmp(false); setPicked([]); };
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Ritten')}</h1><p>${t('Hoe je reed en wat je motor daarvan vond, in gewone taal.')}</p></div></div>
    ${pair ? html`<${Compare} a=${pair[0]} b=${pair[1]} onBack=${() => setPair(null)} />`
      : sel ? html`<${Detail} id=${sel} onBack=${() => { setSel(null); load(); }} onDelete=${() => { setSel(null); load(); }} />`
      : error ? html`<${ErrorNote} error=${error} onRetry=${load} />`
      : !items ? html`<${Card}><div class="prog ind"><i></i></div><//>`
      : !items.length ? html`<${Card}><${Empty} icon="route" title=${t('Nog geen ritten')}><${NoTripsText} /><//><//>`
      : html`<div class="stack">
        ${items.length > 1 && (cmp ? html`<${Note} level="info" icon="layers" title=${t('Kies twee ritten om te vergelijken')}>
          <div class="row wrap" style="gap:8px 12px"><span class="small">${picked.length} ${t('van 2 gekozen')}</span><span class="spacer"></span>
            <${Btn} sm kind="primary" icon="layers" disabled=${picked.length !== 2} onClick=${() => { const st = (id) => (items.find((t) => t.id === id) || {}).started || 0; setPair([...picked].sort((x, y) => st(x) - st(y))); }}>${t('Vergelijk')}<//>
            <${Btn} sm kind="ghost" onClick=${stopCmp}>${t('Annuleren')}<//></div><//>`
          : html`<div class="row"><span class="spacer"></span><${Btn} sm icon="layers" onClick=${() => setCmp(true)}>${t('Ritten vergelijken')}<//></div>`)}
        <section class="card flush"><div class="list">${items.map((tr) => {
        const f = tripFields(tr);
        const info = scoreInfo(f.score);
        const on = picked.includes(f.id);
        return html`<button class="li btnlike" key=${f.id} onClick=${() => (cmp ? pick(f.id) : setSel(f.id))} aria-pressed=${cmp ? String(on) : undefined}>
          ${cmp && html`<span class=${on ? 'c-ok' : 'faint'} style="flex:none"><${Icon} name=${on ? 'checkCircle' : 'minusCircle'} size=${22} /></span>`}
          <span class="trip-score"><b class="num">${f.score == null ? DASH : Math.round(f.score)}</b></span>
          <div class="grow col" style="gap:1px">
            <span class="t ellipsis">${f.name || dateTime(f.started)}</span>
            <span class="s num">${tr.events_count ? t('{events_count} gebeurtenissen · ', { events_count: tr.events_count }) : ''}${f.distance == null ? DASH : `${num(f.distance, 1)} km`} · ${durText(f.duration)}${tags[f.id] && tags[f.id].kind ? ` · ${TRIP_KIND()[tags[f.id].kind]}` : ''}</span>
          </div>
          ${!cmp && html`<span class="hide-narrow"><${Status} level=${info.lvl} icon=${info.icon}>${info.txt}<//></span>`}
          ${!cmp && html`<span class="chev"><${Icon} name="chevRight" size=${16} /></span>`}
        </button>`;
      })}</div></section>
        <div class="row"><span class="spacer"></span><${AsyncBtn} sm kind="ghost" icon="download" onClick=${() => tripsCsv(new Date().getFullYear())}>${t('Rittenlijst van dit jaar (csv)')}<//></div></div>`}
  </div>`;
}
