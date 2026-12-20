// D8 and D10 in the REAL app (python -m autocan --sim ...), real browser at 390 px.
//   obd: Ontdekken -> "Start met meekijken" -> after a while a field gets a matched OBD value; shown as a hint with confidence, unit and scale.
//   sgw: the simulated Security Gateway hides all traffic -> Ontdekken says so in plain words and never claims the car is silent.
// usage: node ui_discover.mjs <base-url> <output-dir> <obd|sgw>   (exit 77 = playwright-core not available)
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
const [, , base, out, mode] = process.argv;
mkdirSync(out, { recursive: true });
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const page = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage();
const errors = [];
// "AudioContext … audio device": the Mac's sound output (alert beeps), not the app — seen when the audio device sleeps or changes
const noisy = /Failed to load resource|favicon|ERR_FAILED|status of 4\d\d|AudioContext encountered an error from the audio device/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
page.on('response', (r) => { if (new URL(r.url()).pathname.startsWith('/api/') && r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
const shot = (n) => page.screenshot({ path: join(out, `${n}.png`), fullPage: true });
const body = () => page.evaluate(() => document.body.innerText);
const api = (path) => page.evaluate(async (p) => (await fetch(p)).json(), path);
async function open(hash, ui) {
  await page.goto(`${base}/#${hash}`);
  await page.evaluate((m) => { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); }, ui);
  await page.reload();
  await page.waitForSelector('main > .page', { timeout: 20000 });
}
try {
  await open('discover', 'eenvoudig');
  await page.waitForFunction(() => document.body.innerText.includes('Verbonden') || true, null, { timeout: 5000 });
  await page.getByRole('button', { name: 'Start met meekijken' }).click({ timeout: 20000 });

  if (mode === 'sgw') {
    // before any scan the car is not known: the note must still explain, in plain words, without calling the car silent
    await page.getByText('We zien geen gewone berichten').first().waitFor({ timeout: 40000 });
    let text = await body();
    await shot('sgw-1-voor-scan');
    if (!/Security Gateway/.test(text)) throw new Error('de uitleg noemt de Security Gateway niet');
    if (/auto is stil|geen verkeer in de auto|auto is dood|er is niets mis|de auto zendt niets/i.test(text)) throw new Error('de pagina beweert dat de auto stil is');
    if (!/Dat wil niet zeggen dat de auto zelf stil is/.test(text)) throw new Error('de pagina zegt niet dat de auto niet stil hoeft te zijn');
    if (!/Foutcodes en standaardwaarden blijven gewoon werken/.test(text)) throw new Error('de pagina zegt niet dat foutcodes gewoon werken');
    const st = await api('/api/decode/status');
    if (st.frames !== 0) throw new Error(`de simulator zou geen gewone berichten mogen laten zien, maar ${st.frames} gezien`);
    // after a scan the car is known (Alfa Romeo 2024): now the note says "waarschijnlijk een Security Gateway"
    await page.evaluate(() => fetch('/api/scan', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }));
    await until(page, async () => (await (await fetch('/api/state')).json()).jobs.some((j) => j.kind === 'scan' && j.state === 'done'), 120000);
    await until(page, async () => ((await (await fetch('/api/sgw')).json()).effective) === 'waarschijnlijk', 30000);
    await page.waitForFunction(() => document.body.innerText.includes('Je auto heeft waarschijnlijk een beveiligde tussenschakel (Security Gateway)'), null, { timeout: 15000 });
    text = await body();
    await shot('sgw-2-na-scan');
    if (!/Dat wil niet zeggen dat de auto zelf stil is/.test(text)) throw new Error('na de scan ontbreekt "niet stil"');
    if (/auto is stil/i.test(text.replace(/Dat wil niet zeggen dat de auto zelf stil is/, ''))) throw new Error('na de scan beweert de pagina dat de auto stil is');
  } else if (mode === 'obd') {
    // wait until the backend has linked at least one field to an OBD value (needs ~20 s of overlapping data and a moving car)
    const t0 = Date.now();
    await page.locator('#link-wait').waitFor({ timeout: 30000 });                    // while nothing is linked yet the page says why, in plain words
    if (!/pas als de auto rijdt/.test(await page.locator('#link-wait').innerText())) throw new Error('de wachttekst klopt niet');
    for (;;) {
      const j = await api('/api/decode/messages');
      // wait for the one field whose truth we know: SYN_SPEED_RPM (0x300, bus 0), SPEED at bit 0 = 0.01 km/h per step
      if (j.items.some((m) => m.id === 768 && m.bus === 0 && m.fields.some((f) => f.start === 0 && f.matched_signal === 'speed'))) break;
      if (Date.now() - t0 > 170000) throw new Error(`na 170 s is het snelheidsveld van bericht 0x300 niet aan de OBD-snelheid gekoppeld (${j.items.length} berichten, ${j.items.flatMap((m) => m.fields).filter((f) => f.matched_signal).length} velden gekoppeld)`);
      await page.waitForTimeout(2000);
    }
    const secs = Math.round((Date.now() - t0) / 1000);
    const msgs = (await api('/api/decode/messages')).items;
    const hits = msgs.flatMap((m) => m.fields.filter((f) => f.matched_signal).map((f) => ({ m, f })));
    console.log(`matched fields: ${hits.length} after ${secs} s: ${[...new Set(hits.map((h) => h.f.matched_signal))].join(', ')}`);
    // the simulator's truth table: message 0x300 (768) bus 0 has SPEED at bit 0, scale 0.01 km/h; the found scale must be that, within 5 %
    const spd = hits.find((h) => h.m.id === 768 && h.m.bus === 0 && h.f.matched_signal === 'speed' && h.f.start === 0);
    if (!spd) throw new Error('het gekoppelde snelheidsveld van 0x300 is verdwenen');
    if (Math.abs(spd.f.scale / 0.01 - 1) > 0.05) throw new Error(`schaal ${spd.f.scale} wijkt af van de waarheid 0.01`);
    if (spd.f.unit !== 'km/h') throw new Error(`eenheid ${spd.f.unit}`);
    console.log(`id 0x300 start 0: scale ${spd.f.scale} (truth 0.01), offset ${spd.f.offset}, unit ${spd.f.unit}, confidence ${spd.f.confidence}`);
    await page.locator('#link-wait').waitFor({ state: 'detached', timeout: 15000 });  // and it is gone once a field is linked
    const pick = hits.find((h) => h.f.matched_signal === 'speed') || hits[0];
    // Eenvoudig: the hint is a sentence with a confidence word and the unit
    await page.getByPlaceholder('Zoek op naam').fill('Volgt');
    await page.locator('.dtc-row').first().waitFor({ timeout: 20000 });
    await page.locator('.dtc-row').first().click();
    const plain = await page.locator('.dtc-row').first().locator('xpath=..').innerText();
    await shot('obd-1-eenvoudig');
    if (!/Volgt .+ \(\d+% overeenkomst met de OBD-waarde, \d+ metingen\)|Stijgt en daalt mee met/.test(plain)) throw new Error(`geen uitleg over de gekoppelde OBD-waarde: ${plain.slice(0, 200)}`);
    if (!/Vrij zeker|Waarschijnlijk|Onzeker/.test(plain)) throw new Error('geen zekerheid bij de gekoppelde waarde');
    if (!/(km\/h|rpm|°C|%)/.test(plain)) throw new Error('geen eenheid bij de gekoppelde waarde');
    // Expert: the table with unit, scale + offset and the confidence
    await open('discover', 'expert');
    await page.getByPlaceholder('Zoek op naam').fill('Volgt');
    await page.locator('.dtc-row').first().waitFor({ timeout: 20000 });
    await page.locator('.dtc-row').first().click();
    const table = await page.locator('table.tbl').first().innerText();
    await shot('obd-2-expert');
    if (!/Volgt|Stijgt en daalt mee/.test(table)) throw new Error('de tabel toont de OBD-uitleg niet');
    if (!/-?\d[\d.,]*\s*\+\s*-?\d/.test(table)) throw new Error(`geen schaal en offset in de tabel: ${table.slice(0, 200)}`);
    if (!/(km\/h|rpm|°C|%)/.test(table)) throw new Error('geen eenheid in de tabel');
    if (!/Vrij zeker|Waarschijnlijk|Onzeker/.test(table)) throw new Error('geen zekerheid in de tabel');
    void pick;
  } else throw new Error(`onbekende modus ${mode}`);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  if (overflow > 0) errors.push(`horizontale scroll ${overflow}px`);
} catch (e) {
  await shot('fout').catch(() => {});
  errors.push(`flow: ${e.message}`);
}
await browser.close();
console.log(errors.length ? `FOUT\n${errors.join('\n')}` : 'OK');
process.exit(errors.length ? 1 : 0);
