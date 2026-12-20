// G3, B3 and 2.4/3.1 (1) in the REAL app: the app connects to the simulated Giulia as a diesel or as a petrol car (adapter options), reads
// the car (scan), and Live shows the roetfilter card with DPF values and verdicts for the diesel and NOTHING of it for the petrol car.
// Also counts how many live values get "ziet er normaal uit" / "afwijkend" / "zonder oordeel" (printed for the report).
// usage: node ui_diesel.mjs <base-url> <output-dir> <diesel|benzine> <json list of PIDs>   (exit 77 = no playwright-core)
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
const [, , base, out, fuel, pidJson] = process.argv;
const pidList = JSON.parse(pidJson);
setTimeout(() => { console.log('FOUT watchdog: de browsertest duurde langer dan 10 minuten'); process.exit(2); }, 600000).unref();
mkdirSync(out, { recursive: true });
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const page = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage();
const errors = [];
// "AudioContext … audio device": the Mac's sound output (alert beeps), not the app — seen when the audio device sleeps or changes
const noisy = /Failed to load resource|favicon|ERR_FAILED|status of 4\d\d|AudioContext encountered an error from the audio device/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
page.on('response', (r) => { if (new URL(r.url()).pathname.startsWith('/api/') && r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
// a screenshot is evidence, not an assertion: on a busy machine Chrome can stall on a full-page capture, which must not fail the run
const shot = (n) => page.screenshot({ path: join(out, `${n}.png`), fullPage: true, timeout: 90000 }).catch((e) => console.log(`(screenshot ${n} mislukt: ${String(e.message).split('\n')[0]})`));
const body = () => page.evaluate(() => document.body.innerText);
const api = (path, method = 'GET', b) => page.evaluate(async ([p, m, bb]) => {
  const r = await fetch(p, { method: m, headers: { 'Content-Type': 'application/json' }, body: bb === undefined ? undefined : JSON.stringify(bb) });
  return r.json().catch(() => null);
}, [path, method, b]);
try {
  await page.addInitScript(() => { localStorage.setItem('autocan.tourDone', 'true'); });
  await page.goto(`${base}/#connect`);
  await page.waitForSelector('main > .page', { timeout: 20000 });
  // connect the simulated car as diesel or petrol (adapter options; the Verbinden screen has an "extra options" field for this)
  await page.evaluate(() => localStorage.setItem('autocan.mode', JSON.stringify('expert')));
  await page.reload();
  await page.waitForSelector('main > .page', { timeout: 20000 });
  const selects = page.locator('form select.inp');
  await selects.nth(0).selectOption('simulator');
  await selects.nth(1).selectOption('virtual');
  await page.locator('form input.inp[placeholder*="giulia"]').fill('giulia');
  await page.locator('form input.inp[placeholder*="ble_service"]').fill(JSON.stringify({ alles: true, v3: true, diesel: fuel === 'diesel' }));
  // the button of the manual form: the list of found adapters has "Verbind" buttons too (they appear sooner when the Bluetooth scan is quick)
  await page.locator('form').getByRole('button', { name: 'Verbind', exact: true }).click();
  await until(page, async () => (await (await fetch('/api/state')).json()).conn.state === 'connected', 60000);
  await page.evaluate(() => localStorage.setItem('autocan.mode', JSON.stringify('eenvoudig')));

  // read the car so the app knows the fuel (from the car's own answer, PID 51)
  await api('/api/scan', 'POST', {});
  await until(page, async () => (await (await fetch('/api/state')).json()).jobs.some((j) => j.kind === 'scan' && j.state === 'done'), 150000);
  for (let i = 0; i < 40; i += 1) {
    const p = await api('/api/vehicle/profile');
    if (p && p.fuel) break;
    await page.waitForTimeout(1000);
  }
  const profile = await api('/api/vehicle/profile');
  const want = fuel === 'diesel' ? 'diesel' : 'benzine';
  if (profile.fuel !== want) throw new Error(`profiel zegt brandstof ${profile.fuel}, verwacht ${want}`);

  await api('/api/live', 'POST', { pids: pidList, interval_ms: 250 });
  await page.goto(`${base}/#live`);
  await page.reload();
  await page.waitForSelector('main > .page', { timeout: 20000 });
  await page.waitForFunction(() => /\d+ waarden · tik voor uitleg/.test(document.body.innerText), null, { timeout: 60000 });
  await page.waitForTimeout(12000);                                              // let the situation (engine running, warm?) settle
  const text = await body();
  const tally = (text.match(/[^\n]*zien? er normaal uit[^\n]*/) || [''])[0];
  const rows = await page.locator('#verdict-tally').innerText();
  const count = async (label) => page.locator('.verdict', { hasText: label }).count();
  const normaal = await count('Ziet er normaal uit');
  const afwijkend = await count('Afwijkend');
  const onbekend = await count('Geen ') ;
  const nValues = (text.match(/(\d+) waarden · tik voor uitleg/) || [])[1];
  console.log(`[${fuel}] ${nValues} live waarden; verdicts in de lijst: ${normaal} normaal, ${afwijkend} afwijkend, ${onbekend} zonder oordeel; tally: ${rows.slice(0, 200)}`);
  await shot(`live-${fuel}`);
  void tally;
  const signals = (await api('/api/signals')).values;
  const dpfSignals = Object.keys(signals).filter((k) => /^dpf/.test(k));
  if (fuel === 'diesel') {
    if (!dpfSignals.length) throw new Error('de diesel geeft geen DPF-waarden op de signaalbus');
    await page.getByText('Roetfilter en regeneratie').first().waitFor({ timeout: 15000 });
    if (await page.getByText('Heb je een diesel? Lees over het roetfilter').count()) throw new Error('bij een bekende diesel staat de kaart nog dichtgeklapt achter "Heb je een diesel?"');
    const card = page.locator('section.card', { hasText: 'Roetfilter en regeneratie' }).first();
    await card.waitFor({ timeout: 10000 });
    await page.waitForFunction(() => { const c = [...document.querySelectorAll('section.card')].find((x) => x.innerText.includes('Roetfilter en regeneratie')); return c && /DPF inlaat bank 1[\s\S]{0,120}\d+(,\d+)?\s*°C/.test(c.innerText); }, null, { timeout: 30000 });
    const cardText = await card.innerText();
    await card.scrollIntoViewIfNeeded();
    await shot('dpf-kaart-diesel');
    if (!/DPF uitlaat bank 1/.test(cardText)) throw new Error('de uitlaattemperatuur van het roetfilter ontbreekt');
    if (!/Geen oordeel|Geen richtwaarde|Ziet er normaal uit|Afwijkend/.test(cardText)) throw new Error('bij de DPF-waarden staat geen oordeel');
    if (/Geen oordeel|Geen richtwaarde/.test(cardText) && !/regeneratie/i.test(cardText)) throw new Error('geen uitleg bij het ontbrekende oordeel');
    // the DPF temperature has no verdict (a regeneration makes 550-650 degC normal and the app cannot see one): the knowledge base says why
    const und = await api('/api/kb/understanding');
    const dpf = (und.ranges || []).find((r) => r.key === 'dpf_temp');
    if (!dpf || dpf.rules.length || !/regeneratie/i.test(dpf.why_none_nl)) throw new Error('dpf_temp zou geen oordeel mogen hebben, met uitleg over regeneratie');
    console.log(`DPF-signalen: ${dpfSignals.join(', ')}`);
  } else {
    if (dpfSignals.length) throw new Error(`een benzineauto geeft DPF-waarden: ${dpfSignals.join(', ')}`);
    if (/Roetfilter en regeneratie|Heb je een diesel/.test(text)) throw new Error('de roetfilterkaart staat er bij een benzineauto');
  }
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  if (overflow > 0) errors.push(`horizontale scroll ${overflow}px`);
} catch (e) {
  await shot('fout').catch(() => {});
  errors.push(`flow: ${e.message}`);
}
await browser.close();
console.log(errors.length ? `FOUT\n${errors.join('\n')}` : 'OK');
process.exit(errors.length ? 1 : 0);
