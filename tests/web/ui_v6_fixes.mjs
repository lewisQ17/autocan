// v6 shell fixes (2026-12-19), demo backend (?mock=1), 1440 px:
//  - the right Uitleg pane closes with the toolbar button "Uitleg" and with its ×, in Eenvoudig and Expert, and stays closed after a reload;
//  - Coderen: "Schrijfrecht testen" asks first (plain-language explanation), then shows the verdict as colour + shape;
//  - Coderen: after a plan, the three service recipes are links in order that open the recipe, each with its status;
//  - the tree shows the number of open AI tune requests next to Tunen.
// usage: node ui_v6_fixes.mjs <base-url> [screenshot-dir]     exit 0 = all pass; 77 = playwright-core missing.
import { createRequire } from 'module';
import { existsSync, mkdirSync } from 'fs';

function loadPlaywright() {
  const roots = [process.env.PLAYWRIGHT_ROOT, process.cwd() + '/node_modules/', process.env.HOME + '/node_modules/'].filter(Boolean);
  for (const r of roots) { try { return createRequire(r.endsWith('/') ? r : r + '/')('playwright-core'); } catch { /* next */ } }
  return null;
}
const pw = loadPlaywright();
if (!pw) { console.log('SKIP playwright-core not found'); process.exit(77); }
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const [, , base, shots] = process.argv;
const SLOW = Number(process.env.E2E_SLOW || 3);
if (shots) mkdirSync(shots, { recursive: true });

let failed = 0;
const ok = (name, cond, extra = '') => { console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${extra ? ' - ' + extra : ''}`); if (!cond) failed++; };
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const errors = [];

async function newPage(mode) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await ctx.addInitScript((m) => { try {
    localStorage.setItem('autocan.tourDone', 'true');
    if (localStorage.getItem('autocan.mode') === null) localStorage.setItem('autocan.mode', JSON.stringify(m));
  } catch { /* private mode */ } }, mode);
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
  page.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
  return { ctx, page };
}
// scroll only the workspace (scrollIntoView would also shift the fixed shell)
async function scrollWs(page, sel, above = 60) {
  await page.evaluate(([q, a]) => { const c = document.querySelector('.b-c'); const e = document.querySelector(q); c.scrollTop += e.getBoundingClientRect().top - c.getBoundingClientRect().top - a; }, [sel, above]);
  await page.waitForTimeout(300);
}
const paneShown = (page) => page.evaluate(() => { const a = document.querySelector('aside.b-props'); return !!a && a.getBoundingClientRect().width > 0; });
const waitPane = (page, want) => page.waitForFunction((w) => { const a = document.querySelector('aside.b-props'); return (!!a && a.getBoundingClientRect().width > 0) === w; }, want, { timeout: 5000 * SLOW }).then(() => true, () => false);

// ---------------------------------------------------------------- closable Uitleg pane, both modes
for (const mode of ['eenvoudig', 'expert']) {
  const { ctx, page } = await newPage(mode);
  await page.goto(`${base}/index.html?mock=1#home`);
  await page.waitForSelector('main', { timeout: 20000 * SLOW });
  ok(`[${mode}] Uitleg pane is open by default`, await waitPane(page, true));
  ok(`[${mode}] toolbar "Uitleg" is pressed while open`, (await page.getAttribute('.b-tool .b-uitleg', 'aria-pressed')) === 'true');
  await page.click('.b-tool .b-uitleg');
  ok(`[${mode}] toolbar "Uitleg" hides the pane`, await waitPane(page, false));
  ok(`[${mode}] ... and the workspace takes the room`, await page.evaluate(() => document.querySelector('.b-body').classList.contains('no-props')));
  await page.reload();
  await page.waitForSelector('main', { timeout: 20000 * SLOW });
  await page.waitForTimeout(500);
  ok(`[${mode}] closed pane stays closed after a reload`, !(await paneShown(page)) && (await page.getAttribute('.b-tool .b-uitleg', 'aria-pressed')) === 'false');
  if (mode === 'expert' && shots) await page.screenshot({ path: `${shots}/uitleg-dicht-1440.png` });
  await page.click('.b-tool .b-uitleg');
  ok(`[${mode}] toolbar "Uitleg" shows it again`, await waitPane(page, true));
  await page.click('aside.b-props .b-pclose');
  ok(`[${mode}] the × hides the pane`, await waitPane(page, false));
  await page.reload();
  await page.waitForSelector('main', { timeout: 20000 * SLOW });
  await page.waitForTimeout(500);
  ok(`[${mode}] × choice is remembered too`, !(await paneShown(page)));
  await page.click('.b-tool .b-uitleg');   // leave it open for the next run
  ok(`[${mode}] open again`, await waitPane(page, true));
  await ctx.close();
}

// ---------------------------------------------------------------- Coderen: schrijfrecht-proef + recipes after coding (Expert)
{
  const { ctx, page } = await newPage('expert');
  await page.goto(`${base}/index.html?mock=1&scripts=0#functions?tab=coderen`);
  await page.waitForSelector('.fn', { timeout: 20000 * SLOW });
  await page.evaluate(() => fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ allow_write: true }) }));
  await page.selectOption('main .card select', '18da40f1');
  await page.fill('main input.inp.mono', 'f1a5');
  await page.click('main button:has-text("Blok lezen")');
  await page.waitForFunction(() => /Gelezen: \d+ bytes/.test(document.querySelector('main').innerText), null, { timeout: 6000 * SLOW });
  ok('probe button appears once a block is read', (await page.locator('main button:has-text("Schrijfrecht testen")').count()) === 1);
  await page.click('main button:has-text("Schrijfrecht testen")');
  const dlg = await page.waitForSelector('.dlg', { timeout: 4000 * SLOW }).then((d) => d.innerText(), () => '');
  ok('probe asks first, in plain words', /er verandert niets/.test(dlg) && /beveiligde toegang nodig heeft/.test(dlg), dlg.slice(0, 160));
  await page.click('.dlg .btns button:has-text("Ja, test nu")');
  const verdict = await page.waitForSelector('main .probe-v', { timeout: 6000 * SLOW }).then((e) => e.evaluate((x) => ({ cls: x.className, t: x.innerText, mark: !!x.querySelector('svg, .mark') })), () => null);
  ok('probe verdict "mag": green with a mark and the plain sentence', !!verdict && /lv-ok/.test(verdict.cls) && verdict.mark && /AutoCAN kan dit blok zelf schrijven/.test(verdict.t), JSON.stringify(verdict));
  await page.click('main .fn:has-text("Filepiloot") label.fn-head');
  await page.click('main label.check:has-text("eigen verantwoordelijkheid")');
  await page.click('main button:has-text("Maak plan")');
  await page.waitForSelector('main .after-rec li', { timeout: 6000 * SLOW });
  await page.waitForFunction(() => /leren nodig/.test((document.querySelector('main .after-rec') || {}).innerText || ''), null, { timeout: 6000 * SLOW }).catch(() => {});
  const links = await page.evaluate(() => [...document.querySelectorAll('main .after-rec li')].map((li) => ({ label: li.querySelector('a').textContent.trim(), href: li.querySelector('a').getAttribute('href'), st: li.querySelector('.after-rec-st').textContent.trim() })));
  const AFTER = ['giorgio_eps_stuurhoek_kalibreren', 'giorgio_abs_versnellingssensoren_kalibreren', 'giorgio_abs_druksensor_kalibreren', 'giorgio_camera_kalibratie_statisch', 'giorgio_radar_uitlijnen'];
  ok('plan lists the recipes in order', JSON.stringify(links.map((l) => l.label)) === JSON.stringify(['1. Stuurhoeksensor kalibreren', '2. Versnellingssensoren kalibreren', '3. Druksensor van de rem kalibreren', '4. Voorruitcamera kalibreren', '5. Radar uitlijnen']), JSON.stringify(links));
  ok('each opens its v6 service recipe', links.length === AFTER.length && links.every((l, i) => l.href.startsWith(`#service?recipe=${AFTER[i]}`)), JSON.stringify(links));
  ok('each shows its status like the service screen', links.length === AFTER.length && links.every((l) => /leren nodig/.test(l.st)), JSON.stringify(links));
  if (shots) {
    await scrollWs(page, 'main .probe');
    await page.screenshot({ path: `${shots}/coderen-proef.png` });
    await scrollWs(page, 'main .after-rec', 260);
    await page.screenshot({ path: `${shots}/coderen-na-het-coderen.png` });
  }
  await page.click('main .after-rec li:first-child a');
  ok('the link opens the recipe in Servicefuncties', await page.waitForFunction(() => /^#service\?recipe=giorgio_eps_stuurhoek_kalibreren/.test(location.hash) && /stuurhoek/i.test(document.querySelector('main').innerText), null, { timeout: 6000 * SLOW }).then(() => true, () => false));
  // the tree: number of open AI requests next to Tunen
  const tune = await page.evaluate(() => { const li = document.querySelector('.b-tree [data-id="route:tune"]'); return li ? (li.querySelector('.nav-n') || {}).textContent || '' : null; });
  ok('tree shows the open AI tune requests next to Tunen', !!tune && /^\d+/.test(tune.trim()), JSON.stringify(tune));
  await ctx.close();
}
// other verdicts: colour + shape and the bypass hint
for (const [v, re, cls] of [['beveiliging', /beveiligde toegang/, 'lv-warn'], ['geen_antwoord', /bypass-kabel/, 'lv-warn']]) {
  const { ctx, page } = await newPage('expert');
  await page.goto(`${base}/index.html?mock=1&scripts=0&probe=${v}#functions?tab=coderen`);
  await page.waitForSelector('.fn', { timeout: 20000 * SLOW });
  await page.evaluate(() => fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ allow_write: true }) }));
  await page.selectOption('main .card select', '18da40f1');
  await page.fill('main input.inp.mono', 'f1a5');
  await page.click('main button:has-text("Blok lezen")');
  await page.waitForSelector('main button:has-text("Schrijfrecht testen")', { timeout: 6000 * SLOW });
  await page.click('main button:has-text("Schrijfrecht testen")');
  await page.click('.dlg .btns button:has-text("Ja, test nu")');
  const r = await page.waitForSelector('main .probe-v', { timeout: 6000 * SLOW }).then((e) => e.evaluate((x) => ({ cls: x.className, t: x.innerText })), () => null);
  ok(`probe verdict "${v}" is shown as ${cls} with its explanation`, !!r && r.cls.includes(cls) && re.test(r.t), JSON.stringify(r));
  if (v === 'geen_antwoord' && shots) { await scrollWs(page, 'main .probe'); await page.screenshot({ path: `${shots}/coderen-proef-geen-antwoord.png` }); }
  await ctx.close();
}

ok('no console or page errors', errors.filter((e) => !/Failed to load resource|WebSocket/.test(e)).length === 0, errors.slice(0, 5).join(' | '));
await browser.close();
process.exit(failed ? 1 : 0);
