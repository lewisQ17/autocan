// Meten (tab of Rijden): virtual dyno (an ESTIMATE, never a measurement), 0-100 and other acceleration times, lap times from the GPS of this device.
// Backend: /api/dyno, /api/perf, /api/laps, /api/gps (extras/dyno.py, session/drive.py PerfTimers, extras/laps.py, extras/gps.py).
import { html, useState, useEffect, useRef, Fragment } from '../lib.js';
import { Icon } from '../icons.js';
import { useStore } from '../store.js';
import { appState, get, post, del, attempt, toast, errText } from '../api.js';
import { Card, Btn, AsyncBtn, Empty, Note, ErrorNote, Status, Toggle, Field, Seg, Disclosure, JobCard, useLatestJob, useConfirm } from '../ui.js';
import { num, dateTime, durText, DASH } from '../format.js';
import { useExpert, ExportButton } from '../widgets.js';
import { loadPref, savePref } from '../store.js';
import { useGpsShare, useRoute, RouteMap, MotecNote, downloadFile, routePath } from './trips.js';
import { LiveChart } from '../charts.js';
import { lapEvents } from './alerttap.js';
import { LapImport, RouteFiles } from './v9/files-laps.js';
import { Help } from '../help.js';
import { t } from '../i18n.js';
import { localeTag, decSep } from '../i18n-data.js';
import { RangeInput, StartLight, RunDetails, SlipBtn, standing, rangeLabel, RANGE } from './v9/garage-drag.js';

const TABS = () => ([{ value: 'dyno', label: t('Vermogen'), icon: 'engine' }, { value: 'perf', label: t('Optrekken'), icon: 'timer' }, { value: 'laps', label: t('Rondetijden'), icon: 'flag' }]);
const when = (t) => (t ? dateTime(t) : DASH);
const parseNum = (s) => { const v = Number(String(s).trim().replace(',', '.')); return String(s).trim() !== '' && Number.isFinite(v) ? v : null; };
/** 72,345 s -> 1:12,35 */
export function lapText(s) {
  if (typeof s !== 'number' || !Number.isFinite(s)) return DASH;
  const m = Math.floor(s / 60);
  const rest = s - m * 60;
  const t = rest.toFixed(2).replace('.', decSep()).padStart(5, '0');
  return m ? `${m}:${t}` : `${t} s`;
}

// ================================================================ dyno
const Q_LOOK = () => ({ laag: ['warn', t('Betrouwbaarheid: laag')], matig: ['info', t('Betrouwbaarheid: matig')], redelijk: ['ok', t('Betrouwbaarheid: redelijk')] });

/** Power and torque against rpm. Always drawn with the word SCHATTING in it: it is an estimate from how fast the car accelerates. */
export function CurveChart({ curve }) {
  const pts = (curve || []).filter((c) => typeof c.rpm === 'number' && typeof c.kw_engine === 'number');
  if (pts.length < 2) return null;
  const W = 640, H = 260, L = 50, R = 50, T = 18, B = 38;
  const x0 = Math.min(...pts.map((p) => p.rpm)), x1 = Math.max(...pts.map((p) => p.rpm));
  const kwMax = Math.max(...pts.map((p) => p.kw_engine)) * 1.15 || 1;
  const nmPts = pts.filter((p) => typeof p.nm === 'number');
  const nmMax = nmPts.length ? Math.max(...nmPts.map((p) => p.nm)) * 1.15 : 1;
  const X = (v) => L + ((v - x0) / (x1 - x0 || 1)) * (W - L - R);
  const Yk = (v) => T + (1 - v / kwMax) * (H - T - B);
  const Yn = (v) => T + (1 - v / nmMax) * (H - T - B);
  const line = (arr, f, key) => arr.map((p, i) => `${i ? 'L' : 'M'}${X(p.rpm).toFixed(1)} ${f(p[key]).toFixed(1)}`).join('');
  const xt = [];
  const step = Math.max(250, Math.ceil((x1 - x0) / 5 / 250) * 250);
  for (let v = Math.ceil(x0 / step) * step; v <= x1; v += step) xt.push(v);
  const yt = [0, 0.25, 0.5, 0.75, 1];
  return html`<svg viewBox=${`0 0 ${W} ${H}`} style="width:100%;height:auto;display:block" role="img"
      aria-label=${t('Geschatte vermogenscurve, schatting. Piek ongeveer {round} kW.', { round: Math.round(Math.max(...pts.map((p) => p.kw_engine))) })}>
    ${yt.map((f) => html`<line key=${f} x1=${L} x2=${W - R} y1=${T + (1 - f) * (H - T - B)} y2=${T + (1 - f) * (H - T - B)} stroke="var(--line)" />`)}
    ${yt.map((f) => html`<text key=${`k${f}`} x=${L - 6} y=${T + (1 - f) * (H - T - B) + 4} text-anchor="end" fill="var(--text-3)" style="font:13px var(--sans)">${Math.round(f * kwMax)}</text>`)}
    ${nmPts.length > 1 && yt.map((f) => html`<text key=${`n${f}`} x=${W - R + 6} y=${T + (1 - f) * (H - T - B) + 4} fill="var(--text-3)" style="font:13px var(--sans)">${Math.round(f * nmMax)}</text>`)}
    ${xt.map((v) => html`<text key=${v} x=${X(v)} y=${H - 18} text-anchor="middle" fill="var(--text-3)" style="font:13px var(--sans)">${num(v, 0)}</text>`)}
    <text x=${L} y=${H - 1} fill="var(--text-3)" style="font:13px var(--sans)">${t('toeren per minuut')}</text>
    <text x=${L - 6} y="10" text-anchor="end" fill="var(--accent)" style="font:13px var(--sans)">kW</text>
    ${nmPts.length > 1 && html`<text x=${W - R + 6} y="10" fill="var(--info)" style="font:13px var(--sans)">Nm</text>`}
    <text x=${(L + W - R) / 2} y=${(H - B) / 2 + 10} text-anchor="middle" fill="var(--text)" opacity="0.07" style="font:700 54px var(--sans);letter-spacing:6px">${t('SCHATTING')}</text>
    <path d=${line(pts, Yk, 'kw_engine')} fill="none" stroke="var(--accent)" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round" />
    ${nmPts.length > 1 && html`<path d=${line(nmPts, Yn, 'nm')} fill="none" stroke="var(--info)" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round" stroke-dasharray="7 5" />`}
  </svg>
  <div class="legend-row" style="margin-top:6px"><span><i style="background:var(--accent)"></i>${t('Vermogen (kW)')}</span>${nmPts.length > 1 && html`<span><i style="background:var(--info)"></i>${t('Koppel (Nm), gestreept')}</span>`}</div>`;
}

function DynoResult({ r, expert, onDelete }) {
  const [lvl, qtxt] = Q_LOOK()[r.quality] || ['off', t('Betrouwbaarheid onbekend')];
  const pk = r.peak || {};
  const rows = () => (r.curve || []).map((c) => ({ 'toeren (tpm)': c.rpm, 'vermogen motor (kW, schatting)': c.kw_engine, 'vermogen wielen (kW, schatting)': c.kw_wheel, 'koppel (Nm, schatting)': c.nm }));
  return html`<${Card} title=${t('Geschat vermogen')} icon="engine" sub=${`${when(r.t)}${r.source && r.source !== 'live' ? t(' · uit {source}', { source: r.source }) : t(' · live gemeten run')}`}
      actions=${html`<${Btn} sm kind="ghost" icon="trash" onClick=${onDelete} title=${t('Verwijder dit resultaat')} label=${t('Verwijder dit resultaat')} />`}>
    <div class="col" style="gap:14px">
      <${Note} level="warn" icon="info" title=${r.label_nl || t('Schatting, geen meting')}>${t('Dit is een schatting uit hoe snel de auto optrekt, geen meting op een rollenbank. Ze kan tientallen procenten afwijken. Gebruik ze om je eigen runs met elkaar te vergelijken, op dezelfde weg en in dezelfde omstandigheden.')}<//>
      <div class="grid g3">
        <div class="col" style="gap:2px"><span class="small muted">${t('Piekvermogen (schatting)')}</span><span class="num" style="font:300 30px var(--display)">≈ ${num(pk.kw, 0)} kW</span><span class="small muted num">≈ ${num(pk.pk, 0)} ${t('pk')}${pk.rpm ? t(' bij {num} tpm', { num: num(pk.rpm, 0) }) : ''}</span></div>
        <div class="col" style="gap:2px"><span class="small muted">${t('Piekkoppel (schatting)')}</span><span class="num" style="font:300 30px var(--display)">${pk.nm != null ? `≈ ${num(pk.nm, 0)} Nm` : DASH}</span><span class="small muted num">${pk.nm_rpm ? t('bij {num} tpm', { num: num(pk.nm_rpm, 0) }) : t('toerental onbekend')}</span></div>
        <div class="col" style="gap:2px"><span class="small muted">${t('De run')}</span><span class="num" style="font:300 30px var(--display)">${r.duration_s != null ? `${num(r.duration_s, 1)} s` : DASH}</span><span class="small muted num">${r.speed_from_kmh != null ? t('van {num} tot {num2} km/u', { num: num(r.speed_from_kmh, 0), num2: num(r.speed_to_kmh, 0) }) : ''}</span></div>
      </div>
      ${(r.curve || []).length > 1 ? html`<${CurveChart} curve=${r.curve} />` : html`<p class="small muted" style="margin:0">${t('Geen curve: het toerental was niet bekend, dus alleen de piek.')}</p>`}
      <div class="row wrap"><${Status} level=${lvl}>${qtxt}<//><span class="grow"></span><${ExportButton} rows=${rows} filename="autocan-vermogen-schatting" label=${t('Curve exporteren')} /></div>
      ${(r.warnings_nl || []).length > 0 && html`<ul class="small muted" style="margin:0;padding-left:18px">${r.warnings_nl.map((w, i) => html`<li key=${i} style="margin:4px 0">${w}</li>`)}</ul>`}
      <${Disclosure} summary=${html`<span class="small">${t('Waarmee is dit uitgerekend?')}</span>`}>
        <div class="col" style="gap:8px">
          ${(r.assumptions_nl || []).map((a, i) => html`<p class="small muted" style="margin:0" key=${i}>${a}</p>`)}
          <p class="small muted" style="margin:0">${r.text_nl}</p>
          ${expert && r.params && html`<p class="tiny faint mono" style="margin:0">${Object.entries(r.params).map(([k, v]) => `${k}=${typeof v === 'number' ? num(v, 3) : v}`).join(' · ')} · ${r.samples} ${t('metingen')} · ${num(r.hz, 1)} Hz</p>`}
        </div>
      <//>
    </div>
  <//>`;
}

function DynoTab() {
  const expert = useExpert();
  const connected = useStore(appState, (s) => !!(s && s.conn && s.conn.state === 'connected'));
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [weight, setWeight] = useState(() => String(loadPref('dynoWeight', '') || ''));
  const [source, setSource] = useState('live');
  const [trips, setTrips] = useState(null);
  const [tripId, setTripId] = useState('');
  const [adv, setAdv] = useState({});
  const [sel, setSel] = useState(null);
  const [err, setErr] = useState(null);
  const [ask, dlg] = useConfirm();
  const job = useLatestJob(['dyno']);
  const lastJob = useRef(null);
  const load = async (pick) => {
    try {
      const d = await get('/api/dyno');
      setData(d);
      setError(null);
      if (pick !== false) setSel((cur) => (cur && d.results.some((x) => x.id === cur) ? cur : d.results.length ? d.results[d.results.length - 1].id : null));
      return d;
    } catch (e) { setError(e); return null; }
  };
  useEffect(() => { load(); }, []);
  useEffect(() => {
    if (source !== 'trip' || trips) return;
    get('/api/trips').then((r) => { const l = r.items || r.trips || (Array.isArray(r) ? r : []); setTrips(l); if (l[0]) setTripId(l[0].id); }).catch((e) => setErr(errText(e)));
  }, [source]);
  useEffect(() => {   // a run that just finished: show its result
    if (job && job.state !== 'running' && lastJob.current && lastJob.current.id === job.id && lastJob.current.state === 'running') {
      load().then((d) => { if (d && job.state === 'done' && job.result && job.result.id) setSel(job.result.id); });
    }
    lastJob.current = job;
  }, [job && job.state, job && job.id]);
  const running = !!(job && job.state === 'running') || !!(data && data.running);
  const body = () => {
    const w = parseNum(weight);
    if (w == null || w < 300 || w > 6000) { setErr(t('Vul het gewicht van de auto in, in kilogram (tussen 300 en 6000). Zonder gewicht kan geen vermogen geschat worden.')); return null; }
    savePref('dynoWeight', String(w));
    const b = { weight_kg: w, source };
    for (const [k, v] of Object.entries(adv)) { const n = parseNum(v); if (n != null) b[k] = n; }
    if (source === 'trip') { if (!tripId) { setErr(t('Kies eerst een rit.')); return null; } b.trip_id = tripId; } else b.max_wait_s = 180;
    setErr(null);
    return b;
  };
  const start = async () => {
    const b = body();
    if (!b) return;
    const r = await attempt(() => post('/api/dyno/run', b));
    if (r && source === 'trip') { await load(false); setSel(r.id); toast('ok', t('Schatting gemaakt.')); }
  };
  const remove = async (r) => {
    const ok = await ask({ title: t('Resultaat verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p style="margin:0">${t('De schatting van')} ${when(r.t)} ${t('wordt verwijderd')}.</p>` });
    if (ok && (await attempt(() => del(`/api/dyno/${encodeURIComponent(r.id)}`), t('Verwijderd.'))) !== undefined) { setSel(null); load(); }
  };
  if (error && !data) return html`<${ErrorNote} error=${error} onRetry=${load} />`;
  if (!data) return html`<${Card}><div class="prog ind"><i></i></div><//>`;
  const results = [...data.results].reverse();
  const shown = data.results.find((r) => r.id === sel);
  const d = data.defaults || {};
  const advFields = [['cda_m2', t('Luchtweerstand CdA (m²)')], ['crr', t('Rolweerstand')], ['drivetrain_loss', t('Aandrijfverlies (0 tot 0,4)')], ['rot', t('Draaiende delen (0 tot 0,2)')]];
  return html`<div class="stack">
    <${Card} title=${t('Vermogen schatten')} icon="engine" sub=${t('Een schatting, geen rollenbankmeting')}>
      <div class="col" style="gap:14px">
        <p class="small muted" style="margin:0">${data.explain_nl}</p>
        <${Field} label=${t('Gewicht van de auto (kg)')} help=${data.weight_hint_nl || t('Auto met bestuurder en brandstof.')}>
          <input class="inp" inputmode="decimal" value=${weight} placeholder=${t('bijvoorbeeld 1500')} onInput=${(e) => setWeight(e.currentTarget.value)} /><//>
        <div class="col" style="gap:6px"><span class="small muted">${t('Waaruit schatten?')}</span>
          <${Seg} label=${t('Bron')} value=${source} onChange=${setSource} options=${[{ value: 'live', label: t('Nu rijden') }, { value: 'trip', label: t('Uit een rit') }]} /></div>
        ${source === 'trip' && (trips && !trips.length ? html`<p class="small muted" style="margin:0">${t('Er zijn nog geen ritten bewaard.')}</p>`
          : html`<${Field} label=${t('Welke rit?')} help=${(data.defaults && t('Ritten worden maar twee keer per seconde bewaard: een live meting is nauwkeuriger.')) || null}>
            <select class="inp" value=${tripId} onChange=${(e) => setTripId(e.currentTarget.value)}>${(trips || []).map((t) => html`<option key=${t.id} value=${t.id}>${t.name || when(t.started)}${t.summary && t.summary.distance_km != null ? ` · ${num(t.summary.distance_km, 1)} km` : ''}</option>`)}</select><//>`)}
        ${expert && html`<${Disclosure} summary=${html`<span class="small">${t('Aannames aanpassen')}</span>`}>
          <div class="form-grid">${advFields.map(([k, label]) => html`<${Field} label=${label} key=${k}><input class="inp" inputmode="decimal" placeholder=${String(d[k] ?? '')} value=${adv[k] ?? ''} onInput=${(e) => setAdv({ ...adv, [k]: e.currentTarget.value })} /><//>`)}</div>
          <p class="tiny faint" style="margin:8px 0 0">${t('Leeg = gemiddelde aanname. Dit zijn gewone richtwaarden, niet van jouw auto.')}</p><//>`}
        ${err && html`<${Note} level="crit">${err}<//>`}
        <div class="row wrap">
          <${AsyncBtn} kind="primary" icon=${source === 'live' ? 'play' : 'engine'} disabled=${running || (source === 'live' && !connected)} onClick=${start}>${source === 'live' ? t('Meting starten') : t('Schatting maken')}<//>
          ${source === 'live' && !connected && html`<span class="small muted">${t('Verbind eerst met de auto.')}</span>`}
        </div>
        <${Disclosure} summary=${html`<span class="small">${t('Zo doe je een run')}</span>`}>
          <ol class="small muted" style="margin:0;padding-left:18px">${(data.howto_nl || []).map((t, i) => html`<li key=${i} style="margin:5px 0">${t}</li>`)}</ol>
          ${data.polling_hint && html`<p class="tiny faint" style="margin:8px 0 0">${data.polling_hint.uitleg_nl}</p>`}
        <//>
      </div>
    <//>
    ${job && job.state === 'running' && html`<${Card} title=${t('Meting loopt')} icon="timer"><div class="col" style="gap:10px"><${JobCard} job=${job} title=${t('Vermogensmeting')} />
      <p class="small muted" style="margin:0">${t('Rij alleen op een veilige, vlakke weg waar het mag. Haal je neus niet van de weg: stop de meting als het niet veilig is. AutoCAN vraagt nooit om te hard te rijden.')}</p></div><//>`}
    ${job && job.state === 'error' && html`<${Note} level="warn" title=${t('De meting is niet gelukt')}>${job.error}<//>`}
    ${shown ? html`<${DynoResult} r=${shown} expert=${expert} onDelete=${() => remove(shown)} />`
      : html`<${Card}><${Empty} icon="engine" title=${t('Nog geen schatting')}>${t('Vul je gewicht in en start een meting. Het resultaat is een schatting en blijft bewaard zodat je runs kan vergelijken.')}<//><//>`}
    ${results.length > 1 && html`<${Card} title=${t('Eerdere schattingen')} icon="clock" sub=${t('Vergelijk alleen runs op dezelfde weg')}><div class="list">${results.map((r) => html`<button key=${r.id} class="li btnlike" onClick=${() => setSel(r.id)} aria-current=${r.id === sel ? 'true' : undefined}>
      <div class="grow col" style="gap:1px"><span class="t num">≈ ${num(r.peak && r.peak.kw, 0)} ${t('kW (schatting')})</span><span class="s">${when(r.t)} · ${r.source === 'live' ? 'live' : r.source} · ${t('gewicht')} ${r.params ? num(r.params.weight_kg, 0) : DASH} kg · ${r.quality}</span></div>
      <span class="chev"><${Icon} name="chevRight" size=${16} /></span></button>`)}</div><//>`}
    ${dlg}
  </div>`;
}

// ================================================================ acceleration timers
const KINDS = () => ([{ value: '0-100', label: '0–100' }, { value: '80-120', label: '80–120' }, { value: '100-0', label: '100–0' }, { value: 'achtste', label: t('⅛ mijl') }, { value: 'kwartmijl', label: t('¼ mijl') }, { value: 'eigen', label: t('Eigen') }]);
const KIND_NL = () => ({ '0-100': t('0 tot 100 km/u'), '80-120': t('80 tot 120 km/u'), '100-0': t('100 tot 0 km/u (remmen)'), kwartmijl: t('Kwart mijl (402 m)'), achtste: t('Achtste mijl (201 m)') });
const kindName = (r) => KIND_NL()[r.kind] || (RANGE.test(r.kind) ? rangeLabel(r.kind) : r.label || r.kind);

/** THE acceleration timer (0-100, 80-120, 100-0, quarter mile): the Cockpit only links here. Same choice as before in loadPref('perfKind'). */
export function AccelTimer() {
  const connected = useStore(appState, (s) => !!(s && s.conn && s.conn.state === 'connected'));
  const [perf, setPerf] = useState(null);
  const [error, setError] = useState(null);
  const [kind, setKind] = useState(() => loadPref('perfKind', '0-100'));
  const load = async () => { try { setPerf(await get('/api/perf')); setError(null); } catch (e) { setError(e); } };
  useEffect(() => { load(); const id = setInterval(load, 2500); return () => clearInterval(id); }, []);
  const [own, setOwn] = useState(() => loadPref('perfOwn', '60-140'));
  const [light, setLight] = useState(false);
  const [greenAt, setGreenAt] = useState(null);
  const what = kind === 'eigen' ? own : kind;
  const arm = async () => {
    const react = light && standing(what);
    const r = await attempt(() => (react ? post('/api/v9/garage/drag/arm', { kind: what, reaction: true }) : post('/api/perf/arm', { kind: what })));
    if (!r) return;
    setGreenAt(r.green_in_s != null ? performance.now() + r.green_in_s * 1000 : null);
    load();
  };
  if (error && !perf) return html`<${ErrorNote} error=${error} onRetry=${load} />`;
  if (!perf) return html`<${Card}><div class="prog ind"><i></i></div><//>`;
  const results = perf.results || (perf.last ? [perf.last] : []);
  const armed = Array.isArray(perf.armed) && perf.armed.length ? perf.armed[0] : null;
  const best = {};
  for (const r of results) if (typeof r.seconds === 'number' && (!best[r.kind] || r.seconds < best[r.kind].seconds)) best[r.kind] = r;
  const la = perf.last_abort;
  const abort = !la ? null : typeof la === 'string' ? la : la[what] || Object.values(la).find((x) => typeof x === 'string') || null;
  // the long safety and accuracy text lives behind the (i): the card itself keeps one short warning
  const warn = String(perf.warning_nl || '').replace(/^Alleen op een afgesloten terrein[^.]*\.\s*/, '');
  const accuracyText = [warn, perf.hint && perf.hint.uitleg_nl].filter(Boolean).join(' ');
  const accuracy = accuracyText ? { t: t('Hoe nauwkeurig is de tijd?'), x: accuracyText } : null;
  const rows = () => results.map((r) => ({ meting: kindName(r), 'tijd (s)': r.seconds, datum: r.t ? new Date(r.t * 1000).toLocaleString(localeTag()) : '', 'opmerking': r.note_nl || '' }));
  return html`<div class="stack">
    <${Card} title=${t('Optrekken en remmen')} icon="timer" sub=${t('De tijd start vanzelf vanuit stilstand')}>
      <div class="col" style="gap:12px">
        <${Seg} label=${t('Soort meting')} value=${kind} onChange=${(v) => { setKind(v); savePref('perfKind', v); }} options=${KINDS()} />
        ${kind === 'eigen' && html`<${RangeInput} value=${own || '60-140'} onChange=${(v) => { setOwn(v); if (v) savePref('perfOwn', v); }} />`}
        ${what && standing(what) && html`<${Toggle} checked=${light} onChange=${setLight} title=${t('Met startlicht')} sub=${t('Meet ook hoe snel je reageert op groen')} />`}
        ${armed && greenAt != null && html`<${StartLight} at=${greenAt} />`}
        <div class="row wrap">
          ${armed ? html`<${Status} level="info" icon="timer">${armed.uitleg_nl || t('Klaar om te meten')}<//>`
            : html`<${AsyncBtn} kind="primary" icon="play" disabled=${!connected || !what} onClick=${arm}>${t('Meting klaarzetten')}<//>`}
          ${!connected && !armed && html`<span class="small muted">${t('Verbind eerst met de auto.')} <a href="#connect">${t('Naar Verbinden ›')}</a></span>`}
        </div>
        ${abort && html`<p class="small muted" style="margin:0">${abort}</p>`}
        <${Note} level="warn">${t('Alleen op een afgesloten terrein, nooit in het verkeer')}. ${accuracy && html`<${Help} term=${accuracy} icon />`}<//>
      </div>
    <//>
    <${Card} title=${t('Je beste tijden')} icon="star" actions=${results.length > 0 && html`<${ExportButton} rows=${rows} filename="autocan-optrekken" label=${t('Exporteren')} />`}>
      ${results.length === 0 ? html`<${Empty} icon="timer" title=${t('Nog geen metingen')}>${t('Zet een meting klaar, sta stil en rij weg waar het veilig en toegestaan is.')}<//>` : html`<div class="grid g2">
        ${Object.values(best).map((r) => ({ value: r.kind, r })).map((k) => html`<div class="col" style="gap:2px" key=${k.value}><span class="small muted">${kindName(k.r)}</span>
          <span class="num" style="font:300 30px var(--display)">${num(best[k.value].seconds, 2)} s</span><span class="small muted">${best[k.value].t ? new Date(best[k.value].t * 1000).toLocaleDateString(localeTag()) : ''}</span></div>`)}
      </div>
      <div class="list" style="margin-top:12px">${results.slice(0, 20).map((r, i) => html`<div class="li" key=${i} style="padding-left:0;padding-right:0">
        <div class="grow col" style="gap:1px"><span class="t">${kindName(r)}</span><${RunDetails} r=${r} />${r.note_nl && html`<span class="s">${r.note_nl}</span>`}</div>
        <b class="num">${num(r.seconds, 2)} s</b><span class="faint tiny num">${r.t ? new Date(r.t * 1000).toLocaleDateString(localeTag()) : ''}</span>${r.splits && html`<${SlipBtn} r=${r} />`}</div>`)}</div>`}
    <//>
  </div>`;
}

// ================================================================ lap times from GPS
/** The driven route of one saved session (shape only, speed-coloured) or the honest reason there is none. */
function LapRoute({ id, hasTrack }) {
  const route = useRoute(hasTrack === false ? null : `/api/laps/${encodeURIComponent(id)}/route`);
  if (hasTrack === false) return html`<p class="small muted" style="margin:0">${t('Van deze sessie is geen route bewaard (ze is van vóór deze functie, of er waren te weinig plaatsen).')}</p>`;
  if (route === undefined) return html`<div class="prog ind"><i></i></div>`;
  if (!route || !route.points || route.points.length < 2) return html`<p class="small muted" style="margin:0">${(route && route.note_nl) || t('De route van deze sessie kon niet gelezen worden.')}</p>`;
  return html`<${RouteMap} data=${route} label=${t('Route van de sessie, {length} punten, met de start/finish-lijn', { length: route.points.length })} />`;
}

// ---------------------------------------------------------------- compare two laps on the map
// Backend: GET /api/lap-compare (extras/laps.py compare_laps). Lap A is solid, lap B dashed, in two colours from laps.css (--lap-a, --lap-b).
const SECTOR_SHORT = ['begin', 'midden', 'einde'];
const cap = (t) => (t ? t[0].toUpperCase() + t.slice(1) : t);
/** A CSS colour token as a plain colour (the chart draws on a canvas, which does not understand var()). */
function tokenColour(name, fallback) {
  try { return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback; } catch { return fallback; }
}
const swatch = (which, dashed) => html`<i class=${`lapcmp-sw ${which} ${dashed ? 'dashed' : ''}`} aria-hidden="true"></i>`;

function LapPicker({ which, label, value, other, choices, onChange }) {
  const groups = [];
  for (const c of choices) {
    let g = groups[groups.length - 1];
    if (!g || g.id !== c.session_id) { g = { id: c.session_id, label: `${when(c.started)}${c.line_name ? ` · ${c.line_name}` : ''}`, items: [] }; groups.push(g); }
    g.items.push(c);
  }
  return html`<label class="field lapcmp-pick">
    <span class="lab row" style="gap:8px">${swatch(which, which === 'b')}${label}</span>
    <select class="inp" value=${value || ''} data-lap-pick=${which} onChange=${(e) => onChange(e.currentTarget.value)}>
      ${groups.map((g) => html`<optgroup key=${g.id} label=${g.label}>${g.items.map((c) => html`<option key=${c.key} value=${c.key} disabled=${c.key === other}>
        ${t('Ronde')} ${c.n} · ${lapText(c.time_s)}${c.uncertain ? t(' · onzeker') : ''}</option>`)}</optgroup>`)}
    </select></label>`;
}

/** Both laps on one route drawing (same projection, so they lie over each other as they were driven), the line and the three parts. */
function LapCompareMap({ c }) {
  const ok = (p) => Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1]);
  const pa = (c.a.points || []).filter(ok), pb = (c.b.points || []).filter(ok);
  if (pa.length < 2 || pb.length < 2) return null;
  const W = 640, H = 300;
  const line = c.line && c.line.a && c.line.b ? [c.line.a, c.line.b] : [];
  const secs = c.sectors || [];
  const all = [...pa, ...pb].map((p) => ({ lat: p[0], lon: p[1] })).concat(line, secs.map((s) => s.start), secs.map((s) => s.mid));
  const xy = routePath(all, W, H, 26);
  let i = 0;
  const take = (n) => { const out = xy.slice(i, i + n); i += n; return out; };
  const xa = take(pa.length), xb = take(pb.length), xl = take(line.length), xs = take(secs.length), xm = take(secs.length);
  const d = (pts) => pts.map(([x, y], k) => `${k ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join('');
  const cx = xa.reduce((s, p) => s + p[0], 0) / xa.length, cy = xa.reduce((s, p) => s + p[1], 0) / xa.length;
  const out = ([x, y], dist) => { const dx = x - cx, dy = y - cy, n = Math.hypot(dx, dy) || 1; return [x + (dx / n) * dist, y + (dy / n) * dist]; };
  return html`<svg class="lapcmp-map" viewBox=${`0 0 ${W} ${H}`} role="img" data-lap-compare data-a-points=${pa.length} data-b-points=${pb.length}
      aria-label=${t('{cap} (doorlopende lijn) en {name_nl} (gestreepte lijn) over elkaar, met de start/finish-lijn en de drie delen van de ronde', { cap: cap(c.a.name_nl), name_nl: c.b.name_nl })}>
    <path data-lap="a" d=${d(xa)} class="lapcmp-a" />
    <path data-lap="b" d=${d(xb)} class="lapcmp-b" />
    ${xl.length === 2 && html`<line x1=${xl[0][0]} y1=${xl[0][1]} x2=${xl[1][0]} y2=${xl[1][1]} class="lapcmp-line" />`}
    ${xs.map((p, k) => k > 0 && html`<circle key=${`s${k}`} cx=${p[0]} cy=${p[1]} r="4.5" class="lapcmp-cut" />`)}
    ${xm.map((p, k) => { const [x, y] = out(p, 18); return html`<text key=${`m${k}`} x=${x} y=${y + 4} text-anchor="middle" class="lapcmp-num">${k + 1}</text>`; })}
  </svg>`;
}

function SectorTable({ c }) {
  const head = (x, which) => html`<span class="lapcmp-th row" style="gap:6px" role="columnheader">${swatch(which, which === 'b')}${t('Ronde')} ${x.n}</span>`;
  const winner = (s) => (s.faster === 'a' ? c.a : s.faster === 'b' ? c.b : null);
  return html`<div class="lapcmp-table" role="table" aria-label=${t('Tijd per deel van de ronde')}>
    <span class="lapcmp-th" role="columnheader">${t('Deel')}</span>${head(c.a, 'a')}${head(c.b, 'b')}<span class="lapcmp-th" role="columnheader">${t('Sneller')}</span>
    ${(c.sectors || []).map((s) => { const w = winner(s); return html`<${Fragment} key=${s.n}>
      <span role="cell" class="col" style="gap:0"><b>${t('Deel')} ${s.n}</b><span class="tiny faint">${SECTOR_SHORT[s.n - 1] || ''}</span></span>
      <span role="cell" class=${`num ${s.faster === 'a' ? 'c-ok' : ''}`}>${num(s.a_s, 2)} s</span>
      <span role="cell" class=${`num ${s.faster === 'b' ? 'c-ok' : ''}`}>${num(s.b_s, 2)} s</span>
      <span role="cell" class="lapcmp-win">${w ? html`${swatch(s.faster, s.faster === 'b')}<span>${t('Ronde')} ${w.n}, <b class="num">${num(Math.abs(s.diff_s), 2)} s</b></span>` : html`<span class="faint">${t('ongeveer gelijk')}</span>`}</span>
    <//>`; })}
  </div>`;
}

function DeltaChart({ c }) {
  const pts = (c.delta || []).filter((p) => Number.isFinite(p[0]) && Number.isFinite(p[1]));
  if (pts.length < 2) return null;
  const end = pts[pts.length - 1][0] || 1;
  const series = [
    { key: 'nul', label: t('Nul: even ver'), unit: 's', colour: tokenColour('--text-3', '#8592aa'), pts: [[0, 0], [end, 0]] },
    { key: 'delta', label: t('Voorsprong van {name_nl}', { name_nl: c.a.name_nl }), unit: 's', colour: tokenColour('--text', '#e8eef8'), pts: pts.map((p) => [p[0], p[1]]) },
  ];
  return html`<div class="col lapcmp-delta" style="gap:8px" data-lap-delta=${pts.length}>
    <${LiveChart} series=${series} window=${end} now=${end} height=${200} />
    <p class="small muted" style="margin:0">${c.delta_help_nl}</p>
    <p class="tiny faint" style="margin:0">${t('Onderaan staat de tijd in')} ${c.a.name_nl}, ${t('links het verschil in seconden')}.</p>
  </div>`;
}

function LapCompare({ version }) {
  const [sel, setSel] = useState({ a: null, b: null });
  const [data, setData] = useState(null);
  const [choices, setChoices] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setSel({ a: null, b: null }); }, [version]);
  useEffect(() => {
    let gone = false;
    const q = sel.a && sel.b ? `?a=${encodeURIComponent(sel.a)}&b=${encodeURIComponent(sel.b)}` : '';
    setBusy(true);
    get(`/api/lap-compare${q}`).then((d) => { if (gone) return; setData(d); setChoices(d.choices || []); setErr(null); })
      .catch((e) => { if (!gone) { setErr(e); setData(null); } }).finally(() => { if (!gone) setBusy(false); });
    return () => { gone = true; };
  }, [sel.a, sel.b, version]);
  if (!choices && !err) return html`<${Card} title=${t('Twee ronden vergelijken')} icon="route"><div class="prog ind"><i></i></div><//>`;
  if (!choices) return html`<${ErrorNote} error=${err} onRetry=${() => setSel({ a: null, b: null })} />`;
  if (choices.length < 2) return html`<${Card} title=${t('Twee ronden vergelijken')} icon="route">
    <${Empty} icon="route" title=${t('Nog niets om te vergelijken')}>${(data && data.note_nl) || t('Rij minstens twee ronden in een sessie. Dan zie je hier waar je tijd won of verloor.')}<//><//>`;
  const a = sel.a || (data && data.a), b = sel.b || (data && data.b);
  const pick = (which) => (v) => setSel({ a: which === 'a' ? v : a, b: which === 'b' ? v : b });
  const c = data && data.compare;
  return html`<${Fragment}>
    <${Card} title=${t('Twee ronden vergelijken')} icon="route" sub=${t('Waar win of verlies je tijd?')}>
      <div class="col" style="gap:14px">
        <div class="grid g2 lapcmp-picks">
          <${LapPicker} which="a" label=${t('Ronde A (doorlopende lijn)')} value=${a} other=${b} choices=${choices} onChange=${pick('a')} />
          <${LapPicker} which="b" label=${t('Ronde B (gestreepte lijn)')} value=${b} other=${a} choices=${choices} onChange=${pick('b')} />
        </div>
        ${!sel.a && !sel.b && data && data.default_nl && html`<p class="tiny faint" style="margin:-6px 0 0">${data.default_nl}</p>`}
        ${err && html`<${Note} level="crit" title=${t('Deze twee ronden kunnen niet vergeleken worden')}>${errText(err)}<//>`}
        ${busy && !c && !err && html`<div class="prog ind"><i></i></div>`}
        ${c && html`<div class="col lapcmp-verdict" style="gap:6px" data-lap-verdict>${c.verdict_nl.map((t, k) => html`<p key=${k} class=${k ? 'muted' : 'lead'} style="margin:0">${t}</p>`)}</div>
          <${LapCompareMap} c=${c} />
          <div class="legend-row lapcmp-legend">
            <span>${swatch('a')}${cap(c.a.name_nl)} · ${lapText(c.a.time_s)}</span>
            <span>${swatch('b', true)}${cap(c.b.name_nl)} · ${lapText(c.b.time_s)}</span>
            <span class="faint">${t('1, 2, 3 = de delen van de ronde')}</span>
          </div>
          <p class="tiny faint" style="margin:0">${t('Geen kaart: alleen de vorm van de ronden. Noord is boven.')}</p>`}
      </div>
    <//>
    ${c && html`<${Card} title=${t('Per deel van de ronde')} icon="list" sub=${t('Groen = de snelste in dat deel')}><${SectorTable} c=${c} /><//>
      <${Card} title=${t('Voorsprong door de ronde')} icon="activity" sub=${t('Hoeveel {name_nl} voor of achter ligt', { name_nl: c.a.name_nl })}>
        <${DeltaChart} c=${c} />
        <ul class="tiny faint lapcmp-caveats">${(c.caveats_nl || []).map((t, k) => html`<li key=${k}>${t}</li>`)}</ul>
      <//>`}
  <//>`;
}

// The running clock ticks on its own: the rest of the tab (sessions, routes, comparison) is not drawn five times a second.
function LapClock({ base, at }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const id = setInterval(() => setNow(Date.now()), 200); return () => clearInterval(id); }, []);
  return lapText(base + Math.max(0, now - at) / 1000);
}

function LapsTab() {
  const [laps, setLaps] = useState(null);
  const [gps, setGps] = useState(null);
  const [error, setError] = useState(null);
  const [share, setShare] = useState(false);
  const [lineName, setLineName] = useState('');
  const [open, setOpen] = useState(null);
  const [detail, setDetail] = useState(null);
  const polled = useRef(Date.now());
  const [ask, dlg] = useConfirm();
  const events = useStore(lapEvents);
  useGpsShare(share, (msg) => { toast('warn', msg); setShare(false); });
  const load = async () => {
    try {
      const [l, g] = await Promise.all([get('/api/laps'), get('/api/gps')]);
      polled.current = Date.now();
      setLaps(l); setGps(g); setError(null);
    } catch (e) { setError(e); }
  };
  useEffect(() => { load(); const id = setInterval(load, 1500); return () => clearInterval(id); }, []);
  useEffect(() => { if (events.length) load(); }, [events.length]);
  useEffect(() => {
    if (!open) { setDetail(null); return; }
    get(`/api/laps/${encodeURIComponent(open)}`).then(setDetail).catch((e) => toast('error', errText(e)));
  }, [open]);
  const act = async (action, extra = {}, okMsg) => { const r = await attempt(() => post('/api/laps', { action, ...extra }), okMsg); if (r) { setLaps(r.finished ? { ...r } : r); load(); } return r; };
  const secure = typeof window !== 'undefined' && window.isSecureContext && 'geolocation' in navigator;
  if (error && !laps) return html`<${ErrorNote} error=${error} onRetry=${load} />`;
  if (!laps) return html`<${Card}><div class="prog ind"><i></i></div><//>`;
  const started = laps.running && laps.current_lap_s != null;
  const sess = laps.session;
  const list = sess ? [...sess.laps] : [];
  const best = list.filter((l) => !l.uncertain).reduce((m, l) => (m == null || l.time_s < m ? l.time_s : m), null);
  const fresh = gps && gps.fresh;
  const remove = async (s) => {
    const ok = await ask({ title: t('Sessie verwijderen?'), danger: true, confirmText: t('Verwijder'), body: html`<p style="margin:0">${t('De ronden van')} ${when(s.started)} ${t('worden verwijderd')}.</p>` });
    if (ok && (await act('delete_session', { id: s.id }, t('Sessie verwijderd.')))) setOpen(null);
  };
  return html`<div class="stack">
    <${Card} title=${t('Rondetijden')} icon="flag" sub=${t('Met de plaats van dit toestel (GPS)')}>
      <div class="col" style="gap:14px">
        <p class="small muted" style="margin:0">${laps.help_nl}</p>
        <div class="col" style="gap:6px"><span class="t">${t('1. Plaats van dit toestel gebruiken')}</span>
          ${secure ? html`<${Toggle} checked=${share} onChange=${setShare} title=${t('Plaats delen met AutoCAN')} sub=${t('Alleen terwijl dit scherm open is. De plaats blijft op deze computer en wordt alleen bewaard tijdens een rit.')} />`
            : html`<${Note} level="warn">${t('Dit toestel of deze verbinding laat plaatsbepaling niet toe. Een browser vraagt daarvoor een beveiligde verbinding (https) of localhost. Open AutoCAN op de telefoon via een beveiligde verbinding, of gebruik een toestel dat de plaats al doorgeeft.')}<//>`}
          <span class="small">${gps && gps.has_fix ? html`<${Status} level=${fresh ? 'ok' : 'warn'}>${fresh ? t('Recente plaats ontvangen{v}', { v: gps.accuracy_m != null ? t(', nauwkeurig tot ongeveer {num} m', { num: num(gps.accuracy_m, 0) }) : '' }) : t('Laatste plaats is {durText} oud', { durText: durText(gps.age_s) })}<//>` : html`<span class="muted">${t('Nog geen plaats ontvangen.')}</span>`}</span>
          ${gps && gps.limit_nl && html`<span class="tiny faint">${gps.limit_nl}</span>`}
        </div>
        <div class="col" style="gap:8px"><span class="t">${t('2. Start/finish-lijn')}</span>
          ${laps.line ? html`<div class="row wrap"><${Status} level="ok">${t('Lijn staat')}${laps.line.name ? `: ${laps.line.name}` : ''}<//><span class="grow"></span>
            <${AsyncBtn} sm kind="ghost" icon="trash" disabled=${laps.running} onClick=${() => act('clear_line', {}, t('Lijn gewist.'))}>${t('Wis lijn')}<//></div>`
            : html`<p class="small muted" style="margin:0">${t('Nog geen lijn. Sta op de plek van de start/finish, in de rijrichting, en zet de lijn hier. Je moet even bewogen hebben zodat de rijrichting bekend is.')}</p>`}
          <div class="row wrap"><input class="inp" style="max-width:260px" placeholder=${t('Naam van het circuit (mag leeg)')} maxlength="60" value=${lineName} onInput=${(e) => setLineName(e.currentTarget.value)} aria-label=${t('Naam van het circuit')} />
            <${AsyncBtn} sm icon="pin" disabled=${laps.running || !fresh} onClick=${() => act('set_line', lineName ? { name: lineName } : {}, t('Lijn gezet op deze plek.'))}>${t('Zet lijn hier')}<//>
            ${!fresh && html`<span class="small muted">${t('Wacht op een recente plaats.')}</span>`}</div>
        </div>
        <div class="col" style="gap:8px"><span class="t">${t('3. Sessie')}</span>
          <div class="row wrap">
            ${laps.running ? html`<${AsyncBtn} kind="danger" icon="stop" onClick=${() => act('stop', {}, t('Sessie gestopt.'))}>${t('Stop sessie')}<//>`
              : html`<${AsyncBtn} kind="primary" icon="play" disabled=${!laps.line} onClick=${() => act('start')}>${t('Start sessie')}<//>`}
            ${!laps.line && !laps.running && html`<span class="small muted">${t('Zet eerst een lijn.')}</span>`}
          </div>
          <span class="tiny faint">${t('De eerste keer over de lijn start de klok. Elke volgende keer geeft een ronde. Rij alleen op een circuit of afgesloten terrein, nooit in het verkeer.')}</span>
          ${laps.privacy_nl && html`<span class="tiny faint">${laps.privacy_nl}</span>`}
        </div>
      </div>
    <//>
    ${laps.running && html`<${Card} title=${t('Nu')} icon="timer"><div class="col" style="gap:10px">
      <div class="row" style="gap:24px;align-items:flex-end"><div class="col" style="gap:0"><span class="small muted">${t('Huidige ronde')}</span><span class="num" style="font:300 44px var(--display)">${started ? html`<${LapClock} base=${laps.current_lap_s} at=${polled.current} />` : DASH}</span></div>
        <div class="col" style="gap:0"><span class="small muted">${t('Beste ronde')}</span><span class="num" style="font:300 26px var(--display)">${lapText(best)}</span></div></div>
      ${!started && html`<p class="small muted" style="margin:0">${t('De klok start zodra je voor het eerst over de lijn rijdt.')}</p>`}
      ${list.length > 0 && html`<div class="list">${[...list].reverse().map((l) => html`<div class="li" key=${l.n} style="padding-left:0;padding-right:0">
        <span class="faint num" style="width:2.5em">${l.n}</span><b class="num grow">${lapText(l.time_s)}</b>
        <span class=${`small num ${l.delta_best_s == null ? 'faint' : l.delta_best_s <= 0 ? 'c-ok' : 'muted'}`}>${l.delta_best_s == null ? 'eerste' : `${l.delta_best_s > 0 ? '+' : '−'}${num(Math.abs(l.delta_best_s), 2)} s`}</span>
        ${l.uncertain && html`<span class="tiny c-warn" title=${t('Weinig plaatsmetingen rond de lijn')}>${t('onzeker')}</span>`}</div>`)}</div>`}
    </div><//>`}
    <${Card} title=${t('Eerdere sessies')} icon="clock" sub=${laps.best_ever_s != null ? t('Beste ronde ooit: {lapText}', { lapText: lapText(laps.best_ever_s) }) : null}>
      <${LapImport} onDone=${(id) => { load(); setOpen(id); }} />
      ${(laps.sessions || []).length === 0 ? html`<${Empty} icon="flag" title=${t('Nog geen sessies')}>${t('Een sessie wordt bewaard zodra ze minstens één volledige ronde heeft.')}<//>`
        : html`<div class="list">${[...laps.sessions].reverse().map((s) => html`<div key=${s.id}><button class="li btnlike" onClick=${() => setOpen(open === s.id ? null : s.id)} aria-expanded=${open === s.id}>
          <div class="grow col" style="gap:1px"><span class="t">${when(s.started)}</span><span class="s">${s.lap_count} ${s.lap_count === 1 ? 'ronde' : 'ronden'}${s.line && s.line.name ? ` · ${s.line.name}` : ''}</span></div>
          <span class=${`chev ${open === s.id ? 'open' : ''}`}><${Icon} name="chevRight" size=${16} /></span></button>
          ${open === s.id && html`<div style="padding:0 0 12px">${!detail ? html`<div class="prog ind"><i></i></div>` : html`<div class="col" style="gap:8px">
            <p class="small muted" style="margin:0">${detail.summary && detail.summary.text_nl}${detail.summary && detail.summary.average_s != null ? t(' Gemiddeld {lapText}.', { lapText: lapText(detail.summary.average_s) }) : ''}</p>
            <div class="list">${detail.laps.map((l) => html`<div class="li" key=${l.n} style="padding-left:0;padding-right:0;min-height:40px"><span class="faint num" style="width:2.5em">${l.n}</span><b class="num grow">${lapText(l.time_s)}</b>
              <span class="tiny faint num">${l.max_kmh ? t('{num} km/u max', { num: num(l.max_kmh, 0) }) : ''}</span>${l.uncertain && html`<span class="tiny c-warn">${t('onzeker')}</span>`}</div>`)}</div>
            <${LapRoute} id=${s.id} hasTrack=${detail.has_track !== false} />
            <div class="row wrap"><${ExportButton} rows=${() => detail.laps.map((l) => ({ ronde: l.n, 'tijd (s)': l.time_s, 'verschil met beste (s)': l.delta_best_s, 'hoogste snelheid (km/u)': l.max_kmh, onzeker: l.uncertain ? 'ja' : 'nee' }))} filename="autocan-rondetijden" label=${t('Exporteren')} />
              <${AsyncBtn} sm kind="ghost" icon="download" disabled=${detail.has_track === false} title=${t('MoTeC-bestand van deze sessie')}
                onClick=${() => downloadFile(`/api/laps/${encodeURIComponent(s.id)}/export.motec.csv`, `autocan-rondes-${String(s.id).replace(/[^\w-]/g, '_')}-motec.csv`)}>${t('MoTeC-bestand')}<//>
              ${detail.has_track !== false && html`<${RouteFiles} id=${s.id} />`}
              <span class="grow"></span><${Btn} sm kind="ghost" icon="trash" onClick=${() => remove(s)}>${t('Verwijder')}<//></div>
            <${MotecNote} /></div>`}</div>`}</div>`)}</div>`}
    <//>
    <${LapCompare} version=${(laps.sessions || []).map((s) => `${s.id}.${s.lap_count}`).join(',')} />
    ${dlg}
  </div>`;
}

export function PerformanceScreen() {
  const expert = useExpert();
  const [saved, setSaved] = useState(() => { const t = loadPref('perfTab', 'dyno'); return TABS().some((x) => x.value === t) ? t : 'dyno'; });
  // Eenvoudig: only the acceleration timer. Vermogen and Rondetijden are Expert parts (also when the choice was saved in Expert).
  const tab = expert ? saved : 'perf';
  return html`<div class="page">
    <div class="ph"><div><h1>${t('Meten')}</h1><p>${expert ? t('Hoeveel vermogen heeft je auto ongeveer, hoe snel trekt hij op en hoe snel ben je op een circuit? Alles hier is een schatting of een meting met beperkte nauwkeurigheid.') : t('Hoe snel trekt je auto op? Meet het alleen op een afgesloten terrein. De tijd is een meting met beperkte nauwkeurigheid.')}</p></div></div>
    <div class="stack">
      ${expert && html`<${Seg} label=${t('Onderdeel')} value=${tab} onChange=${(v) => { setSaved(v); savePref('perfTab', v); }} options=${TABS()} />`}
      ${tab === 'dyno' ? html`<${DynoTab} />` : tab === 'perf' ? html`<${AccelTimer} />` : html`<${LapsTab} />`}
    </div>
  </div>`;
}
