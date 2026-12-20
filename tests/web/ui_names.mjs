// Stap 0 + M12 against the mock backend: one name per thing on every screen and tab, the demo note only on Thuis,
// "nog nooit op een echte auto getest" only on Thuis and the screens that write, and the bottom bar fits at 360 px.
// usage: node ui_names.mjs <base-url>      exit 0 = all pass, 77 = playwright-core missing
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

const SCREENS = ['home', 'home?tab=details', 'dtc', 'dtc?tab=zelftests', 'drive', 'drive?tab=ritten', 'drive?tab=meten', 'dash', 'dash?tab=waarden',
  'connect', 'connect?tab=test', 'garage', 'buying', 'export', 'scripts?tab=meldingen', 'scripts?tab=bibliotheek', 'scripts?tab=eigen', 'scripts?tab=uitgevoerd',
  'functions', 'functions?tab=coderen', 'tune', 'tune?tab=kaarten', 'tune?tab=profielen', 'tune?tab=logs', 'tune?tab=signalen', 'tune?tab=werkplaats', 'tune?tab=schrijven', 'discover', 'discover?tab=monitor', 'discover?tab=opnames', 'settings', 'settings?tab=agents', 'woorden', 'ecus'];
const WRITES = new Set(['functions', 'functions?tab=coderen', 'tune', 'tune?tab=schrijven', 'discover?tab=monitor', 'home', 'home?tab=details']);       // may say it: they write/send, or are Thuis
const RETIRED = /dongle|OBD-stekker|diagnosestekker|CAN-interface|Verbindingsdokter|Volledige scan|Start scan|Readiness|Zelftests van de|Boordnet|Accuspanning|Spanning regeleenheid|Regelpakket|regeleenheid|Schrijfdiensten toestaan|Wat scripts deden|bij Live\b|Ritten automatisch opnemen|Elke rit opnemen/;
const CLAIM = /nog nooit op een echte|nog niet op een echte auto|niet op een echte auto getest/gi;

for (const mode of ['eenvoudig', 'expert']) {
  const ctx = await browser.newContext({ viewport: { width: 1100, height: 900 } });
  await ctx.addInitScript((m) => { try { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); } catch { /* private mode */ } }, mode);
  const page = await ctx.newPage();
  let cur = '';
  page.on('pageerror', (e) => errors.push(`${mode} ${cur}: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`${mode} ${cur}: ${m.text()}`); });
  for (const hash of SCREENS) {
    cur = hash;
    await page.goto('about:blank');
    await page.goto(`${base}/index.html?mock=1&scripts=0#${hash}`);
    await page.waitForSelector('main > .page, main .page', { timeout: 30000 });
    await page.waitForTimeout(700);
    const t = await page.evaluate(() => document.querySelector('main').innerText);
    const retired = t.match(RETIRED);
    ok(`[${mode}] ${hash}: no retired name`, !retired, retired ? retired[0] : '');
    const demo = (t.match(/Demo: voorbeeldgegevens van de simulator/g) || []).length;
    ok(`[${mode}] ${hash}: demo note ${hash.startsWith('home') ? 'once' : 'not repeated'}`, hash.startsWith('home') ? demo === 1 : demo === 0, `n=${demo}`);
    const claims = (t.match(CLAIM) || []).length;
    ok(`[${mode}] ${hash}: "nog nooit op een echte auto" ${WRITES.has(hash) ? 'at most once' : 'absent'}`, WRITES.has(hash) ? claims <= 1 : claims === 0, `n=${claims}`);
  }
  await ctx.close();
}

// the bottom bar at 360 px: the full names fit, nothing is cut off
const ctx = await browser.newContext({ viewport: { width: 360, height: 740 } });
await ctx.addInitScript(() => { try { localStorage.setItem('autocan.tourDone', 'true'); } catch { /* private mode */ } });
const page = await ctx.newPage();
page.on('pageerror', (e) => errors.push(`360: ${e.message}`));
await page.goto(`${base}/index.html?mock=1&scripts=0#home`);
await page.waitForSelector('.tabbar button', { timeout: 30000 });
const bar = await page.$$eval('.tabbar button', (bs) => bs.map((b) => ({ t: b.textContent.trim(), cut: b.scrollWidth > b.clientWidth + 1 })));
ok('360 px: bottom bar shows Foutcodes and Mijn scherm in full', bar.some((b) => b.t === 'Foutcodes') && bar.some((b) => b.t === 'Mijn scherm'), JSON.stringify(bar));
ok('360 px: no label is cut off', bar.every((b) => !b.cut), JSON.stringify(bar));
ok('360 px: no horizontal scroll', await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
await ctx.close();

ok('no console or page errors', errors.length === 0, errors.slice(0, 3).join(' | '));
await browser.close();
process.exit(failed ? 1 : 0);
