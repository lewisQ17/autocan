// Verifies the UI-FEATURES screens in the demo backend at phone and desktop width: no page errors, no horizontal page scroll,
// the screens render their core content. Screenshots go to <output-dir> for eyeballing.
// usage: node ui_features.mjs <base-url> <output-dir>   (exit 77 = playwright-core not available)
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
const page = await browser.newPage();
page.setDefaultTimeout(90000);   // a loaded machine makes a click or a screenshot slow; the checks themselves are unchanged
const errors = [];
const noisy = /Failed to load resource|favicon/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });

const has = (txt) => page.waitForFunction((t) => document.body.innerText.includes(t), txt, { timeout: 15000 });
const SCREENS = [
  ['agents', async () => { await has('Wat mogen agents?'); await has('Alleen kijken'); await has('Wacht op jou'); }],
  ['discover', async () => { await has('Dit konden we al lezen'); await has('Druk iets in'); await has('Alles wat we zien'); }],
  ['library', async () => { await has('Past bij je auto'); await has('Past niet bij je auto'); }],
  ['functions', async () => { await has('Comfortramen met de sleutel'); await has('Weten we nog niet'); }],
  ['garage', async () => { await has('Olie en filter'); await has('Te laat'); }],
  ['export', async () => { await has('Wat wil je meenemen?'); }],
  ['doctor', async () => { await has('Onderzoek starten'); }],
  ['dtc', async () => { await has('Kan ik rijden?'); }],
  ['live', async () => { await has('Waarden van de fabrikant'); }],
  ['connect', async () => { await has('Adapter testen'); }],
  ['settings', async () => { await has('Agents'); await has('Koppelingen'); await has('Op je telefoon gebruiken'); }],
  ['trips', async () => { await page.waitForSelector('.trip-score'); }],
];

let failed = 0;
const fail = (msg) => { failed++; console.log(`FAIL ${msg}`); };

for (const [prefix, w, h] of [['phone', 390, 844], ['desktop', 1366, 900]]) {
  await page.setViewportSize({ width: w, height: h });
  for (const mode of ['eenvoudig', 'expert']) {
    for (const [id, check] of SCREENS) {
      await page.goto(`${base}/index.html?mock=1#${id}`);
      await page.evaluate((m) => { localStorage.clear(); localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); }, mode);
      await page.reload();
      const before = errors.length;
      try {
        await page.waitForSelector('main > .page', { timeout: 20000 });
        await check();
        await page.waitForTimeout(250);
      } catch (e) { fail(`${prefix}/${mode}/${id}: ${e.message.split('\n')[0]}`); }
      const ov = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      if (ov > 1) fail(`${prefix}/${mode}/${id}: horizontal scroll ${ov}px`);
      if (mode === 'eenvoudig' || ['discover', 'functions', 'live', 'agents'].includes(id)) await page.screenshot({ path: join(out, `${prefix}-${mode}-${id}.png`), fullPage: true });
      if (errors.length > before) fail(`${prefix}/${mode}/${id}: ${errors.slice(before).join(' | ')}`);
      console.log(`ok ${prefix}/${mode}/${id} overflow=${ov}`);
    }
  }
}

// Flows
await page.setViewportSize({ width: 390, height: 844 });
const open = async (id, mode = 'eenvoudig') => {
  await page.goto(`${base}/index.html?mock=1#${id}`);
  await page.evaluate((m) => { localStorage.clear(); localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); }, mode);
  await page.reload();
  await page.waitForSelector('main > .page');
};
async function flow(name, fn) {
  try { await fn(); console.log(`ok flow ${name}`); } catch (e) { fail(`flow ${name}: ${e.message.split('\n')[0]}`); }
}
await flow('agents: raising to level 4 asks first, token shows once', async () => {
  await open('agents');
  await has('Wat mogen agents?');
  await page.click('label:has-text("Ook instellingen wijzigen")');
  await page.waitForSelector('.dlg');
  await page.click('.dlg .btns button:has-text("Annuleren")');
  await page.waitForSelector('input[name="agent-level"]:nth-of-type(1)');
  const checked = await page.$eval('label:has-text("Alleen kijken") input', (e) => e.checked);
  if (!checked) throw new Error('niveau veranderde zonder bevestiging');
  await page.fill('input[placeholder^="Bv. assistent"]', 'testprogramma');
  await page.click('button:has-text("Maak sleutel")');
  await has('maar één keer');
  await has('demo_');
});
await flow('functions: safety item asks an extra confirmation, a tool-only item says why', async () => {
  // v3.1 demo backend (web/mock_v31_a.js): the driver-assistance item is safety relevant, the parking sensors are tool-only
  await open('functions');
  await has('Filepiloot, snelwegpiloot');
  await page.click('.dtc-row:has-text("Filepiloot, snelwegpiloot")');
  await has('Raakt je veiligheid');
  await page.selectOption('.dtc-body select.inp', { index: 4 });
  await page.fill('.dtc-body input.inp', 'f1a5');
  await page.click('button:has-text("Maak een plan")');
  await page.waitForSelector('.dlg');
  await has('Dit raakt je veiligheid');
  const disabled = await page.$eval('.dlg .btns .btn.danger', (b) => b.disabled);
  if (!disabled) throw new Error('bevestigen kan zonder vinkje');
  await page.check('.dlg input[type=checkbox]');
  const enabled = await page.$eval('.dlg .btns .btn.danger', (b) => !b.disabled);
  if (!enabled) throw new Error('bevestigen blijft uit na het vinkje');
  await page.click('.dlg .btns .btn.ghost');
  await page.click('.dtc-row:has-text("Parkeersensoren vooraan")');
  await has('AutoCAN schrijft dit niet zelf');
});
await flow('functions: confirmed block gives a checklist, nothing is written yet', async () => {
  await open('functions');
  await has('Comfortramen met de sleutel');
  await page.click('button:has-text("Zoek mijn instellingen")');
  await has('denkt dit blok gevonden');
  await page.click('button:has-text("Dit klopt, bevestigen")');
  await page.waitForSelector('.dlg');
  await page.check('.dlg input[type=checkbox]');
  await page.click('.dlg .btns .btn.primary');
  await has('Door jou bevestigd');
  await page.click('.dtc-row:has-text("Spiegels automatisch")');
  await page.click('button:has-text("Aanzetten")');
  await has('Controle voor je begint');
  await has('Los eerst op');                      // 'Schrijven' is off in Instellingen: AutoCAN says what to fix and writes nothing
  await has('Staat uit');
});
await flow('functions: paste proxi dump', async () => {
  await open('functions');
  await page.fill('textarea', '4F 55 54 50');
  await page.click('button:has-text("Lees uit")');
  await has('bytes gelezen');
  await has('Ruiten met de sleutel');
  await page.screenshot({ path: join(out, 'flow-proxi.png'), fullPage: true });
});
await flow('discover: name a field and claim a change', async () => {
  await open('discover');
  await page.click('.dtc-row:has-text("Snelheid en stuur")');
  await page.click('.li.btnlike:has-text("Snelheid (demo)")');
  await page.waitForSelector('.dlg');
  await page.fill('.dlg input', 'mijn snelheid');
  await page.click('.dlg .btns .btn.primary');
  await has('Naam bewaard');
  await page.waitForSelector('button:has-text("Dit was ik")', { timeout: 15000 });
});
await flow('library: install and filter', async () => {
  await open('library');
  await has('Waarschuw bij koude motor');
  await page.fill('input[type="search"], .search input', 'koude motor');
  await page.click('.lib-row:has-text("Waarschuw bij koude motor") .lib-head');
  await page.click('.lib-row:has-text("Waarschuw bij koude motor") button:has-text("Installeren")');
  await has('Geladen, staat uit');
  await page.fill('input[type="search"], .search input', '');
  await page.click('.seg button:has-text("Passend")');
  await page.waitForFunction(() => !document.body.innerText.includes('Ramen dicht bij regen'));
});
await flow('doctor: runs and shows the verdict', async () => {
  await open('doctor');
  await page.click('button:has-text("Start onderzoek")');
  await has('Dit lijkt een goedkope namaak-adapter');
  await has('Probeer dit');
  await page.screenshot({ path: join(out, 'flow-doctor.png'), fullPage: true });
});
await flow('garage: add a car and maintenance', async () => {
  await open('garage');
  await page.click('button:has-text("Auto toevoegen")');
  await page.fill('.dlg input', 'Testwagen');
  await page.click('.dlg .btns .btn.primary');
  await has('Testwagen');
});
await flow('trips: route svg and gpx', async () => {
  await open('trips');
  await page.waitForSelector('.trip-score');
  await page.click('.li.btnlike');
  await page.waitForSelector('svg[aria-label^="Route van deze rit"]');
  const d = await page.$eval('svg[aria-label^="Route van deze rit"] path', (p) => p.getAttribute('d'));
  if (!d || d.length < 40 || /NaN/.test(d)) throw new Error('lege of ongeldige route');
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click('button:has-text("GPX")')]);
  if (!/\.gpx$/.test(dl.suggestedFilename())) throw new Error('geen gpx-bestand');
  await page.screenshot({ path: join(out, 'flow-trip.png'), fullPage: true });
});
await flow('dtc: per-code advice with cause vs consequence', async () => {
  await open('dtc');
  await page.waitForSelector('.dtc-row');
  await page.click('.dtc-row >> nth=0');
  await page.waitForFunction(() => /voor deze code/i.test(document.body.innerText), null, { timeout: 15000 });   // the h4 is set in capitals by the stylesheet
  await page.waitForFunction(() => document.querySelectorAll('.dtc-body h4').length > 0);
  await page.screenshot({ path: join(out, 'flow-dtc.png'), fullPage: true });
});
await flow('live: bookmark toast', async () => {
  await open('live');
  await page.click('button:has-text("Markeer")');
  await has('Moment gemarkeerd');
});
await flow('settings: no AI settings remain', async () => {
  await open('settings');
  await has('Koppelingen');
  const t = await page.evaluate(() => document.body.innerText);
  if (/\bAI\b|AI-assistent|Aanbieder/.test(t)) throw new Error('AI-instellingen staan er nog');
});

await browser.close();
console.log(failed ? `FAILED ${failed}` : 'ALL OK');
process.exit(failed ? 1 : 0);
