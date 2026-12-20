// The Verbinden screen of the REAL app (python -m autocan, no --sim) at phone width: it offers the simulated cars with plain names,
// one click connects the chosen car, a scan reads that car's own VIN and trouble codes. Simulation only; nothing here touched a real car.
// usage: node ui_simcars.mjs <base-url> <output-dir> <car-name> <label> <expected-vin> <expected-make>   (exit 77 = no playwright-core)
import { createRequire } from 'module';
import { existsSync, mkdirSync } from 'fs';
import { join } from 'path';

function loadPlaywright() {
  const roots = [process.env.PLAYWRIGHT_ROOT, process.cwd() + '/node_modules/', process.env.HOME + '/node_modules/'].filter(Boolean);
  for (const r of roots) { try { return createRequire(r.endsWith('/') ? r : r + '/')('playwright-core'); } catch { /* next */ } }
  return null;
}
async function until(page, fn, timeout = 30000, every = 300) {
  const end = Date.now() + timeout;
  for (;;) {
    if (await page.evaluate(fn)) return;
    if (Date.now() > end) throw new Error(`time-out na ${timeout} ms bij: ${String(fn).replace(/\s+/g, ' ').slice(0, 140)}`);
    await page.waitForTimeout(every);
  }
}
const pw = loadPlaywright();
if (!pw) { console.log('SKIP playwright-core not found'); process.exit(77); }
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const [, , base, out, car, label, vin, make] = process.argv;
const ALL = JSON.parse(process.env.SIM_LABELS || '[]');
setTimeout(() => { console.log('FOUT watchdog: de browsertest duurde langer dan 5 minuten'); process.exit(2); }, 300000).unref();
mkdirSync(out, { recursive: true });
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const page = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage();
const errors = [];
const noisy = /Failed to load resource|favicon|ERR_FAILED|status of 4\d\d/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
page.on('response', (r) => { if (new URL(r.url()).pathname.startsWith('/api/') && r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
const shot = (n) => page.screenshot({ path: join(out, `${n}.png`), fullPage: true });
const body = () => page.evaluate(() => document.body.innerText);
const api = (path, method = 'GET', b) => page.evaluate(async ([p, m, bb]) => {
  const r = await fetch(p, { method: m, headers: { 'Content-Type': 'application/json' }, body: bb === undefined ? undefined : JSON.stringify(bb) });
  return r.json().catch(() => null);
}, [path, method, b]);
const fail = (m) => { throw new Error(m); };
try {
  await page.addInitScript(() => { localStorage.setItem('autocan.tourDone', 'true'); if (!localStorage.getItem('autocan.mode')) localStorage.setItem('autocan.mode', JSON.stringify('eenvoudig')); });
  await page.goto(`${base}/#connect`);
  await page.waitForSelector('main > .page', { timeout: 20000 });
  await page.getByText('Demo-auto (geen echte auto nodig)').waitFor({ timeout: 30000 });
  let text = await body();
  await shot('1-keuze');
  for (const l of ALL) if (!text.includes(l)) fail(`de keuze toont "${l}" niet`);
  if (!text.includes('Alfa Romeo Giulia')) fail('de standaard demo-auto (Alfa Romeo Giulia) ontbreekt');
  if (/11-bit|29-bit|\bUDS\b|\bDBC\b|\bPID\b/.test(text)) fail('de keuzelijst bevat vaktaal in Eenvoudig');
  // phone width: nothing wider than the screen
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  if (wide > 1) fail(`horizontaal scrollen op 390 px: ${wide} px te breed`);
  // one click on the chosen car
  const card = page.locator('.ad', { hasText: label });
  if (await card.count() !== 1) fail(`er zou precies één kaart "${label}" moeten zijn, gevonden: ${await card.count()}`);
  await card.getByRole('button', { name: 'Verbind' }).click();
  await until(page, async () => (await (await fetch('/api/state')).json()).conn.state === 'connected', 60000);
  const st = await api('/api/state');
  if (!st.conn.adapter.name.includes(label)) fail(`adapternaam "${st.conn.adapter.name}" noemt ${label} niet`);
  if (st.conn.adapter.address !== `sim-${car}`) fail(`adres ${st.conn.adapter.address}`);
  await shot('2-verbonden');
  // the scan reads this car's own chassis number
  await api('/api/scan', 'POST', {});
  await until(page, async () => (await (await fetch('/api/state')).json()).jobs.some((j) => j.kind === 'scan' && j.state === 'done'), 150000);
  const v = (await api('/api/state')).vehicle;
  if (!v || v.vin !== vin) fail(`VIN ${v && v.vin} in plaats van ${vin}`);
  if (!v.vin_info || !(v.vin_info.manufacturer || '').includes(make)) fail(`merk ${v.vin_info && v.vin_info.manufacturer} in plaats van ${make}`);
  const dtc = await api('/api/dtc');
  console.log(`VIN ${v.vin}, merk ${v.vin_info.manufacturer}, ${v.dtc_count} foutcode(s): ${(dtc.dtcs || []).map((d) => d.code).join(', ')}, protocol ${v.protocol}`);
  await page.goto(`${base}/#home`);
  await page.waitForSelector('main > .page', { timeout: 20000 });
  await shot('3-thuis');
  // expert mode shows which simulated car it is
  await api('/api/disconnect', 'POST', {});
  await page.evaluate(() => localStorage.setItem('autocan.mode', JSON.stringify('expert')));
  await page.goto(`${base}/#connect`);
  await page.reload();
  await page.waitForSelector('main > .page', { timeout: 20000 });
  await page.locator('.ad', { hasText: label }).first().waitFor({ timeout: 30000 });
  if (!(await body()).includes(`Simulatie · ${car}`)) fail('Expert toont de naam van de gesimuleerde auto niet');
  await shot('4-expert');
  if (errors.length) fail(`fouten in de browser: ${errors.slice(0, 5).join(' | ')}`);
  console.log('OK');
} catch (e) {
  console.log(`FOUT ${e.message}`);
  try { await shot('fout'); } catch { /* ignore */ }
  process.exitCode = 1;
} finally {
  await browser.close();
}
