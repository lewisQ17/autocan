// The deep links of the car picture against the mock backend: #dtc?zone=remmen filters the fault codes with a "Filter: Remmen" chip,
// #functions?q=spiegels / #scripts?tab=bibliotheek&q=accu / #dash?tab=waarden&q=motor prefill their search, also when the address changes
// while the screen is already open. usage: node ui_deeplinks.mjs <base-url>      exit 0 = all pass, 77 = playwright-core missing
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

for (const [mode, width] of [['eenvoudig', 1100], ['eenvoudig', 390], ['expert', 1100]]) {
  const tag = `[${mode} ${width}px]`;
  const ctx = await browser.newContext({ viewport: { width, height: 900 } });
  await ctx.addInitScript((m) => { try { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); } catch { /* private mode */ } }, mode);
  const page = await ctx.newPage();
  let cur = '';
  page.on('pageerror', (e) => errors.push(`${tag} ${cur}: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`${tag} ${cur}: ${m.text()}`); });
  const go = async (hash, sel) => {
    cur = hash;
    await page.goto('about:blank');
    await page.goto(`${base}/index.html?mock=1&scripts=0#${hash}`);
    await page.waitForSelector(sel, { timeout: 30000 });
    await page.waitForTimeout(700);
  };
  const rowsText = () => page.$$eval('.dtc-row', (r) => r.map((x) => x.textContent));
  const hash = () => page.evaluate(() => location.hash);
  const noScroll = async (name) => ok(`${tag} ${name}: no horizontal scroll`, await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));

  // ---- Foutcodes: ?zone=
  await go('dtc', '.dtc-row');
  const total = (await rowsText()).length;
  ok(`${tag} Foutcodes without a filter: several codes, no chip`, total >= 4 && (await page.locator('.dtc-zone-chip').count()) === 0, `rows=${total}`);

  await go('dtc?zone=remmen', '.dtc-zone-chip');
  let rows = await rowsText();
  const chip = (await page.textContent('.dtc-zone-chip')).replace(/\s+/g, ' ').trim();
  ok(`${tag} #dtc?zone=remmen: chip says "Filter: Remmen"`, /^Filter: Remmen/.test(chip), chip);
  ok(`${tag} #dtc?zone=remmen: only the brake code C0040 is listed`, rows.length === 1 && /C0040/.test(rows[0]), JSON.stringify(rows));
  const clearBtn = page.locator('.dtc-zone-chip button');
  ok(`${tag} the chip has a clear button with a label and a 44 px target`, (await clearBtn.getAttribute('aria-label')) === 'Filter Remmen wissen'
    && (await clearBtn.boundingBox()).height >= 43.5 && (await clearBtn.boundingBox()).width >= 43.5);
  ok(`${tag} the filter hides the "wis alle codes" button (it would clear everything)`, (await page.locator('.dtc-clear').count()) === 0);
  await noScroll('Foutcodes with a chip');
  await clearBtn.click();
  await page.waitForTimeout(600);
  rows = await rowsText();
  ok(`${tag} clearing the chip removes ?zone and shows every code again`, !/zone=/.test(await hash()) && rows.length === total && (await page.locator('.dtc-zone-chip').count()) === 0, `${await hash()} rows=${rows.length}`);

  await go('dtc?zone=uitlaat', '.dtc-zone-chip');
  rows = await rowsText();
  ok(`${tag} #dtc?zone=uitlaat: only P0420 (the catalyst)`, rows.length >= 1 && rows.every((r) => /P0420/.test(r)), JSON.stringify(rows));

  await go('dtc?zone=klimaat', '.dtc-zone-chip');
  ok(`${tag} a zone without codes says so and offers all codes`, (await page.locator('.dtc-row').count()) === 0 && /Geen foutcodes bij klimaat/.test(await page.innerText('main')) && /Toon alle foutcodes/.test(await page.innerText('main')));

  await go('dtc?zone=bestaat-niet', '.dtc-row');
  ok(`${tag} an unknown zone is ignored (no chip, every code)`, (await page.locator('.dtc-zone-chip').count()) === 0 && (await rowsText()).length === total);

  // ---- Functies: ?q=
  await go('functions?q=spiegels', 'input[type=search]');
  const fq = await page.inputValue('main input[type=search]');
  const fnRows = await page.$$eval('.fn-row .fn-title', (r) => r.map((x) => x.textContent));
  ok(`${tag} #functions?q=spiegels prefills the search`, fq === 'spiegels', fq);
  ok(`${tag} #functions?q=spiegels shows only matching functions`, fnRows.length >= 1 && fnRows.every((t) => /spiegel/i.test(t)), JSON.stringify(fnRows));
  await noScroll('Functies with a search');
  // the address changes while the screen is open (a click on another part of the car)
  await page.evaluate(() => { location.hash = 'functions?q=deur'; });
  await page.waitForTimeout(600);
  ok(`${tag} changing the address updates the search of the open screen`, (await page.inputValue('main input[type=search]')) === 'deur');
  await go('functions', 'input[type=search]');
  ok(`${tag} #functions without q: empty search, more functions`, (await page.inputValue('main input[type=search]')) === '' && (await page.locator('.fn-row').count()) > fnRows.length);

  // ---- Bibliotheek: ?q=
  await go('scripts?tab=bibliotheek&q=accu', 'input[type=search]');
  const lq = await page.inputValue('main input[type=search]');
  const lib = (await page.innerText('main')).toLowerCase();
  ok(`${tag} #scripts?tab=bibliotheek&q=accu prefills the search`, lq === 'accu', lq);
  ok(`${tag} the library shows scripts about the accu`, /accu/.test(lib) && !/koude-motor|waarschuw bij koude motor/.test(lib));
  await noScroll('Bibliotheek with a search');

  // ---- Alle waarden: ?q=
  await go('dash?tab=waarden', '.lv-row');
  await page.waitForTimeout(2500);
  const allVals = await page.locator('.lv-row').count();
  await go('dash?tab=waarden&q=motor', 'main input[type=search]');
  await page.waitForSelector('.lv-row', { timeout: 20000 }).catch(() => {});
  await page.waitForTimeout(2500);
  const vq = await page.inputValue('main input[type=search]');
  const filtered = await page.locator('.lv-row').count();
  ok(`${tag} #dash?tab=waarden&q=motor prefills the search of Alle waarden`, vq === 'motor', vq);
  ok(`${tag} the list is filtered (fewer rows than all ${allVals})`, filtered >= 1 && filtered < allVals, `rows=${filtered}`);
  const names = await page.$$eval('.lv-row .lbl', (r) => r.map((x) => x.textContent));
  ok(`${tag} every shown value belongs to the search`, names.length > 0 && names.every((n) => /motor|toeren|belasting|olie|koel|gas|ontsteking|looptijd/i.test(n)), JSON.stringify(names));
  await page.fill('main input[type=search]', 'zzzzgeenwaarde');
  await page.waitForTimeout(300);
  ok(`${tag} a search without a hit says "Niets gevonden" and can be cleared`, /Niets gevonden/.test(await page.innerText('main')) && (await page.getByRole('button', { name: 'Toon alle waarden' }).count()) === 1);
  await noScroll('Alle waarden with a search');
  await ctx.close();
}
await browser.close();
const real = errors.filter((e) => !/favicon|Failed to load resource|manifest/i.test(e));
ok('no page errors', real.length === 0, real.slice(0, 5).join(' | '));
console.log(failed ? `FAILED: ${failed}` : 'ALL PASS');
process.exit(failed ? 1 : 0);
