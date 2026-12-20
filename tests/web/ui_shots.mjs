// Screenshots of the v2 tabs at phone and desktop width, for docs/screenshots/v2/ and for eyeballing the layout.
// usage: node ui_shots.mjs <base-url> <output-dir>
import { createRequire } from 'module';
import { existsSync, mkdirSync } from 'fs';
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
const page = await browser.newPage();
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });

const SHOTS = [
  ['1-rijden', 'drive', 'trip=1&moving=1', async () => { await page.waitForSelector('svg.ck-arc'); await page.waitForTimeout(900); }],
  ['2-ritten', 'trips', '', async () => { await page.waitForSelector('.trip-score'); }],
  ['2b-rit-detail', 'trips', '', async () => { await page.waitForSelector('.trip-score'); await page.click('.li.btnlike >> nth=0'); await page.waitForSelector('.tl-track'); await page.waitForTimeout(400); }],
  ['3-scripts', 'scripts', '', async () => { await page.waitForSelector('.ed'); await page.waitForTimeout(300); }],
  ['3b-script-fout', 'scripts', '', async () => {
    await page.waitForSelector('.ed-ta'); await page.fill('.ed-ta', 'alls snelheid > 100\n  doe\n  melding "niet gesloten\n');
    await page.click('button:has-text("Bewaren")'); await page.waitForSelector('.note.crit');
  }],
  ['5-functies', 'coding', '', async () => { await page.waitForSelector('.fn'); }],
  ['7-instellingen', 'settings', '', async () => { await page.waitForFunction(() => /Security Gateway/.test(document.body.innerText)); await page.waitForTimeout(300); }],
  ['8-verbinden-sgw', 'connect', '', async () => { await page.waitForFunction(() => /Security Gateway/.test(document.body.innerText)); await page.waitForTimeout(400); }],
  ['9-noodstop-actief', 'scripts', 'estop=1', async () => { await page.waitForSelector('.estop-banner'); }],
];
for (const [prefix, w, h] of [['phone', 390, 844], ['desktop', 1366, 900]]) {
  await page.setViewportSize({ width: w, height: h });
  for (const [name, tab, q, prep] of SHOTS) {
    await page.goto(`${base}/index.html?mock=1${q ? `&${q}` : ''}#${tab}`);
    await page.evaluate(() => localStorage.clear());   // no draft from the previous shot
    await page.reload();
    await page.waitForSelector('main > .page', { timeout: 20000 });
    await prep();
    await page.screenshot({ path: join(out, `${prefix}-${name}.png`), fullPage: true });
    const ov = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    console.log(`${prefix}-${name} overflow=${ov}`);
  }
  // Phone: the grouped Meer sheet.
  if (prefix === 'phone') {
    await page.goto(`${base}/index.html?mock=1#drive`);
    await page.waitForSelector('main > .page');
    await page.click('.tabbar button:has-text("Meer")');
    await page.waitForSelector('.sheet');
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(out, 'phone-meer.png') });
  }
}
// Mounted phone, sideways, in focus mode.
await page.setViewportSize({ width: 844, height: 390 });
await page.goto(`${base}/index.html?mock=1&trip=1&moving=1#drive`);
await page.waitForSelector('svg.ck-arc'); await page.waitForTimeout(800);
await page.click('button[aria-label="Volledig scherm"]'); await page.waitForTimeout(400);
await page.screenshot({ path: join(out, 'landscape-rijden-focus.png') });
console.log('errors:', errors);
await browser.close();
process.exit(errors.length ? 1 : 0);
