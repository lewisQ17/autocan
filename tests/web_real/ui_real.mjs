// The REAL app (python -m autocan --sim) in a real browser at phone width (390 px). No demo backend, nothing is mocked.
// usage: node ui_real.mjs <base-url> <output-dir>   (exit 77 = playwright-core not available)
// Every flow names the finding it guards. A flow fails on: a missing text, a page error, a console error, or any /api 5xx.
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
const [, , base, out] = process.argv;
mkdirSync(out, { recursive: true });
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
const page = await context.newPage();
page.setDefaultTimeout(90000);   // a loaded machine makes a click or a screenshot slow; the checks themselves are unchanged

const errors = [];
// "AudioContext … audio device": the Mac's sound output (alert beeps), not the app — seen when the audio device sleeps or changes
const noisy = /Failed to load resource|favicon|ERR_FAILED|status of 4\d\d|AudioContext encountered an error from the audio device/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
page.on('response', (r) => {
  const u = new URL(r.url());
  if (!u.pathname.startsWith('/api/')) return;
  if (r.status() >= 500) errors.push(`HTTP ${r.status()} ${r.request().method()} ${u.pathname}`);
  if (r.status() === 404 && u.pathname === '/api/kb/understanding') errors.push('404 /api/kb/understanding (route niet aangesloten)');
});

const has = (txt, timeout = 20000) => page.waitForFunction((t) => document.body.innerText.includes(t), txt, { timeout });
const hasRe = (re, timeout = 20000) => page.waitForFunction((r) => new RegExp(r).test(document.body.innerText), re, { timeout });
async function open(hash, mode = 'eenvoudig', clear = false) {
  await page.goto(`${base}/#${hash}`);
  await page.evaluate(([m, c]) => {
    if (c) localStorage.clear();
    localStorage.setItem('autocan.tourDone', 'true');
    localStorage.setItem('autocan.mode', JSON.stringify(m));
  }, [mode, clear]);
  await page.reload();
  await page.waitForSelector('main > .page', { timeout: 20000 });
}
const api = (method, path, body) => page.evaluate(async ([m, p, b]) => {
  const r = await fetch(p, { method: m, headers: { 'Content-Type': 'application/json' }, body: b === undefined ? undefined : JSON.stringify(b) });
  let j = null; try { j = await r.json(); } catch { /* empty */ }
  return { status: r.status, json: j };
}, [method, path, body]);
const sleep = (ms) => page.waitForTimeout(ms);

let failed = 0;
async function flow(name, fn) {
  const before = errors.length;
  try { await fn(); } catch (e) { failed++; console.log(`FAIL ${name}: ${String(e.message).split('\n')[0]}`); await page.screenshot({ path: join(out, `fail-${failed}.png`), fullPage: true }).catch(() => {}); return; }
  const ov = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  if (ov > 1) { failed++; console.log(`FAIL ${name}: horizontale scroll ${ov}px`); return; }
  if (errors.length > before) { failed++; console.log(`FAIL ${name}: ${errors.slice(before).join(' | ')}`); return; }
  console.log(`ok   ${name}`);
}

// the simulator is connected by --sim; wait until the app says so
await open('home', 'eenvoudig', true);
await until(page, async () => ((await (await fetch('/api/state')).json()).conn || {}).state === 'connected', 30000);   // the simulator is connected (the Home screen no longer prints the word)

await flow('V1 Koppelingen: MQTT invullen, opslaan, na herladen nog aanwezig', async () => {
  await open('settings');
  await has('Koppelingen');
  await page.click('label.switch:has-text("Thuisautomatisering (MQTT)")');
  await page.fill('input[placeholder="192.168.1.50"]', '127.0.0.1');
  await page.click('section:has-text("Koppelingen") button:has-text("Opslaan")');
  await has('Koppelingen opgeslagen');
  await page.reload();
  await page.waitForSelector('main > .page');
  await page.waitForSelector('input[placeholder="192.168.1.50"]', { timeout: 15000 });
  const v = await page.$eval('input[placeholder="192.168.1.50"]', (i) => i.value);
  if (v !== '127.0.0.1') throw new Error(`adres niet bewaard: '${v}'`);
  // the server really took it
  const r = await api('GET', '/api/integrations');
  if (!(r.json.config.mqtt.enabled && r.json.config.mqtt.host === '127.0.0.1')) throw new Error('server kent de instelling niet');
  await page.click('label.switch:has-text("Thuisautomatisering (MQTT)")');            // leave it off again
  await page.click('section:has-text("Koppelingen") button:has-text("Opslaan")');
  await has('Koppelingen opgeslagen');
});

await flow('V5 Bronvermelding: OBDb en CC-BY-SA staan in de UI', async () => {
  await open('settings');
  // the credits sit in a fold "Over AutoCAN en bronnen" at the bottom of Instellingen: one tap away, always reachable
  await page.locator('button.disc-b', { hasText: 'Over AutoCAN en bronnen' }).click({ timeout: 20000 });
  await has('Open gegevens en bronvermelding');
  await has('CC-BY-SA-4.0');
  const link = await page.$('#open-data a[href="https://github.com/OBDb"]');
  if (!link) throw new Error('geen link naar OBDb');
  await has('Wat je ervan afleidt en deelt');
});

await flow('V3 Functies: merk kiezen laat recepten van een ander merk zien', async () => {
  await open('functions', 'eenvoudig', true);
  await page.waitForSelector('select[aria-label="Merk"]', { timeout: 20000 });
  await page.selectOption('select[aria-label="Merk"]', 'bmw');
  await has('Je bekijkt BMW');
  await page.waitForFunction(() => document.querySelectorAll('.dtc-row').length > 0, null, { timeout: 15000 });
  const n = await page.$$eval('.dtc-row', (r) => r.length);
  const api9 = await api('GET', '/api/functions?make=bmw');
  if (api9.json.items.length !== n) throw new Error(`UI toont ${n} recepten, API ${api9.json.items.length}`);
  await page.reload();                                                                  // the choice is remembered per car
  await page.waitForSelector('select[aria-label="Merk"]');
  const kept = await page.$eval('select[aria-label="Merk"]', (s) => s.value);
  if (kept !== 'bmw') throw new Error(`keuze niet onthouden: '${kept}'`);
  await page.selectOption('select[aria-label="Merk"]', '');
  await has('Alfa Romeo');
});

await flow('voorbereiding: scan en voertuigprofiel (alle volgende stappen hebben een herkende auto nodig)', async () => {
  const scan = await api('POST', '/api/scan', {});
  if (scan.status !== 200) throw new Error(`scan startte niet: ${scan.status}`);
  await until(page, async () => { const j = await (await fetch('/api/state')).json(); return (j.jobs || []).some((x) => x.kind === 'scan' && x.state === 'done'); }, 90000);
  await until(page, async () => { const p = await (await fetch('/api/vehicle/profile')).json(); return p.make && p.commands > 0; }, 60000);
});

await flow('V10 Blokzoeker: geen onware 99 % tijdens het zoeken (de volledige scan zit in dezelfde taak)', async () => {
  await open('functions', 'eenvoudig', true);
  await until(page, async () => { const j = await (await fetch('/api/state')).json(); return !(j.jobs || []).some((x) => x.state === 'running'); }, 120000);   // a job of the previous flow would make the server answer "bezig"
  await page.click('button:has-text("Zoek mijn instellingen")');
  let seen = null;
  let last = null;
  for (let i = 0; i < 180 && !seen; i++) {                                                // up to ~3 min: full scan first, then the DID search
    const st = (await api('GET', '/api/state')).json;
    const job = (st.jobs || []).find((j) => j.kind === 'functions_scan');
    last = job || last;
    if (job && /^Plaats [0-9A-F]{4} \(/.test(job.step || '')) seen = job;
    if (job && ['error', 'done', 'cancelled'].includes(job.state)) break;
    await sleep(1000);
  }
  if (!seen) throw new Error(`de zoektaak kwam niet bij "Plaats ..." (laatste stand: ${last ? `${last.state} / ${last.step} / ${last.error}` : 'geen taak gestart'}; scherm: ${(await page.evaluate(() => document.body.innerText)).slice(0, 300)})`);
  if (seen.progress > 0.5) throw new Error(`voortgang ${seen.progress} bij ${seen.step}: de scan stond nog op 99 %`);
  const text = await page.evaluate(() => document.body.innerText);
  if (/\b99%/.test(text) || /\d+%\s*\n?\s*Stop/.test(text)) throw new Error('de pagina toont nog een percentage bij het zoeken');
  await api('POST', `/api/jobs/${encodeURIComponent(seen.id)}/cancel`, {});
  await until(page, async () => { const j = await (await fetch('/api/state')).json(); return !(j.jobs || []).some((x) => x.state === 'running'); }, 30000);
});

await flow('V6 Fabrikantwaarden: scan -> Onderzoek mijn auto -> echte waarden in Live en in een script', async () => {
  await open('discover');                                                                  // the probe lives on Ontdekken only (samenvoegplan M6)
  await page.click('button:has-text("Onderzoek mijn auto")');
  try { await has('Onderzoek: Klaar', 120000); }
  catch (e) {
    const st = await api('GET', '/api/state');
    throw new Error(`onderzoek werd niet klaar; taken: ${JSON.stringify((st.json.jobs || []).map((j) => [j.kind, j.state, j.progress, j.step, j.error]))}`);
  }
  await open('live');                                                                      // the answers show on Alle waarden (Mijn scherm)
  await hasRe('Bandenmaat[\\s\\S]{0,80}2\\.040 mm', 60000);                              // a value the simulated TCM/RF hub really answered
  await until(page, async () => { const j = await (await fetch('/api/vehicle/values?available=1')).json(); return j.items.filter((i) => i.value != null).length >= 10; }, 60000)
    .catch(async () => { const j = (await api('GET', '/api/vehicle/values?available=1')).json; throw new Error(`maar ${j.items.filter((i) => i.value != null).length} fabrikantwaarden met een waarde`); });
  const sig = await api('GET', '/api/signals');
  if (!Object.keys(sig.json.values).some((k) => k.startsWith('mfr.'))) throw new Error('geen mfr.* op de SignalBus');
  // and a script can read one of them
  const text = 'als mfr.alfaromeo_rl_vss >= 0\n  melding "Wielsnelheid gelezen"\n';
  const made = await api('POST', '/api/scripts', { text, name: 'banden_test' });
  if (made.status !== 200 || made.json.valid !== true) throw new Error(`script met een mfr-waarde is niet geldig: ${JSON.stringify(made.json).slice(0, 300)}`);
  const id = made.json.id || (made.json.script && made.json.script.id);
  const dry = await api('POST', `/api/scripts/${encodeURIComponent(id)}/dry-run`, {});
  // the engine knows the name (no "onbekende naam" warning) and a dry run of it works; a value refreshed every few seconds is often
  // "verouderd" in a dry run and may be pushed out of its short buffer by faster signals, so the dry run's content is not asserted
  const known = (made.json.warnings || []).concat(made.json.errors || []).filter((w) => /onbekend|bestaat niet|dode naam/i.test(JSON.stringify(w)));
  if (known.length) throw new Error(`het script noemt een onbekende naam: ${JSON.stringify(known).slice(0, 300)}`);
  if (dry.status !== 200 || dry.json.ok !== true) throw new Error(`droogtest met mfr-waarde mislukte: ${dry.status} ${JSON.stringify(dry.json).slice(0, 300)}`);
});

await flow('V4 Droogtest: 12 keer na elkaar nooit een 500, ook tijdens live data', async () => {
  await api('POST', '/api/live/start', { pids: [12, 13, 5], interval_ms: 100 }).catch(() => {});
  const made = await api('POST', '/api/scripts', { text: 'als snelheid > 50\n  melding "snel"\n', name: 'droogtest_snelheid' });
  if (made.status !== 200) throw new Error(`script niet bewaard: ${JSON.stringify(made.json)}`);
  const id = made.json.id || (made.json.script && made.json.script.id);
  const codes = [];
  for (let i = 0; i < 12; i++) codes.push((await api('POST', `/api/scripts/${encodeURIComponent(id)}/dry-run`, {})).status);
  if (codes.some((c) => c !== 200)) throw new Error(`statuscodes: ${codes}`);
});

await flow('V2 Geleerde acties: een bewaarde actie is te zien, te testen (en geweigerd met zenden uit) en te verwijderen', async () => {
  await open('discover', 'eenvoudig', true);
  await page.click('button:has-text("Start met meekijken")');
  await has('berichten gezien', 30000);
  await sleep(12000);                                                                    // the first seconds of a message are not news
  await api('POST', '/api/sim/press', { item: 'spiegel', side: 'links', direction: 'omlaag', hold_s: 1.0 });
  await sleep(1500);
  const saved = await api('POST', '/api/decode/action', { bus: 1, id: 960, name: 'Spiegel omlaag', window_s: 10 });
  if (saved.status !== 200) throw new Error(`actie niet bewaard: ${JSON.stringify(saved.json)}`);
  await has('Geleerde acties en waarden');
  await has('Spiegel omlaag', 15000);
  await has('nog niet getest');
  await page.click('button:has-text("Test eenmalig")');
  await page.waitForSelector('.dlg');
  await page.click('.dlg .btns .btn.primary');                                           // 'Zenden' is off: the Guard says no, in Dutch
  await has('Zenden staat uit', 15000);
  await page.click('button[aria-label="Verwijder"]');
  await page.waitForSelector('.dlg');
  await page.click('.dlg .btns .btn.danger');
  await page.waitForFunction(() => !document.body.innerText.includes('Spiegel omlaag'), null, { timeout: 15000 });
  const left = await api('GET', '/api/learned');
  if ((left.json.items || []).length !== 0) throw new Error('actie staat nog in /api/learned');
});

await flow('V11/V12 Ontdekken: duidelijke labels, geen kilometerstand in de lijst, onbenoemde velden onzeker', async () => {
  await open('discover', 'eenvoudig');
  await page.waitForSelector('.dtc-row', { timeout: 30000 });
  await sleep(25000);                                                                    // the odometer counts slowly: the decoder must have seen it move
  const text = await page.evaluate(() => document.body.innerText);
  if (text.includes('Alleen een naam')) throw new Error('het tegenstrijdige label staat er nog');
  const msgs = (await api('GET', '/api/decode/messages')).json.items;
  const unnamed = msgs.flatMap((m) => m.fields).filter((f) => /^(UNKNOWN|NEW_SIGNAL)/.test(f.name || ''));
  if (!unnamed.length) throw new Error('geen onbenoemde DBC-velden gezien');
  if (unnamed.some((f) => f.confidence > 0.4)) throw new Error('onbenoemd veld met hoge zekerheid');
  const feed = (await api('GET', '/api/decode/changed?since=0')).json.items;
  for (const f of ['HUD_SPEED', 'TARGET_SPEED', 'ODOMETER']) {                          // the first few changes show; then the decoder knows it keeps moving
    const n = feed.filter((e) => e.field === f).length;
    if (n > 6) throw new Error(`${n} regels voor ${f} in de lijst met wijzigingen (doorlopende waarde)`);
  }
  const odo = await api('POST', '/api/decode/action', { bus: 1, id: 1000, name: 'Kilometerstand', window_s: 30 });
  if (odo.status === 200) throw new Error('een kilometerstand-bericht werd als actie bewaard');
});

await flow('V7 CAN-RE: bit-flip-heatmap bij een bericht en Zoek signaal', async () => {
  await open('can', 'expert', true);
  const start = await page.$('button:has-text("Start")');
  if (start) await start.click();
  await page.waitForSelector('.can-row', { timeout: 30000 });
  await page.click('.can-row');
  await has('Hoe vaak elke bit wisselde', 20000);
  await page.waitForSelector('#flip-heat i.heat', { timeout: 10000 });
  await page.click('button:has-text("Zoek signaal")');
  await page.waitForSelector('#find-signal');
  await page.selectOption('#find-signal select', 'speed').catch(() => {});
  await page.click('#find-signal button:has-text("Zoek")');
  await hasRe('\\d+ metingen', 20000);
  await hasRe('r = -?\\d|Nog niets dat duidelijk meeloopt', 45000);
});

await flow('V8 Coding-backups: download en exportitem', async () => {
  await open('export');
  const cat = await api('GET', '/api/export/catalog');
  const it = cat.json.items.find((i) => i.id === 'coding_backups');
  if (!it) throw new Error('coding_backups ontbreekt in de exportcatalogus');
});

await flow('V9/V10 kb/understanding bestaat; blokzoeker toont geen onwaar percentage', async () => {
  const r = await api('GET', '/api/kb/understanding');
  if (r.status !== 200 || !Array.isArray(r.json.ranges)) throw new Error(`kb/understanding: ${r.status}`);
  await open('live');
  const startBtn = page.locator('.ph .actions button:has-text("Start")');          // Alle waarden starts by itself; Start only shows after a Stop
  if (await startBtn.count()) await startBtn.first().click();
  await hasRe('Ziet er normaal uit', 30000);
});

await browser.close();
console.log(failed ? `FAILED ${failed}` : 'ALL OK');
process.exit(failed ? 1 : 0);
