// "Eigen waarden" (Live, Expert) against the demo backend: export buttons, WiCAN-profile import with plain messages, shared answers.
// usage: node ui_custom_values.mjs <base-url> <output-dir>     exit code 77 = playwright-core not found
import { createRequire } from 'module';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'fs';
import { join } from 'path';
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
const errors = [];
const fails = [];
const check = (ok, msg) => { if (!ok) fails.push(msg); console.log(`${ok ? 'ok  ' : 'FAIL'} ${msg}`); };

const PROFILE = { car_model: 'Test: Auto A', init: 'ATSP6;ATSH79B;', pids: [
  { pid: '22A1B21', pid_init: 'ATSH6B4;ATCRA694;', parameters: { LAADNIVEAU: '[B4:B5]/512', TEMP: 'B3-40' } },
  { pid: '2E0001', pid_init: 'ATSH6B4;', parameters: { SCHRIJF: 'A' } }] };
const profilePath = join(out, 'profiel.json');
writeFileSync(profilePath, JSON.stringify(PROFILE));

for (const [prefix, w, h] of [['phone', 390, 844], ['desktop', 1366, 900]]) {
  const ctx = await browser.newContext({ acceptDownloads: true });
  await ctx.addInitScript(() => { try { localStorage.setItem('autocan.mode', '"expert"'); localStorage.setItem('autocan.tour.done', 'true'); } catch (e) { /* ignore */ } });
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push(`${prefix}: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push(`${prefix}: ${m.text()}`); });
  await page.setViewportSize({ width: w, height: h });
  const text = () => page.evaluate(() => document.body.innerText);
  const shot = async (name) => {
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(out, `${prefix}-${name}.png`), fullPage: true });
    const ov = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    check(ov <= 1, `${prefix}-${name} geen horizontale scroll (overflow=${ov})`);
  };
  await page.goto(`${base}/index.html?mock=1#live`);
  await page.waitForSelector('text=Eigen waarden', { timeout: 10000 });
  const card = page.locator('section.card', { has: page.locator('h2:has-text("Eigen waarden"), h3:has-text("Eigen waarden"), :text("Eigen waarden")') }).last();
  await card.scrollIntoViewIfNeeded();
  check(await card.locator('button:has-text("Torque-CSV")').isVisible(), `${prefix}: knop Torque-CSV is zichtbaar`);
  check(await card.locator('button:has-text("AutoCAN-bestand")').isVisible(), `${prefix}: knop AutoCAN-bestand is zichtbaar`);
  await shot('eigen-waarden');

  const [dl1] = await Promise.all([page.waitForEvent('download', { timeout: 30000 }), card.locator('button:has-text("Torque-CSV")').click()]);
  const csv = readFileSync(await dl1.path(), 'utf8');
  check(/torque\.csv$/.test(dl1.suggestedFilename()) && csv.startsWith('"Name","ShortName","ModeAndPID","Equation"'), `${prefix}: Torque-CSV downloadt met de Torque-kolommen (${dl1.suggestedFilename()})`);
  await page.waitForTimeout(2500);        // the toast of the first export may sit on the second button; Chrome also holds back a second download that follows at once
  const [dl2] = await Promise.all([page.waitForEvent('download', { timeout: 30000 }), card.locator('button:has-text("AutoCAN-bestand")').click()]);
  const json = JSON.parse(readFileSync(await dl2.path(), 'utf8'));
  check(json.format === 'autocan-custom-pids' && json.pids.length >= 1, `${prefix}: AutoCAN-bestand downloadt als JSON (${dl2.suggestedFilename()})`);

  await card.locator('input[type=file]').setInputFiles(profilePath);
  await page.waitForFunction(() => /waarden geïmporteerd/.test(document.body.innerText), null, { timeout: 8000 });
  await page.waitForFunction(() => /Deelt één vraag/.test(document.body.innerText), null, { timeout: 8000 }).catch(() => {});
  const t = await text();
  check(/2 waarden geïmporteerd, 1 overgeslagen/.test(t), `${prefix}: import meldt 2 gelukt en 1 overgeslagen`);
  check(/SCHRIJF: .*alleen met 01, 21 en 22/.test(t), `${prefix}: de geweigerde schrijf-vraag heeft een gewone reden`);
  check(/niet vast/.test(t), `${prefix}: de waarschuwing over de byte-nummering staat er`);
  check(/Deelt één vraag met 1 andere waarde/.test(t), `${prefix}: twee waarden uit één antwoord tonen dat ze één vraag delen`);
  await shot('na-import');

  await card.locator('button[title="Nog een waarde uit dit antwoord"]').nth(1).click();
  const vals = await card.locator('input.mono').evaluateAll((els) => els.map((e) => e.value));
  check(vals.some((v) => v === '22A1B2'), `${prefix}: "Nog een waarde" neemt dezelfde vraag over (${vals.join('|')})`);
  check(vals.includes('6B4') && vals.includes('694'), `${prefix}: module en antwoord-adres worden overgenomen`);
  await ctx.close();
}
await browser.close();
if (errors.length) { console.log('PAGE ERRORS', errors.slice(0, 8)); fails.push('pagina-fouten'); }
process.exit(fails.length ? 1 : 0);
