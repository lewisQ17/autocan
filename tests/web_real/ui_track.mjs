// Track and logging in the REAL app (python -m autocan --sim, style "optrek") in a real browser at phone width. Nothing is mocked.
// GPS is fed through POST /api/gps with a simulated oval, paced in real time (the position of a phone is not on the sim's CAN bus).
// usage: node ui_track.mjs <base-url> <output-dir>   (exit 77 = playwright-core not available)
import { createRequire } from 'module';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'fs';
import { join } from 'path';
import { until } from './until.mjs';

function loadPlaywright() {
  const roots = [process.env.PLAYWRIGHT_ROOT, process.cwd() + '/node_modules/', process.env.HOME + '/node_modules/'].filter(Boolean);
  for (const r of roots) { try { return createRequire(r.endsWith('/') ? r : r + '/')('playwright-core'); } catch { /* next */ } }
  return null;
}
const pw = loadPlaywright();
if (!pw) { console.log('SKIP playwright-core not found'); process.exit(77); }
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const [, , base, out] = process.argv;
mkdirSync(out, { recursive: true });
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const context = await browser.newContext({ viewport: { width: 390, height: 844 }, acceptDownloads: true });
const page = await context.newPage();
page.setDefaultTimeout(90000);   // a loaded machine makes a click or a screenshot slow; the checks themselves are unchanged

const errors = [];
// "AudioContext … audio device": the Mac's sound output (alert beeps), not the app — seen when the audio device sleeps or changes
const noisy = /Failed to load resource|favicon|ERR_FAILED|status of 4\d\d|AudioContext encountered an error from the audio device/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
page.on('response', (r) => {
  const u = new URL(r.url());
  if (u.pathname.startsWith('/api/') && r.status() >= 500) errors.push(`HTTP ${r.status()} ${r.request().method()} ${u.pathname}`);
});

const has = (txt, timeout = 20000) => page.waitForFunction((t) => document.body.innerText.includes(t), txt, { timeout });
const hasRe = (re, timeout = 20000) => page.waitForFunction((r) => new RegExp(r).test(document.body.innerText), re, { timeout });
async function open(hash, mode = 'eenvoudig', clear = false) {
  await page.goto(`${base}/#${hash}`);
  await page.evaluate(([m, c]) => {
    if (c) localStorage.clear();
    localStorage.setItem('autocan.tourDone', 'true');
    localStorage.setItem('autocan.mode', JSON.stringify(m));
  }, [mode, clear]);
  await page.reload();
  await page.waitForSelector('main > .page', { timeout: 20000 });
}
const api2 = (method, path) => fetch(base + path, { method, headers: { 'Content-Type': 'application/json' } });   // from node: no page needed
const api = (method, path, body) => page.evaluate(async ([m, p, b]) => {
  const r = await fetch(p, { method: m, headers: { 'Content-Type': 'application/json' }, body: b === undefined ? undefined : JSON.stringify(b) });
  let j = null; try { j = await r.json(); } catch { /* empty */ }
  return { status: r.status, json: j };
}, [method, path, body]);
const sleep = (ms) => page.waitForTimeout(ms);
const shot = (name) => page.screenshot({ path: join(out, `${name}.png`), fullPage: true }).catch(() => {});

let failed = 0;
async function flow(name, fn) {
  const before = errors.length;
  const t0 = Date.now();
  try { await fn(); } catch (e) { failed++; console.log(`FAIL ${name}: ${String(e.message).split('\n')[0]}`); await shot(`fail-${failed}`); return; }
  const ov = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  if (ov > 1) { failed++; console.log(`FAIL ${name}: horizontale scroll ${ov}px`); return; }
  if (errors.length > before) { failed++; console.log(`FAIL ${name}: ${errors.slice(before).join(' | ')}`); return; }
  console.log(`ok   ${name} (${Math.round((Date.now() - t0) / 1000)} s)`);
}
const must = (cond, msg) => { if (!cond) throw new Error(msg); };

/** A MoTeC CSV as text -> {head: {key: [fields]}, order, names, units, rows}. Every field is quoted; empty ones are bare. */
function fields(line) {
  const out = [];
  const re = /("([^"]*)"|[^,]*)(,|$)/g;
  let m;
  while ((m = re.exec(line)) !== null) { out.push(m[2] !== undefined ? m[2] : m[1]); if (m[3] === '' ) break; }
  return out;
}
function parseMotec(text) {
  const lines = text.split('\n');
  const firstBlank = lines.indexOf('');
  const head = {}, order = [];
  for (const l of lines.slice(0, firstBlank)) { const f = fields(l); head[f[0]] = f; order.push(f[0]); }
  const rest = lines.slice(firstBlank).filter((l) => l !== '');           // channel names, units, data rows
  return { head, order, names: fields(rest[0]), units: fields(rest[1]), rows: rest.slice(2).map(fields), raw: lines };
}
async function download(clickFn) {
  const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 30000 }), clickFn()]);
  const path = await dl.path();
  return { name: dl.suggestedFilename(), text: readFileSync(path, 'utf8') };
}

// ---- a simulated oval, driven in real time --------------------------------------------------------------------------------------------
const LAT0 = 50.88, LON0 = 4.70, A = 45, B = 25, LAP_S = 17.3;
const KX = Math.cos((LAT0 * Math.PI) / 180) * 111320, KY = 110574;
const at = (theta) => ({ lat: LAT0 + (-B * Math.cos(theta)) / KY, lon: LON0 + (A * Math.sin(theta)) / KX });
const motion = (theta) => {
  const w = (2 * Math.PI) / LAP_S;
  const dx = A * Math.cos(theta), dy = B * Math.sin(theta);
  return { hdg: ((Math.atan2(dx, dy) * 180) / Math.PI + 360) % 360, spd: w * Math.hypot(dx, dy) };
};
const gpsBody = (theta, t, k = 1) => ({ ...at(theta), accuracy_m: 5, ...Object.fromEntries([['speed_ms', motion(theta).spd * k], ['heading', motion(theta).hdg]]), t });
const postGps = (theta, k = 1) => api('POST', '/api/gps', gpsBody(theta, Date.now() / 1000, k));
// One turn of the oval is slower: between 42 % and 58 % of the third turn the car needs EXTRA seconds more (the middle part of the lap),
// so the lap comparison has a real difference to find, in a known place. Every other turn takes LAP_S.
const SLOW_TURN = 2, EXTRA = 1.0, SLOW_FROM = 0.42, SLOW_TO = 0.58;
function thetaAt(s) {
  const before = SLOW_TURN * LAP_S;
  if (s < before) return [(2 * Math.PI * s) / LAP_S, 1];
  const u = s - before, q0 = SLOW_FROM * LAP_S, mid = (SLOW_TO - SLOW_FROM) * LAP_S + EXTRA;
  if (u >= LAP_S + EXTRA) return [2 * Math.PI * (SLOW_TURN + 1 + (u - LAP_S - EXTRA) / LAP_S), 1];
  if (u < q0) return [2 * Math.PI * (SLOW_TURN + u / LAP_S), 1];
  if (u < q0 + mid) return [2 * Math.PI * (SLOW_TURN + SLOW_FROM + ((SLOW_TO - SLOW_FROM) * (u - q0)) / mid), ((SLOW_TO - SLOW_FROM) * LAP_S) / mid];
  return [2 * Math.PI * (SLOW_TURN + SLOW_TO + (u - q0 - mid) / LAP_S), 1];
}

// ---- set up: the simulator in the "optrek" style (single-gear pulls), connected ---------------------------------------------------------
await open('home', 'expert', true);
await until(page, async () => ((await (await fetch('/api/state')).json()).conn || {}).state === 'connected', 30000);   // the simulator is connected (the Home screen no longer prints the word)
await api('POST', '/api/disconnect');
await sleep(1200);
const conn = await api('POST', '/api/connect', { kind: 'simulator', transport: 'virtual', address: 'giulia', options: { alles: true, v3: true, style: 'optrek' } });
must(conn.status === 200, `opnieuw verbinden mislukte: ${conn.status}`);
await until(page, async () => { const j = await (await fetch('/api/state')).json(); return j.conn && j.conn.state === 'connected'; }, 30000);
// a trip must be recording while the GPS comes in: start one by hand (the automatic one only starts once the car moves)
await sleep(1500);
if (!(await api('GET', '/api/state')).json.trip.running) must((await api('POST', '/api/trip/start')).status === 200, 'rit starten mislukte');
must((await api('GET', '/api/state')).json.trip.running, 'er loopt geen rit');

let lapSession = null;
let tripId = null;

await flow('T1 GPS in de echte app: lijn zetten, sessie, ronden tellen (4 rondes in echte tijd)', async () => {
  await open('perf', 'expert');
  await page.click('.seg button:has-text("Rondetijden")');
  await has('Rondetijden');
  await postGps(0);                                                                   // standing on the line, facing east
  await hasRe('Recente plaats ontvangen');
  await page.fill('input[aria-label="Naam van het circuit"]', 'Testbaan');
  await page.click('button:has-text("Zet lijn hier")');
  await has('Lijn staat: Testbaan');
  await page.click('button:has-text("Start sessie")');
  await has('Stop sessie');
  const t0 = Date.now();
  const total = LAP_S * 4 + 4 + EXTRA;
  let posted = 0;
  while ((Date.now() - t0) / 1000 < total) {
    const [theta, k] = thetaAt((Date.now() - t0) / 1000);
    const r = await postGps(theta, k);
    must(r.status === 200 && r.json.accepted === true, `GPS-punt geweigerd: ${JSON.stringify(r)}`);
    must(r.json.trip_id, 'het GPS-punt hoorde bij geen lopende rit');
    posted++;
    await sleep(1000);
  }
  must(posted >= 60, `te weinig GPS-punten gestuurd: ${posted}`);
  const live = await api('GET', '/api/laps');
  const laps = live.json.session.laps;
  console.log(`     ${posted} punten, ${laps.length} ronden geteld: ${laps.map((l) => l.time_s).join(' / ')} s`);
  must(laps.length >= 2, `minder dan 2 ronden geteld: ${laps.length}`);
  for (const l of laps) must(l.time_s > LAP_S - 1.5 && l.time_s < LAP_S + 1.5, `rondetijd ${l.time_s} s wijkt te veel af van ${LAP_S} s`);
  await has('Huidige ronde');
  await hasRe(`${String(laps[0].time_s).split('.')[0]},\\d\\d`);                      // the first lap time is on screen
  await shot('t1-nu');
  await page.click('button:has-text("Stop sessie")');
  await has('Sessie gestopt');
  await has('Eerdere sessies');
  const after = await api('GET', '/api/laps');
  lapSession = after.json.sessions[after.json.sessions.length - 1];
  must(lapSession.lap_count === laps.length && lapSession.has_track === true, `sessie niet bewaard met route: ${JSON.stringify(lapSession)}`);
  must(/route/.test(after.json.privacy_nl), 'de privacy-uitleg over de route ontbreekt');
});

await flow('T2 Route en MoTeC-bestand van de rondesessie (kaartvorm, snelheidskleur, downloaden)', async () => {
  must(lapSession, 'geen sessie uit T1');
  await open('perf', 'expert');
  await page.click('.seg button:has-text("Rondetijden")');
  await page.click(`.li.btnlike:has-text("${lapSession.lap_count} ronden")`);
  await page.waitForSelector('svg[data-route-points]', { timeout: 20000 });
  const pts = Number(await page.getAttribute('svg[data-route-points]', 'data-route-points'));
  const coloured = await page.getAttribute('svg[data-route-points]', 'data-route-coloured');
  const apiRoute = (await api('GET', `/api/laps/${lapSession.id}/route`)).json;
  must(pts === apiRoute.points.length && pts >= 60, `route heeft ${pts} punten, API ${apiRoute.points.length}`);
  must(coloured === 'ja', 'de lijn is niet snelheidsgekleurd terwijl het GPS een snelheid gaf');
  const strokes = await page.$$eval('svg[data-route-points] path', (p) => [...new Set(p.map((x) => x.getAttribute('stroke')))]);
  must(strokes.length >= 3, `maar ${strokes.length} kleuren in de route`);
  must(apiRoute.line && apiRoute.line.a && apiRoute.laps.length === lapSession.lap_count, 'start/finish-lijn of rondemarkeringen ontbreken in de route');
  await has('Start/finish');
  await has('Niet geprobeerd in MoTeC i2');
  await shot('t2-route');
  const f = await download(() => page.click('button:has-text("MoTeC-bestand")'));
  must(/motec\.csv$/.test(f.name), `bestandsnaam ${f.name}`);
  const m = parseMotec(f.text);
  must(f.text.startsWith('"Format","MoTeC CSV File"'), 'het bestand begint niet met de Format-regel');
  const keys = ['Format', 'Venue', 'Vehicle', 'Driver', 'Device', 'Comment', 'Log Date', 'Log Time', 'Sample Rate', 'Duration', 'Range', 'Beacon Markers'];
  must(JSON.stringify(m.order) === JSON.stringify(keys), `kopregels: ${m.order.join(',')}`);
  must(m.head.Venue[1] === 'Testbaan', 'de naam van het circuit staat niet bij Venue');
  must(/Niet geprobeerd in MoTeC i2/.test(m.head.Comment[1]), 'het bestand zegt niet dat het niet in i2 is geprobeerd');
  const beacons = m.head['Beacon Markers'][1].split(' ').map(Number);
  must(beacons.length === lapSession.lap_count + 1, `${beacons.length} beacons voor ${lapSession.lap_count} ronden`);
  must(beacons.every((b, i) => i === 0 || b > beacons[i - 1]), 'beacons niet oplopend');
  must(!m.head['Beacon Markers'][1].includes(','), 'komma in de beacons (MoTeC wil spaties)');
  const lapTimes = beacons.slice(1).map((b, i) => b - beacons[i]);
  must(lapTimes.every((t) => Math.abs(t - LAP_S) < 1.5), `rondetijden uit de beacons: ${lapTimes.join(' / ')}`);
  must(m.names.join('|') === 'Time|GPS Latitude|GPS Longitude|GPS Speed|GPS Accuracy|Lap Number', `kanalen: ${m.names.join('|')}`);
  must(m.units.join('|') === 's|deg|deg|km/h|m|none', `eenheden: ${m.units.join('|')}`);
  must(m.rows.length >= 60 && m.rows.every((r) => r.length === m.names.length), `${m.rows.length} rijen`);
  const speeds = m.rows.map((r) => Number(r[3])).filter((v) => v > 0);
  must(Math.min(...speeds) > 25 && Math.max(...speeds) < 65, `GPS-snelheid buiten wat we stuurden: ${Math.min(...speeds)}..${Math.max(...speeds)} km/u`);
  writeFileSync(join(out, 'laps-motec.csv'), f.text);
});

await flow('T2b Twee ronden vergelijken: beide routes op de kaart, verschil per deel en door de ronde (390 en 1366 px)', async () => {
  must(lapSession, 'geen sessie uit T1');
  const det = (await api('GET', `/api/laps/${lapSession.id}`)).json;
  const byTime = [...det.laps].sort((x, y) => x.time_s - y.time_s);
  const fast = byTime[0], slow = byTime[byTime.length - 1];
  console.log(`     snelste ronde ${fast.n} (${fast.time_s} s), traagste ronde ${slow.n} (${slow.time_s} s)`);
  must(slow.time_s - fast.time_s > 0.6, `de trage ronde is niet trager: ${byTime.map((l) => l.time_s).join(' / ')}`);
  await open('perf', 'expert');
  await page.click('.seg button:has-text("Rondetijden")');
  await has('Twee ronden vergelijken');
  await page.waitForSelector('svg[data-lap-compare]', { timeout: 20000 });              // the default pick (fastest vs latest) is drawn at once
  const id = lapSession.id;
  await page.selectOption('select[data-lap-pick="a"]', `${id}:${fast.n}`);
  await page.selectOption('select[data-lap-pick="b"]', `${id}:${slow.n}`);
  await hasRe(`Ronde ${fast.n} was \\d,\\d\\d s sneller dan ronde ${slow.n}`);
  const cmp = (await api('GET', `/api/lap-compare?a=${id}:${fast.n}&b=${id}:${slow.n}`)).json.compare;
  const big = [...cmp.sectors].sort((x, y) => Math.abs(y.diff_s) - Math.abs(x.diff_s))[0];
  console.log(`     per deel (B - A): ${cmp.sectors.map((x) => x.diff_s).join(' / ')} s; ${cmp.verdict_nl.join(' ')}`);
  must(big.n === 2 && big.faster === 'a', `het verschil zit niet in deel 2, waar de ronde trager was: ${JSON.stringify(cmp.sectors.map((x) => x.diff_s))}`);
  await has('Het meeste verschil zat in deel 2');
  // both routes on one drawing, in two different colours, B dashed, with the legend naming both laps
  const map = 'svg[data-lap-compare]';
  must(Number(await page.getAttribute(map, 'data-a-points')) === cmp.a.points.length, 'ronde A niet volledig getekend');
  must(Number(await page.getAttribute(map, 'data-b-points')) === cmp.b.points.length, 'ronde B niet volledig getekend');
  const look = await page.$$eval(`${map} path[data-lap]`, (ps) => ps.map((p) => ({ lap: p.dataset.lap, stroke: getComputedStyle(p).stroke, dash: getComputedStyle(p).strokeDasharray })));
  const la = look.find((x) => x.lap === 'a'), lb = look.find((x) => x.lap === 'b');
  must(la && lb && la.stroke !== lb.stroke && la.stroke !== 'none', `de twee ronden hebben geen eigen kleur: ${JSON.stringify(look)}`);
  must(lb.dash && lb.dash !== 'none' && (la.dash === 'none' || !la.dash), `ronde B is niet gestreept: ${JSON.stringify(look)}`);
  await has(`Ronde ${fast.n} · `);
  await has(`Ronde ${slow.n} · `);
  // gap per part and along the lap (uPlot)
  await has('Per deel van de ronde');
  must((await page.$$eval('.lapcmp-table [role="cell"] b', (b) => b.map((x) => x.textContent))).filter((t) => /^Deel \d$/.test(t)).length === 3, 'geen drie delen in de tabel');
  await page.waitForSelector('[data-lap-delta] canvas', { timeout: 15000 });
  must(Number(await page.getAttribute('[data-lap-delta]', 'data-lap-delta')) === cmp.delta.length, 'de voorsprong-grafiek mist punten');
  await has(`Boven de nul ligt ronde ${fast.n} voor`);
  await page.locator('svg[data-lap-compare]').scrollIntoViewIfNeeded();
  await shot('t2b-vergelijken-390');
  await page.setViewportSize({ width: 1366, height: 900 });
  await sleep(700);
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  must(wide <= 1, `horizontale scroll op 1366 px: ${wide}px`);
  const mapW = await page.$eval('svg[data-lap-compare]', (e) => e.getBoundingClientRect().width);
  must(mapW > 400, `de kaart is te smal op 1366 px: ${mapW}`);
  await shot('t2b-vergelijken-1366');
  await page.setViewportSize({ width: 390, height: 844 });
  await sleep(400);
});

await flow('T3 Rit: route getekend uit de bewaarde GPS-punten, GPX en MoTeC-bestand met auto- en GPS-kanalen', async () => {
  const stop = await api('POST', '/api/trip/stop');
  must(stop.status === 200, `rit stoppen: ${stop.status}`);
  const list = (await api('GET', '/api/trips')).json;
  const items = list.items || list.trips || list;
  tripId = items.find((t) => t.id)?.id;
  must(tripId, 'geen rit in de lijst');
  const route = (await api('GET', `/api/trips/${tripId}/route`)).json;
  must(route.count >= 60 && route.speed_source === 'gps', `route-API: ${route.count} punten, bron ${route.speed_source}`);
  await open('trips', 'eenvoudig');
  await page.click('.li.btnlike >> nth=0');
  await has('Route');
  await page.waitForSelector('svg[data-route-points]', { timeout: 20000 });
  const pts = Number(await page.getAttribute('svg[data-route-points]', 'data-route-points'));
  must(pts === route.points.length, `getekend ${pts} punten, API ${route.points.length}`);
  must((await page.getAttribute('svg[data-route-points]', 'data-route-coloured')) === 'ja', 'rit-route niet gekleurd');
  await has('Noord is boven');
  await shot('t3-rit');
  // GPX: complete, with the car's own speed and rpm joined to the GPS points
  const gpx = await download(() => page.click('button:has-text("GPX")'));
  const trkpts = (gpx.text.match(/<trkpt /g) || []).length;
  must(trkpts === route.count, `GPX heeft ${trkpts} punten, route ${route.count}`);
  must(/<ac:obd_speed_kmh>/.test(gpx.text) && /<ac:rpm>/.test(gpx.text), 'GPX mist de snelheid/het toerental van de auto');
  // MoTeC: the trip's own channels and the GPS channels
  await has('Voor racesoftware');
  await has('Niet geprobeerd in MoTeC i2');
  const f = await download(() => page.click('section:has-text("Voor racesoftware") button:has-text("MoTeC-bestand")'));
  const m = parseMotec(f.text);
  must(!m.order.includes('Beacon Markers'), 'een rit hoort geen beacons te hebben');
  for (const c of ['Time', 'Ground Speed', 'Engine RPM', 'GPS Latitude', 'GPS Longitude', 'GPS Speed']) must(m.names.includes(c), `kanaal ${c} ontbreekt: ${m.names.join('|')}`);
  const col = (n) => m.rows.map((r) => r[m.names.indexOf(n)]);
  const filled = (n) => col(n).filter((v) => v !== '').length;
  must(m.rows.length > 100, `${m.rows.length} rijen voor een rit van ${m.head.Duration[1]} s`);
  must(Math.abs(m.rows.length - 1 - Number(m.head.Duration[1]) * Number(m.head['Sample Rate'][1])) < 1.01, 'aantal rijen klopt niet met duur x frequentie');
  must(filled('GPS Latitude') >= 55 && filled('GPS Latitude') <= m.rows.length, `GPS gevuld in ${filled('GPS Latitude')} van ${m.rows.length} rijen`);   // blanks outside the GPS range: see tests/extras/test_ex_motec.py
  must(filled('Ground Speed') > m.rows.length * 0.9, 'snelheid van de auto bijna overal leeg');
  must(col('Ground Speed').some((v) => Number(v) > 60), 'de auto reed nooit sneller dan 60 km/u in de rit?');
  must(Math.abs(Number(m.head.Range[5]) - 1000 * (items.find((t) => t.id === tripId).summary?.distance_km ?? NaN)) < 2, 'End Distance wijkt af van de afstand van de rit');
  must(!/NaN|undefined|null/.test(f.text), 'NaN/undefined/null in het bestand');
  writeFileSync(join(out, 'trip-motec.csv'), f.text);
});

await flow('T4 Dyno live (nu rijden) in de echte app: een run van de sim, een schatting op het scherm', async () => {
  await api('POST', '/api/disconnect'); await sleep(800);
  await api('POST', '/api/connect', { kind: 'simulator', transport: 'virtual', address: 'giulia', options: { alles: true, v3: true, style: 'optrek' } });
  await until(page, async () => { const j = await (await fetch('/api/state')).json(); return j.conn && j.conn.state === 'connected'; }, 30000);
  await api('POST', '/api/trip/stop');
  await open('perf', 'expert');
  await page.click('.seg button:has-text("Vermogen")');
  await page.fill('input[placeholder="bijvoorbeeld 1500"]', '1500');
  await page.click('button:has-text("Meting starten")');
  await has('Meting loopt', 15000);
  await has('Geschat vermogen', 170000);
  const kw = Number((await page.innerText('main')).match(/≈ (\d+) kW/)?.[1]);
  const dyno = (await api('GET', '/api/dyno')).json;
  const last = dyno.results[dyno.results.length - 1];
  console.log(`     live: piek ${last.peak.kw} kW bij ${last.peak.rpm} tpm, kwaliteit ${last.quality}, ${last.samples} metingen, ${last.hz} Hz, van ${last.speed_from_kmh} tot ${last.speed_to_kmh} km/u`);
  must(kw > 30 && kw < 400 && last.source === 'live', `schatting ${kw} kW uit ${last.source}`);
  must(last.curve.length >= 3 && last.peak.rpm, 'geen curve per toerental');
  await has('Schatting, geen meting');
  await shot('t4-dyno-live');
});

await flow('T5 Dyno uit een rit in de echte app', async () => {
  await open('perf', 'expert');
  await page.click('.seg button:has-text("Vermogen")');
  await page.fill('input[placeholder="bijvoorbeeld 1500"]', '1500');
  await page.click('.seg button:has-text("Uit een rit")');
  await page.waitForSelector('select.inp', { timeout: 15000 });
  await page.selectOption('select.inp', tripId);
  await page.click('button:has-text("Schatting maken")');
  await has('Schatting gemaakt', 20000);
  const dyno = (await api('GET', '/api/dyno')).json;
  const last = dyno.results[dyno.results.length - 1];
  console.log(`     uit rit: piek ${last.peak.kw} kW, kwaliteit ${last.quality}, ${last.samples} metingen, ${last.hz} Hz`);
  must(String(last.source).startsWith('rit') && last.peak.kw > 30 && last.peak.kw < 400, `uit rit: ${last.source} ${last.peak.kw}`);
  await has('uit rit');
});

await flow('T6 0-100 in de echte app: klaarzetten, wegrijden in de sim, tijd bewaard', async () => {
  await open('perf', 'expert');
  await page.click('.seg button:has-text("Optrekken")');
  await page.click('.seg button:has-text("0–100")');
  await page.click('button:has-text("Meting klaarzetten")');
  await hasRe('Sta stil|Klaar|Bezig', 20000);
  await has('Je beste tijden');
  let r = null;
  for (let i = 0; i < 85 && !r; i++) {
    const perf = (await api('GET', '/api/perf')).json;
    r = [...(perf.results || []), ...(perf.last ? [perf.last] : [])].find((x) => x.kind === '0-100') || null;
    if (!r) await sleep(2000);
  }
  must(r, 'na 170 s nog geen 0-100-tijd');
  console.log(`     0-100: ${r.seconds} s, ${r.samples} metingen, afstand ${r.distance_m} m`);
  must(r.seconds > 5 && r.seconds < 12, `0-100 in ${r.seconds} s`);
  await has(`${r.seconds.toFixed(2).replace('.', ',')} s`, 15000);
  await shot('t6-0-100');
});

await flow('T7 Gemeten verversing: in Eenvoudig bij de uitleg van een waarde (Alle waarden), in Expert ook op elke tegel', async () => {
  // Eenvoudig: the tiles stay calm (no refresh rate, no technical "/s"); the measured rate is in the detail of a value on Alle waarden.
  await open('dash', 'eenvoudig', true);
  await page.waitForSelector('.dtile', { timeout: 20000 });
  await sleep(3000);
  const simpleText = await page.innerText('main');
  must(!simpleText.includes('/s') && !/ververst/i.test(simpleText), 'Eenvoudig toont de verversing op de tegels (dat is Expert-informatie)');
  await shot('t7-tegels-eenvoudig');
  // Expert: every tile carries the MEASURED rate (data-hz), not the requested one
  await open('dash', 'expert');
  await page.waitForSelector('.dtile', { timeout: 20000 });
  await page.waitForFunction(() => [...document.querySelectorAll('.dtile [data-hz]')].some((e) => Number(e.getAttribute('data-hz')) > 0), null, { timeout: 40000 });
  const tiles = await page.$$eval('.dtile [data-hz]', (els) => els.map((e) => ({ hz: e.getAttribute('data-hz'), text: e.textContent })));
  console.log(`     tegels (Expert): ${tiles.map((t) => t.text).join(' | ')}`);
  must(tiles.some((t) => Number(t.hz) > 0 && /\d+([,.]\d)?\/s$/.test(t.text)), `geen gemeten verversing in de tegels: ${JSON.stringify(tiles)}`);
  await shot('t7-tegels-expert');
  // Live in Eenvoudig: open a value, its detail says in plain words how often it really arrives
  // Alle waarden starts by itself, also when its first start gets lost (here: on purpose)
  await page.goto('about:blank');
  await api2('DELETE', '/api/live');
  let starts = 0;
  const loseFirst = (r) => (r.request().method() === 'POST' && ++starts === 1 ? r.abort() : r.continue());
  await page.route('**/api/live', loseFirst);
  await open('live', 'eenvoudig');
  await page.waitForSelector('.lv-row', { timeout: 60000 });
  await page.unroute('**/api/live', loseFirst);
  must(starts >= 2, `Alle waarden startte niet opnieuw na een verloren start (${starts})`);
  const speedRow = page.locator('button.lv-row', { hasText: /snelheid/i }).first();
  await speedRow.click();
  await page.locator('button.lv-row').filter({ hasNotText: /snelheid/i }).first().click();
  await page.waitForFunction(() => [...document.querySelectorAll('[data-hz][data-key]')].filter((e) => Number(e.getAttribute('data-hz')) > 0).length >= 2, null, { timeout: 40000 });
  const rows = await page.$$eval('[data-hz][data-key]', (els) => els.map((e) => ({ key: e.getAttribute('data-key'), hz: Number(e.getAttribute('data-hz')), text: e.textContent })));
  console.log(`     live: ${rows.map((r) => `${r.key} ${r.text}`).join(' | ')}`);
  must(rows.every((r) => /^Komt nu .+ binnen\.$/.test(r.text) && r.hz > 0), `live-uitleg zonder duidelijke verversing: ${JSON.stringify(rows)}`);
  must(!(await page.innerText('main')).includes('/s'), 'het technische "/s" staat in Eenvoudig op Alle waarden');
  await shot('t7-live');
  // the request is the one refresh setting; the rows say what really arrived
  const st = (await api('GET', '/api/state')).json;
  const requested = Math.round((1000 / ((st.live && st.live.interval_ms) || (st.settings && st.settings.live_interval_ms) || 250)) * 10) / 10;
  const speed = rows.find((r) => r.key === 'speed');
  const rates = (await api('GET', '/api/rates')).json;
  const server = rates.channels.find((c) => c.key === 'speed');
  // Doctor: what the adapter can do in a dedicated test
  await open('doctor', 'eenvoudig');
  await page.click('button:has-text("Start onderzoek"), button:has-text("Opnieuw onderzoeken")');
  let doc = null;
  for (let i = 0; i < 60 && !doc; i++) {
    const d = (await api('GET', '/api/doctor/run')).json;
    if (d && !d.running && d.last && d.last.facts && d.last.facts.hz_batch != null) doc = d.last.facts; else await sleep(2000);
  }
  must(doc, 'de Doctor gaf geen uitslag');
  console.log(`     gevraagd ${requested}/s | Live-rij speed ${speed && speed.hz}/s | server-meting speed ${server && server.hz}/s | Doctor (adaptertest) ${doc.hz_batch}/s per waarde`);
  must(speed && speed.hz > 0, 'speed niet gemeten in Live');
  // These are different counts on purpose: the Live row counts the answers to ITS poll that reached the browser; the server counts every
  // publication of the key `speed` (also from other sources); the Doctor measures what the adapter can do with only four values.
  must(speed.hz <= doc.hz_batch * 1.05, `Live meet meer (${speed.hz}) dan de adapter in de Doctor kan (${doc.hz_batch})`);
  must(speed.hz <= 25, `Live-meting ${speed.hz}/s is onwaarschijnlijk hoog`);
  writeFileSync(join(out, 'hz.json'), JSON.stringify({ requested, live_row: speed && speed.hz, server: server && server.hz, doctor_batch: doc.hz_batch, doctor_single: doc.hz_single }, null, 1));
});

await browser.close();
console.log(failed ? `${failed} stroom(en) mislukt` : 'alles ok');
process.exit(failed ? 1 : 0);
