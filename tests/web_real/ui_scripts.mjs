// Scripts for anyone, in the REAL app (python -m autocan --sim ...), real Chrome at 390 px. Simulator only; nothing here touched a real car.
//   packs: Bibliotheek -> one-tap packs show what fits this car BEFORE loading; load one (stays off), load and switch on another;
//          download a .script, upload an edited one, upload a broken one (reasons per line).
//   learn: Bibliotheek -> "Spiegels omlaag bij achteruit" says it is not ready -> "Leer deze knop" -> Ontdekken with the name filled in ->
//          meekijken, the simulated mirror button pressed, "Dit was ik" (name already there), test once -> the library says "Klaar".
// usage: node ui_scripts.mjs <base-url> <output-dir> <packs|learn>   (exit 77 = playwright-core not available)
import { createRequire } from 'module';
import { existsSync, mkdirSync, writeFileSync, readFileSync } from 'fs';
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
const page = await (await browser.newContext({ viewport: { width: 390, height: 844 }, acceptDownloads: true })).newPage();
const errors = [];
// "AudioContext … audio device": the Mac's sound output (alert beeps), not the app — seen when the audio device sleeps or changes
const noisy = /Failed to load resource|favicon|ERR_FAILED|status of 4\d\d|AudioContext encountered an error from the audio device/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
page.on('response', (r) => { if (new URL(r.url()).pathname.startsWith('/api/') && r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
const shot = (n) => page.screenshot({ path: join(out, `${n}.png`), fullPage: false });
const body = () => page.evaluate(() => document.body.innerText);
const api = (path) => page.evaluate(async (p) => (await fetch(p)).json(), path);
const ok = (cond, msg) => { if (!cond) throw new Error(msg); };
async function open(hash) {
  await page.goto(`${base}/#${hash}`);
  await page.evaluate(() => { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify('eenvoudig')); });
  await page.reload();
  await page.waitForSelector('main > .page', { timeout: 20000 });
}
const installedScripts = async () => (await api('/api/scripts')).items;
// The library shows three packs first, "Meer pakketten" for the rest and a closed fold for packs that hardly fit: open both.
async function showAllPacks() {
  const more = page.locator('button', { hasText: /^Meer pakketten/ });
  if (await more.count()) await more.first().click();
  const weak = page.locator('button.disc-b', { hasText: /Minder passend bij je auto/ });
  if (await weak.count() && (await weak.first().getAttribute('aria-expanded')) !== 'true') await weak.first().click();
}
// A script is one row that opens on a tap. "Alles" lists every script (also the ones that do not fit yet), the search shows the whole category.
async function openScript(id, name) {
  const all = page.locator('.seg[aria-label="Welke"] button', { hasText: 'Alles' });
  if ((await all.getAttribute('aria-pressed')) !== 'true') await all.click();
  await page.locator('input[type=search]').first().fill(name);
  const row = page.locator(`[data-script="${id}"]`);
  await row.waitFor({ timeout: 20000 });
  const head = row.locator('.lib-head');
  if ((await head.getAttribute('aria-expanded')) !== 'true') await head.click();
  await row.locator('.lib-body').waitFor({ timeout: 10000 });
  return row;
}

try {
  await open('library');
  await page.locator('[data-pack]').first().waitFor({ timeout: 20000 });
  if (mode === 'packs') {
    // let the app read the car, so the packs can say what fits (the scan fills the car's own list of answers)
    await page.evaluate(() => fetch('/api/scan', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }));
    await until(page, async () => (await (await fetch('/api/state')).json()).jobs.some((j) => j.kind === 'scan' && j.state === 'done'), 180000);
    await page.reload();
    await page.waitForSelector('[data-pack]', { timeout: 20000 });
    await showAllPacks();
  }

  if (mode === 'packs') {
    const packIds = await page.$$eval('[data-pack]', (els) => els.map((e) => e.getAttribute('data-pack')));
    for (const id of ['dagelijks', 'accu', 'circuit', 'diesel', 'elektrisch', 'opnames']) ok(packIds.includes(id), `pakket ${id} ontbreekt (${packIds})`);
    ok((await installedScripts()).length === 0, 'er stonden al scripts geladen');
    let text = await body();
    ok(/(\d+ van \d+|Alle \d+) passen bij je auto|Past bij je auto/.test(text), 'een pakket zegt niet wat bij deze auto past');
    ok(!/Verbind je auto om te zien welke passen/.test(text), 'na de scan zegt een pakket nog dat het de auto niet kent');
    await shot('packs-1-overzicht');
    // a petrol car: the diesel pack says up front that its diesel scripts do not fit
    const diesel = page.locator('[data-pack="diesel"]');
    await diesel.locator('button.disc-b', { hasText: 'Wat zit erin?' }).first().click();
    const dtext = await diesel.innerText();
    ok(/Past niet bij je auto|0 van \d+ passen|dieselmotor/.test(dtext), `het dieselpakket zegt niet dat het niet past: ${dtext.slice(0, 300)}`);
    const dj = await api('/api/scripts/packs/diesel');
    ok(dj.counts.nee >= 1 && dj.items.find((i) => i.id === 'adblue-laag').compatible === 'nee', 'dieselscripts horen op een benzineauto "past niet" te zijn');

    // load a pack: they land OFF
    const before = (await installedScripts()).length;
    await page.locator('[data-pack="accu"]').getByRole('button', { name: 'Alleen laden' }).click();
    await page.locator('#pack-accu').getByText('Geladen, nog uit').waitFor({ timeout: 20000 });
    let items = await installedScripts();
    ok(items.length > before + 3, `na het laden staan er maar ${items.length} scripts`);
    ok(items.every((s) => !s.enabled), 'een geladen pakket staat meteen aan');
    await shot('packs-2-geladen');
    // load and switch on
    await page.locator('[data-pack="opnames"]').getByRole('button', { name: /^Zet aan \(\d+ scripts?\)$/ }).click();
    await page.locator('#pack-opnames').getByText('Geladen en aangezet').waitFor({ timeout: 30000 });
    items = await installedScripts();
    const rec = items.filter((s) => /opname/i.test(s.name || '') || /opname/i.test(s.text || ''));
    ok(rec.length > 0 && rec.some((s) => s.enabled), 'na "Zet aan" staat er niets aan');

    // download one .script and read it back
    const row = await openScript('motor-te-warm', 'Motor te warm');
    await row.scrollIntoViewIfNeeded();
    const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 20000 }), row.getByRole('button', { name: 'Download .script' }).click()]);
    ok(dl.suggestedFilename() === 'motor-te-warm.script', `bestandsnaam ${dl.suggestedFilename()}`);
    const path = join(out, 'motor-te-warm.script');
    await dl.saveAs(path);
    const downloaded = readFileSync(path, 'utf8');
    ok(downloaded.startsWith('# beschrijving:') && /script "Motor te warm"/.test(downloaded), 'het gedownloade bestand is niet het script');

    // upload an edited copy: appears as a new script (off); a broken one gets its reasons
    const edited = downloaded.replace('Motor te warm', 'Motor te warm (mijn versie)').replace('> 105', '> 100');
    const editedPath = join(out, 'mijn-versie.script');
    writeFileSync(editedPath, edited);
    const n0 = (await installedScripts()).length;
    await page.locator('input[type=file]').first().setInputFiles(editedPath);
    await page.getByText(/1 script toegevoegd/).first().waitFor({ timeout: 20000 });
    items = await installedScripts();
    ok(items.length === n0 + 1, 'het geüploade script staat niet in de lijst');
    ok(items.some((s) => /mijn versie/i.test(s.name || '') && !s.enabled), 'het geüploade script heeft niet de nieuwe naam of staat aan');
    const brokenPath = join(out, 'stuk.script');
    writeFileSync(brokenPath, 'script "Stuk"\nals snelheid >\n  melding "x"\n');
    await page.locator('input[type=file]').first().setInputFiles(brokenPath);
    await page.getByText(/niet gelukt|ongeldig|Wat er niet klopt|Dat script kon niet geladen worden/).first().waitFor({ timeout: 20000 });
    ok((await installedScripts()).length === n0 + 1, 'een kapot script is toch geïnstalleerd');
    await shot('packs-3-upload');
    // the zip export holds the uploaded one
    const zip = await page.evaluate(async () => { const r = await fetch('/api/scripts/export.zip'); return { ok: r.ok, size: (await r.arrayBuffer()).byteLength }; });
    ok(zip.ok && zip.size > 500, 'de zip met scripts is leeg');
  } else if (mode === 'learn') {
    const spiegel = await openScript('spiegels-omlaag-bij-achteruit', 'Spiegels omlaag bij achteruit');
    await spiegel.scrollIntoViewIfNeeded();
    let t = await spiegel.innerText();
    ok(/Nog niet klaar: leer eerst spiegels omlaag, spiegels terug/.test(t), `het script zegt niet dat het niet klaar is: ${t.slice(0, 300)}`);
    ok(/Past niet bij je auto/.test(t), 'het script had "past niet" moeten zeggen zolang de knop niet is aangeleerd');
    const learnBtns = spiegel.getByRole('link', { name: 'Leer deze knop' });
    ok((await learnBtns.count()) === 2, 'er horen twee "Leer deze knop"-knoppen te zijn');
    await shot('learn-1-bibliotheek');
    await learnBtns.first().click();
    await page.waitForURL(/#discover\?leer=spiegels_omlaag/, { timeout: 10000 });
    await page.locator('#learn-guide').waitFor({ timeout: 20000 });
    t = await page.locator('#learn-guide').innerText();
    ok(/Leer deze knop: spiegels omlaag/.test(t), `de gids noemt de knop niet: ${t.slice(0, 200)}`);
    await shot('learn-2-gids');
    // 1. look along
    await page.locator('#learn-guide').getByRole('button', { name: 'Start met meekijken' }).click({ timeout: 20000 });
    await until(page, async () => (await (await fetch('/api/decode/status')).json()).running === true, 20000);
    await page.waitForTimeout(7000);          // the decoder ignores the first 5 s of every message (engine.SETTLE_S): a press earlier than that is not a change
    // 2. press the (simulated) button and claim the change
    console.log('t pressing', new Date().toISOString());
    await page.locator('#learn-guide').getByRole('button', { name: /Simulator: druk de spiegelknop/ }).click();
    const claim = page.locator('.li', { hasText: '3C0' }).getByRole('button', { name: 'Dit was ik' }).first();     // the mirror switch message; the feed holds noise too
    await claim.waitFor({ timeout: 30000 });
    console.log('t row visible', new Date().toISOString());
    await claim.click();
    const name = page.locator('input[placeholder="Bv. raam links open"]');
    await name.waitFor({ timeout: 10000 });
    ok((await name.inputValue()) === 'spiegels omlaag', `de naam stond niet al ingevuld: "${await name.inputValue()}"`);
    await shot('learn-3-naam-ingevuld');
    await page.getByRole('button', { name: 'Bewaar' }).click();
    await until(page, async () => (await (await fetch('/api/learned')).json()).items.some((i) => i.slug === 'spiegels_omlaag' && i.kind === 'actie'), 20000);
    // a bit of time for the guide to tick step 2
    await page.waitForFunction(() => document.querySelectorAll('.learn-step[data-done="1"]').length >= 2, null, { timeout: 15000 });
    const flags = ((await api('/api/learned')).items.find((i) => i.slug === 'spiegels_omlaag') || {}).flags || [];
    console.log(`geleerde actie gevlagd als: ${JSON.stringify(flags)}`);
    // sending must be allowed (a person's switch) before the one test fire
    await open('settings');
    await page.getByText('Berichten naar de auto sturen').first().click();
    await page.getByRole('button', { name: 'Ja, toestaan' }).click();
    await until(page, async () => (await (await fetch('/api/state')).json()).settings.allow_send === true, 15000);
    await open('discover?leer=spiegels_omlaag');
    // 3. test once, car standing still (the app runs with --sim-parked)
    await page.locator('#learn-guide').getByRole('button', { name: 'Test eenmalig' }).click({ timeout: 20000 });
    await page.getByRole('button', { name: 'Ja, stuur één keer' }).click();
    await until(page, async () => (await (await fetch('/api/learned')).json()).items.some((i) => i.slug === 'spiegels_omlaag' && i.tested), 30000);
    await page.locator('#learn-guide').getByText('Klaar', { exact: false }).first().waitFor({ timeout: 15000 });
    await shot('learn-4-klaar');
    // 4. back in the library: one button is ready, the other still needs teaching -> the script says so
    await open('library');
    const sp2 = await openScript('spiegels-omlaag-bij-achteruit', 'Spiegels omlaag bij achteruit');
    await sp2.scrollIntoViewIfNeeded();
    t = await sp2.innerText();
    ok(/spiegels omlaag: Aangeleerd en getest/.test(t), `de bibliotheek ziet de geleerde knop niet: ${t.slice(0, 300)}`);
    ok(/Nog niet klaar: leer eerst spiegels terug/.test(t), 'het script had nog "spiegels terug" moeten vragen');
    ok((await sp2.getByRole('link', { name: 'Leer deze knop' }).count()) === 1, 'er hoort nog één "Leer deze knop" over te zijn');
    // teach the second button the same way, via the link
    await sp2.getByRole('link', { name: 'Leer deze knop' }).click();
    await page.waitForURL(/#discover\?leer=spiegels_terug/);
    await page.locator('#learn-guide').waitFor({ timeout: 20000 });
    await page.evaluate(() => fetch('/api/sim/press', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ item: 'spiegel', side: 'links', direction: 'omhoog', hold_s: 0.8 }) }));
    const claim2 = page.locator('.li', { hasText: '3C0' }).getByRole('button', { name: 'Dit was ik' }).first();
    await claim2.waitFor({ timeout: 30000 });
    await claim2.click();
    ok((await page.locator('input[placeholder="Bv. raam links open"]').inputValue()) === 'spiegels terug', 'de tweede naam stond niet al ingevuld');
    await page.getByRole('button', { name: 'Bewaar' }).click();
    await until(page, async () => (await (await fetch('/api/learned')).json()).items.some((i) => i.slug === 'spiegels_terug'), 20000);
    await page.locator('#learn-guide').getByRole('button', { name: 'Test eenmalig' }).click({ timeout: 20000 });
    await page.getByRole('button', { name: 'Ja, stuur één keer' }).click();
    await until(page, async () => (await (await fetch('/api/learned')).json()).items.every((i) => i.kind !== 'actie' || i.tested), 30000);
    await open('library');
    const sp3 = await openScript('spiegels-omlaag-bij-achteruit', 'Spiegels omlaag bij achteruit');
    await sp3.scrollIntoViewIfNeeded();
    t = await sp3.innerText();
    await shot('learn-5-bibliotheek-klaar');
    ok(/Klaar: alle knoppen die dit script nodig heeft zijn aangeleerd en getest/.test(t), `het script meldt niet dat het klaar is: ${t.slice(0, 400)}`);
    ok(/Past bij je auto/.test(t), 'het script past nog steeds niet terwijl alle knoppen klaar zijn');
    ok((await sp3.getByRole('link', { name: 'Leer deze knop' }).count()) === 0, 'er staat nog een "Leer deze knop"');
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
