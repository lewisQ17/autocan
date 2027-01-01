// Scripts screen (Meldingen, Bibliotheek, Eigen scripts, Uitgevoerd) and Mijn scherm / Alle waarden: what moved where, in both modes.
// usage: node ui_scripts_dash.mjs <base-url>      Exits 0 when everything passes; exit 77 when playwright-core is missing.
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
const SLOW = Number(process.env.E2E_SLOW || 3);
let failed = 0;
const ok = (name, cond, extra = '') => { console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${extra ? ' - ' + extra : ''}`); if (!cond) failed++; };

const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const errors = [];
const BATT_WORDS = ['Goed', 'Let op', 'Te laag of te hoog', 'Geen oordeel'];

for (const mode of ['eenvoudig', 'expert']) {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
  await ctx.addInitScript((m) => { try { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); } catch { /* private mode */ } }, mode);
  const page = await ctx.newPage();
  let cur = '';
  page.on('pageerror', (e) => errors.push(`${mode} ${cur}: pageerror ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`${mode} ${cur}: console ${m.text()}`); });
  const go = async (hash) => {
    await page.goto('about:blank');
    await page.goto(`${base}/index.html?mock=1&scripts=0#${hash}`);
    await page.waitForSelector('main > .page', { timeout: 20000 * SLOW });
    await page.waitForTimeout(400);
  };
  const text = () => page.evaluate(() => document.body.innerText);
  const waitText = (re, ms = 8000 * SLOW) => page.waitForFunction((s) => new RegExp(s).test(document.body.innerText), re.source, { timeout: ms }).then(() => true, () => false);

  // ---- Eigen scripts: no example gallery, no second log, a way to the library
  cur = 'eigen';
  await go('scripts?tab=eigen');
  let t = await text();
  ok(`[${mode}] Eigen scripts: title`, /Eigen scripts/.test(t));
  ok(`[${mode}] Eigen scripts: no example gallery and no second log`, !/Gebruik dit voorbeeld/.test(t) && !/Laatste acties van je scripts/.test(t));
  ok(`[${mode}] Eigen scripts: "Begin vanuit de bibliotheek" goes to the Bibliotheek`, await page.locator('a#from-library').getAttribute('href') === '#scripts?tab=bibliotheek');
  await page.click('a#from-library');
  ok(`[${mode}] ... and opens the Bibliotheek tab`, await page.waitForFunction(() => /tab=bibliotheek/.test(location.hash), null, { timeout: 5000 }).then(() => true, () => false));
  ok(`[${mode}] the word "Regels" is not used as a screen name`, !/\bRegels\b/.test(await text()));

  // ---- Bibliotheek: pack names equal category names; one "fits" line per card
  cur = 'bibliotheek';
  await go('scripts?tab=bibliotheek');
  await waitText(/Scriptpakketten in één tik/);
  t = await text();
  const titles = await page.locator('main section.card h2, main section.card h3, main .card-h .t, main .card .ct').allInnerTexts().catch(() => []);
  for (const bad of ['Accu bewaken', 'Zuinig rijden', 'Opname bij problemen', 'Circuit en plezier', 'Track en fun', 'Opnames en logboek']) ok(`[${mode}] Bibliotheek: no "${bad}"`, !t.includes(bad));
  ok(`[${mode}] Bibliotheek: pack "Circuit en sprint" and the category share the name`, (t.match(/Circuit en sprint/g) || []).length >= 2, `${(t.match(/Circuit en sprint/g) || []).length}x`);
  ok(`[${mode}] Bibliotheek: pack "Opnames" and the category share the name`, (t.match(/\bOpnames\b/g) || []).length >= 2);
  const dup = await page.evaluate(() => [...document.querySelectorAll('[data-script]')].filter((el) => /Past bij je auto/.test(el.innerText) && /Past bij jouw auto/.test(el.innerText)).length);
  ok(`[${mode}] Bibliotheek: no card says "Past bij je auto" and "Past bij jouw auto"`, dup === 0, `${dup} cards`);
  ok(`[${mode}] Bibliotheek: the badge "Past bij je auto" is still there`, /Past bij je auto/.test(t));

  // ---- Meldingen: link to the library examples
  cur = 'meldingen';
  await go('scripts?tab=meldingen');
  await waitText(/Jouw meldingen/);
  ok(`[${mode}] Meldingen: "Meer voorbeelden in de Bibliotheek"`, await page.locator('a#more-examples').getAttribute('href') === '#scripts?tab=bibliotheek');
  ok(`[${mode}] Meldingen: the five examples are still there`, /Koelvloeistof warm/.test(await text()) && /Brandstofpeil laag/.test(await text()));

  // ---- Uitgevoerd: both logs in one place
  cur = 'uitgevoerd';
  await go('scripts?tab=uitgevoerd');
  t = await text();
  ok(`[${mode}] Uitgevoerd: alerts and script log together`, /Laatste meldingen/.test(t) && /Laatste acties van je scripts/.test(t));

  // ---- Alle waarden (tab of Mijn scherm)
  cur = 'waarden';
  await go('live');
  ok(`[${mode}] #live lands on Mijn scherm > Alle waarden`, await page.evaluate(() => /^#dash\?tab=waarden/.test(location.hash)));
  ok(`[${mode}] Alle waarden: title and the one line about where values are chosen`, await waitText(/Alle waarden/) && /De waarden die je auto nu doorgeeft, met uitleg/.test(await text()));
  t = await text();
  ok(`[${mode}] Alle waarden: no value picker and no meters`, !/Waarden \(\d+\)/.test(t) && !/Als meter tonen/.test(t) && (await page.locator('.gauges').count()) === 0);
  ok(`[${mode}] Alle waarden: probe and Autopakketten are only on Ontdekken`, !/Wat antwoordt mijn auto echt/.test(t) && !/Autopakketten/.test(t));
  ok(`[${mode}] Alle waarden: link "Onderzoek mijn auto" goes to Ontdekken`, await page.locator('a#probe-link').getAttribute('href') === '#discover');
  ok(`[${mode}] Alle waarden: values arrive without pressing Start`, await waitText(/\d+ waarden · tik voor uitleg/));
  if (mode === 'eenvoudig') {
    ok('[eenvoudig] Alle waarden: the refresh rate is in the (i) help with where to change it, no extra line and no choice here',
      (await page.locator('#live-rate').count()) === 0 && (await page.locator('select[aria-label=Interval]').count()) === 0
      && await (async () => { await page.click('#waarden-uitleg button.help-link'); const ok = await waitText(/\d+× per seconde aan de auto; dat stel je in bij Instellingen/); await page.click('.sheet button:has-text("Begrepen")'); return ok; })());
  } else {
    ok('[expert] Alle waarden: the refresh choice is here', (await page.locator('select[aria-label=Interval]').count()) === 1);
    await page.selectOption('select[aria-label=Interval]', '500');
    await page.waitForFunction(() => document.querySelector('select[aria-label=Interval]').value === '500', null, { timeout: 8000 });
    await page.evaluate(() => { location.hash = 'settings'; });          // in the app, not a new page load: the demo backend keeps its state only while the page lives
    await page.waitForTimeout(800);
    const val = await page.evaluate(() => { const s = [...document.querySelectorAll('select')].find((x) => [...x.options].some((o) => /500 ms/.test(o.textContent))); return s ? s.value : null; });
    ok('[expert] ... and it is the same setting as in Instellingen (one refresh setting)', val === '500', `settings shows ${val}`);
  }

  // ---- one battery text: row in Alle waarden, tile on Mijn scherm, status bar
  cur = 'accu';
  await go('dash?tab=waarden');
  await waitText(/\d+ waarden · tik voor uitleg/);
  await page.waitForTimeout(1200);
  const row = await page.evaluate((words) => {
    const r = [...document.querySelectorAll('.lv-row')].find((x) => /^Accu\b/.test(x.innerText.trim()));
    if (!r) return null;
    const verdict = r.querySelector('.verdict');
    const m = /(\d+[.,]\d)\s*V/.exec(r.innerText);
    return { verdict: verdict ? verdict.textContent.trim() : '', value: m ? m[1] : null, words };
  }, BATT_WORDS);
  ok(`[${mode}] Alle waarden: the battery row is called "Accu" with a battery word`, !!row && BATT_WORDS.includes(row.verdict), JSON.stringify(row));
  ok(`[${mode}] Alle waarden: nothing is called "Spanning regeleenheid" or "Accuspanning"`, !/Spanning regeleenheid|Accuspanning/.test(await text()));
  const bar = await page.evaluate(() => { const i = document.querySelector('.b-stat [data-seg="accu"]'); /* v6 shell: the status bar at the bottom */ return i ? { title: i.getAttribute('title'), v: (i.querySelector('.num') || {}).textContent } : null; });
  ok(`[${mode}] status bar says the same battery level text`, !!bar && !!row && new RegExp(`^Accu: ${row.verdict}`).test(bar.title), JSON.stringify([bar, row]));
  // both read in one go, and again when a new value has just reached only one of the two
  const pair = () => page.evaluate(() => {
    const r = [...document.querySelectorAll('.lv-row')].find((x) => /^Accu\b/.test(x.innerText.trim())), i = document.querySelector('.b-stat [data-seg="accu"] .num');
    return [((i && i.textContent) || '').replace(/\s*V$/, ''), (/(\d+[.,]\d)\s*V/.exec(r ? r.innerText : '') || [])[1]];
  });
  let both = await pair();
  for (let n = 0; n < 8 && both[0] !== both[1]; n++) { await page.waitForTimeout(150); both = await pair(); }
  ok(`[${mode}] status bar and list show the same battery value`, !!both[0] && both[0] === both[1], JSON.stringify(both));
  await go('dash?tab=scherm');
  await page.waitForTimeout(1500);
  const tile = await page.evaluate(() => {
    const el = [...document.querySelectorAll('.dtile')].find((x) => /^Accu\b/.test(x.innerText.trim()));
    if (!el) return null;
    const v = el.querySelector('.verdict');
    const m = /(\d+[.,]\d)/.exec(el.innerText);
    return { verdict: v ? v.textContent.trim() : '', value: m ? m[1] : null };
  });
  ok(`[${mode}] Mijn scherm: the battery tile is "Accu" with the same level text`, !!tile && BATT_WORDS.includes(tile.verdict) && (!row || tile.verdict === row.verdict), JSON.stringify([tile, row]));
  ok(`[${mode}] Mijn scherm: no "Ziet er normaal uit" on the battery tile`, !!tile && tile.verdict !== 'Ziet er normaal uit');

  // ---- Ontdekken keeps the probe (and the car packs in Expert)
  cur = 'discover';
  await go('discover');
  await waitText(/Wat antwoordt mijn auto echt/);
  t = await text();
  ok(`[${mode}] Ontdekken: "Wat antwoordt mijn auto echt?" is here`, /Wat antwoordt mijn auto echt/.test(t));
  ok(`[${mode}] Ontdekken: Autopakketten ${mode === 'expert' ? 'shown' : 'not shown'}`, /Autopakketten/.test(t) === (mode === 'expert'));
  await ctx.close();
}
await browser.close();
if (errors.length) { const uniq = [...new Set(errors)]; console.log(`FAIL console/page errors (${uniq.length})`); uniq.slice(0, 12).forEach((e) => console.log('  ' + e)); failed++; }
else ok('no console or page errors', true);
console.log(failed ? `\n${failed} FAILED` : '\nALL PASSED');
process.exit(failed ? 1 : 0);
