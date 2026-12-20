// Role B screens (Aankoopcontrole, Meldingen, Prestaties, Zelftests, Ritten vergelijken) against the mock backend, at phone and desktop width.
// usage: node ui_b.mjs <base-url> <output-dir>     exit code 77 = playwright-core not found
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
const fails = [];
const check = (ok, msg) => { if (!ok) fails.push(msg); console.log(`${ok ? 'ok  ' : 'FAIL'} ${msg}`); };
for (const [prefix, w, h] of [['phone', 390, 844], ['desktop', 1366, 900]]) {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
page.setDefaultTimeout(90000);   // a loaded machine makes a click or a screenshot slow; the checks themselves are unchanged
  page.on('pageerror', (e) => errors.push(`${prefix}: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push(`${prefix}: ${m.text()}`); });
  await page.setViewportSize({ width: w, height: h });
  const shot = async (name, full = true) => {
    await page.waitForTimeout(450);
    await page.screenshot({ path: join(out, `${prefix}-${name}.png`), fullPage: full });
    const ov = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    check(ov <= 1, `${prefix}-${name} geen horizontale scroll (overflow=${ov})`);
  };
  // goto with only a new #hash is a same-document navigation; on a busy machine it sometimes does not take after a reload. One reload then retries it.
  const open = async (hash, wait) => {
    await page.goto(`${base}/index.html?mock=1#${hash}`);
    try { await page.waitForSelector(wait, { timeout: 10000 }); }
    catch { await page.reload(); await page.waitForSelector(wait, { timeout: 30000 }); }
  };
  const text = () => page.evaluate(() => document.body.innerText);

  // ---- Aankoopcontrole
  await open('buying', '.bc-verdict');
  await page.waitForTimeout(600);
  check(/Duidelijke aanwijzingen/.test(await text()), `${prefix}: aankoopcontrole toont een verdict`);
  check(/Wat dit niet kan zien/.test(await text()), `${prefix}: aankoopcontrole zegt wat ze niet kan zien`);
  check(!/\bveilig\b/i.test(await page.evaluate(() => document.querySelector('.bc-print').innerText)), `${prefix}: het rapport zegt nergens "veilig"`);
  await shot('aankoopcontrole');
  await page.fill('input[placeholder^="bijvoorbeeld 87500"]', '38000');
  await page.click('button:has-text("Vergelijk")');
  await page.waitForFunction(() => /verschillen/.test(document.body.innerText), null, { timeout: 5000 });
  check(true, `${prefix}: kilometerstand van de verkoper wordt vergeleken`);
  await shot('aankoopcontrole-km');
  await page.emulateMedia({ media: 'print' });
  await page.waitForTimeout(200);
  const hidden = await page.evaluate(() => ['.tabbar', '.rail', '.strip'].every((s) => { const e = document.querySelector(s); return !e || getComputedStyle(e).display === 'none'; }));
  check(hidden, `${prefix}: bij afdrukken verdwijnen menu en statusbalk`);
  await page.screenshot({ path: join(out, `${prefix}-aankoopcontrole-print.png`), fullPage: true });
  await page.emulateMedia({ media: 'screen' });

  // ---- Meldingen
  await open('alerts', 'text=Jouw meldingen');
  await page.waitForTimeout(500);
  await shot('meldingen');
  await page.click('button:has-text("Nieuwe melding")');
  await page.waitForSelector('text=Welke waarde?');
  await page.selectOption('select >> nth=0', 'oil_temp');
  await page.fill('input[placeholder="bijvoorbeeld 105"]', '90');
  await shot('meldingen-formulier');
  await page.click('button:has-text("Bewaren")');
  await page.waitForSelector('text=Olietemperatuur boven 90');
  check(true, `${prefix}: nieuwe melding bewaard`);
  await shot('meldingen-lijst');

  // ---- Prestaties (Expert)
  await page.evaluate(() => localStorage.setItem('autocan.mode', JSON.stringify('expert')));
  await page.reload();
  await open('perf', 'text=Vermogen schatten');
  await page.waitForSelector('svg[aria-label^="Geschatte vermogenscurve"]');
  check(/Schatting, geen meting/.test(await text()), `${prefix}: dyno-resultaat is als schatting gelabeld`);
  await shot('prestaties-vermogen');
  await page.fill('input[placeholder="bijvoorbeeld 1500"]', '1480');
  await page.click('button:has-text("Optrekken")'); await page.waitForSelector('text=Je beste tijden');
  await shot('prestaties-optrekken');
  await page.click('button:has-text("Rondetijden")'); await page.waitForSelector('text=Start/finish-lijn');
  await shot('prestaties-rondetijden');
  await page.click('button:has-text("Zet lijn hier")'); await page.waitForSelector('text=Lijn staat');
  await page.click('button:has-text("Start sessie")'); await page.waitForSelector('text=Huidige ronde');
  await shot('prestaties-sessie');
  await page.click('button:has-text("Stop sessie")');

  // ---- Zelftests
  await open('selftests', 'text=Zelftests motor lezen');
  await page.click('button:has-text("Zelftests motor lezen")');
  await page.waitForSelector('text=Per onderdeel');
  await shot('zelftests');
  await page.click('#zelftests-motor .li .disc-b >> nth=0');   // the first test of the list, inside the Expert section of Foutcodes
  await shot('zelftests-open');

  // ---- Ritten vergelijken
  await open('trips', 'button:has-text("Ritten vergelijken")');
  await page.click('button:has-text("Ritten vergelijken")');
  await page.waitForSelector('text=Kies twee ritten om te vergelijken');
  await page.locator('section.card .li').nth(0).click();
  await page.locator('section.card .li').nth(1).click();
  await shot('ritten-kiezen');
  await page.click('button:has-text("Vergelijk")');
  await page.waitForSelector('text=De cijfers');
  await page.waitForSelector('.chart-wrap');
  await shot('ritten-vergelijken');
  check(/Wat valt op/.test(await text()), `${prefix}: vergelijking toont wat opvalt`);

  // ---- navigatie
  if (prefix === 'phone') {
    await page.click('.tabbar button:has-text("Meer")'); await page.waitForSelector('.sheet .more-grid');
    const t = await page.evaluate(() => document.querySelector('.sheet').innerText);
    check(/Aankoopcontrole/.test(t) && /Scripts/.test(t) && /Modules/.test(t), 'phone: Meer toont Aankoopcontrole, Scripts (met Meldingen als tab) en in Expert Modules' + (/Modules/.test(t) ? '' : ' [' + t.replace(/\n/g, '|') + ']'));
    await shot('meer-expert', false);
    await page.keyboard.press('Escape');
    await page.evaluate(() => localStorage.setItem('autocan.mode', JSON.stringify('eenvoudig')));
    await page.reload(); await page.waitForSelector('.tabbar');
    await page.click('.tabbar button:has-text("Meer")'); await page.waitForSelector('.sheet .more-grid');
    const e = await page.evaluate(() => document.querySelector('.sheet').innerText);
    check(/Aankoopcontrole/.test(e) && /Scripts/.test(e) && !/Modules/.test(e) && !/Prestaties/.test(e) && !/Zelftests/.test(e), 'phone: Eenvoudig toont Aankoopcontrole en Scripts, niet Modules, Prestaties en Zelftests');
  }
  await ctx.close();
}
await browser.close();
if (errors.length) { console.log('CONSOLE ERRORS:\n' + errors.join('\n')); fails.push('console errors'); }
process.exit(fails.length ? 1 : 0);
