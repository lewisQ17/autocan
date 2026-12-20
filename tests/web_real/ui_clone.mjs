// The REAL app (no --sim) connected over TCP to the simulated ELM327 (autocan.sim --elm-clone <profile>), driven in a real browser at
// phone width: connect through the Verbinden form, run the Verbindingsdokter, and read what it says about the adapter.
// usage: node ui_clone.mjs <base-url> <output-dir> <address host:port> <expect: kloon|onzeker|geen_tekens>   (exit 77 = no playwright-core)
import { createRequire } from 'module';
import { existsSync, mkdirSync } from 'fs';
import { join } from 'path';
import { until } from './until.mjs';

function loadPlaywright() {
  const roots = [process.env.PLAYWRIGHT_ROOT, process.cwd() + '/node_modules/', process.env.HOME + '/node_modules/'].filter(Boolean);
  for (const r of roots) { try { return createRequire(r.endsWith('/') ? r : r + '/')('playwright-core'); } catch { /* next */ } }
  return null;
}
const pw = loadPlaywright();
if (!pw) { console.log('SKIP playwright-core not found'); process.exit(77); }
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const [, , base, out, address, expect] = process.argv;
mkdirSync(out, { recursive: true });
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const page = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage();
page.setDefaultTimeout(90000);   // a loaded machine makes a click or a screenshot slow; the checks themselves are unchanged
const errors = [];
// "AudioContext … audio device": the Mac's sound output (alert beeps), not the app — seen when the audio device sleeps or changes
const noisy = /Failed to load resource|favicon|ERR_FAILED|status of 4\d\d|AudioContext encountered an error from the audio device/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
page.on('response', (r) => { if (new URL(r.url()).pathname.startsWith('/api/') && r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
await page.addInitScript(() => { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify('expert')); });
const shot = (n) => page.screenshot({ path: join(out, `${n}.png`), fullPage: true });
const body = () => page.evaluate(() => document.body.innerText);
try {
  // 1. connect through the form, like a person with a WiFi adapter would
  await page.goto(`${base}/#connect`);
  await page.waitForSelector('main > .page', { timeout: 20000 });
  const selects = page.locator('form select.inp');
  await selects.nth(0).selectOption('elm327');
  await selects.nth(1).selectOption('tcp');
  await page.locator('form input.inp[placeholder="192.168.0.10:35000"]').fill(address);
  await page.getByRole('button', { name: 'Verbind', exact: true }).click();
  await until(page, async () => (await (await fetch('/api/state')).json()).conn.state === 'connected', 60000);

  // 2. the doctor
  await page.goto(`${base}/#doctor`);
  await page.waitForSelector('main > .page', { timeout: 20000 });
  await page.getByRole('button', { name: /Start onderzoek|Opnieuw onderzoeken/ }).click();
  await page.getByText('Is de adapter echt?').first().waitFor({ timeout: 120000 });
  await page.getByText('Wat betekent dat voor jou?').first().waitFor({ timeout: 120000 });
  await shot(`doctor-${expect}`);
  const text = await body();
  const impactRow = (name) => page.locator('.li', { hasText: name }).filter({ hasText: /Werkt|Beperkt|Onbekend/ }).first().innerText();
  if (expect === 'kloon') {
    for (const t of ['Dit lijkt een goedkope namaak-adapter', 'Meldt ‘ELM327 v2.1’'.replace(/[‘’]/g, "'"), 'ATAMC', 'Probeer dit', 'Gebruik een kloon niet om te coderen']) {
      if (!text.includes(t)) throw new Error(`mist op het scherm: "${t}"`);
    }
    const coderen = await impactRow('Coderen (schrijven naar een module)');
    if (!/Beperkt/.test(coderen) || !/raden coderen met een kloon/.test(coderen)) throw new Error(`coderen-regel zegt niets over de kloon: ${coderen}`);
    const merk = await impactRow('Merkspecifieke waarden en modules');
    if (!/Beperkt/.test(merk)) throw new Error(`merkwaarden niet beperkt: ${merk}`);
    // plain words in Eenvoudig: no CAN jargon in the verdict card (the expert-only "Technische gegevens" card is allowed to have it)
  } else if (expect === 'onzeker') {
    if (text.includes('Dit lijkt een goedkope namaak-adapter')) throw new Error('een echte (v2.1) adapter is als kloon bestempeld');
    if (!text.includes('Onzeker: dit type wordt vaak nagebouwd')) throw new Error('de eerlijke "onzeker"-uitslag ontbreekt');
    if (text.includes('Waarschijnlijk een kloon')) throw new Error('een adapter zonder tegenspraak kreeg "Waarschijnlijk een kloon"');
    // the v2.1 banner alone is no proof either way (docs/research/wishes.md 2.3): the cautious coding tip may stay, the verdict must not
  } else if (expect === 'geen_tekens') {
    if (text.includes('namaak-adapter') && text.includes('Dit lijkt een goedkope')) throw new Error('een echte adapter is als kloon bestempeld');
    if (!text.includes('We zien geen tekenen van namaak')) throw new Error('"geen tekenen van namaak" ontbreekt');
    if (text.includes('Gebruik een kloon niet om te coderen')) throw new Error('kloon-advies bij een echte stekker');
    const coderen = await impactRow('Coderen (schrijven naar een module)');
    if (/raden coderen met een kloon/.test(coderen)) throw new Error(`coderen-regel waarschuwt voor kloon: ${coderen}`);
  } else throw new Error(`onbekende verwachting ${expect}`);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  if (overflow > 0) errors.push(`horizontale scroll ${overflow}px`);
} catch (e) {
  await shot('fout').catch(() => {});
  errors.push(`flow: ${e.message}`);
}
await browser.close();
console.log(errors.length ? `FOUT\n${errors.join('\n')}` : 'OK');
process.exit(errors.length ? 1 : 0);
