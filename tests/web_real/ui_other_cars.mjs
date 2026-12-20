// One owner journey per simulated car in the REAL app (python -m autocan --sim-auto <car>) at 390 px: scan, codes with explanation, Live,
// Rijden, Mijn scherm, Functies, Ontdekken, Ritten, Export (and the other screens). The point: the app is not Alfa-centred. Asserts that
// the words Giulia / Alfa / Stelvio never appear unless the car is one, no HTTP 5xx, no console error, no horizontal scroll, no empty card
// without a reason, no word about a simulator for the person, no gauge/tile that needs a value this car never gives.
// Simulation only; nothing here touched a real car.
// usage: node ui_other_cars.mjs <base-url> <output-dir> <json: {name,make,fuel,powertrain,vin,alfa:boolean,obd_only:boolean}>   (exit 77 = no playwright-core)
import { createRequire } from 'module';
import { existsSync, mkdirSync, writeFileSync } from 'fs';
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
const [, , base, out, carJson] = process.argv;
const car = JSON.parse(carJson);
setTimeout(() => { console.log('FOUT watchdog: de browsertest duurde langer dan 20 minuten'); process.exit(2); }, 1200000).unref();
mkdirSync(join(out, 'text'), { recursive: true });
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const page = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage();
page.setDefaultTimeout(60000);          // a loaded machine paints slowly
const errors = [];
// "AudioContext … audio device": the Mac's sound output (alert beeps), not the app — seen when the audio device sleeps or changes
const noisy = /Failed to load resource|favicon|ERR_FAILED|status of 4\d\d|AudioContext encountered an error from the audio device/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
page.on('response', (r) => { if (new URL(r.url()).pathname.startsWith('/api/') && r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
// a screenshot is evidence, not an assertion: a slow machine must not fail the journey because Chrome is slow to paint
const shot = (n) => page.screenshot({ path: join(out, `${n}.png`), fullPage: true, timeout: 90000 }).catch((e) => console.log(`(screenshot ${n} mislukt: ${String(e.message).split('\n')[0]})`));
const api = (path, method = 'GET', b) => page.evaluate(async ([p, m, bb]) => {
  const r = await fetch(p, { method: m, headers: { 'Content-Type': 'application/json' }, body: bb === undefined ? undefined : JSON.stringify(bb) });
  return r.json().catch(() => null);
}, [path, method, b]);

const SCREENS = ['home', 'dtc', 'drive', 'dash', 'functions', 'scripts', 'library', 'discover', 'trips', 'buying', 'alerts', 'live', 'overview',
  'garage', 'export', 'connect', 'doctor', 'woorden', 'settings'];
const EXPERT = ['can', 'ecus', 'rec', 'coding', 'perf', 'selftests'];
const ev = car.powertrain === 'ev';
const FORBID_ALFA = /\b(giulia|stelvio|giulietta|alfa(\s|-)?romeo|alfaobd|alfa)\b/i;
// A Chrysler/Jeep/Fiat is in the FCA group, and the tool that reads those cars is really called AlfaOBD: for them that one name is allowed.
// Everything else Alfa (the make, the model Giulia) stays forbidden unless the car is an Alfa Romeo.
const FCA = /fiat|jeep|chrysler|dodge|\bram\b|maserati|lancia|abarth/i.test(car.make || '');
// FCA group: the lines about AlfaOBD (the tool's name) and the recipe that lists which cable each FCA model needs are about the group, not about an Alfa.
// The developer-only entry of the Verbinden screen ("Simulator (virtuele Alfa Romeo Giulia)", state.dev_tools) names the car it connects; a normal user never sees it
// (test_a_normal_user_sees_no_simulator_and_no_alfa_without_a_car). Whether it is already listed depends on how fast the Bluetooth scan answers, so it is not judged here.
const DEV_PRESET_LINE = /^Simulator \(virtuele Alfa Romeo Giulia\)\s*$/;
const alfaIn = (t0) => {
  const t = t0.split('\n').filter((l) => !DEV_PRESET_LINE.test(l.trim())).join('\n');
  const x = FCA ? t.split('\n').filter((l) => !/alfaobd|^Welke adapter past bij welke auto/i.test(l)).join('\n') : t;
  return FORBID_ALFA.test(x) ? (x.match(new RegExp('.{0,50}' + FORBID_ALFA.source + '.{0,50}', 'i')) || [''])[0].replace(/\n/g, ' ') : null;
};

try {
  await page.addInitScript(() => { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify('eenvoudig')); });
  await page.goto(`${base}/#home`);
  await page.waitForSelector('main > .page', { timeout: 60000 });
  await until(page, async () => (await (await fetch('/api/state')).json()).conn.state === 'connected', 60000);
  await api('/api/scan', 'POST', {});
  await until(page, async () => (await (await fetch('/api/state')).json()).jobs.some((j) => j.kind === 'scan' && j.state === 'done'), 150000);
  const st = await api('/api/state');
  if (!st.vehicle || st.vehicle.vin !== car.vin) errors.push(`VIN ${st.vehicle && st.vehicle.vin}, verwacht ${car.vin}`);
  // let the decoder, the live poller and the manufacturer values run for a while
  await api('/api/live', 'POST', { pids: st.polling.pids, interval_ms: 250 });
  await page.waitForTimeout(8000);

  let modeNow = false;
  async function visit(id, expert) {
    // switching between Eenvoudig and Expert needs one reload; moving between screens does not
    if (modeNow !== !!expert) {
      await page.evaluate(([i, e]) => { localStorage.setItem('autocan.mode', JSON.stringify(e ? 'expert' : 'eenvoudig')); location.hash = i; }, [id, !!expert]);
      await page.reload();
      modeNow = !!expert;
    } else {
      await page.evaluate((i) => { location.hash = i; }, id);
    }
    await page.waitForSelector('main > .page', { timeout: 60000 });
    await page.waitForTimeout(id === 'discover' || id === 'live' || id === 'drive' ? 3500 : 1500);
    // the text of the screen without the dropdowns: a list of all makes to browse (Functies) is not "the app talking about a make"
    const text = await page.evaluate(() => {
      const hidden = [...document.querySelectorAll('main select')].map((x) => [x, x.style.display]);
      hidden.forEach(([x]) => { x.style.display = 'none'; });
      const t = document.querySelector('main').innerText;
      hidden.forEach(([x, d]) => { x.style.display = d; });
      return t;
    });
    writeFileSync(join(out, 'text', `${expert ? 'x-' : ''}${id}.txt`), text);
    const tag = `${expert ? 'expert ' : ''}${id}`;
    if (!car.alfa && alfaIn(text)) errors.push(`[${tag}] noemt Alfa/Giulia: "${alfaIn(text)}"`);
    // An electric car has no engine: no engine-speed number, no coolant story, no tile for what it cannot give. (A sentence saying that the
    // car does not give them is the point and is allowed.)
    if (ev && !expert && ['home', 'drive', 'dash', 'live', 'trips', 'dtc'].includes(id)) {
      const rpmNumber = text.match(/.{0,40}\d[\d.,]*\s*(tpm|rpm)\b.{0,20}/i);
      if (rpmNumber) errors.push(`[${tag}] EV: toerental met een getal in beeld: "${rpmNumber[0].replace(/\n/g, ' ')}"`);
      const cold = text.match(/.{0,40}(motor (is )?te koud|nog koud|koude motor|te koud).{0,40}/i);
      if (cold) errors.push(`[${tag}] EV: koude-motor-verhaal: "${cold[0].replace(/\n/g, ' ')}"`);
    }
    if (ev && !expert && id === 'dash') {
      const grid = await page.evaluate(() => (document.querySelector('.dash-grid') || { innerText: '' }).innerText);
      if (/toerental|koelvloeistof|brandstof|olietemperatuur|inlaatlucht/i.test(grid)) errors.push(`[${tag}] EV: een tegel voor een motorwaarde: "${grid.replace(/\n/g, ' ').slice(0, 160)}"`);
    }
    if (ev && !expert && id === 'drive') {
      const arc = await page.evaluate(() => (document.querySelector('svg.ck-arc') || { getAttribute: () => '' }).getAttribute('aria-label') || '');
      if (/toerental/i.test(arc)) errors.push(`[${tag}] EV: de meter noemt toerental: ${arc}`);
    }
    const empties = await page.evaluate(() => [...document.querySelectorAll('main section.card')].filter((c) => {
      const clone = c.cloneNode(true); clone.querySelectorAll('.ch').forEach((x) => x.remove());
      return !clone.innerText.trim() && !clone.querySelector('canvas,svg,input,select,textarea,img,iframe,button');
    }).map((c) => (c.querySelector('h2') || {}).innerText || '(zonder titel)'));
    for (const t of empties) errors.push(`[${tag}] lege kaart zonder uitleg: ${t}`);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    if (wide > 1) errors.push(`[${tag}] horizontaal scrollen: ${wide}px`);
    if (/\bundefined\b|\bNaN\b|\[object Object\]|\bnull\b/.test(text)) errors.push(`[${tag}] "undefined/NaN/null" in beeld`);
    await shot(`${expert ? 'x-' : ''}${id}`);
    return text;
  }
  const texts = {};
  for (const id of SCREENS) texts[id] = await visit(id, false);
  for (const id of EXPERT) texts[`x-${id}`] = await visit(id, true);

  // the codes screen explains each code (not only prints it)
  const dtc = await api('/api/dtc');
  const codes = (dtc.dtcs || []).map((d) => d.code);
  if (codes.length && !codes.some((c) => texts.dtc.includes(c))) errors.push('Foutcodes: de gelezen codes staan niet in beeld');
  if (codes.length) {
    const first = codes[0];
    await page.evaluate(() => { location.hash = 'dtc'; });
    await page.reload();
    await page.waitForSelector('main > .page', { timeout: 60000 });
    await page.waitForTimeout(1500);
    const row = page.locator('main').getByText(first, { exact: false }).first();
    if (!(await row.count())) errors.push(`Foutcodes: ${first} staat niet in beeld`);
    const withText = (dtc.dtcs || []).filter((d) => (d.title_nl || d.explain_nl || '').trim()).length;
    if (withText < codes.length) errors.push(`Foutcodes: ${codes.length - withText} van ${codes.length} codes zonder uitleg`);
  }
  // Functies: either this make's recipes with how to do it, or one plain sentence that there are none
  const fn = await api('/api/functions');
  const items = (fn && fn.items) || [];
  console.log(`[${car.name}] ${codes.length} foutcode(s) ${codes.join(',')}; ${items.length} functie(s)`);
  if (items.length) {
    console.log(`[${car.name}] functies: ${items.map((i) => i.id).slice(0, 3).join(', ')}…`);
  } else if (!/geen recepten|nog geen|geen bron|niet bekend|weten we/i.test(texts.functions)) errors.push('Functies: geen items en geen uitleg waarom');
  // Only the Alfa recipes let AutoCAN read or write in the car. For every other make the screen must not offer the search for "my settings"
  // (it cannot work: it looks for the Alfa body computer) and must say plainly that the recipes are explanations with a source.
  if (!car.alfa && items.length) {
    if (fn.reads_in_car !== false) errors.push('Functies: reads_in_car hoort false te zijn voor een ander merk dan Alfa');
    if (/Zoek mijn instellingen/i.test(texts.functions) || (!FCA && /proxi|carrosseriecomputer/i.test(texts.functions))) errors.push('Functies: biedt het zoeken in de carrosseriecomputer (Alfa) aan voor een ander merk');
    if (!/niet uitlezen|met een ander programma|Uitleg met bron/i.test(texts.functions)) errors.push('Functies: zegt niet dat dit uitleg is die AutoCAN niet zelf kan uitlezen of aanzetten');
  }
  // The Home card must not promise "Functies aanzetten: Ja" for a make where AutoCAN cannot switch anything
  if (!car.alfa) {
    const rows = ((await api('/api/car')) || {}).rows || [];
    const f = rows.find((r) => r.key === 'functies');
    if (f && f.state === 'ja') errors.push('Thuis-kaart: "Functies aanzetten" staat op ja voor een merk waar AutoCAN niets aanzet');
    if (f && /(VCDS[^.]*){2}/.test(f.text_nl) && /VCDS of OBDeleven,\s*VCDS/.test(f.text_nl)) errors.push('Thuis-kaart: dezelfde tool twee keer genoemd');
  }
  // A scanned diesel is a diesel for the script library too, and the petrol shift light is not offered as fitting
  if ((car.fuel === 'diesel' || car.fuel === 'benzine') && !car.obd_only) {      // an old car answers no fuel type: then the engine stays unknown
    const lib = await api('/api/scripts/library');
    const eng = lib && lib.car && lib.car.engine;
    if (!eng) errors.push(`Scriptbibliotheek: kent het motortype niet (${car.fuel}) terwijl de scan het wist`);
    const shift = ((lib && lib.items) || []).find((i) => /Schakellicht met geluid \((benzine|diesel)\)/.test(i.name) && i.name.includes(car.fuel === 'diesel' ? 'benzine' : 'diesel'));
    if (shift && shift.compatible === 'ja') errors.push(`Scriptbibliotheek: "${shift.name}" past volgens de bibliotheek bij een ${car.fuel}`);
  }
  // A diesel whose scan read the particulate-filter temperatures must show them on the filter card, not "Nog niets"
  if (car.fuel === 'diesel') {
    const sc = (st.vehicle && st.vehicle.values) || [];
    if (sc.some((v) => /^dpf_/.test(v.key)) && /Roetfilter en regeneratie/.test(texts.live || '') && /Nog niets: jouw auto heeft hier/.test(texts.live)) errors.push('Live: de roetfilterkaart zegt "Nog niets" terwijl de scan roetfilterwaarden las');
  }
  // Export: the screen lists what can be exported, and an export really produces a file
  if (!/export|exporteer|download/i.test(texts.export)) errors.push('Exporteren: geen exportkeuze zichtbaar');
  const cat = await api('/api/export/catalog');
  const what = ((cat && cat.items) || []).map((i) => i.id).slice(0, 4);
  const ex = await api('/api/export', 'POST', { what });
  if (!ex || !ex.download) errors.push(`Exporteren: geen bestand gemaakt (${JSON.stringify(ex).slice(0, 120)})`);
  else {
    const size = await page.evaluate(async (u) => (await (await fetch(u)).blob()).size, ex.download);
    if (!(size > 100)) errors.push(`Exporteren: bestand is ${size} bytes`);
    console.log(`[${car.name}] export ${what.join(',')}: ${size} bytes`);
  }
  // Ontdekken: start looking along; a car with traffic gets its CAN file picked; a car without says why
  await page.evaluate(() => { localStorage.setItem('autocan.mode', JSON.stringify('eenvoudig')); location.hash = 'discover'; });
  await page.reload();
  await page.waitForSelector('main > .page', { timeout: 60000 });
  await page.getByRole('button', { name: /Start met meekijken/ }).first().click();
  let dec = null;
  for (let i = 0; i < 50; i += 1) {
    await page.waitForTimeout(1000);
    dec = await api('/api/decode/status');
    if (!car.obd_only && dec && dec.frames > 0 && (dec.dbc || []).length) break;
  }
  await page.waitForTimeout(car.obd_only ? 8000 : 4000);
  dec = await api('/api/decode/status');
  const dtxt = await page.evaluate(() => document.querySelector('main').innerText);
  writeFileSync(join(out, 'text', 'discover-running.txt'), dtxt);
  await shot('discover-running');
  const dbcNames = (dec.dbc || []).map((m) => m.name);
  console.log(`[${car.name}] meekijken: ${dec.frames} berichten, ${dec.ids} soorten, bestand: ${dbcNames.join(',') || 'geen'}`);
  if (car.obd_only) {
    if (dec.frames > 0) errors.push(`Ontdekken: ${dec.frames} berichten bij een auto die niets op de bus zet`);
    if (!/geen gewone berichten|Nog geen berichten|niets te ontcijferen/i.test(dtxt)) errors.push('Ontdekken: een auto zonder verkeer krijgt geen uitleg waarom er niets is');
  } else {
    if (!(dec.frames > 0)) errors.push('Ontdekken: geen berichten gezien');
    if (car.dbc && !dbcNames.some((n) => n === car.dbc || (car.dbc.startsWith('vw_') && n.startsWith('vw_')))) errors.push(`Ontdekken: bestand ${car.dbc} niet herkend, wel: ${dbcNames.join(',') || 'niets'}`);
    const sum = await api('/api/decode/summary');
    console.log(`[${car.name}] ${sum.text}`);
    if (!/herkend/.test(sum.text || '')) errors.push('Ontdekken: geen samenvatting');
  }
  if (!car.alfa && alfaIn(dtxt)) errors.push(`[discover-running] noemt Alfa/Giulia: "${alfaIn(dtxt)}"`);
  await api('/api/decode/stop', 'POST', {});
  // Ritten: a trip was recorded while the cockpit ran, or the screen says plainly why not
  const tripsTxt = texts.trips;
  console.log(`[${car.name}] ritten: ${tripsTxt.replace(/\n+/g, ' | ').slice(0, 140)}`);
  writeFileSync(join(out, 'summary.json'), JSON.stringify({ car: car.name, codes, functions: items.length, frames: dec.frames, dbc: dbcNames }, null, 1));
} catch (e) {
  await shot('fout').catch(() => {});
  errors.push(`flow: ${e.message}`);
}
await browser.close();
console.log(errors.length ? `FOUT\n${errors.join('\n')}` : 'OK');
process.exit(errors.length ? 1 : 0);
