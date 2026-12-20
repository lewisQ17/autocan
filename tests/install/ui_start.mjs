// The first-run path in the REAL app (python -m autocan, no --sim) at phone width, as someone with no knowledge of cars and no Alfa sees it:
// the guide on Thuis and Verbinden (plug, how to connect per connection type with a drawing, phone), the tour, and NOWHERE a simulator.
// usage: node ui_start.mjs <base-url> <output-dir> [dev]     (exit 77 = no playwright-core; "dev" = the app was started with AUTOCAN_DEV=1)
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
const [, , base, out, mode] = process.argv;
const dev = mode === 'dev';
setTimeout(() => { console.log('FOUT watchdog: de browsertest duurde langer dan 4 minuten'); process.exit(2); }, 240000).unref();
mkdirSync(out, { recursive: true });
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
const page = await ctx.newPage();
const errors = [];
const noisy = /Failed to load resource|favicon|ERR_FAILED|status of 4\d\d/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
page.on('response', (r) => { if (new URL(r.url()).pathname.startsWith('/api/') && r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
const shot = (n) => page.screenshot({ path: join(out, `${n}.png`), fullPage: true });
const body = () => page.evaluate(() => document.body.innerText);
const fail = (m) => { throw new Error(m); };
const SIM = /simulator|simulatie|demo-auto|gesimuleerd|virtuele auto|nagebootst/i;
const noSim = async (where) => { const t = await body(); const m = t.match(SIM); if (m) fail(`${where}: toont "${m[0]}" aan een gewone gebruiker`); };
const noWide = async (where) => { const w = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth); if (w > 1) fail(`${where}: horizontaal scrollen op 390 px (${w} px te breed)`); };
try {
  // 1. first start, tour not done yet: the tour must not talk about a simulation
  await page.goto(`${base}/#home`);
  await page.waitForSelector('main > .page', { timeout: 20000 });
  await page.getByText('Eerst verbinden').first().waitFor({ timeout: 10000 }).catch(() => {});
  const seen = [];
  for (let i = 0; i < 8; i++) {
    const sheet = page.locator('.tour');
    if (!(await sheet.count())) break;
    seen.push(await sheet.innerText());
    if (i === 1) await shot('0-rondleiding-verbinden');
    const next = page.getByRole('button', { name: /Volgende|Klaar/ });
    await next.click();
    await page.waitForTimeout(150);
  }
  if (seen.length < 5) fail(`de rondleiding had ${seen.length} stappen`);
  if (SIM.test(seen.join('\n'))) fail('de rondleiding noemt een simulatie');
  if (!seen.some((t) => /Daar staat in stappen/.test(t))) fail('de rondleiding verwijst niet naar de stappen op Verbinden');

  // The guide on Verbinden is a fold: open by itself only when the search found nothing; open it when it is still closed.
  const openGuide = async () => {
    const summary = page.getByRole('button', { name: /Nieuw hier\? Zo begin je/ });
    await summary.waitFor({ timeout: 15000 });
    // The fold re-mounts (and may open by itself) when the adapter search finishes. Clicking before that races with it: the
    // click can land just after the fold opened and close it again (seen under load in the full suite). So wait for the
    // search result first ("Gezocht om …"), then click only while it is still closed.
    await page.getByText(/Gezocht om/).first().waitFor({ timeout: 20000 }).catch(() => {});
    for (let i = 0; i < 3 && !(await page.locator('#start-guide').count()); i++) {
      await summary.click();
      await page.waitForTimeout(400);
    }
    await page.waitForSelector('#start-guide', { timeout: 15000 });
  };
  // 2. Thuis has no copy of the guide (one verdict with a button to Verbinden); Verbinden shows the guide for someone who has not connected a car
  await page.goto(`${base}/#home`);
  await page.waitForSelector('main > .page', { timeout: 15000 });
  await page.waitForTimeout(500);
  if (await page.locator('#start-guide').count()) fail('Thuis toont de startgids; die staat alleen op Verbinden');
  if (!(await body()).includes('Naar Verbinden')) fail('Thuis mist de knop naar Verbinden');
  await page.goto(`${base}/#connect`);
  await openGuide();
  let text = await body();
  await shot('1-thuis');
  for (const w of ['Nieuw hier? Zo begin je', 'Zoek de poort in je auto', 'Koop een passende adapter', 'Sluit de adapter aan op je computer', 'Kijk wat je auto zegt', 'Liever op je telefoon meekijken?', 'start-telefoon']) {
    if (!text.includes(w)) fail(`Thuis mist "${w}"`);
  }
  // With developer tools the simulated cars (an Alfa among them) are listed once the search is done; the guide itself must still
  // be brand-neutral. For a normal user the whole page is checked.
  const alfaScope = dev ? await page.locator('#start-guide').innerText() : text;
  if (/Alfa|Giulia|Stelvio|FCA/.test(alfaScope)) fail('Thuis (eerste keer) noemt een Alfa; het hoort voor elk merk te zijn');
  if (/\bUDS\b|\bDBC\b|\bPID\b|\bCAN-bus\b|\bECU\b|11-bit|29-bit/.test(text)) fail('de eerste-keer-stappen bevatten vaktaal');
  if (!dev) await noSim('Thuis');      // with developer tools the Demo-auto group is meant to be there (checked in step 4)
  await noWide('Thuis');
  const svgs = await page.locator('#start-guide svg[role="img"]').count();
  if (svgs < 2) fail(`er hoorden minstens 2 tekeningen te zijn, gevonden: ${svgs}`);
  for (const [label, needle] of [['Met kabel', 'kabel in je computer|Steek het andere uiteinde'], ['Bluetooth', 'Bluetooth-instellingen'], ['Wifi', 'eigen wifi-netwerk']]) {
    await page.locator('#start-guide .seg').getByRole('button', { name: label }).click();
    const t = await page.locator('#start-guide').innerText();
    if (!new RegExp(needle).test(t)) fail(`de stappen voor "${label}" tonen "${needle}" niet`);
    const alt = await page.locator('#start-guide svg[role="img"]').nth(1).getAttribute('aria-label');
    if (!alt || !alt.toLowerCase().includes(label === 'Met kabel' ? 'kabel' : label.toLowerCase())) fail(`de tekening bij "${label}" heeft een verkeerde beschrijving: ${alt}`);
    await shot(`2-${label.replace(/\W/g, '')}`);
  }
  // the choice is remembered
  await page.reload();
  await openGuide();
  if ((await page.locator('#start-guide .seg button[aria-pressed="true"]').innerText()).trim() !== 'Wifi') fail('de gekozen verbindingsmanier werd niet onthouden');

  // 3. the link to the advice card ends on the card
  await page.getByRole('link', { name: 'Welke adapter past bij mij?' }).click();
  await page.waitForSelector('#adapter-advice', { timeout: 15000 });
  await shot('3-advieskaart');

  // 4. Verbinden: the same guide, no simulator group, plain empty state
  await page.goto(`${base}/#connect`);
  await openGuide();
  await page.getByRole('heading', { name: 'Gevonden adapters' }).waitFor({ timeout: 15000 });
  await page.waitForFunction(() => !document.body.innerText.includes('Poorten, Bluetooth en CAN-adapters doorzoeken'), null, { timeout: 40000 });
  text = await body();
  await shot('4-verbinden');
  if (dev) {
    if (!text.includes('Demo-auto (geen echte auto nodig)')) fail('met AUTOCAN_DEV=1 hoort de ontwikkelaarsgroep er wel te zijn');
  } else {
    await noSim('Verbinden');
    const adCards = await page.locator('.ad').allInnerTexts();
    if (adCards.some((t) => SIM.test(t))) fail('een adapterkaart noemt een simulatie');
  }
  await noWide('Verbinden');

  // 5. Expert mode: the guide is a closed fold, the manual form has no simulator kind
  await page.evaluate(() => localStorage.setItem('autocan.mode', JSON.stringify('expert')));
  await page.reload();
  await page.waitForSelector('main > .page', { timeout: 20000 });
  await page.getByText('Handmatig verbinden').waitFor({ timeout: 15000 });
  if (await page.locator('#start-guide').count()) fail('in Expert hoort de gids dicht te zijn');
  const kinds = await page.locator('form select.inp').first().innerText();
  if (dev ? !/Simulator/.test(kinds) : /Simulator/.test(kinds)) fail(`soorten adapter in Expert: ${JSON.stringify(kinds)}`);
  await page.getByRole('button', { name: /Hoe sluit ik een adapter aan/ }).click();
  await page.waitForSelector('#start-guide', { timeout: 5000 });
  await shot('5-expert');
  if (!dev) await noSim('Verbinden (Expert)');
  await page.evaluate(() => localStorage.setItem('autocan.mode', JSON.stringify('eenvoudig')));

  // 6. status bar and the pages a first-time user reaches never say simulation
  if (!dev) for (const r of ['home', 'dtc', 'doctor', 'settings', 'woorden']) { await page.goto(`${base}/#${r}`); await page.waitForSelector('main > .page', { timeout: 15000 }); await page.waitForTimeout(300); await noSim(r); }

  if (errors.length) fail('fouten in de browser:\n' + errors.join('\n'));
  console.log(`rondleiding ${seen.length} stappen, ${svgs} tekeningen, drie verbindingsmanieren, geen simulatie${dev ? ' (ontwikkelaarsmodus gecontroleerd)' : ''}`);
  console.log('OK');
} catch (e) {
  await shot('fout').catch(() => {});
  console.log('FOUT ' + e.message);
  process.exitCode = 1;
} finally {
  await browser.close();
}
