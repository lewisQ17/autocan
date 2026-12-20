// Role C UI checks in the demo backend at phone (390) and desktop (1366) width: Live verdicts, DPF card, Foutcodes (niet-betekenis + garagekaart),
// Modules (capability map), Mijn scherm (multi graph, per-car layouts), Ontdekken (graph + range, Expert). Screenshots go to <output-dir>.
// usage: node ui_v31c.mjs <base-url> <output-dir>   (exit 77 = playwright-core not available)
// mock.js of role B may not wire mock_v31_c.js yet: this script patches it in on the fly when the line is missing (same wiring, nothing else).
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
const noisy = /Failed to load resource|favicon|ERR_FAILED/;
let failed = 0;
const fail = (msg) => { failed++; console.log(`FAIL ${msg}`); };
const pass = (msg) => console.log(`ok   ${msg}`);

const WIRE = `
try { const m31 = await import('./mock_v31_c.js'); const mine = m31.install({ ...mockCtx }); const prev31 = routeV3Features;
  routeV3Features = async (...a) => { const r = await mine(...a); return r !== undefined ? r : prev31(...a); }; } catch (e) { console.warn('mock_v31_c', e && e.message); }
`;
async function newPage(w, h) {
  const ctx = await browser.newContext({ viewport: { width: w, height: h } });
  const page = await ctx.newPage();
page.setDefaultTimeout(90000);   // a loaded machine makes a click or a screenshot slow; the checks themselves are unchanged
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
  await page.route('**/mock.js*', async (route) => {
    const res = await route.fetch();
    let body = await res.text();
    if (!body.includes('mock_v31_c')) body = body.replace('const realFetch = window.fetch.bind(window);', `${WIRE}\nconst realFetch = window.fetch.bind(window);`);
    await route.fulfill({ response: res, body, headers: { ...res.headers(), 'content-type': 'text/javascript' } });
  });
  return page;
}
const has = (page, txt, timeout = 20000) => page.waitForFunction((t) => document.body.innerText.toLowerCase().includes(t.toLowerCase()), txt, { timeout });
const hasRe = (page, re, timeout = 20000) => page.waitForFunction((r) => new RegExp(r).test(document.body.innerText), re, { timeout });
async function open(page, query, hash, mode = 'eenvoudig') {
  await page.goto(`${base}/index.html?mock=1${query}#${hash}`);
  await page.evaluate((m) => { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); }, mode);
  await page.reload();
  await page.waitForSelector('main > .page', { timeout: 20000 });
}
async function noOverflow(page, label) {
  const ov = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  if (ov > 1) fail(`${label}: horizontal scroll ${ov}px`);
}
async function shot(page, name) { await page.screenshot({ path: join(out, `${name}.png`), fullPage: true }); }
async function step(label, fn) {
  const before = errors.length;
  try { await fn(); pass(label); } catch (e) { fail(`${label}: ${String(e.message).split('\n')[0]}`); }
  if (errors.length > before) fail(`${label}: ${errors.slice(before).join(' | ')}`);
}

for (const [prefix, w, h] of [['phone', 390, 844], ['desktop', 1366, 900]]) {
  const page = await newPage(w, h);

  await step(`${prefix}: live shows a plain verdict per value`, async () => {
    await open(page, '&moving=1', 'live');
    await page.waitForSelector('.lv-row');
    await has(page, 'Ziet er normaal uit');
    const tally = await page.locator('#verdict-tally').innerText();
    // Eenvoudig: the tally counts what is judged; "zonder oordeel" is Expert detail, not repeated for a car owner
    if (!/zien er normaal uit|ziet er normaal uit/.test(tally) || /zonder oordeel/.test(tally)) throw new Error(`tally: ${tally}`);
    await noOverflow(page, `${prefix}/live`);
    await shot(page, `${prefix}-live`);
  });

  await step(`${prefix}: live detail explains range, situation and source`, async () => {
    // the 12 V battery row now has the one shared battery text (tests/web/ui_scripts_dash.mjs); this checks the general detail of any other value
    await page.locator('.lv-row', { hasText: 'Koelvloeistoftemperatuur' }).first().click();
    await has(page, 'Bron:');
    await has(page, 'Richtwaarde');
    await shot(page, `${prefix}-live-detail`);
  });

  await step(`${prefix}: live DPF card is honest about unverified Giulia values`, async () => {
    await open(page, '&moving=1&fuel=diesel', 'live');
    await has(page, 'Roetfilter en regeneratie');
    await has(page, 'is niet bevestigd');
    await has(page, 'AutoCAN start zelf geen regeneratie');
    await noOverflow(page, `${prefix}/live-dpf`);
    await shot(page, `${prefix}-live-diesel`);
  });

  await step(`${prefix}: dtc shows what a code does NOT mean and the garage card`, async () => {
    await open(page, '', 'dtc');
    await page.waitForSelector('.dtc-row');
    await page.locator('.dtc-row', { hasText: 'P0420' }).first().click();
    await has(page, 'Wat dit niet betekent');
    await has(page, 'niet automatisch dat de katalysator stuk is');
    await has(page, 'Waarom ziet de garage meer dan ik?');
    await page.locator('#garage-gap .disc-b').click();      // background reading, folded by default
    await has(page, 'Security Gateway');
    await noOverflow(page, `${prefix}/dtc`);
    await shot(page, `${prefix}-dtc`);
  });

  await step(`${prefix}: modules capability map`, async () => {
    await open(page, '', 'ecus');
    await has(page, 'Wat kan ik bij deze auto lezen?');
    await has(page, 'Tweede bus (pinnen 12 en 13)');
    await page.locator('button.li.btnlike', { hasText: 'ABS / ESC' }).first().click();
    await has(page, 'Wat kan AutoCAN met deze module?');
    await has(page, 'AutoCAN leest hier alleen, altijd');
    await noOverflow(page, `${prefix}/ecus`);
    await shot(page, `${prefix}-ecus`);
  });

  await step(`${prefix}: mijn scherm: tile verdicts, multi graph, per-car layout`, async () => {
    await open(page, '&moving=1', 'dash');
    await page.waitForSelector('.dash-grid');
    await has(page, 'Deze indeling hoort bij Alfa Romeo');
    // the battery tile says the one battery word ("Goed", from the shared battery text); in Eenvoudig a tile without a judgement has no status line
    await page.waitForFunction(() => /Goed/.test(document.querySelector('.dash-grid').innerText) && !/Geen (oordeel|richtwaarde)/.test(document.querySelector('.dash-grid').innerText), null, { timeout: 20000 });
    await page.click('button:has-text("Aanpassen")');
    await page.click('button:has-text("Waarde toevoegen")');
    await page.waitForSelector('.sheet .pick');
    await page.locator('.sheet .seg button', { hasText: 'Meerdere' }).click();
    await page.locator('.sheet .pick', { hasText: 'Toerental' }).locator('input[type=checkbox]').check();
    await page.locator('.sheet .pick', { hasText: 'Koelvloeistoftemperatuur' }).locator('input[type=checkbox]').check();
    await page.locator('.sheet .pick', { hasText: 'Accu' }).first().locator('input[type=checkbox]').check();      // one entry "Accu" for the 12 V battery
    await page.locator('.sheet button', { hasText: 'Grafiek maken' }).click();
    await page.waitForSelector('.dtile.k-multi svg');
    await page.waitForTimeout(2500);
    const legend = await page.locator('.dtile.k-multi .legend-row').innerText();
    if (!/Toerental/.test(legend) || !/Koelvloeistof/.test(legend)) throw new Error(`legend: ${legend}`);
    await shot(page, `${prefix}-dash`);
    await page.reload();
    await page.waitForSelector('.dtile.k-multi');
    const stored = await page.evaluate(() => JSON.parse(localStorage.getItem('autocan.dashboards')));
    if (stored.v !== 2 || !Object.keys(stored.cars).some((k) => k.length >= 11)) throw new Error(`stored: ${JSON.stringify(stored).slice(0, 200)}`);
    await noOverflow(page, `${prefix}/dash`);
  });

  await step(`${prefix}: ontdekken expert: graph, range and reference line`, async () => {
    await open(page, '&moving=1', 'discover', 'expert');
    await has(page, 'Alles wat we zien');
    await page.locator('button.dtc-row', { hasText: 'afgeleid' }).first().click().catch(() => {});
    await page.locator('button.dtc-row').first().click();
    await page.locator('button:has-text("Grafiek")').first().click();
    await page.waitForSelector('#field-graph svg');
    await page.selectOption('#field-graph select[aria-label="Referentie"]', { index: 1 });
    await page.waitForTimeout(5000);
    await has(page, 'Mogelijk bereik door de bits');
    await has(page, 'Laagste in dit venster');
    await noOverflow(page, `${prefix}/discover`);
    await shot(page, `${prefix}-discover-graph`);
  });
  await page.context().close();
}
await browser.close();
console.log(failed ? `${failed} FAILED` : 'ALL OK');
process.exit(failed ? 1 : 0);
