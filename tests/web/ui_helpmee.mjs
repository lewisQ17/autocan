// Help mee (screens/v7/helpmee.js) in a real browser on the demo backend. usage: node ui_helpmee.mjs <base-url> [screenshot dir]
import { createRequire } from 'module';
import { existsSync, mkdirSync } from 'fs';
import { join } from 'path';

function loadPlaywright() {
  for (const r of [process.env.PLAYWRIGHT_ROOT, process.cwd() + '/node_modules/', process.env.HOME + '/node_modules/'].filter(Boolean)) { try { return createRequire(r.endsWith('/') ? r : r + '/')('playwright-core'); } catch { /* next */ } }
  return null;
}
const pw = loadPlaywright();
if (!pw) { console.log('SKIP playwright-core not found'); process.exit(77); }
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const [, , base, shots] = process.argv;
if (shots) mkdirSync(shots, { recursive: true });
let failed = 0;
const ok = (name, cond, extra = '') => { console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${extra ? ' - ' + extra : ''}`); if (!cond) failed++; };
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const errors = [];
for (const [name, viewport, colorScheme] of [['desk', { width: 1280, height: 900 }, 'dark'], ['phone', { width: 390, height: 844 }, 'light']]) {
  const page = await (await browser.newContext({ viewport, colorScheme, serviceWorkers: 'block' })).newPage();
  page.setDefaultTimeout(15000);
  page.on('pageerror', (e) => errors.push(e.message));
  const shot = (n) => (shots ? page.screenshot({ path: join(shots, `${name}-${n}.png`), fullPage: true }) : null);
  await page.goto(`${base}/?mock=1&help=1#home`);
  await page.waitForSelector('[data-help-ask]');
  const q = await page.textContent('[data-help-ask]');
  ok(`${name}: question says what never goes`, /Nooit: chassisnummer/.test(q));
  await shot('ask');
  await page.click('[data-help-ask] button:has-text("Nee")');
  await page.waitForSelector('[data-help-ask]', { state: 'detached' });
  ok(`${name}: No makes the question go away`, true);
  await page.goto(`${base}/?mock=1&help=1#bijdragen`);
  await page.waitForSelector('[data-helpmee]');
  ok(`${name}: off by default`, !(await page.isChecked('[data-help-toggle]')));
  await page.fill('[data-helpmee] textarea', 'Camera aanzetten op ZARFAEBN7J7123456');
  ok(`${name}: nothing to send before looking`, (await page.locator('[data-help-send]').count()) === 0);
  await page.click('[data-help-look]');
  await page.waitForSelector('[data-help-preview]');
  const pre = await page.inputValue('[data-help-preview] textarea');
  ok(`${name}: preview is stripped`, !pre.includes('ZARFAEBN7J7123456') && pre.includes('Camera aanzetten'));
  await shot('preview');
  await page.fill('[data-helpmee] textarea', 'Iets anders');
  ok(`${name}: a change needs a new look`, (await page.locator('[data-help-send]').count()) === 0);
  await page.click('[data-help-look]');
  await page.click('[data-help-send]');
  await page.waitForSelector('[data-helpmee] [role=status]');
  ok(`${name}: sent`, /Verstuurd/.test(await page.textContent('[data-helpmee] [role=status]')));
  ok(`${name}: what others learned is off by default`, (await page.locator('[data-learned]').count()) === 0);
  await page.click('[data-optin]');
  await page.waitForSelector('[data-learned]');
  await page.click('button:has-text("Kijk wat er nieuw is")');
  await page.waitForSelector('[data-learned-car]');
  const learned = await page.innerText('[data-learned]');
  ok(`${name}: your car comes first, with counts`, /Giulia \(jouw auto\)/.test(learned) && /bij 2 mensen gelukt, bij 1 mens geweigerd/.test(learned) && /0x2F10/.test(learned));
  ok(`${name}: a module that was not found here is marked`, /0x18DA40F1\s+niet gevonden bij jou/.test(learned) && !/0x18DA10F1\s+niet gevonden/.test(learned));
  await (await page.$('[data-learned]')).scrollIntoViewIfNeeded();
  await shot('learned');
  await page.selectOption('[data-learned-car]', '1');
  ok(`${name}: any other car can be looked up`, /DME/.test(await page.innerText('[data-learned]')) && !/Radar/.test(await page.innerText('[data-learned]')));
  await page.click('[data-part] button:has-text("Toevoegen aan AutoCAN")');
  await page.waitForSelector('[data-learned] [role=status], [data-learned] .b-note');
  ok(`${name}: a building block is added`, /toegevoegd/.test(await page.innerText('[data-learned]')), (await page.innerText('[data-learned]')).slice(0, 200));
  await page.goto(`${base}/?mock=1&help=1&x=${name}#bijdragen?wil=Camera%20aan`);
  await page.waitForSelector('[data-helpmee]');
  ok(`${name}: a wish from another screen is filled in`, (await page.inputValue('[data-helpmee] textarea')) === 'Camera aan');
  await page.click('[data-help-look]');
  await page.click('[data-help-send]');
  await page.waitForSelector('[data-helpmee] [role=status]');
  await page.selectOption('[data-help-kind]', 'part');
  await page.click('button:has-text("Kies iets uit AutoCAN")');
  await page.click('button[aria-label="Kies warme-stoelen"]');
  await shot('part');
  await page.click('button:has-text("Wis alles wat ik instuurde")');
  await page.click('[data-help-erase]');
  await page.waitForFunction(() => /Gewist: 1 inzending\./.test(document.querySelector('[data-helpmee]').innerText));
  ok(`${name}: erase`, true);
  const over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  ok(`${name}: no sideways scrolling`, over <= 0, String(over));
}
ok('no page errors', errors.length === 0, errors.join(' | '));
await browser.close();
process.exit(failed ? 1 : 0);
