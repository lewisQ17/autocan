// Rijden, tab Cockpit: for a mounted phone or tablet. (Ritten and Meten are the other tabs; the running-trip strip is trips.js TripBanner.) Every value is the live signal or a dash: stale or missing is shown as unknown.
import { html, useState, useEffect, useRef } from '../lib.js';
import { Icon } from '../icons.js';
import { createStore, useStore, loadPref, savePref } from '../store.js';
import { appState, signalsTick, freshSignal, mergeSignals, tripEvents, tripStatus, get, post, del, attempt } from '../api.js';
import { Btn, AsyncBtn, Note, ErrorNote } from '../ui.js';
import { num, DASH, levelClass, LEVEL_ICON, durText, clock } from '../format.js';
import { useBattery } from '../battery.js';
import { useCar, carHas, shows, isEv, isHybrid, isDiesel, missingNames } from '../car.js';
import { useExpert } from '../widgets.js';
import { Help } from '../help.js';
import { CarAuto, useWant3d } from '../carauto.js';
import { ZONE_ORDER, useZoneStates } from '../zones.js';
import { ZonePanel, useWide, useRevealCar } from './zonepanel.js';
import { t } from '../i18n.js';

export const focusMode = createStore(loadPref('driveFocus', false), 'focus');

const K = {
  rpm: ['rpm'], speed: ['speed'], gear: ['afgeleid.versnelling'], boost: ['afgeleid.boost_kpa'], coolant: ['coolant_temp'],
  oil: ['oil_temp'], intake: ['intake_temp'], gearSrc: ['afgeleid.versnelling_bron'], knock: ['afgeleid.klop_indicatie'],
  retard: ['afgeleid.ontsteking_terugname'], fuel: ['afgeleid.verbruik_l100'], power: ['afgeleid.vermogen_kw'], accel: ['afgeleid.versnelling_g'],
  hv: ['hybrid_batt_life'],
};
const FUEL_MIN_KMH = 20;  // L/100 km is meaningless at crawling speed (the division by distance explodes)
const SLOW_AGE = 8;     // temperatures change slowly and a slow adapter polls them less often
const numOf = (s) => (s && typeof s.v === 'number' && Number.isFinite(s.v) ? s.v : null);

// Colour thresholds are display hints only, phrased as advice; none of them is a measurement.
function coolantInfo(v) {
  if (v == null) return { lvl: 'off', txt: t('Onbekend') };
  if (v < 70) return { lvl: 'info', txt: t('Nog koud'), icon: 'snow' };
  if (v > 118) return { lvl: 'crit', txt: t('Te heet'), icon: 'octagon' };
  if (v > 108) return { lvl: 'warn', txt: t('Warm') };
  return { lvl: 'ok', txt: t('Op temperatuur') };
}
function oilInfo(v) {
  if (v == null) return { lvl: 'off', txt: t('Onbekend') };
  if (v < 80) return { lvl: 'info', txt: t('Nog rustig aan'), icon: 'snow' };
  if (v > 130) return { lvl: 'warn', txt: t('Heet') };
  return { lvl: 'ok', txt: t('Op temperatuur') };
}
// The knock indicator is an inference from the ignition advance, so "calm" is never claimed: only "no retard seen".
function knockInfo(k, retard) {
  if (k == null) {
    if (retard != null && retard >= 1.5) return { lvl: 'warn', txt: t('Ontsteking blijft teruggenomen') };
    return { lvl: 'off', txt: t('Onbekend') };
  }
  if (k >= 0.6) return { lvl: 'warn', txt: t('Veel terugname') };
  if (k >= 0.25) return { lvl: 'info', txt: t('Af en toe') };
  return { lvl: 'ok', txt: t('Geen terugname gezien') };
}
// ---------------------------------------------------------------- the big dial: speed, always
// The arc and the big number measure the SAME thing (km/u), for every car. Gear and engine speed are a small labelled line under it,
// so nobody has to guess what an unlabelled 0..7 scale means. A hybrid's engine stands still on purpose; an electric car has no engine speed.
const CX = 160, CY = 150, R = 124, A0 = 150, SWEEP = 240, RPM_MAX = 7000, SPEED_MAX = 240;
const pol = (deg, r) => { const a = (deg * Math.PI) / 180; return [CX + r * Math.cos(a), CY + r * Math.sin(a)]; };
function arcD(f0, f1, r = R) {
  const a0 = A0 + SWEEP * f0, a1 = A0 + SWEEP * f1;
  if (a1 - a0 < 0.05) return '';
  const [x0, y0] = pol(a0, r), [x1, y1] = pol(a1, r);
  return `M${x0.toFixed(2)} ${y0.toFixed(2)}A${r} ${r} 0 ${a1 - a0 > 180 ? 1 : 0} 1 ${x1.toFixed(2)} ${y1.toFixed(2)}`;
}
/** "3e versnelling", "versnelling R"; null when there is nothing to say. */
function gearWords(gear, estimated) {
  if (gear == null || gear === '') return t('versnelling onbekend');
  const g = typeof gear === 'number' || /^\d+$/.test(String(gear)) ? t('{gear}e versnelling', { gear }) : t('versnelling {gear}', { gear });
  return estimated ? t('{g} (geschat)', { g }) : g;
}
export function SpeedArc({ rpm, gear, gearEstimated, speed, noRpm = false, noGear = false, engineStill = false }) {
  const f = speed == null ? 0 : Math.max(0, Math.min(1, speed / SPEED_MAX));
  const ticks = Array.from({ length: SPEED_MAX / 20 + 1 }, (_, i) => i * 20);
  const rpmText = noRpm ? null : rpm == null ? t('toerental onbekend') : engineStill ? t('motor staat stil (hybride)') : t('{num} tpm', { num: num(rpm) });
  // The engine speed has its own labelled bar under the dial (Cockpit); the dial says it only when there is no bar (no gear to show either).
  const sub = noGear ? '' : gearWords(gear, gearEstimated);
  const label = t('Snelheid {v}{v2}{v3}', { v: speed == null ? 'onbekend' : `${Math.round(speed)} km/u`, v2: sub ? `, ${sub}` : '', v3: rpmText ? `, ${rpmText}` : '' });
  return html`<svg class="ck-arc" viewBox="0 -6 320 254" role="img" aria-label=${label}>
    <path d=${arcD(0, 1)} stroke="var(--track)" stroke-width="14" fill="none" stroke-linecap="round" />
    ${speed != null && html`<path d=${arcD(0, Math.max(f, 0.005))} stroke="var(--accent)" stroke-width="14" fill="none" stroke-linecap="round" style="transition: d .2s linear" />`}
    ${ticks.map((t) => {
      const a = A0 + SWEEP * (t / SPEED_MAX);
      const major = t % 40 === 0;
      const [x0, y0] = pol(a, R - 12), [x1, y1] = pol(a, R - (major ? 20 : 16)), [tx, ty] = pol(a, R + 19);
      return html`<g key=${t}><line x1=${x0} y1=${y0} x2=${x1} y2=${y1} stroke="var(--text-3)" stroke-width=${major ? 1.5 : 1} />
        ${major && html`<text x=${tx} y=${ty + 4} text-anchor="middle" fill="var(--text-3)" style="font: 500 11px var(--sans); font-variant-numeric: tabular-nums">${t}</text>`}</g>`;
    })}
    <text x="160" y="150" text-anchor="middle" fill="var(--text)" style="font: 300 96px/1 var(--display); font-variant-numeric: tabular-nums; letter-spacing: -2px">${speed == null ? DASH : num(speed)}</text>
    <text x="160" y="178" text-anchor="middle" fill="var(--text-2)" style="font: 500 14px var(--sans)">${t('km/u')}</text>
    ${sub && html`<text x="160" y="214" text-anchor="middle" fill="var(--text-2)" style="font: 400 13px var(--sans); font-variant-numeric: tabular-nums">${sub}</text>`}
  </svg>`;
}

function Meter({ f, from = 0, level }) {
  const pct = Math.max(0, Math.min(1, f == null ? 0 : f)) * 100;
  const start = Math.max(0, Math.min(1, from)) * 100;
  const left = Math.min(pct, start), width = Math.abs(pct - start);
  return html`<div class="ck-meter" aria-hidden="true">${f != null && html`<i class=${`m-${level || 'acc'}`} style=${`left:${left}%;width:${width}%`}></i>`}</div>`;
}

/** Fixed-height tile: a value that appears or disappears never moves the layout. */
function Tile({ icon, label, value, unit, info, meter, note, help }) {
  const c = levelClass(info && info.lvl);
  return html`<div class="ck-tile">
    <span class="lbl"><${Icon} name=${icon} size=${16} /><span class="ellipsis">${label}</span>${help && html`<${Help} term=${help} icon />`}</span>
    <span class="big">${value}${unit && html`<small>${unit}</small>`}</span>
    ${meter}
    <span class="foot">${info ? html`<span class=${`st ${c}`}><${Icon} name=${info.icon || LEVEL_ICON[c]} size=${14} />${info.txt}</span>` : html`<span class="faint">${note || ''}</span>`}</span>
  </div>`;
}

const BOOST_HELP = () => ({ t: t('Inlaatdruk'), x: t('De luchtdruk in de inlaat van de motor, vergeleken met de buitenlucht. Onder nul zuigt de motor zelf lucht aan: normaal bij weinig gas. Boven nul perst een turbo of compressor extra lucht in de motor.') });

function Cockpit() {
  useStore(signalsTick);
  const car = useCar();
  const expert = useExpert();
  // Also re-render when messages stop arriving, so stale values turn into dashes.
  const [, setNow] = useState(0);
  useEffect(() => { const id = setInterval(() => setNow((n) => n + 1), 1000); return () => clearInterval(id); }, []);

  const rpm = numOf(freshSignal(K.rpm));
  const speed = numOf(freshSignal(K.speed));
  const gearSig = freshSignal(K.gear);
  const boost = numOf(freshSignal(K.boost));
  const coolant = numOf(freshSignal(K.coolant, SLOW_AGE));
  const oil = numOf(freshSignal(K.oil, SLOW_AGE));
  const intake = numOf(freshSignal(K.intake, SLOW_AGE));
  const batt = useBattery();       // the one 12 V value and text of the whole app (battery.js)
  const volt = batt.v;
  const knock = numOf(freshSignal(K.knock));
  const retard = numOf(freshSignal(K.retard));
  const fuel = numOf(freshSignal(K.fuel));
  const power = numOf(freshSignal(K.power));
  const accel = numOf(freshSignal(K.accel));
  const hv = numOf(freshSignal(K.hv));

  const gear = gearSig ? gearSig.v : null;
  const gearSrc = freshSignal(K.gearSrc);
  // What this car gives (state.car from the scan). Unknown (no scan yet) = the general layout, as before.
  const ev = isEv(car), hybrid = isHybrid(car), diesel = isDiesel(car);
  const noRpm = carHas(car, 'rpm') === false;
  const noGear = car.scanned && carHas(car, 'gear') === false && !car.gear_estimate;
  const engineStill = hybrid && rpm != null && rpm < 50;
  const gearEstimated = !!(gearSrc && gearSrc.v === 'geschat');
  const bar = boost == null ? null : boost / 100;
  const boostF = bar == null ? null : (bar + 0.5) / 3;  // scale -0,5..2,5 bar
  const knockUseful = !ev && !hybrid && !diesel && shows(car, 'timing');      // an indirect knock estimate needs ignition timing of a petrol engine
  const showBoost = shows(car, 'map') && shows(car, 'baro');       // the pressure over the outside air needs both the intake pressure and the outside pressure
  const tiles = [];
  if (showBoost) {
    // Expert keeps the technical name; a car owner reads "Inlaatdruk" with an explanation (not "Turbodruk": a car without a turbo has the same value).
    tiles.push(html`<${Tile} key="boost" icon="turbo" label=${expert ? t('Inlaatdruk (boost)') : t('Inlaatdruk')} help=${expert ? null : BOOST_HELP()}
        value=${bar == null ? DASH : `${bar > 0 ? '+' : ''}${num(bar, 2)}`} unit="bar" note=${bar == null ? t('Onbekend') : bar < 0 ? (expert ? t('Vacuüm') : t('Motor zuigt aan')) : (expert ? t('Overdruk') : t('Turbo duwt lucht in'))}
        meter=${html`<${Meter} f=${boostF} from=${1 / 6} />`} />`);
  }
  if (knockUseful && expert) {      // an indirect estimate: Expert only
    tiles.push(html`<${Tile} key="knock" icon="flame" label=${t('Klop (indirect)')} value=${knock == null ? DASH : num(knock * 100)} unit=${knock == null ? '' : '%'} info=${knockInfo(knock, retard)}
        meter=${html`<${Meter} f=${knock} level=${knockInfo(knock, retard).lvl === 'warn' ? 'warn' : 'acc'} />`} />`);
  }
  if (shows(car, 'coolant')) tiles.push(html`<${Tile} key="coolant" icon="thermo" label=${t('Koelvloeistof')} value=${num(coolant)} unit="°C" info=${coolantInfo(coolant)} />`);
  if (shows(car, 'oil')) tiles.push(html`<${Tile} key="oil" icon="thermo" label=${t('Olie')} value=${num(oil)} unit="°C" info=${oilInfo(oil)} />`);
  if (shows(car, 'intake')) {
    tiles.push(html`<${Tile} key="intake" icon="wave" label=${t('Inlaatlucht')} value=${num(intake)} unit="°C" note=${!knockUseful || !expert ? '' : retard == null ? t('Ontstekingsterugname onbekend') : t('Terugname {num}°', { num: num(retard, 1) })} />`);
  }
  if (carHas(car, 'hv_battery') === true || (hv != null && (ev || hybrid))) {
    tiles.push(html`<${Tile} key="hv" icon="battery" label=${t('Hoogspanningsaccu')} value=${hv == null ? DASH : num(hv)} unit="%" note=${hv == null ? t('Onbekend') : t('Hoe vol de grote accu is (de auto meldt dit zelf)')}
        meter=${html`<${Meter} f=${hv == null ? null : hv / 100} />`} />`);
  }
  if (shows(car, 'voltage')) tiles.push(html`<${Tile} key="volt" icon="battery" label=${ev || hybrid ? t('Accu (12 V)') : t('Accu')} value=${num(volt, 1)} unit="V" info=${{ lvl: batt.level, txt: batt.text }} />`);
  const missing = missingNames(car, ['rpm', 'coolant', 'oil', 'intake', 'map', 'baro', 'voltage']);
  const engineExtras = !ev && !noRpm;       // power, consumption: estimates from engine values; a car without any has none of those

  // The small live car next to the dial: wheels, speed, gear, doors, lights. A tap on a part opens the same panel as on Thuis.
  const zs = useZoneStates();
  const wide = useWide();
  const d3 = useWant3d();
  const [sel, setSel] = useState(null);
  const panel = sel && html`<${ZonePanel} zoneId=${sel} details=${zs.details[sel]} state=${zs.zones[sel] && zs.zones[sel].state} count=${zs.zones[sel] && zs.zones[sel].count} onClose=${() => setSel(null)} peek=${d3} />`;
  useRevealCar(sel, d3 && !wide, '.ck-carbox .c3-stage');

  return html`<div class="ck">
    <section class="card ck-arc-card">
      <div class=${`ck-top${d3 ? ' ck-top--3d' : ''}`}>
        <div class="ck-dial">
          <${SpeedArc} rpm=${rpm} gear=${gear} gearEstimated=${gearEstimated} speed=${speed} noRpm=${noRpm} noGear=${noGear} engineStill=${engineStill} />
          ${!noRpm && !ev && html`<div class="ck-rpm" title=${t('Hoe snel de motor draait')}>
            <span class="small muted">${t('Toerental')}</span>
            <${Meter} f=${rpm == null || engineStill ? null : rpm / (diesel ? 6000 : RPM_MAX)} level=${rpm != null && rpm > (diesel ? 4500 : 6000) ? 'warn' : 'acc'} />
            <span class="small num">${rpm == null ? 'onbekend' : engineStill ? t('stil (hybride)') : t('{num} tpm', { num: num(rpm) })}</span>
          </div>`}
        </div>
        <div class="ck-carbox"><${CarAuto} zones=${zs.zones} selected=${ZONE_ORDER.includes(sel) ? sel : null} onSelect=${setSel} live=${zs.live} size="compact" /></div>
      </div>
      <div class="ck-extra">
        ${engineExtras && expert && html`<span><span class="muted">${t('Vermogen (schatting)')}</span> <b class="num">${power == null ? DASH : `ca. ${num(power)} kW`}</b></span>`}
        ${engineExtras && html`<span><span class="muted">${expert ? t('Verbruik (schatting)') : t('Verbruik nu, ongeveer')}</span> <b class="num">${fuel == null || speed == null || speed < FUEL_MIN_KMH ? DASH : `${expert ? 'ca. ' : ''}${num(fuel, 1)} L/100 km`}</b></span>`}
        ${expert && html`<span><span class="muted">${t('G-kracht (uit snelheid)')}</span> <b class="num">${accel == null ? DASH : num(accel, 2)}</b></span>`}
      </div>
    </section>
    ${tiles.length > 0 && html`<div class="ck-tiles">${tiles}</div>`}
    ${panel && html`<div class="ck-panel">${panel}</div>`}
    ${car.scanned && (missing.length > 0 || ev || tiles.length === 0) && html`<p class="small muted" style="margin:0 2px" id="ck-missing">
      ${ev ? t('{v}: er is geen motortoerental, koelvloeistof of brandstof om te tonen. ', { v: car.powertrain === 'ev' ? t('Elektrische auto') : t('Deze auto geeft geen motorwaarden door (waarschijnlijk elektrisch)') }) : ''}${missing.length && !ev ? t('Deze auto geeft via de OBD-poort niet door: {join}. AutoCAN laat dat dus weg. ', { join: missing.join(', ') }) : ''}${tiles.length === 0 ? t('Deze auto geeft hier geen meters voor door; de snelheid hierboven is wat er wel is.') : ''}</p>`}
  </div>`;
}

// ---------------------------------------------------------------- live event feed
const eventClock = (ev) => (typeof ev.t === 'number' && ev.t > 1e9 ? clock(ev.t) : typeof ev.t === 'number' ? `+${durText(ev.t)}` : '');
function EventFeed() {
  const list = useStore(tripEvents);
  const car = useCar();
  const expert = useExpert();
  const feedExamples = isEv(car) ? t('Een zwakke gewone accu, hard remmen en hard optrekken')
    : isDiesel(car) || isHybrid(car) || !expert ? t('Een zwakke accu, een te warme motor, hard remmen en hard optrekken') : t('Klop (indirect), lage laadspanning, koude motor te hard belast…');
  return html`<section class=${`card flush ck-feed-card${list.length ? '' : ' is-empty'}`}>
    <div class="ch"><span class="ic-wrap"><${Icon} name="bulb" /></span><div class="col" style="gap:0"><h2>${t('Gebeurtenissen')}</h2><span class="sub">${t('Tijdens deze rit')}</span></div></div>
    <div class="ck-feed" aria-live="polite">
      ${!list.length ? html`<p class="small muted" style="margin:0;padding:6px 16px 14px">${t('Nog niets gebeurd')}. ${feedExamples} ${t('verschijnen hier')}.</p>`
        : list.slice(0, 20).map((ev, i) => {
          const c = levelClass(ev.severity);
          return html`<div class="ck-ev" key=${`${ev.t}-${i}`}>
            <span class=${`c-${c === 'off' ? 'acc' : c}`}><${Icon} name=${LEVEL_ICON[c === 'off' ? 'info' : c]} size=${17} /></span>
            <div class="grow col" style="gap:1px"><span class="t">${ev.title_nl || ev.kind}</span>${ev.advice_nl && html`<span class="s">${ev.advice_nl}</span>`}</div>
            <span class="tiny faint num nowrap">${eventClock(ev)}</span>
          </div>`;
        })}
    </div>
  </section>`;
}

// ---------------------------------------------------------------- screen
export function DriveScreen() {
  const s = useStore(appState);
  const focus = useStore(focusMode);
  const trip = useStore(tripStatus);
  const connected = s && s.conn && s.conn.state === 'connected';
  const [watch, setWatch] = useState({ state: 'idle', error: null });
  const running = !!(trip && trip.running);
  const car = useCar();
  const expert = useExpert();
  const knockPart = isDiesel(car) || isHybrid(car) || isEv(car) || !shows(car, 'timing') ? '' : t('Klop (indirect) is een schatting uit de ontstekingsvervroeging, geen meting van de klopsensor. ');
  const noGearHere = car.scanned && carHas(car, 'gear') === false && !car.gear_estimate;     // this car reports no gear and AutoCAN estimates none
  const estimates = [noGearHere ? null : t('versnelling (als ze geschat is)'), isEv(car) ? null : t('vermogen'), isEv(car) ? null : t('verbruik'), t('G-kracht')].filter(Boolean);
  const footNote = expert ? t('{knockPart}{v} Kijk nooit langer naar dit scherm dan veilig is.', { knockPart, v: estimates.length > 1
    ? t('{replace} en {v} zijn schattingen uit andere waarden en kunnen flink afwijken.', { replace: estimates.slice(0, -1).join(', ').replace(/^./, (c) => c.toUpperCase()), v: estimates[estimates.length - 1] })
    : t('G-kracht is een schatting uit andere waarden en kan flink afwijken.') })
    : t('{v}Kijk nooit langer naar dit scherm dan veilig is.', { v: isEv(car) ? '' : t('Het verbruik is berekend, niet gemeten, en kan afwijken. ') });
  const keepRef = useRef(false);
  keepRef.current = running || !!(s && s.settings && s.settings.auto_trip);

  const startWatch = async () => {
    setWatch({ state: 'starting', error: null });
    try { await post('/api/drive/watch', {}, { timeout: 15000 }); setWatch({ state: 'on', error: null }); }
    catch (e) { console.warn('drive watch mislukt', e); setWatch({ state: 'error', error: e }); }
  };
  useEffect(() => {
    if (!connected) { setWatch({ state: 'idle', error: null }); return undefined; }
    startWatch();
    return () => { if (!keepRef.current) del('/api/drive/watch', { timeout: 8000 }).catch((e) => console.warn('drive watch stoppen mislukt', e)); };
  }, [connected]);

  // The WS sends only changed values, so a steady value would look stale without this snapshot.
  useEffect(() => {
    let stop = false;
    const tick = async () => {
      try { const r = await get('/api/signals', { timeout: 3000 }); if (!stop) mergeSignals(r); }
      catch (e) { console.debug('signalen ophalen mislukt', e.message); }
    };
    tick();
    const id = setInterval(tick, 2000);
    return () => { stop = true; clearInterval(id); };
  }, []);

  // Keep the screen awake while the cockpit is open (secure contexts only; localhost counts).
  useEffect(() => {
    let lock = null, stop = false;
    const req = async () => {
      if (!navigator.wakeLock || document.visibilityState !== 'visible') return;
      try { const l = await navigator.wakeLock.request('screen'); if (stop) l.release(); else lock = l; }
      catch (e) { console.debug('scherm wakker houden niet beschikbaar', e.message); }
    };
    req();
    const onVis = () => { if (document.visibilityState === 'visible') req(); };
    document.addEventListener('visibilitychange', onVis);
    return () => { stop = true; document.removeEventListener('visibilitychange', onVis); if (lock) lock.release().catch(() => {}); };
  }, []);

  const toggleFocus = () => { const v = !focusMode.get(); focusMode.set(v); savePref('driveFocus', v); };
  const startTrip = async () => { const r = await attempt(() => post('/api/trip/start', {})); if (r) tripStatus.set(r); };
  return html`<div class="page cockpit">
    <div class="ck-head">
      <div class="grow"><h1>${t('Cockpit')}</h1>${!running && html`<${TripLine} auto=${s && s.settings && s.settings.auto_trip} />`}</div>
      <div class="row wrap">
        ${!running && html`<${AsyncBtn} sm kind="primary" icon="play" disabled=${!connected} onClick=${startTrip}>${t('Start rit')}<//>`}
        <${Btn} sm kind="ghost" icon=${focus ? 'x' : 'focus'} label=${focus ? t('Volledig scherm sluiten') : t('Volledig scherm')} title=${focus ? t('Sluiten') : t('Volledig scherm')} onClick=${toggleFocus} />
      </div>
    </div>
    ${!connected && html`<${Note} level="info" title=${t('Geen adapter verbonden')}>${t('Alle waarden blijven leeg tot je verbindt.')} <a href="#connect">${t('Naar Verbinden ›')}</a><//>`}
    ${connected && watch.state === 'error' && html`<${ErrorNote} title=${t('Waarden starten lukte niet')} error=${watch.error} onRetry=${startWatch} />`}
    <${Cockpit} />
    <${EventFeed} />
    <p class="small" style="margin:0 2px"><a href="#drive?tab=meten">${t('Tijdmeting klaarzetten ›')}</a> <span class="muted">${t('0–100, 80–120 en remmen meet je op een afgesloten terrein, op het tabblad Meten.')}</span></p>
    <p class="tiny faint" style="margin:0 2px">${footNote}</p>
  </div>`;
}

/** The line under the title while no trip runs (the running trip has its own strip under the tabs). */
function TripLine({ auto }) {
  return html`<span class="small muted">${auto ? t('Een rit start vanzelf zodra je rijdt.') : t('Start een rit om hem achteraf terug te zien bij Ritten.')}</span>`;
}
