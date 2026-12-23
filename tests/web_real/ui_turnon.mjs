// The REAL app (python -m autocan --sim --sim-sgw bypass --sim-parked) in a real browser at phone width: everything a person does to
// turn a function on, by clicking. Search runs over a narrow range through the API only because the full range takes many minutes.
// usage: node ui_turnon.mjs <base-url> <output-dir> <hex-did>   (exit 77 = playwright-core not available)
import { createRequire } from 'module';
import { existsSync, mkdirSync, readFileSync } from 'fs';
import { join } from 'path';

function loadPlaywright() {
  const roots = [process.env.PLAYWRIGHT_ROOT, process.cwd() + '/node_modules/', process.env.HOME + '/node_modules/'].filter(Boolean);
  for (const r of roots) { try { return createRequire(r.endsWith('/') ? r : r + '/')('playwright-core'); } catch { /* next */ } }
  return null;
}
const pw = loadPlaywright();
if (!pw) { console.log('SKIP playwright-core not found'); process.exit(77); }
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const [, , base, out, didHex, mode = 'parked'] = process.argv;   // mode: parked (the whole flow) | driving (the engine-running refusal) | afstemmen (filepiloot + the other modules)
mkdirSync(out, { recursive: true });
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const page = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage();
page.setDefaultTimeout(90000);   // a loaded machine makes a click or a screenshot slow; the checks themselves are unchanged
const errors = [];
// "AudioContext … audio device": the Mac's sound output (alert beeps), not the app — seen when the audio device sleeps or changes
const noisy = /Failed to load resource|favicon|ERR_FAILED|status of 4\d\d|AudioContext encountered an error from the audio device/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
page.on('response', (r) => { if (new URL(r.url()).pathname.startsWith('/api/') && r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
await page.addInitScript(() => localStorage.setItem('autocan.tourDone', 'true'));
const api = (method, path, body) => page.evaluate(async ([m, p, b]) => {
  const r = await fetch(p, { method: m, headers: { 'Content-Type': 'application/json' }, body: b === undefined ? undefined : JSON.stringify(b) });
  let j = null; try { j = await r.json(); } catch { /* empty */ }
  return { status: r.status, json: j };
}, [method, path, body]);
const backupsOf = async () => { const r = (await api('GET', '/api/coding/backups')).json; return r.items || r.backups || (Array.isArray(r) ? r : []); };
const shot = (n) => page.screenshot({ path: join(out, `${n}.png`), fullPage: true });
try {
  // Eenvoudig mode: the Security Gateway choice and the write switch must both be reachable.
  await page.goto(`${base}/#settings`);
  await page.waitForSelector('select[aria-label="Security Gateway"]', { timeout: 20000 });
  await page.selectOption('select[aria-label="Security Gateway"]', 'bypass');
  await page.waitForTimeout(600);
  await page.getByText('Wijzigen in de auto toestaan').first().click();
  await page.getByRole('button', { name: 'Ja, toestaan' }).click();
  await page.waitForTimeout(600);

  await page.goto(`${base}/#functions`);
  await page.reload();
  await page.getByRole('button', { name: 'Lees mijn auto' }).click({ timeout: 15000 });
  // after reading the car the model is either derived from the chassis number (nothing to choose) or asked for in #model-card
  await page.waitForFunction(() => document.querySelector('#model-card') || [...document.querySelectorAll('button')].some((b) => /Zoek mijn instellingen/.test(b.innerText)), null, { timeout: 200000 });
  if (await page.locator('#model-card').count()) {
    await page.locator('#model-choices button').first().click();
    await page.locator('#model-card').waitFor({ state: 'detached', timeout: 15000 });
  }
  await page.getByRole('button', { name: /Zoek mijn instellingen/ }).first().waitFor({ timeout: 10000 });
  const did = parseInt(didHex, 16);
  // The car is on the screen a moment before the scan has saved its history; until then the app answers "er loopt al een scan" (409): ask again, as a person would.
  let search = await api('POST', '/api/functions/scan', { from: did - 2, to: did + 2 });
  for (let i = 0; search.status === 409 && i < 60; i += 1) { await page.waitForTimeout(500); search = await api('POST', '/api/functions/scan', { from: did - 2, to: did + 2 }); }
  if (search.status !== 200) throw new Error(`zoeken is niet gestart: ${search.status} ${JSON.stringify(search.json).slice(0, 300)}`);
  for (let i = 0; ; i += 1) {
    const job = (await api('GET', '/api/state')).json.jobs.find((j) => j.id === search.json.id);
    if (job && job.state === 'done') break;
    if (!job || job.state !== 'running' || i > 240) throw new Error(`zoeken is niet gelukt: ${JSON.stringify(job || null).slice(0, 600)}`);
    await page.waitForTimeout(500);
  }
  const confirm = page.getByRole('button', { name: /Dit klopt, bevestigen/ });
  await page.reload();
  await confirm.waitFor({ timeout: 60000 });
  await shot('1-gevonden');
  await confirm.click();
  await page.getByText('Ik heb gelezen waarom AutoCAN dit denkt').click();
  await page.getByRole('button', { name: 'Ja, dit is het' }).click();
  await page.getByText('Door jou bevestigd').waitFor({ timeout: 15000 });

  if (mode === 'afstemmen') {
    // filepiloot, the whole way: look at the other modules, switch on, align them, everything equal
    const card = page.locator('#afstemmen');
    await card.getByRole('button', { name: 'Modules nakijken' }).click();
    await card.getByText(/leesbare modules hebben hetzelfde blok/).waitFor();
    if (await card.getByRole('button', { name: 'Afstemmen…' }).count()) throw new Error('er valt niets af te stemmen, toch staat de knop er');
    await shot('a1-vooraf');
    const pilot = page.locator('.dtc', { hasText: 'Filepiloot, snelwegpiloot en intelligente snelheid' }).first();
    await pilot.locator('.dtc-row').click();
    await pilot.getByRole('button', { name: 'Maak een plan' }).click();   // the block is confirmed: no module or number to type
    await page.getByText('Ik begrijp dat dit mijn eigen verantwoordelijkheid is').click();
    await page.getByRole('button', { name: 'Ik begrijp het, ga verder' }).click();
    await pilot.getByRole('button', { name: 'Schrijven…' }).click();
    await page.getByText('Ik heb dit gelezen en neem het risico zelf').click();
    await page.getByRole('button', { name: 'Ja, schrijf nu' }).click();
    await pilot.getByText('Geschreven en teruggelezen: klopt').waitFor();
    await card.getByRole('button', { name: 'Modules nakijken' }).click();
    await card.getByText(/moeten afgestemd worden/).waitFor();
    await shot('a2-verschilt');
    await card.getByRole('button', { name: 'Afstemmen…' }).click();
    const yes = page.getByRole('button', { name: 'Ja, afstemmen' });
    if (await yes.isEnabled()) throw new Error('afstemmen kan zonder het woord te typen');
    await page.screenshot({ path: join(out, 'a3-bevestigen.png') });
    await page.getByLabel(/Typ afstemmen/).fill('afstemmen');
    await yes.click();
    await card.getByText(/modules zijn afgestemd en teruggelezen/).waitFor();
    await shot('a4-klaar');
    const end = (await api('GET', '/api/functions/align')).json;
    if (!end.last_run || end.last_run.ok !== true || end.last_run.done.length !== 7) throw new Error(`niet alles afgestemd: ${JSON.stringify(end.last_run).slice(0, 400)}`);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    if (wide > 0) throw new Error(`horizontale scroll ${wide}px`);
    throw Object.assign(new Error('klaar'), { done: true });
  }

  const rows = page.locator('.dtc');
  let row = null;
  for (let i = 0; i < await rows.count(); i += 1) {
    const r = rows.nth(i);
    if (!/Staat uit|\bUit\b/.test(await r.locator('.dtc-row').innerText())) continue;
    await r.locator('.dtc-row').click();
    if (await r.getByRole('button', { name: 'Aanzetten' }).count()) { row = r; break; }
    await r.locator('.dtc-row').click();
  }
  if (!row) throw new Error('geen functie die uit staat en aangezet kan worden');
  const fnName = (await row.locator('.dtc-row').innerText()).split('\n')[0].trim();
  const backupsAtStart = (await backupsOf()).length;
  await row.getByRole('button', { name: 'Aanzetten' }).click();
  if (mode === 'driving') {
    // an engine-running case: AutoCAN refuses, in plain words, before it offers any plan; and the backend refuses a plan asked for anyway
    await row.getByText('Controle voor je begint').waitFor({ timeout: 20000 });
    await row.getByText('De motor draait nu').waitFor({ timeout: 20000 });
    const text = await row.innerText();
    await shot('4-motor-draait');
    if (!/Motor uit/.test(text) || !/Zet hem uit, contact aan laten/.test(text)) throw new Error(`de weigering voor een draaiende motor is niet in gewone taal: ${text.slice(0, 300)}`);
    if (!/Nog niet/.test(text) || !/Los eerst op wat hierboven niet klopt/.test(text)) throw new Error('de pagina zegt niet dat het nog niet kan');
    if (await row.getByRole('button', { name: 'Toon wat er verandert' }).count()) throw new Error('er is een plan-knop terwijl de motor draait');
    const fns = (await api('GET', '/api/functions')).json.items;
    const fid = (fns.find((f) => f.name_nl === fnName) || {}).id;
    if (!fid) throw new Error(`functie ${fnName} niet gevonden in de API`);
    const plan = await api('POST', `/api/functions/${encodeURIComponent(fid)}/plan`, { want: 'aan' });
    if (plan.status < 400 || !/motor/i.test(JSON.stringify(plan.json))) throw new Error(`plan bij draaiende motor: ${plan.status} ${JSON.stringify(plan.json).slice(0, 300)}`);
    console.log(`motor draait: plan geweigerd (${plan.status}): ${String(plan.json.error || plan.json.message || JSON.stringify(plan.json)).slice(0, 160)}`);
    if ((await backupsOf()).length !== backupsAtStart) throw new Error('er is een backup gemaakt terwijl niets geschreven werd');
    throw Object.assign(new Error('klaar'), { done: true });
  }
  await row.getByText('Controle voor je begint').waitFor({ timeout: 20000 });
  const backupsBefore = (await backupsOf()).length;
  await row.getByRole('button', { name: 'Toon wat er verandert' }).click({ timeout: 15000 });
  // F4/C3: the diff (before -> after, per setting) is on the screen BEFORE anything is written; nothing is written or backed up yet
  await row.locator('.mono', { hasText: '→' }).first().waitFor({ timeout: 15000 });
  const diffRows = await row.locator('.mono', { hasText: '→' }).allInnerTexts();
  if (!diffRows.length || !diffRows.every((t) => /^[0-9A-F]+ → [0-9A-F]+$/.test(t.trim()))) throw new Error(`de wijziging wordt niet als voor → na getoond: ${JSON.stringify(diffRows)}`);
  const beforeWrite = await row.innerText();
  if (/Staat aan, teruggelezen/.test(beforeWrite)) throw new Error('er staat al "Staat aan" voor er geschreven is');
  if ((await backupsOf()).length !== backupsBefore) throw new Error('er is al een backup gemaakt voor de bevestiging');
  await shot('1b-diff-voor-schrijven');
  console.log(`diff voor het schrijven: ${diffRows.join(' | ')}`);
  await row.getByRole('button', { name: /Aanzetten \(schrijven\)/ }).click({ timeout: 15000 });
  await page.getByText('Er hangt een acculader').click();
  await page.getByText('Ik heb dit gelezen en neem het risico zelf').click();
  await page.getByRole('button', { name: 'Ja, aanzetten' }).click();
  await row.getByText('Staat aan, teruggelezen en gecontroleerd').waitFor({ timeout: 60000 });
  await shot('2-aan');
  await row.getByRole('button', { name: 'Terugzetten' }).click();
  await page.waitForTimeout(400);
  const yes = page.getByRole('button', { name: /^Ja/ });
  if (await yes.count()) await yes.first().click();
  await row.getByText('Teruggezet naar hoe het stond').waitFor({ timeout: 60000 });
  await shot('3-terug');

  // G4/C3/Top-10 #7: the backup the app made before writing is in Coderen, with Download and Terugzetten; the download is valid JSON
  const made = await backupsOf();
  if (made.length < 1) throw new Error('er is geen backup bewaard');
  await page.goto(`${base}/#coding`);
  await page.evaluate(() => localStorage.setItem('autocan.mode', JSON.stringify('expert')));
  await page.reload();
  const card = page.locator('section.card', { hasText: 'Backups' }).first();
  await card.getByRole('button', { name: 'Download' }).first().waitFor({ timeout: 20000 });
  await card.getByRole('button', { name: 'Terugzetten' }).first().waitFor({ timeout: 5000 });
  if (!/Bewaar een kopie buiten je computer/.test(await card.innerText())) throw new Error('de uitleg over een kopie buiten de computer ontbreekt');
  const [download] = await Promise.all([page.waitForEvent('download', { timeout: 20000 }), card.getByRole('button', { name: 'Download' }).first().click()]);
  const file = join(out, 'backup-download.json');
  await download.saveAs(file);
  let parsed;
  try { parsed = JSON.parse(readFileSync(file, 'utf8')); } catch (e) { throw new Error(`de gedownloade backup is geen geldige JSON: ${e.message}`); }
  const text = JSON.stringify(parsed);
  if (!parsed || typeof parsed !== 'object' || !/"sha256"/.test(text) || !/"did"/.test(text) || !/[0-9a-f]{40,}/i.test(text)) throw new Error(`de backup mist DID, hash of het blok: ${text.slice(0, 300)}`);
  if (/mac|secret|geheim/i.test(Object.keys(parsed).join(' '))) throw new Error('de backup bevat een geheim');
  console.log(`backup-download: geldige JSON, sleutels ${Object.keys(parsed).join(', ')}, ${(await download.suggestedFilename())}`);
  await shot('5-backup-in-coderen');

  // C3: refuse in plain words when the Security Gateway is 'aanwezig' (the user says so): no plan is offered and the backend refuses too
  await page.evaluate(() => localStorage.setItem('autocan.mode', JSON.stringify('eenvoudig')));
  await page.goto(`${base}/#settings`);
  await page.reload();
  await page.waitForSelector('select[aria-label="Security Gateway"]', { timeout: 20000 });
  await page.selectOption('select[aria-label="Security Gateway"]', 'aanwezig');
  await page.waitForTimeout(800);
  await page.goto(`${base}/#functions`);
  await page.reload();
  const row2 = page.locator('.dtc', { hasText: fnName }).first();
  await row2.locator('.dtc-row').click({ timeout: 20000 });
  await shot('6a-gateway-rij');
  const btn = row2.getByRole('button', { name: 'Aanzetten' });
  if (await btn.count()) {
    await btn.click();
    await row2.getByText('Controle voor je begint').waitFor({ timeout: 20000 });
    await row2.getByText('Security Gateway laat schrijven toe').waitFor({ timeout: 10000 });
    const t2 = await row2.innerText();
    await shot('6-gateway-weigert');
    if (!/Nog niet/.test(t2) || !/Los eerst op wat hierboven niet klopt/.test(t2)) throw new Error(`geen weigering bij een Security Gateway: ${t2.slice(0, 400)}`);
    if (await row2.getByRole('button', { name: 'Toon wat er verandert' }).count()) throw new Error('er is een plan-knop terwijl de gateway schrijven tegenhoudt');
  } else {
    const t2 = await row2.innerText();
    if (!/Security Gateway/.test(t2)) throw new Error(`geen Aanzetten-knop en ook geen uitleg over de gateway: ${t2.slice(0, 300)}`);
  }
  const t3 = await row2.innerText();
  if (!/Security Gateway/.test(t3)) throw new Error('de rij noemt de Security Gateway niet');
  const fns = (await api('GET', '/api/functions')).json.items;
  const fid = (fns.find((f) => f.name_nl === fnName) || {}).id;
  const plan = await api('POST', `/api/functions/${encodeURIComponent(fid)}/plan`, { want: 'aan' });
  if (plan.status < 400 || !/Security Gateway/.test(JSON.stringify(plan.json))) throw new Error(`plan bij Security Gateway aanwezig: ${plan.status} ${JSON.stringify(plan.json).slice(0, 300)}`);
  console.log(`gateway aanwezig: plan geweigerd (${plan.status}): ${String(plan.json.error || plan.json.message || JSON.stringify(plan.json)).slice(0, 200)}`);
  await page.selectOption('select[aria-label="Security Gateway"]', 'bypass').catch(() => {});
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  if (overflow > 0) errors.push(`horizontale scroll ${overflow}px`);
} catch (e) {
  if (!e.done) {
    await shot('fout').catch(() => {});
    errors.push(`flow: ${e.message}`);
  }
}
await browser.close();
console.log(errors.length ? `FOUT\n${errors.join('\n')}` : 'OK');
process.exit(errors.length ? 1 : 0);
