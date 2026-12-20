// Screenshots of the v3 shell (Thuis, Mijn scherm, Meer, zoeken, rondleiding, HUD) at phone and desktop width, for docs/screenshots/v3/.
// usage: node ui_v3_shell.mjs <base-url> <output-dir>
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
const errors = [];
for (const [prefix, w, h] of [['phone', 390, 844], ['desktop', 1366, 900]]) {
  const ctx = await browser.newContext();   // a fresh profile per width: the first-run tour must show
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push(`${prefix}: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push(`${prefix}: ${m.text()}`); });
  await page.setViewportSize({ width: w, height: h });
  const shot = async (name, full = true) => { await page.waitForTimeout(350); await page.screenshot({ path: join(out, `${prefix}-${name}.png`), fullPage: full }); const ov = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth); console.log(`${prefix}-${name} overflow=${ov}`); };
  await page.goto(`${base}/index.html?mock=1&tour=1#home`);
  await page.waitForSelector('.tour');
  await shot('rondleiding', false);
  await page.click('.tour .ghost');
  await page.waitForFunction(() => /Laat de|Hoe gaat het/.test(document.body.innerText));
  await page.waitForFunction(() => /Kan ik rijden/.test(document.body.innerText));
  await page.waitForTimeout(900);
  await shot('thuis');
  await page.goto(`${base}/index.html?mock=1&moving=1#dash`);
  await page.waitForSelector('.dash-grid');
  await page.waitForTimeout(1800);
  await shot('mijn-scherm');
  await page.click('button:has-text("Aanpassen")');
  await page.waitForSelector('.dtile button[aria-label$="naar achteren"]');
  await shot('mijn-scherm-aanpassen');
  await page.click('button:has-text("Waarde toevoegen")');
  await page.waitForSelector('.pick');
  await shot('waarde-toevoegen', false);
  await page.keyboard.press('Escape');
  await page.reload(); await page.waitForSelector('.dash-grid');
  await page.click('.ph button:has-text("Volledig scherm")');
  await page.waitForSelector('.dash-focus');
  await page.waitForTimeout(1200);
  await shot('volledig-scherm', false);
  await page.click('.dash-focus-bar button:has-text("Spiegel uit")');
  await page.waitForSelector('.dash-grid.mirror');
  await shot('hud-spiegel', false);
  await page.click('.dash-focus-bar button:has-text("Spiegel aan")');
  await page.click('.dash-focus-bar button:has-text("Sluiten")');
  await page.waitForSelector('.ph');
  if (prefix === 'phone') {
    await page.click('.tabbar button:has-text("Meer")'); await page.waitForSelector('.sheet .more-grid'); await shot('meer-eenvoudig', false);
    await page.click('.more-top button:has-text("Expert")'); await page.waitForFunction(() => /CAN-monitor/.test(document.querySelector('.sheet').innerText)); await shot('meer-expert', false);
    await page.click('.more-top button:has-text("Eenvoudig")'); await page.keyboard.press('Escape');
  }
  await page.click('.strip-search');
  await page.waitForSelector('.sr-input');
  await page.fill('.sr-input', 'p0');
  await page.waitForFunction(() => document.querySelectorAll('.sr-row').length > 0);
  await page.waitForTimeout(600);
  await shot('zoeken', false);
  await page.keyboard.press('Escape');
  await page.close();
}
console.log('errors:', errors);
await browser.close();
process.exit(errors.length ? 1 : 0);
