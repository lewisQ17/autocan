// Tunen, the v5 pro features, clicked through in a real browser against the REAL backend (python -m autocan --sim, the simulator with
// its fake tune ECU). Nothing is mocked. Console errors, page errors and failed or 4xx/5xx requests fail the run.
// usage: node ui_tune_pro.mjs <base-url> <output-dir> <fixtures-dir>   (exit 77 = playwright-core not available)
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
const [, , base, out, fx] = process.argv;
mkdirSync(out, { recursive: true });
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const context = await browser.newContext({ viewport: { width: 1200, height: 900 }, acceptDownloads: true });
const page = await context.newPage();
page.setDefaultTimeout(30000);

// ---- everything that goes wrong in the browser is collected and fails the run ----------------------------------------------------------
const errors = [];
const noisy = /AudioContext encountered an error from the audio device/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
page.on('requestfailed', (r) => { if (!/ERR_ABORTED/.test(r.failure()?.errorText || '')) errors.push(`requestfailed: ${r.method()} ${r.url()} ${r.failure()?.errorText}`); });
page.on('response', (r) => {
  const u = new URL(r.url());
  if (u.pathname.startsWith('/api/') && r.status() >= 400) errors.push(`HTTP ${r.status()} ${r.request().method()} ${u.pathname}`);
});

const sleep = (ms) => page.waitForTimeout(ms);
const has = (txt, timeout = 30000) => page.waitForFunction((t) => document.body.innerText.includes(t), txt, { timeout });
const hasNot = (txt, timeout = 30000) => page.waitForFunction((t) => !document.body.innerText.includes(t), txt, { timeout });
const must = (cond, msg) => { if (!cond) throw new Error(msg); };
const shot = (name) => page.screenshot({ path: join(out, `${name}.png`), fullPage: true }).catch(() => {});
async function go(hash) {
  await page.goto(`${base}/#${hash}`);
  await page.waitForSelector('main > .page', { timeout: 30000 });
}
/** The human's API calls (UI token from the page, like the app's own api.js). */
const api = (method, path, body) => page.evaluate(async ([m, p, b]) => {
  const tok = document.querySelector('meta[name="autocan-ui-token"]')?.content || '1';
  const r = await fetch(p, { method: m, headers: { 'Content-Type': 'application/json', 'X-AutoCAN-UI': tok }, body: b === undefined ? undefined : JSON.stringify(b) });
  let j = null; try { j = await r.json(); } catch { /* empty */ }
  return { status: r.status, json: j };
}, [method, path, body]);
// the innermost card with that title (the first-test step cards sit inside the first-test card)
const card = (title) => page.locator('.card', { has: page.locator('h2', { hasText: title }) }).last();
const btn = (name, scope = page) => scope.getByRole('button', { name, exact: true });
const images = async () => (await api('GET', '/api/tune/images')).json.items;
async function download(clickFn) {
  const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 30000 }), clickFn()]);
  const path = await dl.path();
  return { name: dl.suggestedFilename(), path, bytes: readFileSync(path) };
}

let failed = 0;
async function flow(name, fn) {
  const before = errors.length;
  const t0 = Date.now();
  try { await fn(); } catch (e) { failed++; console.log(`FAIL ${name}: ${String(e.message).split('\n').slice(0, 3).join(' | ')}`); await shot(`fail-${failed}`); return; }
  if (errors.length > before) { failed++; console.log(`FAIL ${name}: ${errors.slice(before).join(' | ')}`); await shot(`fail-${failed}`); return; }
  console.log(`ok   ${name} (${Math.round((Date.now() - t0) / 1000)} s)`);
}

// ---- set up: the simulator with its tune ECU, the Tunen screen in Expert mode ------------------------------------------------------------
await go('home');
await page.evaluate(() => { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify('expert')); });
await page.reload();
await page.waitForSelector('main > .page');
await until(page, async () => ((await (await fetch('/api/state')).json()).conn || {}).state === 'connected', 30000);   // the simulator is connected (the Home screen no longer prints the word)
await api('POST', '/api/disconnect');
await sleep(1200);
const conn = await api('POST', '/api/connect', { kind: 'simulator', transport: 'virtual', address: 'giulia', options: { tune_ecu: true, style: 'optrek' } });
must(conn.status === 200, `opnieuw verbinden mislukte: ${conn.status}`);
await until(page, async () => { const j = await (await fetch('/api/state')).json(); return j.conn && j.conn.state === 'connected'; }, 30000);
// The human has to start the scan before the ECU list exists; the first test's "ecus" step needs it. (Only reads.)
const scan = await api('POST', '/api/scan', { deep: false });
must(scan.status === 200, `scan: ${scan.status}`);
const jobId = scan.json && scan.json.id;
{
  const end = Date.now() + 90000;
  for (;;) {
    const st = await api('GET', `/api/jobs/${jobId}`);
    if (st.json && st.json.state && st.json.state !== 'running') { must(st.json.state === 'done', `scan: ${JSON.stringify(st.json).slice(0, 200)}`); break; }
    must(Date.now() < end, 'scan duurde te lang');
    await sleep(500);
  }
}

// ---- 4a. Logs: start the short log now, so that the car drives its flat-out pull while the other flows run ----------------------------------
let logName = 'korte-proef';
let logT0 = Date.now();
await flow('Logs: start een korte opname en zie live metingen', async () => {
  await go('tune?tab=logs');
  await page.getByLabel('Naam van het log').fill(logName);
  logT0 = Date.now();
  await btn('Opname starten').click();
  await has('Opname gestart.');
  await page.waitForFunction(() => /\b[1-9]\d* metingen/.test(document.body.innerText), null, { timeout: 30000 });   // live rows are counted while recording
  must(await page.getByRole('button', { name: 'Stop en bewaar' }).isVisible(), 'Stop-knop ontbreekt tijdens de opname');
});

// ---- 1. Overzicht ------------------------------------------------------------------------------------------------------------------------
await flow('Overzicht: ECU herkennen, beeld importeren, stock markeren', async () => {
  await go('tune?tab=overzicht');
  await btn('ECU herkennen').click();
  await page.getByRole('button', { name: 'Opnieuw herkennen' }).waitFor();
  await page.locator('#tn-files').getByLabel('Naam voor een nieuw beeld').fill('stock-sim');
  await page.locator('#tn-files input[type=file]').nth(0).setInputFiles(join(fx, 'stock.bin'));
  await has('Beeld geïmporteerd');
  await card('Mijn bestanden').getByText('stock-sim').first().waitFor();
  // the first image of a recognised ECU becomes its stock image by itself (tune/image.py); the list says so
  await card('Mijn bestanden').locator('.st', { hasText: 'Stock-beeld' }).waitFor();
  const imgs = await images();
  const stock = imgs.find((i) => i.stock);
  must(stock && stock.label === 'stock-sim' && stock.ecu_key, `stock-beeld niet gekoppeld aan de ECU: ${JSON.stringify(stock)}`);
});

await flow('Overzicht: Eerste test draait adapter + ECU-stap en toont de uitslag', async () => {
  await go('tune?tab=overzicht');
  await page.getByRole('button', { name: 'Start of bekijk de eerste test' }).click();
  await btn('Start de eerste test').click();
  for (const title of ['Adapter controleren', 'Motor- en versnellingsbakcomputer herkennen']) {
    const c = card(title);
    await c.getByRole('button', { name: 'Start', exact: true }).click();
    await c.locator('ul li.small').first().waitFor({ timeout: 60000 });          // the result Note lists its evidence
    const t = await c.innerText();
    must(/Geslaagd|Mislukt|Onbekend/.test(t) && !/Nog niet gedaan/.test(t), `${title}: geen uitslag: ${t.slice(0, 200)}`);
    console.log(`     ${title}: ${t.split('\n').filter((l) => /Geslaagd|Mislukt|Onbekend/.test(l))[0]}`);
  }
  await has('SIMULATOR');                                                          // the run says honestly that this is the simulator
  await btn('Rapport tonen').click();
  await page.locator('pre').filter({ hasText: /\S/ }).first().waitFor();
});

await flow('Overzicht: Checksums tonen de simulator-plug-in, Formaten openen voor het gekozen beeld', async () => {
  await go('tune?tab=overzicht');
  const tools = card('Gereedschap voor beelden');
  await tools.getByText('Voor stock-sim').waitFor();
  await tools.getByRole('button', { name: 'Controleren', exact: true }).click();
  await page.locator('[data-cks-report]').waitFor();
  must(/Checksum klopt/.test(await page.locator('[data-cks-report]').innerText()), 'de checksum van het sim-beeld klopt niet volgens het scherm');
  const cov = await page.locator('[data-cks-coverage]').innerText();
  must(/AutoCAN-simulator/.test(cov) && /simulator/i.test(cov), 'de simulator-plug-in staat niet in "Welke ECU, welke checksum"');
  await page.locator('[data-cks-coverage]').getByText('AutoCAN-simulator').scrollIntoViewIfNeeded();
  await tools.getByRole('button', { name: 'Formaten', exact: true }).click();
  await page.locator('[data-tune-pro-formats]').waitFor();
  await card('Beeld exporteren').locator('.sub', { hasText: 'stock-sim' }).waitFor();                   // the export card is for the selected image
  const d = await download(() => btn('Downloaden', card('Beeld exporteren')).click());
  must(d.bytes.length > 100 && d.bytes[0] === 0x3a, `Intel HEX verwacht (":..."), kreeg ${d.name} ${d.bytes.slice(0, 8)}`);   // 0x3a = ':'
  await card('Beeld exporteren').locator('select').first().selectOption('bin');
  const b = await download(() => btn('Downloaden', card('Beeld exporteren')).click());
  must(b.bytes.length === 16384, `ruw bestand moet 16384 bytes zijn, is ${b.bytes.length}`);
});

// ---- 2. Kaartzoeker -> definitie -> Kaarten ----------------------------------------------------------------------------------------------
await flow('Kaarten: Kaartzoeker zoekt, opent een kandidaat en bewaart hem als definitie', async () => {
  await go('tune?tab=kaarten');
  const pro = card('Pro-gereedschap');
  await pro.getByRole('button', { name: 'Kaartzoeker', exact: true }).click();
  await btn('Kaarten zoeken').click();
  await page.locator('[data-mapfind-list]').waitFor();
  await page.locator('[data-mapfind-row]', { hasText: '0x101C' }).first().click();
  await page.locator('[data-mapfind-open]').waitFor();
  await page.waitForFunction(() => document.querySelectorAll('[data-mapfind-preview] td').length === 48);   // the 6 x 8 raw values
  const name = page.locator('[data-mapfind-name]');
  const field = (label) => name.locator('label', { hasText: label }).locator('input').first();
  await field('Naam').first().fill('Laaddruk kaart');
  await name.locator('label', { hasText: 'Eenheid' }).first().locator('input').fill('kPa');
  await name.locator('label', { hasText: 'Schaal (uitdrukking in X)' }).locator('input').fill('X*0.1');
  await name.locator('label', { hasText: 'Naam van de kolom-as' }).locator('input').fill('Toerental');
  await name.locator('label', { hasText: 'Naam van de rij-as' }).locator('input').fill('Belasting');
  await name.locator('label', { hasText: 'Rol (optioneel)' }).locator('select').selectOption('boost_target');   // only the person names what a map does
  await page.locator('[data-mapfind-actions]').getByText('1 benoemd').waitFor();
  await btn('Bewaren als definitie').click();
  await has('Bewaard als definitie.');
  const defs = (await api('GET', '/api/tune/defs')).json.items;
  must(defs.some((d) => d.tables === 1), `geen definitie bewaard: ${JSON.stringify(defs)}`);
  await go('tune?tab=kaarten');
  await page.locator('[data-tune-list]').getByText('Laaddruk kaart').waitFor();     // the definition now shows up in Kaarten
});

// ---- 3. Pro-editor -----------------------------------------------------------------------------------------------------------------------
let editedBefore = 0;
await flow('Kaarten: Pro-editor, bereik +5 %, ongedaan, opnieuw, controleren, as bewerken, toepassen', async () => {
  editedBefore = (await images()).length;
  // the limits: the human confirms the gearbox torque limit, then picks the profile "Meer koppel" (under "Standaard" no change is allowed)
  await go('tune?tab=profielen');
  await page.getByLabel('Koppelgrens in Nm').fill('450');
  await card('Koppelgrens van de versnellingsbak').getByRole('button', { name: 'Opslaan', exact: true }).click();
  await page.locator('.dlg .btns').getByRole('button', { name: 'Ja, deze waarde klopt' }).click();
  await has('Koppelgrens opgeslagen.');
  await go('tune?tab=kaarten');
  const pro = card('Pro-gereedschap');
  await pro.getByRole('button', { name: 'Pro-editor', exact: true }).click();
  await page.getByLabel('Profiel voor de grenzen').selectOption('koppel');
  await page.getByLabel('Groep of tabel voor de pro-editor').selectOption('table:Laaddruk kaart');
  await page.locator('[data-pro-editor]').waitFor();
  const grid = page.locator('[data-pro-grid]');
  const cell = (r, c) => grid.locator(`td[data-rc="${r},${c}"]`);
  const changed = () => grid.locator('td[data-changed="1"]').count();
  must((await changed()) === 0, 'de editor begint met wijzigingen');
  await cell(1, 1).click();
  await cell(2, 3).click({ modifiers: ['Shift'] });                                   // a range of 2 x 3 cells
  await has('6 cellen geselecteerd');
  await page.getByLabel('Waarde', { exact: true }).fill('5');
  await btn('Toepassen').click();
  await page.waitForFunction(() => document.querySelectorAll('[data-pro-grid] td[data-changed="1"]').length === 6);
  await btn('Ongedaan').click();
  await page.waitForFunction(() => document.querySelectorAll('[data-pro-grid] td[data-changed="1"]').length === 0);
  await btn('Opnieuw').click();
  await page.waitForFunction(() => document.querySelectorAll('[data-pro-grid] td[data-changed="1"]').length === 6);
  await btn('Controleer grenzen').click();
  await page.waitForFunction(() => /Let op|Geblokkeerd|Geen bezwaren van de grenscontrole/.test(document.body.innerText));
  const verdict = await card('Controleren en toepassen').innerText();
  console.log(`     grenscontrole: ${verdict.split('\n').filter((l) => /Let op|Geblokkeerd|Geen bezwaren/.test(l)).join(' / ').slice(0, 220)}`);
  must(await page.locator('[data-pro-axis="x"][data-editable="1"]').count() === 1, 'de X-as zou aanpasbaar moeten zijn');
  // an axis point within 10 % of stock: no extra confirmation
  const xax = (i) => page.getByLabel(`X-as (kolommen) punt ${i}`);
  await xax(2).fill('1250');
  await xax(2).press('Enter');
  await page.waitForFunction(() => /1 aspunt/.test(document.body.innerText));
  await btn('Controleer grenzen').click();
  await page.waitForFunction(() => /Let op|Geblokkeerd|Geen bezwaren van de grenscontrole/.test(document.body.innerText));
  must(await page.locator('[data-pro-axis-confirm]').count() === 0, 'een aspunt binnen 10 % hoort geen extra bevestiging te vragen');
  // beyond 10 % of stock (1600 -> 1790, still below the next point): the human has to confirm
  await xax(4).fill('1790');
  await xax(4).press('Enter');
  await page.waitForFunction(() => /2 aspunt/.test(document.body.innerText));
  await btn('Controleer grenzen').click();
  await page.locator('[data-pro-axis-confirm]').waitFor();
  await page.locator('[data-pro-axis-confirm] input').check();
  // apply: the check always runs first; warnings are shown and need a second click
  let saved = false;
  for (let i = 0; i < 4 && !saved; i++) {
    await page.getByRole('button', { name: /Controleer en maak nieuw beeld|Maak nieuw beeld/ }).click();
    saved = await page.waitForFunction(() => /Nieuw beeld opgeslagen/.test(document.body.innerText), null, { timeout: 5000 }).then(() => true, () => false);
  }
  must(saved, `geen nieuw beeld gemaakt: ${(await card('Controleren en toepassen').innerText()).slice(0, 400)}`);
  const imgs = await images();
  must(imgs.length === editedBefore + 1, `er hoort 1 nieuw beeld bij te zijn: ${editedBefore} -> ${imgs.length}`);
  const edited = imgs.find((i) => i.source === 'edited');
  must(edited && !edited.stock, 'het nieuwe beeld is "bewerkt" en niet stock');
  await go('tune?tab=overzicht');
  await card('Mijn bestanden').getByText('bewerkt').first().waitFor();
});

// ---- 4b. Logs stoppen, Dyno -----------------------------------------------------------------------------------------------------------------
await flow('Logs: stop de opname; Dyno: schat, bewaar, lijst, wis; blad met kolomkeuze', async () => {
  await go('tune?tab=logs');
  // the simulated car ('optrek' style) needs a while before its flat-out pull is in the log; the dyno needs a real pull
  await sleep(Math.max(0, 55000 - (Date.now() - logT0)));
  await page.getByRole('button', { name: 'Stop en bewaar' }).click();
  await has('Opname bewaard.');
  await page.locator('[data-tune-loglist]').getByText(logName).waitFor();
  await page.getByRole('button', { name: /Dyno en|Sensoren en/ }).click();
  const dyno = page.locator('[data-tune-dyno-pro]');
  await dyno.waitFor();
  await dyno.getByLabel('Log', { exact: true }).selectOption({ label: logName });
  await dyno.getByLabel('Gewicht', { exact: true }).fill('1500');
  await btn('Schat vermogen', dyno).click();
  await dyno.locator('[data-dyno-result]').waitFor();
  const peak = await dyno.locator('[data-dyno-result] p').first().innerText();
  must(/\d+ kW/.test(peak), `geen piekvermogen: ${peak}`);
  console.log(`     dyno: ${peak.slice(0, 120)}`);
  await dyno.getByPlaceholder('bijv. heen, 3e versnelling').fill('proef 1');
  await btn('Run bewaren', dyno).click();
  await has('Run bewaard.');
  await dyno.locator('[data-dyno-runs] li').getByText('proef 1').waitFor();
  // a rollenbank sheet whose headers AutoCAN cannot read: the human picks the columns and the units
  await dyno.getByRole('button', { name: /Kolommen zelf kiezen/ }).click();
  const m = dyno.locator('[data-dyno-mapping] input');
  await m.nth(0).fill('Drehzahl'); await m.nth(1).fill('Leistung'); await m.nth(2).fill('Moment');
  const sel = dyno.locator('[data-dyno-mapping] select');
  await sel.nth(0).selectOption('kW'); await sel.nth(1).selectOption('Nm');
  await dyno.locator('input[type=file]').setInputFiles(join(fx, 'dyno-blad.csv'));
  await has('Blad ingelezen.');
  await dyno.getByLabel('Blad', { exact: true }).locator('option', { hasText: 'dyno-blad' }).waitFor({ state: 'attached' });
  await btn('Vergelijk', dyno).click();
  await dyno.locator('[data-dyno-overlay]').waitFor();
  await btn('Blad wissen', dyno).click();
  await page.locator('.dlg .btns').getByRole('button', { name: 'Wissen' }).click();
  await has('Blad gewist.');
  await dyno.getByRole('button', { name: 'Run proef 1 wissen' }).click();          // the saved run
  await page.locator('.dlg .btns').getByRole('button', { name: 'Wissen' }).click();
  await has('Run gewist.');
  await dyno.getByText('Nog geen bewaarde runs').waitFor();
});

// ---- 5. Werkplaats --------------------------------------------------------------------------------------------------------------------------
await flow('Werkplaats: klant, voertuig, bestandsgeschiedenis, opdracht, rapport, uitwisselen', async () => {
  await go('tune?tab=werkplaats');
  const nc = card('Nieuwe klant');
  await nc.locator('input').nth(0).fill('Jan Peeters');
  await nc.locator('input').nth(1).fill('0470 00 00 00');
  await btn('Toevoegen', nc).click();
  await has('Klant toegevoegd.');
  await card('Jan Peeters').getByRole('button', { name: 'Voertuigen' }).click();
  const nv = card('Nieuw voertuig');
  const v = nv.locator('input');
  await v.nth(0).fill('1-ABC-123'); await v.nth(2).fill('Alfa Romeo'); await v.nth(3).fill('Giulia'); await v.nth(4).fill('2018'); await v.nth(5).fill('120000');
  await btn('Toevoegen', nv).click();
  await has('Voertuig toegevoegd.');
  const veh = card('1-ABC-123');
  await veh.getByRole('button', { name: 'Geschiedenis en opdrachten' }).click();
  const pick = veh.locator('[data-ws-pick]');
  await pick.waitFor();
  await pick.selectOption({ label: (await pick.locator('option', { hasText: 'stock-sim' }).first().innerText()).trim() });
  await veh.getByRole('combobox').nth(1).selectOption('ori');                           // Label
  await btn('Vastleggen', veh).click();
  await has('Versie vastgelegd.');
  await veh.locator('table.tbl').getByText('ori').first().waitFor();
  await veh.getByLabel('Titel').fill('Stage 1 op de simulator');
  await veh.getByLabel('Uitgevoerd werk').fill('Kaart bijgewerkt in de simulatie');
  await btn('Opdracht maken', veh).click();
  await has('Opdracht aangemaakt.');
  const [popup] = await Promise.all([context.waitForEvent('page', { timeout: 20000 }), btn('Rapport (afdrukken/PDF)', veh).click()]);
  await popup.waitForLoadState();
  const rep = await popup.content();
  must(/Stage 1 op de simulator/.test(rep) && /1-ABC-123/.test(rep) && /Jan Peeters/.test(rep), `rapport mist gegevens: ${rep.slice(0, 200)}`);
  await popup.close();
  // signed exchange: make a package of the stock image, then verify and import it
  await page.getByRole('tab', { name: 'Uitwisselen' }).click();
  await page.locator('input[type=password]').fill('wachtzin-van-de-test');
  await card('Delen').locator('label', { hasText: 'stock-sim' }).locator('input').check();
  await card('Delen').getByLabel('Jouw naam of bedrijf (een bewering)').fill('Testwerkplaats');
  const pkg = await download(() => btn('Pakket maken', card('Delen')).click());
  must(pkg.name.endsWith('.autocan-tune') && pkg.bytes.length > 1000, `pakket onverwacht: ${pkg.name} ${pkg.bytes.length}`);
  const file = join(out, 'uitwisseling.autocan-tune');
  writeFileSync(file, pkg.bytes);
  const recv = page.locator('[data-ws-receive]');
  await recv.locator('input[type=file]').nth(0).setInputFiles(file);
  await has('Handtekening klopt.');
  await page.getByText('Afzender (bewering): Testwerkplaats').waitFor();
  const before = (await images()).length;
  await recv.locator('input[type=file]').nth(1).setInputFiles(file);
  await has('Pakket geimporteerd');
  await page.waitForFunction(() => /beeld\(en\) opgeslagen/.test(document.body.innerText));
  must((await images()).length >= before, 'import verloor beelden');
  // the search finds the customer again
  await page.getByRole('tab', { name: 'Zoeken' }).click();
  await page.getByPlaceholder('naam, nummerplaat, VIN, id, tekst…').fill('1-ABC');
  await page.getByText('1-ABC-123').first().waitFor();
});

// ---- 6. AI-tab: an agent asks, the human approves ---------------------------------------------------------------------------------------------
await flow('AI: een agent (niveau 2) vraagt een toepassing, jij keurt goed, het nieuwe beeld verschijnt', async () => {
  must((await api('PUT', '/api/agent/level', { level: 2 })).status === 200, 'agent-niveau 2 zetten mislukte');
  const tok = (await api('POST', '/api/agent/tokens', { name: 'claude-tuner' })).json;
  must(tok && tok.token, `geen agent-token: ${JSON.stringify(tok)}`);
  const agent = async (tool, args) => {
    const r = await fetch(`${base}/api/agent/call`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${tok.token}` }, body: JSON.stringify({ tool, args }) });
    const j = await r.json();
    must(j.status === 'uitgevoerd', `${tool}: ${JSON.stringify(j).slice(0, 300)}`);
    return j.data;
  };
  const imgs = await images();
  const stock = imgs.find((i) => i.stock);
  const defs = (await api('GET', '/api/tune/defs')).json.items;
  const def = defs[0];
  const prop = await agent('tune_propose_edits', { image: stock.id, def: def.id, note: 'Iets meer laaddruk in het midden.',
    profile: 'koppel', edits: [{ table: 'Laaddruk kaart', row: 2, col: 3, value: 114, reason: 'Kleine stap in het midden van de kaart.' }] });
  const pid = (prop.proposal && prop.proposal.id) || prop.id;
  must(pid, `geen voorstel-id: ${JSON.stringify(prop).slice(0, 300)}`);
  await agent('tune_request_action', { kind: 'apply', params: { proposal: pid }, reason: 'Graag toepassen: kleine stap met een log erna.' });
  const before = (await images()).length;
  await go('tune?tab=ai');
  const req = page.locator('[data-tune-request][data-kind="apply"][data-state="wacht"]');
  await req.waitFor();
  await req.getByText('claude-tuner').first().waitFor();                                // the request names who asked
  await req.getByRole('button', { name: 'Goedkeuren', exact: true }).click();
  await page.locator('.dlg .btns').getByRole('button', { name: 'Ja, goedkeuren en uitvoeren' }).click();
  await has('Goedgekeurd en uitgevoerd.');
  await until(page, async () => (await (await fetch('/api/tune/images')).json()).items.length > 0, 5000);
  const after = await images();
  must(after.length === before + 1, `na goedkeuren hoort er 1 beeld bij te komen: ${before} -> ${after.length}`);
  must(after.some((i) => i.source === 'edited' && !i.stock), 'het nieuwe beeld is niet "bewerkt"');
  await go('tune?tab=overzicht');
  await card('Mijn bestanden').getByText('bewerkt').first().waitFor();
});

await browser.close();
console.log(errors.length ? `\nconsole/netwerk: ${errors.length} fout(en)\n${errors.slice(0, 12).join('\n')}` : '\ngeen console- of netwerkfouten');
if (errors.length && !failed) failed++;
process.exit(failed ? 1 : 0);
