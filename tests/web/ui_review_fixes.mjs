// Fixes after the review of the merged screens (docs/research/samenvoegplan.md, "Uitgevoerd"): against the mock backend, both modes.
//  - Modules: UDS console, 29-bit and service codes are Expert only, also via the address.
//  - Thuis without a scan: the Foutcodes tile is unknown, not "0"; no copy of the start guide (Verbinden has it).
//  - Alle waarden: no second copy of the values in the chart legend; no link to itself.
//  - Adapter testen: no verdict card before a test; Ontdekken: one "meekijken staat uit" message.
//  - Meer: one "Hulp" heading. Search: Vermogen/Rondetijden words only find Meten in Expert. Tab bars do not cut a label at 360 px.
// usage: node ui_review_fixes.mjs <base-url>      exit 0 = all pass, 77 = playwright-core missing
import { createRequire } from 'module';
import { existsSync } from 'fs';

function loadPlaywright() {
  const roots = [process.env.PLAYWRIGHT_ROOT, process.cwd() + '/node_modules/', process.env.HOME + '/node_modules/'].filter(Boolean);
  for (const r of roots) { try { return createRequire(r.endsWith('/') ? r : r + '/')('playwright-core'); } catch { /* next */ } }
  return null;
}
const pw = loadPlaywright();
if (!pw) { console.log('SKIP playwright-core not found'); process.exit(77); }
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const [, , base] = process.argv;
let failed = 0;
const ok = (name, cond, extra = '') => { console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${extra ? ' - ' + extra : ''}`); if (!cond) failed++; };
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const errors = [];

for (const mode of ['eenvoudig', 'expert']) {
  const ctx = await browser.newContext({ viewport: { width: 360, height: 800 } });
  await ctx.addInitScript((m) => { try { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); } catch { /* private mode */ } }, mode);
  const page = await ctx.newPage();
  let cur = '';
  page.on('pageerror', (e) => errors.push(`${mode} ${cur}: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`${mode} ${cur}: ${m.text()}`); });
  const go = async (hash, extra = '') => {
    cur = hash;
    await page.goto('about:blank');
    await page.goto(`${base}/index.html?mock=1&scripts=0${extra}#${hash}`);
    await page.waitForSelector('main > .page', { timeout: 30000 });
    await page.waitForTimeout(1000);
    return page.evaluate(() => document.querySelector('main').innerText);
  };
  const expert = mode === 'expert';

  // Modules: Expert-only parts
  let t = await go('ecus');
  const hasConsole = /UDS-console/.test(t), has29 = /29-bit/.test(t), hasTp = /TesterPresent/.test(t), hasZend = /Zend-ID/.test(t);
  ok(`[${mode}] Modules: UDS console ${expert ? 'is' : 'is not'} shown`, hasConsole === expert && hasZend === expert, JSON.stringify({ hasConsole, hasZend }));
  ok(`[${mode}] Modules: 29-bit and TesterPresent ${expert ? 'are' : 'are not'} shown`, has29 === expert && hasTp === expert, JSON.stringify({ has29, hasTp }));
  ok(`[${mode}] Modules: the menu name has no "(ECU's)"`, !/ECU's/.test(t));

  // Thuis without a car
  t = await go('home', '&conn=0');
  const tile = await page.evaluate(() => { const a = [...document.querySelectorAll('.tile')].find((x) => /Foutcodes/.test(x.innerText)); return a ? a.innerText.replace(/\s+/g, ' ').trim() : null; });
  ok(`[${mode}] Thuis without a scan: no Foutcodes tile (nothing read yet), never a made-up 0`, tile === null || (/Nog onbekend/.test(tile) && !/\b0\b/.test(tile)), tile);
  ok(`[${mode}] Thuis: no copy of the start guide`, (await page.locator('#start-guide').count()) === 0);
  ok(`[${mode}] Thuis: the way to Verbinden is there`, /Naar Verbinden/.test(t));
  t = await go('connect?tab=verbinden', '&conn=0');
  ok(`[${mode}] Verbinden: the start guide is here, below the adapters (folded unless nothing was found)`, expert ? /Hoe sluit ik een adapter aan/.test(t) : /Nieuw hier\? Zo begin je/.test(t) && t.indexOf('Gevonden adapters') < t.indexOf('Nieuw hier'));
  if (!expert) ok('[eenvoudig] Verbinden: the guide does not send you to Verbinden', !/Ga naar Verbinden/.test(t));

  // Alle waarden
  t = await go('dash?tab=waarden');
  ok(`[${mode}] Alle waarden: no link to itself`, !/open Alle waarden/.test(t));
  const legend = await page.evaluate(() => [...document.querySelectorAll('.legend-row')].map((x) => x.innerText).join(' | '));
  ok(`[${mode}] Alle waarden: the chart legend has names, no second copy of the values`, legend.length > 0 && !/\d+[.,]?\d*\s*(km\/u|tpm|°C|V|%)/.test(legend), legend.slice(0, 200).replace(/\n/g, ' | '));
  ok(`[${mode}] Alle waarden: the refresh rate is no extra line for a car owner (it is in the (i) help)`, expert ? true : !/Ververst \d+× per seconde/.test(t));

  // Adapter testen without a test
  t = await go('connect?tab=test', '&conn=0');
  ok(`[${mode}] Adapter testen: "Is de adapter echt?" appears once before a test`, (t.match(/Is de adapter echt\?/g) || []).length <= 1 && !/We konden niet vaststellen/.test(t));

  // Ontdekken
  t = await go('discover', '&conn=0');
  ok(`[${mode}] Ontdekken: monitor-off is not said three times`, (t.match(/staat uit/gi) || []).length <= 1 && !/CAN-monitor staat uit/.test(t), (t.match(/staat uit/gi) || []).length + '');

  // Meer: one Hulp heading
  await go('home');
  await page.click('.tabbar button:has-text("Meer")');
  await page.waitForSelector('.sheet .more-grid');
  const hulp = await page.evaluate(() => [...document.querySelectorAll('.sheet .more-h')].filter((x) => /^Hulp\b/.test(x.textContent.trim())).length);
  ok(`[${mode}] Meer: one "Hulp" heading`, hulp === 1, String(hulp));
  ok(`[${mode}] Meer: the Rondleiding button is still there`, (await page.locator('.sheet .more-grid button:has-text("Rondleiding")').count()) === 1);
  await page.keyboard.press('Escape');

  // Search
  for (const [word, expectMeten] of [['dyno', expert], ['rondetijd', expert], ['optrekken', true]]) {
    await go('home');
    await page.click('.b-msearch');
    const inp = page.locator('.sr-input');
    await inp.waitFor({ timeout: 5000 });
    await inp.fill(word);
    await page.waitForTimeout(500);
    const titles = await page.$$eval('.sr-row .t', (els) => els.map((e) => e.textContent.trim()));
    ok(`[${mode}] search "${word}" ${expectMeten ? 'finds' : 'does not find'} Meten`, titles.includes('Meten') === expectMeten, JSON.stringify(titles));
    await page.keyboard.press('Escape');
  }

  // Tab bars do not cut a label at 360 px
  for (const h of ['scripts?tab=uitgevoerd', 'scripts?tab=bibliotheek', 'drive', 'connect']) {
    await go(h);
    const bar = await page.evaluate(() => { const b = document.querySelector('main > .tabsbar'); return b ? [b.scrollWidth, b.clientWidth] : null; });
    ok(`[${mode}] ${h}: tab bar fits at 360 px`, !!bar && bar[0] <= bar[1], JSON.stringify(bar));
  }
  await ctx.close();
}
ok('no console or page errors', errors.length === 0, errors.slice(0, 5).join(' | '));
await browser.close();
process.exit(failed ? 1 : 0);
