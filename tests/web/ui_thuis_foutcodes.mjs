// M1/M8/M10/M11 of the samenvoegplan against the mock backend: one scan control, one "Kan ik rijden?", details folded on Thuis,
// the car card on Functies, Zelftests motor only in Expert, one garage-report button per place, Aankoopcontrole with the shared scan buttons.
// usage: node ui_thuis_foutcodes.mjs <base-url>      exit 0 = all pass, 77 = playwright-core missing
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
  const ctx = await browser.newContext({ viewport: { width: 1100, height: 900 } });
  await ctx.addInitScript((m) => { try { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); } catch { /* private mode */ } }, mode);
  const page = await ctx.newPage();
  let cur = '';
  page.on('pageerror', (e) => errors.push(`${mode} ${cur}: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`${mode} ${cur}: ${m.text()}`); });
  const go = async (hash, sel = 'main > .page') => {
    cur = hash;
    await page.goto('about:blank');
    await page.goto(`${base}/index.html?mock=1&scripts=0#${hash}`);
    await page.waitForSelector(sel, { timeout: 30000 });
    await page.waitForTimeout(900);
  };
  const text = () => page.evaluate(() => document.querySelector('main').innerText);
  const count = (re, t) => (t.match(re) || []).length;

  // ---- Thuis
  await go('home');
  let t = await text();
  const names = await page.$$eval('main button', (b) => b.map((x) => x.textContent.trim()));
  ok(`[${mode}] Thuis: exactly one "Scan" button`, names.filter((n) => n === 'Scan').length === 1, JSON.stringify(names));
  ok(`[${mode}] Thuis: no "Volledige scan" / "Start scan"`, !/Volledige scan|Start scan/.test(t));
  ok(`[${mode}] Thuis: "Diepe scan" ${mode === 'expert' ? 'is shown' : 'is behind "Meer scanopties"'}`, mode === 'expert' ? names.includes('Diepe scan') : !names.includes('Diepe scan') && names.includes('Meer scanopties'));
  ok(`[${mode}] Thuis: "Kan ik rijden?" is written once`, count(/Kan ik rijden\?/g, t) === 1, `n=${count(/Kan ik rijden\?/g, t)}`);
  ok(`[${mode}] Thuis: four tiles Accu, Motorlampje, Foutcodes, Modules`, ['Accu', 'Motorlampje', 'Foutcodes', 'Modules'].every((l) => new RegExp(`${l}\\n`).test(t)));
  ok(`[${mode}] Thuis: no tile "Alle details" and no car card`, !/Alle details/.test(t) && !/Wat AutoCAN over jouw/.test(t));
  const open = await page.getAttribute('#scan-details > .disc > button', 'aria-expanded');
  ok(`[${mode}] Thuis: "Details van de scan" is ${mode === 'expert' ? 'open' : 'closed'}`, open === (mode === 'expert' ? 'true' : 'false'), open);
  if (mode === 'eenvoudig') {
    await page.click('#scan-details > .disc > button');
    await page.waitForTimeout(300);
    t = await text();
    ok('[eenvoudig] Thuis: the details open on a click', /Voertuig/.test(t) && /Keuringstests/.test(t));
  }
  t = await text();
  const order = ['Voertuig', 'Accu', 'Keuringstests', 'Modules', 'Keuring', 'Geschiedenis', 'Rapport voor de garage'].map((l) => t.lastIndexOf(l));
  ok(`[${mode}] details come in the planned order`, order.every((p, i) => p >= 0 && (i === 0 || p > order[i - 1])), JSON.stringify(order));
  // The same battery value everywhere: tile, gauge in the details and the status bar (battery.js is the one source).
  const vals = await page.evaluate(() => {
    const num = (x) => (String(x || '').match(/\d+,\d/) || [null])[0];
    return { tile: num(document.querySelector('.tiles .tile .big')?.textContent), gauge: num(document.querySelector('#scan-details svg text')?.textContent),
      bar: num([...document.querySelectorAll('.strip .meta .item')].map((e) => e.textContent).find((x) => /\bV$/.test(x.trim()))) };
  });
  ok(`[${mode}] Thuis: tile, gauge and status bar show one battery value`, !!vals.tile && vals.tile === vals.gauge && (!vals.bar || vals.bar === vals.tile), JSON.stringify(vals));
  ok(`[${mode}] Thuis: one garage-report button`, (await page.$$('a:has-text("Rapport voor de garage")')).length === 1);
  ok(`[${mode}] Thuis: "Zelftests" only as "Zelftests motor" (never for the keuringstests)`, !/Zelftests van de auto/.test(t));

  // ---- the old address opens the details
  await go('overview');
  const o2 = await page.getAttribute('#scan-details > .disc > button', 'aria-expanded');
  ok(`[${mode}] #overview opens Thuis with the details open`, /^#?home/.test(await page.evaluate(() => location.hash.replace('#', ''))) && o2 === 'true', o2);

  // ---- Functies: the car card moved here
  await go('functions');
  t = await text();
  ok(`[${mode}] Functies: what AutoCAN knows is one line at the top, the details folded`, (await page.locator('#car-knowledge').count()) === 1 && /Wat weet AutoCAN over dit merk\?/.test(t) && t.indexOf('Wat weet AutoCAN over dit merk') < t.indexOf('Uitleg met bron, geen garantie'));

  // ---- Foutcodes
  await go('dtc', '.dtc-row');
  t = await text();
  ok(`[${mode}] Foutcodes: one "Kan ik rijden?" (no second "Kan ik doorrijden?")`, count(/Kan ik rijden\?/g, t) === 1 && !/Kan ik doorrijden/.test(t), `n=${count(/Kan ik rijden\?/g, t)}`);
  ok(`[${mode}] Foutcodes: the full card says what to check first`, /Kijk eerst na/i.test(t));
  await page.click('#garage-gap .disc-b');          // "Waarom ziet de garage meer dan ik?" is folded by default
  await page.waitForTimeout(300);
  t = await text();
  ok(`[${mode}] Foutcodes: the gateway is explained once (SgwNote)`, count(/beveiligde poort \(Security Gateway\)/g, t) === 1, `n=${count(/beveiligde poort \(Security Gateway\)/g, t)}`);
  const sec = await page.$('[data-section=zelftests]');
  ok(`[${mode}] Foutcodes: section "Zelftests motor" ${mode === 'expert' ? 'is there' : 'is absent'}`, mode === 'expert' ? !!sec : !sec);
  await page.click('.dtc-row >> nth=0');
  await page.waitForTimeout(800);
  t = await text();
  ok(`[${mode}] Foutcodes: the per-code advice is headed "Voor deze code"`, /voor deze code/i.test(t));
  await go('dtc?tab=zelftests', '.dtc-row');
  ok(`[${mode}] #dtc?tab=zelftests ${mode === 'expert' ? 'opens the section' : 'does not open Zelftests motor'}`, mode === 'expert' ? !!(await page.$('[data-section=zelftests] button:has-text("Zelftests motor lezen")')) : !(await page.$('[data-section=zelftests]')));

  // ---- Exporteren: the one garage-report button
  await go('export');
  ok(`[${mode}] Exporteren: has "Rapport voor de garage"`, (await page.$$('a:has-text("Rapport voor de garage")')).length === 1);

  // ---- Aankoopcontrole
  await go('buying');
  t = await text();
  const bn = await page.$$eval('main button', (b) => b.map((x) => x.textContent.trim()));
  ok(`[${mode}] Aankoopcontrole: "Diepe scan" button, no own scan name`, bn.includes('Diepe scan') && !/Volledige scan starten/.test(t));
  ok(`[${mode}] Aankoopcontrole: no "Vraag:" repeated per check`, !/Vraag:/.test(t));
  await ctx.close();
}

ok('no console or page errors', errors.length === 0, errors.slice(0, 5).join(' | '));
await browser.close();
process.exit(failed ? 1 : 0);
