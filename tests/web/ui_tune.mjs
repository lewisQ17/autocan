// Tunen (docs/V4.md) against the mock backend (a simulated ECU): tabs per mode, honest texts, the heatmap grid and editing, limits and
// forbidden tables, profile proposals as a diff, logs with a chart, the Schrijven checklist and a simulated write, export, 360 px.
// usage: node ui_tune.mjs <base-url>      exit 0 = all pass, 77 = playwright-core missing
import { createRequire } from 'module';
import { existsSync, readFileSync } from 'fs';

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
const CLAIM = /nog nooit op een echte|nog niet op een echte auto|niet op een echte auto getest/gi;

async function open(mode, width = 1100) {
  const ctx = await browser.newContext({ viewport: { width, height: 900 }, acceptDownloads: true });
  await ctx.addInitScript((m) => { try { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); } catch { /* private mode */ } }, mode);
  const page = await ctx.newPage();
  page.on('pageerror', (e) => { if (!/localStorage/.test(e.message)) errors.push(`${mode}: ${e.message}`); });
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`${mode}: ${m.text()}`); });
  const go = async (hash, extra = '') => {
    await page.goto('about:blank');
    await page.goto(`${base}/index.html?mock=1&scripts=0${extra}#${hash}`);
    await page.waitForSelector('main > .page, main .page', { timeout: 30000 });
    await page.waitForTimeout(600);
  };
  return { ctx, page, go };
}
const text = (page) => page.evaluate(() => document.querySelector('main').innerText);
const tabLabels = (page) => page.$$eval('main > .tabsbar [role=tab]', (b) => b.map((x) => x.textContent.trim()));
const waitText = (page, re, ms = 8000) => page.waitForFunction((s) => new RegExp(s).test(document.querySelector('main').innerText), re.source, { timeout: ms });

// ---------------------------------------------------------------- tabs per mode, Overzicht honesty
{
  const { ctx, page, go } = await open('eenvoudig');
  await go('tune');
  ok('[eenvoudig] tabs: Overzicht, Kaarten, Profielen, Logs, Signalen, Werkplaats, AI (no Schrijven)', JSON.stringify(await tabLabels(page)) === JSON.stringify(['Overzicht', 'Kaarten', 'Profielen', 'Logs', 'Signalen', 'Werkplaats', 'AI']), JSON.stringify(await tabLabels(page)));
  const t = await text(page);
  ok('Overzicht names the ECU, the step plan, the files and the legal note', /Gesimuleerde ECU/.test(t) && /Stappenplan/.test(t) && /Mijn bestanden/.test(t) && /verzekering/.test(t) && /keuring/.test(t));
  ok('Overzicht says once that it is not tested on a real car', (t.match(CLAIM) || []).length === 1, `n=${(t.match(CLAIM) || []).length}`);
  ok('Overzicht is honest about writing (no own writer for real ECUs)', /alleen met een methode die jij zelf toevoegt/.test(t));
  ok('Overzicht never claims AutoCAN bypasses security', !/omzeil(t|en) (de )?(beveiliging|security|SGW)/i.test(t.replace(/omzeilt geen beveiliging/g, '')));
  await go('tune?tab=schrijven');
  ok('[eenvoudig] Schrijven typed in the address falls back to Overzicht', /Stappenplan/.test(await text(page)));
  for (const tab of ['overzicht', 'kaarten', 'profielen', 'logs', 'signalen', 'werkplaats']) {
    await go(`tune?tab=${tab}`);
    ok(`[eenvoudig] ${tab}: no demo note`, !/Demo: voorbeeldgegevens van de simulator/.test(await text(page)));
  }
  // v5 pro parts (docs/V5.md): where they sit, and that each loads against its demo backend
  await go('tune');
  const ov = await text(page);
  ok('[v5] Overzicht: first test card and the image tools (checksums)', /Eerste test op je auto/.test(ov) && /Gereedschap voor beelden/.test(ov));
  try { await waitText(page, /Controleren, corrigeren en zelf uitrekenen|Checksum/); ok('[v5] checksums part loads', true); } catch { ok('[v5] checksums part loads', false); }
  await go('tune?tab=kaarten');
  ok('[v5] Kaarten: pro tools with Kaartzoeker and Pro-editor', /Pro-gereedschap/.test(await text(page)) && /Kaartzoeker/.test(await text(page)) && /Pro-editor/.test(await text(page)));
  await go('tune?tab=logs');
  ok('[v5] Logs: Sensoren en Dyno (folded)', /Sensoren en Dyno/.test(await text(page)));
  await go('tune?tab=signalen');
  ok('[v5] Signalen tab', /Zoek uit wat onbekende waarden/.test(await text(page)));
  await go('tune?tab=werkplaats');
  try { await waitText(page, /Klanten/); ok('[v5] Werkplaats tab shows customers', true); } catch { ok('[v5] Werkplaats tab shows customers', false, (await text(page)).slice(0, 200)); }
  await ctx.close();
}
{
  const { ctx, page, go } = await open('expert');
  await go('tune');
  ok('[expert] tabs include Schrijven', JSON.stringify(await tabLabels(page)) === JSON.stringify(['Overzicht', 'Kaarten', 'Profielen', 'Logs', 'Signalen', 'Werkplaats', 'AI', 'Schrijven']));
  ok('[expert] Overzicht shows the method plug-ins and technical values', /Methode-plug-ins/.test(await text(page)) && /DID/.test(await text(page)));
  await page.click('main > .tabsbar [role=tab]:has-text("Kaarten")');
  await page.waitForSelector('[data-tune-list]');
  ok('clicking a tab opens it (address changes)', /tab=kaarten/.test(await page.evaluate(() => location.hash)));
  await ctx.close();
}

// ---------------------------------------------------------------- unidentified -> identify, MM10JA is honest
{
  const { ctx, page, go } = await open('eenvoudig');
  await go('tune', '&tunefam=none');
  ok('no ident yet: empty state with the button', /Je ECU is nog niet herkend/.test(await text(page)));
  await page.click('button:has-text("ECU herkennen")');
  await waitText(page, /Gesimuleerde ECU/);
  ok('after "ECU herkennen" the ECU shows', true);
  await ctx.close();
}
{
  const { ctx, page, go } = await open('eenvoudig');
  await go('tune', '&tunefam=mm10ja');
  const t = await text(page);
  ok('MM10JA: says what AutoCAN does and what a tool must do', /Magneti Marelli MM10JA/.test(t) && /Wat een gereedschap moet doen/.test(t) && /Autotuner/.test(t) && /importeren/.test(t));
  ok('MM10JA: unknown stays unknown (ZF-style null shows Onbekend, sources linked)', /Bronnen/.test(t) && !!(await page.$('a[href*="autotuner.com"]')));
  await ctx.close();
}

// ---------------------------------------------------------------- Kaarten: list, forbidden, grid, editing, limits
{
  const { ctx, page, go } = await open('eenvoudig');
  await go('tune?tab=kaarten');
  await page.waitForSelector('[data-tune-list] button');
  const n = await page.$$eval('[data-tune-list] > button', (b) => b.length);
  ok('Kaarten lists the 12 tables of the definition', n === 12, `n=${n}`);
  const locks = await page.$$eval('[data-tune-list] > button', (bs) => bs.filter((b) => /alleen bekijken/.test(b.innerText)).length);
  ok('the four forbidden tables are marked "alleen bekijken"', locks === 4, `locks=${locks}`);
  await page.fill('input[type=search]', 'boost');
  ok('search filters the list', (await page.$$eval('[data-tune-list] > button', (b) => b.length)) === 1);
  await page.fill('input[type=search]', '');
  // forbidden table: read only
  await page.click('[data-tname="EGR_doel"]');
  await page.waitForSelector('.tn-grid');
  const t = await text(page);
  ok('forbidden table: shows the reason and the values, offers no edit and no apply', /Alleen bekijken/.test(t) && /nooit aan/.test(t) && !/Wijzigen/.test(await page.$$eval('.card h2', (h) => h.map((x) => x.textContent).join('|'))) && !/Toepassen als nieuw beeld/.test(t));
  await page.click('.tn-c');
  ok('forbidden table: a cell can be looked at but there is still no edit field', (await page.$$('input[aria-label="Nieuwe waarde"]')).length === 0);
  await page.click('button:has-text("Alle kaarten")');
  await page.waitForSelector('[data-tune-list]');
  // an editable table
  await page.click('[data-tname="Boost_doel"]');
  await page.waitForSelector('.tn-grid');
  ok('table: has an explanation card and axes with units', /Wat betekent deze tabel/.test(await text(page)) && /Belasting/.test(await text(page)) && /tpm/.test(await text(page)));
  const cells = await page.$$eval('.tn-c', (c) => c.length);
  ok('grid: 6 x 8 cells, heat colour variables set', cells === 48 && (await page.$$eval('.tn-c.heat', (c) => c.filter((x) => x.style.getPropertyValue('--m')).length)) === 48, `cells=${cells}`);
  const cell = (r, c) => page.locator(`[data-rc="${r},${c}"]`);
  await cell(3, 4).click();
  await page.fill('input[aria-label="Percentage"]', '3');
  await page.click('button:has-text("Pas toe")');
  await waitText(page, /1 cel aangepast/);
  ok('editing a cell marks it as pending (dashed) and counts it', await cell(3, 4).evaluate((e) => e.classList.contains('pend') && e.classList.contains('chg')));
  await page.waitForSelector('.note.crit');
  ok('without a drivetrain limit a torque/boost raise is blocked with the reason', /koppelgrens van je versnellingsbak/.test(await text(page)));
  ok('apply stays off while something is blocked', await page.locator('button:has-text("Toepassen als nieuw beeld")').isDisabled());
  ok('the blocked cell gets a marker', await cell(3, 4).evaluate((e) => e.classList.contains('iss-blok')));
  // a bigger change than allowed
  await page.fill('input[aria-label="Percentage"]', '30');
  await page.click('button:has-text("Pas toe")');
  await waitText(page, /Meer dan \d+ % verandering/);
  ok('a change over the relative limit says which limit', true);
  // revert to stock value: marks vanish
  await page.click('button:has-text("Alles wissen")');
  await waitText(page, /Nog niets aangepast/);
  ok('"Alles wissen" removes edits and issues', (await page.$$('.note.crit')).length === 0);
  // diff mode
  await page.click('button:has-text("Verschil met stock")');
  ok('diff mode shows 0 for unchanged cells', (await cell(3, 4).innerText()) === '0');
  await page.click('button:has-text("Waarden")');
  // keyboard: arrow moves the selection
  await cell(0, 0).click();
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowDown');
  ok('arrow keys move the selected cell', await cell(1, 1).evaluate((e) => e.getAttribute('aria-pressed') === 'true'));
  await page.keyboard.press('Shift+ArrowRight');
  ok('shift+arrow extends to a block', await cell(1, 2).evaluate((e) => e.getAttribute('aria-pressed') === 'true') && /2 cellen gekozen/.test(await text(page)));
  await ctx.close();
}
// limits, LSPI, apply, diff vs stock, export
{
  const { ctx, page, go } = await open('eenvoudig');
  await go('tune?tab=profielen');
  await page.fill('input[aria-label="Koppelgrens in Nm"]', '450');
  await page.click('#tn-limit button:has-text("Opslaan")');
  await page.click('.dlg button:has-text("Ja, deze waarde klopt")');
  await waitText(page, /Nu ingesteld: 450 Nm/);
  ok('the drivetrain limit is stored only after an explicit confirmation', true);
  await go('tune?tab=kaarten&kaart=Boost_doel', '&tunelimit=450');
  await page.waitForSelector('.tn-grid');
  const cell = (r, c) => page.locator(`[data-rc="${r},${c}"]`);
  await cell(4, 0).click();                       // 90 % load at 1000 rpm: LSPI zone
  await page.fill('input[aria-label="Percentage"]', '2');
  await page.click('button:has-text("Pas toe")');
  await waitText(page, /ongecontroleerde ontsteking/);
  ok('LSPI: a raise at low rpm and high load is blocked and says why', true);
  await page.click('button:has-text("Alles wissen")');
  await cell(4, 5).click();                       // 90 % at 5000 rpm: fine
  await page.fill('input[aria-label="Percentage"]', '3');
  await page.click('button:has-text("Pas toe")');
  await waitText(page, /Binnen de grenzen/);
  ok('a small change above the LSPI zone passes the check', !(await page.locator('button:has-text("Toepassen als nieuw beeld")').isDisabled()));
  await page.click('button:has-text("Toepassen als nieuw beeld")');
  await page.click('.dlg button:has-text("Toepassen")');
  await waitText(page, /Nieuw beeld klaar/);
  ok('apply creates a new image and says the stock image is untouched', true);
  await page.waitForFunction(() => document.querySelector('[data-rc="4,5"]')?.classList.contains('chg') && !document.querySelector('[data-rc="4,5"]').classList.contains('pend'), null, { timeout: 8000 });
  ok('the done note stays after the table reloads', /Nieuw beeld klaar/.test(await text(page)));
  ok('the new image is shown with its difference to stock (underline, +3 %)', await cell(4, 5).evaluate((e) => e.classList.contains('chg') && !e.classList.contains('pend')));
  await page.click('button:has-text("Verschil met stock")');
  ok('diff mode shows the percentage', /\+3 %/.test(await cell(4, 5).innerText()));
  const dl = page.waitForEvent('download');
  await page.click('main button:has-text("Exporteren")');
  const d = await dl;
  ok('export downloads a zip with the image and a manifest', /\.zip$/.test(d.suggestedFilename()));
  const buf = readFileSync(await d.path());
  ok('the zip is a real zip and holds manifest.json with the not-tested warning', buf.slice(0, 2).toString() === 'PK' && buf.toString('latin1').includes('manifest.json') && /Niet getest op een echte auto/.test(buf.toString('latin1')));
  await page.click('button:has-text("Alle kaarten")');
  await page.waitForSelector('[data-tune-list]');
  await page.click('summary, button:has-text("Verschil tussen twee beelden")');
  await page.click('button:has-text("Toon verschil")');
  await page.waitForSelector('[data-tune-diff]');
  ok('"Verschil tussen twee beelden" lists the changed table', /Boostdoel/.test(await page.evaluate(() => document.querySelector('[data-tune-diff]').innerText)));
  await ctx.close();
}

// ---------------------------------------------------------------- Profielen: proposal as a diff, issues, apply
{
  const { ctx, page, go } = await open('eenvoudig');
  await go('tune?tab=profielen');
  const titles = await page.$$eval('[data-tune-profile]', (p) => p.map((x) => x.closest('.card').querySelector('h2').textContent.trim()));
  ok('four profile cards', JSON.stringify(titles) === JSON.stringify(['Zuinig', 'Meer koppel', 'Lange levensduur', 'Standaard']), JSON.stringify(titles));
  ok('each card says what it does not promise', (await text(page)).match(/Dit belooft het niet/g).length >= 3);
  await page.click('[data-tune-profile="koppel"] button:has-text("Voorstel maken")');
  await page.waitForSelector('[data-tune-proposal="koppel"]');
  const t = await text(page);
  ok('proposal is a diff with a reason per change and old -> new', /Boven 3500 tpm mag het koppel 3 % hoger/.test(t) && /→/.test(t));
  ok('without a limit the koppel proposal is blocked: issues shown, apply off', /Geblokkeerd/.test(t) && await page.locator('button:has-text("Dit voorstel toepassen")').isDisabled());
  await page.click('[data-tune-profile="standaard"] button:has-text("Voorstel maken")');
  await waitText(page, /Dit profiel verandert hier niets/);
  ok('the neutral profile proposes nothing and explains why', true);
  await page.click('[data-tune-profile="zuinig"] button:has-text("Voorstel maken")');
  await page.waitForSelector('[data-tune-proposal="zuinig"]');
  ok('zuinig proposal can be applied', !(await page.locator('button:has-text("Dit voorstel toepassen")').isDisabled()));
  await page.click('button:has-text("Dit voorstel toepassen")');
  await page.click('.dlg button:has-text("Toepassen")');
  await waitText(page, /Nieuw beeld klaar/);
  ok('applying the proposal needs the confirm dialog and gives a new image', true);
  ok('agent proposals point to Agents (a human accepts there)', /Voorstellen van agents/.test(await text(page)));
  await go('tune?tab=profielen', '&tunelimit=450');
  await page.click('[data-tune-profile="koppel"] button:has-text("Voorstel maken")');
  await page.waitForSelector('[data-tune-proposal="koppel"]');
  ok('with a limit the koppel proposal passes', !(await page.locator('button:has-text("Dit voorstel toepassen")').isDisabled()));
  await ctx.close();
}

// ---------------------------------------------------------------- Logs: list, health verdict, baseline, chart, recording
{
  const { ctx, page, go } = await open('expert');
  await go('tune?tab=logs');
  await page.waitForSelector('[data-tune-loglist]');
  ok('logs: three demo logs', (await page.$$eval('[data-tune-loglist] > button', (b) => b.length)) === 3);
  await page.click('[data-tune-loglist] button:has-text("proef met te veel voorsprong")');
  await page.waitForSelector('[data-tune-verdict="stop"]');
  ok('verdict Stop with a plain Stop note and findings', /Stop: niet verder rijden zo/.test(await text(page)) && (await page.$$('[data-tune-findings] .li')).length >= 2);
  ok('without a baseline the finding says "indicatief (forumbron)"', /indicatief \(forumbron\)/.test(await text(page)));
  await page.selectOption('select[aria-label="Vergelijkingslog"]', { label: 'stock, 3e versnelling' });
  await waitText(page, /t\.o\.v\. stock-log/);
  ok('with a baseline the findings say "t.o.v. stock-log"', !/indicatief \(forumbron\)/.test(await text(page)));
  await page.waitForSelector('[data-tune-chart] canvas');
  ok('uPlot chart(s) drawn, one panel per unit', (await page.$$('[data-tune-chart] .chart-panel canvas')).length >= 2);
  ok('klopindicatie is labelled indirect', /indirect/.test(await text(page)));
  await page.click('[data-tune-chart] button.chip[aria-pressed=true]');
  ok('signals can be toggled', (await page.$$('[data-tune-chart] .chart-panel')).length >= 1);
  await page.click('[data-tune-loglist] button:has-text("stock, 3e versnelling")');
  await page.waitForSelector('[data-tune-verdict="goed"]');
  ok('stock log: verdict goed', /Ziet er goed uit/.test(await text(page)));
  await page.fill('input[aria-label="Naam van het log"]', 'mijn proef');
  await page.click('button:has-text("Opname starten")');
  await page.waitForSelector('button:has-text("Stop en bewaar")');
  ok('recording shows a running state', /mijn proef/.test(await text(page)));
  await page.waitForTimeout(1200);
  await page.click('button:has-text("Stop en bewaar")');
  await page.waitForSelector('[data-tune-loglist] button:has-text("mijn proef")');
  ok('a stopped recording appears in the list', (await page.$$('[data-tune-loglist] > button')).length === 4);
  await ctx.close();
}

// ---------------------------------------------------------------- v4.2 Verzoeken: the AI asks, you approve or refuse; count next to Tunen
{
  const { ctx, page, go } = await open('expert');
  await go('tune?tab=ai');
  await page.waitForSelector('[data-tune-requests] [data-tune-request][data-kind="set_limits"]');
  ok('Verzoeken: two open requests and the count next to Tunen in the menu', (await page.innerText('.b-tree .nav-n')).trim().startsWith('2'), await page.innerText('.b-tree'));
  const lim = page.locator('[data-tune-request][data-kind="set_limits"]');
  ok('Verzoeken: shows what and why, approve waits for the retyped limit', /fiche van de versnellingsbak/.test(await lim.innerText()) && !(await lim.locator('button:has-text("Goedkeuren")').isEnabled()));
  await lim.locator('input[aria-label="Koppelgrens overtypen"]').fill('480');
  await lim.locator('button:has-text("Goedkeuren")').click();
  await page.click('button:has-text("Ja, goedkeuren en uitvoeren")');
  await waitText(page, /1 wacht op jou/);
  await page.locator('[data-tune-request][data-kind="apply"] button:has-text("Weigeren")').click();
  await page.click('.dlg button:has-text("Weigeren"), dialog button:has-text("Weigeren")');
  await waitText(page, /Niets dat wacht/);
  ok('Verzoeken: approve and refuse are handled, the menu count is gone', (await page.$$('.b-tree .nav-n')).length === 0);
  await ctx.close();
}

// ---------------------------------------------------------------- AI tab: agent card, proposals (human apply), import, live, werkboek
for (const mode of ['eenvoudig', 'expert']) {
  const { ctx, page, go } = await open(mode);
  await go('tune?tab=ai');
  await page.waitForSelector('[data-tune="ai"] [data-tune-ai-proposal]');
  ok(`[${mode}] AI: the card "Laat je AI tunen" has the MCP command and a copyable starter prompt`, /Laat je AI tunen/.test(await text(page)) && /autocan mcp/.test(await text(page)) && /Tunen met een agent/.test(await text(page)));
  ok(`[${mode}] AI: links to Instellingen, Agents`, (await page.$$('a[href="#settings?tab=agents"]')).length >= 1);
  await page.fill('input[aria-label="Doel voor je AI"]', 'soepeler pedaal');
  ok(`[${mode}] AI: the goal ends up in the starter prompt`, /soepeler pedaal/.test(await text(page)));
  ok(`[${mode}] AI: the proposal shows cells, reasons and a human apply button`, /Rustiger pedaalrespons/.test(await text(page)) && await page.locator('button:has-text("Toepassen als nieuw beeld")').isEnabled());
  // log import: CSV upload, mapping shown
  await page.setInputFiles('#tn-ai-import input[type=file]', { name: 'rit.csv', mimeType: 'text/csv', buffer: Buffer.from('Time (s),RPM,Boost,Onbekend\n0,1000,100,1\n1,2000,150,2\n2,3000,170,3\n') });
  await page.waitForSelector('[data-tune-mapping]');
  ok(`[${mode}] AI: import shows what each column became, and unrecognised columns stay unused`, /3 metingen ingelezen/.test(await text(page)) && /niet herkend/.test(await text(page)));
  ok(`[${mode}] AI: editing the mapping is an Expert thing`, mode === 'expert' ? (await page.$$('[data-tune-mapping] select')).length >= 3 : (await page.$$('[data-tune-mapping] select')).length === 0);
  // live: start a log, watch rows arrive
  await page.fill('input[aria-label="Naam van het log"]', 'live-proef');
  await page.click('#tn-ai-logging button:has-text("Opname starten")');
  await page.waitForSelector('#tn-ai-logging button:has-text("Stop en bewaar")');
  await page.waitForSelector('[data-tune-live] .chart-panel canvas', { timeout: 15000 });
  await page.waitForFunction(() => /metingen in beeld/.test(document.querySelector('main').innerText), null, { timeout: 15000 });
  ok(`[${mode}] AI: live view draws a chart and shows the newest values`, (await page.$$('[data-tune-now] .tn-now-i')).length >= 1);
  await page.click('#tn-ai-logging button:has-text("Stop en bewaar")');
  await page.waitForSelector('#tn-ai-logging button:has-text("Opname starten")');
  // apply the proposal as the human; the werkboek gets an "applied" step
  await page.click('button:has-text("Toepassen als nieuw beeld")');
  await page.click('button:has-text("Ja, nieuw beeld maken")');
  await page.waitForSelector('[data-tune-ai-proposal] :text("Toegepast door jou")', { timeout: 10000 });
  await page.waitForSelector('[data-tune-timeline] :text("Toegepast door jou")', { timeout: 15000 });
  ok(`[${mode}] AI: applying works through the human route and lands in the werkboek`, true);
  // werkboek: a note and a verdict
  await page.fill('textarea[aria-label="Tekst voor het werkboek"]', 'Rit gedaan, voelt rustiger.');
  await page.click('#tn-ai-sessions button:has-text("Toevoegen")');
  await page.waitForSelector('[data-tune-timeline] :text("Rit gedaan")');
  ok(`[${mode}] AI: a note you add shows in the timeline as yours`, /jij/.test(await page.innerText('[data-tune-timeline]')));
  ok(`[${mode}] AI: no claim about real cars outside the one allowed line`, (await text(page)).match(CLAIM).length === 1);
  await ctx.close();
}

// ---------------------------------------------------------------- Functies: learn what a setting does (two dumps -> diff -> name -> save -> share)
for (const mode of ['eenvoudig', 'expert']) {
  const { ctx, page, go } = await open(mode);
  await go('functions');
  await page.waitForSelector('#fn-learn');
  await page.click('#fn-learn button:has-text("Zelf twee uitlezingen plakken")');
  await page.fill('textarea[aria-label="Uitlezing van voor de wijziging"]', '4F 55 54 00 10 20');
  await page.fill('textarea[aria-label="Uitlezing van na de wijziging"]', '4F 55 54 00 30 20');
  await page.click('#fn-learn button:has-text("Vergelijk")');
  await page.waitForSelector('[data-learn-diff]');
  ok(`[${mode}] learn: one byte changed, both numberings shown because the base is not proven`, /Eén byte is veranderd/.test(await text(page)) && /4 of 5/.test(await page.innerText('[data-learn-diff]')));
  ok(`[${mode}] learn: bits are an Expert detail`, mode === 'expert' ? /Bits aan/i.test(await page.innerText('[data-learn-diff]')) : !/Bits aan/i.test(await page.innerText('[data-learn-diff]')));
  await page.fill('input[aria-label="Naam van de wijziging"]', 'Testinstelling aan');
  await page.click('#fn-learn button:has-text("Bewaar als recept")');
  await page.waitForSelector('[data-learn-list] :text("Testinstelling aan")');
  ok(`[${mode}] learn: the saved recipe is listed as self-learned`, /Zelf geleerd/.test(await page.innerText('[data-learn-list]')));
  await page.click('#fn-learn button:has-text("Delen met iemand anders")');
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click('#fn-learn button:has-text("Exporteer mijn recepten")')]);
  ok(`[${mode}] learn: export downloads a json file`, /\.json$/.test(dl.suggestedFilename()));
  const exported = JSON.parse(readFileSync(await dl.path(), 'utf8'));
  ok(`[${mode}] learn: the export has no VIN hash or human flag`, exported.recipes.length === 1 && !('vin_hash' in exported.recipes[0]) && !('human_confirmed' in exported.recipes[0]));
  exported.recipes[0].id = 'geleerd-aaaaaaaaaaaa';
  await page.setInputFiles('#fn-learn input[type=file]', { name: 'van-een-ander.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(exported)) });
  await page.waitForSelector('[data-learn-list] :text("Niet geverifieerd")');
  ok(`[${mode}] learn: an imported recipe is marked not verified`, true);
  await ctx.close();
}

// ---------------------------------------------------------------- Schrijven: live checklist, dry run, typed serial, simulated write
{
  const { ctx, page, go } = await open('expert');
  await go('tune?tab=schrijven');
  await page.waitForSelector('[data-tune-checklist] li');
  const st = () => page.$$eval('[data-tune-checklist] li', (l) => Object.fromEntries(l.map((x) => [x.dataset.check, x.dataset.ok])));
  let s = await st();
  ok('checklist lists the T4 conditions', ['allow_write', 'wired', 'speed', 'rpm', 'battery', 'charger', 'estop', 'backup', 'method', 'checksum', 'dryrun'].every((k) => k in s), Object.keys(s).join(','));
  ok('Wijzigen in de auto toestaan off -> that line is red', s.allow_write === 'false');
  ok('says once that nothing was tested on a real car', ((await text(page)).match(CLAIM) || []).length === 1);
  ok('start is off, with a reason next to it', await page.locator('button:has-text("Schrijven starten")').isDisabled() && (await page.$$('.btn-why .why')).length >= 1);
  await page.evaluate(() => fetch('/api/settings', { method: 'PUT', body: JSON.stringify({ allow_write: true }) }));
  await page.check('input[type=checkbox]');
  await page.waitForFunction(() => document.querySelector('[data-check="allow_write"]')?.dataset.ok === 'true' && document.querySelector('[data-check="charger"]')?.dataset.ok === 'true', null, { timeout: 12000 });
  s = await st();
  ok('the checklist updates live (allow_write and the charger line turned green)', s.allow_write === 'true' && s.charger === 'true');
  ok('the dry-run line is still red before a dry run', s.dryrun === 'false');
  await page.click('button:has-text("Proefrun starten")');
  await page.waitForSelector('[data-tune-flash="running"]');
  ok('progress shows the phases', /Sessie openen/.test(await text(page)) && /Herstart/.test(await text(page)));
  await page.waitForSelector('[data-tune-flash="done"]', { timeout: 15000 });
  await page.waitForSelector('[data-check="dryrun"][data-ok="true"]', { timeout: 10000 });
  ok('dry run finished: the dry-run line is green', true);
  ok('start still off: serial not typed', await page.locator('button:has-text("Schrijven starten")').isDisabled());
  await page.fill('input[aria-label="Serienummer van de ECU"]', 'SIM-0001-DEM');
  ok('a wrong serial keeps start off', await page.locator('button:has-text("Schrijven starten")').isDisabled());
  await page.fill('input[aria-label="Serienummer van de ECU"]', 'SIM-0001-DEMO');
  ok('with everything in order and the serial typed, start is on', !(await page.locator('button:has-text("Schrijven starten")').isDisabled()));
  await page.click('button:has-text("Schrijven starten")');
  await page.click('.dlg button:has-text("Ja, schrijf naar de ECU")');
  await page.waitForSelector('[data-tune-flash="running"]');
  ok('an abort button exists while writing', await page.locator('button:has-text("Afbreken")').isVisible());
  await page.waitForSelector('[data-tune-flash="done"]', { timeout: 15000 });
  ok('simulated write ends with a read-back verification', /Teruglezen klopt/.test(await text(page)));
  await ctx.close();
}
{
  const { ctx, page, go } = await open('expert');
  await go('tune?tab=schrijven');
  await page.evaluate(() => fetch('/api/settings', { method: 'PUT', body: JSON.stringify({ allow_write: true }) }));
  await page.check('input[type=checkbox]');
  await page.fill('input[aria-label="Serienummer van de ECU"]', 'SIM-0001-DEMO');
  await page.waitForFunction(() => document.querySelector('[data-check="charger"]')?.dataset.ok === 'true', null, { timeout: 12000 });
  await page.click('button:has-text("Proefrun starten")');
  await page.waitForSelector('[data-tune-flash="running"]');
  await page.click('button:has-text("Afbreken")');
  await page.click('.dlg button:has-text("Ja, afbreken")');
  await page.waitForSelector('[data-tune-flash="aborted"]');
  ok('abort shows clear recovery steps', /Wat nu te doen/.test(await text(page)) && /back-up terug/.test(await text(page)));
  await ctx.close();
}
{
  const { ctx, page, go } = await open('expert');
  await go('tune?tab=schrijven', '&tunefam=mm10ja');
  await page.waitForSelector('[data-tune-checklist] li');
  const t = await text(page);
  ok('MM10JA: AutoCAN says it does not write this ECU itself and points to export + a tool', /AutoCAN schrijft deze ECU niet zelf/.test(t) && /Exporteer het bewerkte bestand/.test(t));
  ok('MM10JA: no security bypass claimed', /geen beveiligingssleutels/.test(t));
  const s = await page.$$eval('[data-tune-checklist] li', (l) => Object.fromEntries(l.map((x) => [x.dataset.check, x.dataset.ok])));
  ok('MM10JA: no method plug-in (red) and unknown checksum counts as not in order', s.method === 'false' && s.checksum === 'null');
  ok('MM10JA: start can never be enabled', await page.locator('button:has-text("Schrijven starten")').isDisabled());
  await ctx.close();
}

// ---------------------------------------------------------------- v5 closer (audit 2026-12-16): the pro parts actually work
{
  const { ctx, page, go } = await open('eenvoudig');
  const before = errors.length;
  // Overzicht > Gereedschap: Formaten used to crash (an id string where the image object was expected)
  await go('tune');
  await page.click('[role=group][aria-label="Gereedschap"] button:has-text("Formaten")');
  try { await page.waitForSelector('[data-tune-pro-formats] #tn-fmt-export', { timeout: 8000 }); ok('[closer] Formaten opens with the export card for the chosen image', true); }
  catch { ok('[closer] Formaten opens with the export card for the chosen image', false, (await text(page)).slice(0, 200)); }
  ok('[closer] Formaten: no page error', errors.length === before, errors.slice(before).join(' | '));
  await page.click('[role=group][aria-label="Gereedschap"] button:has-text("Checksum")').catch(() => {});
  // Werkplaats: sub-tabs are real tabs (aria-selected, visible), wiping uses the app dialog, receiving uses buttons
  await go('tune?tab=werkplaats');
  await page.waitForSelector('[role=tablist][aria-label="Werkplaats"] [role=tab]');
  const sel0 = await page.$$eval('[role=tablist][aria-label="Werkplaats"] [role=tab]', (b) => b.map((x) => x.getAttribute('aria-selected')));
  ok('[closer] Werkplaats tabs carry aria-selected (first chosen)', JSON.stringify(sel0) === JSON.stringify(['true', 'false', 'false', 'false']), JSON.stringify(sel0));
  const bg = await page.$eval('[role=tablist][aria-label="Werkplaats"] [role=tab][aria-selected=true]', (b) => getComputedStyle(b).backgroundColor);
  const bg2 = await page.$eval('[role=tablist][aria-label="Werkplaats"] [role=tab][aria-selected=false]', (b) => getComputedStyle(b).backgroundColor);
  ok('[closer] the chosen Werkplaats tab looks chosen', bg !== bg2, `${bg} vs ${bg2}`);
  await page.focus('#ws-tab-klanten');
  await page.keyboard.press('ArrowRight');
  ok('[closer] arrow key moves to the next Werkplaats tab', (await page.getAttribute('#ws-tab-voertuigen', 'aria-selected')) === 'true');
  await page.click('#ws-tab-uitwisselen');
  ok('[closer] Uitwisselen: Controleren and Importeren are buttons', (await page.$$('[data-ws-receive] button')).length === 2);
  await page.click('#ws-tab-klanten');
  await page.waitForSelector('[role=tabpanel] .card');
  await page.fill('[role=tabpanel] .card:has-text("Nieuwe klant") input >> nth=0', 'Testklant (demo)');
  await page.click('[role=tabpanel] .card:has-text("Nieuwe klant") button:has-text("Toevoegen")');
  await page.waitForSelector('[role=tabpanel] .card:has-text("Testklant (demo)")', { timeout: 6000 }).catch(() => {});
  const wipe = page.locator('[role=tabpanel] .card:has-text("Testklant (demo)") button:has-text("Wissen")').first();
  if (await wipe.count()) {
    let native = false;
    page.once('dialog', async (d) => { native = true; await d.dismiss(); });
    await wipe.click();
    await page.waitForSelector('.dlg', { timeout: 4000 }).catch(() => {});
    ok('[closer] wiping a customer asks in the app dialog, not confirm()', !native && (await page.$('.dlg')) !== null);
    await page.click('.dlg button:has-text("Annuleren")').catch(() => {});
  } else ok('[closer] wiping a customer asks in the app dialog, not confirm()', false, 'no customer in the demo');
  // Signalen: the module comes from the scan, the inputs are styled, the form row wraps
  await go('tune?tab=signalen');
  await page.waitForSelector('[data-discover-form]');
  ok('[closer] Signalen: module picker with the modules of the scan', (await page.$$('[data-discover-module] option')).length >= 3);
  ok('[closer] Signalen: inputs use the app style', await page.$$eval('[data-discover-form] input', (l) => l.length > 0 && l.every((x) => x.classList.contains('inp'))));
  ok('[closer] Signalen: the form row wraps', await page.$eval('[data-discover-form]', (e) => getComputedStyle(e).flexWrap === 'wrap'));
  // Kaartzoeker: search is enabled with the chosen image, rows open with the keyboard
  await go('tune?tab=kaarten');
  await page.click('#tune-kaarten-pro [role=group] button:has-text("Kaartzoeker")');
  await page.waitForSelector('[data-mapfind]');
  const search = page.locator('[data-mapfind] button:has-text("zoeken")').first();
  ok('[closer] Kaarten zoeken is usable right away (chosen image)', await search.isEnabled());
  await search.click();
  try {
    await page.waitForSelector('[data-mapfind-row]', { timeout: 8000 });
    ok('[closer] found rows are focusable', (await page.getAttribute('[data-mapfind-row]', 'tabindex')) === '0');
    await page.focus('[data-mapfind-row]');
    await page.keyboard.press('Enter');
    await page.waitForSelector('[data-mapfind-open]', { timeout: 4000 });
    ok('[closer] Enter opens a found map', true);
  } catch (e) { ok('[closer] Kaartzoeker rows work with the keyboard', false, e.message.slice(0, 120)); }
  // Pro-editor: the demo tables are the definition's tables; axes editable per definition; copy without a selection; checked before apply
  await page.click('#tune-kaarten-pro [role=group] button:has-text("Pro-editor")');
  await page.waitForSelector('select[aria-label="Groep of tabel voor de pro-editor"]');
  const opts = await page.$$eval('select[aria-label="Groep of tabel voor de pro-editor"] option', (o) => o.map((x) => x.value));
  ok('[closer] editor packs follow the definition (cat:begrenzers)', opts.includes('pack:cat:begrenzers') && !opts.some((v) => /demo\)/.test(v)), opts.join(','));
  await page.selectOption('select[aria-label="Groep of tabel voor de pro-editor"]', 'table:Ontsteking_basis');
  await page.waitForSelector('[data-pro-editor] [data-pro-grid]');
  ok('[closer] X axis editable, Y axis read-only with a reason', (await page.getAttribute('[data-pro-axis="x"]', 'data-editable')) === '1'
    && (await page.getAttribute('[data-pro-axis="y"]', 'data-editable')) === '0' && /alleen-lezen/.test(await page.textContent('[data-pro-axis="y"]')));
  ok('[closer] Kopieer works without a selection (whole table)', await page.locator('[data-pro-editor] button:has-text("Kopieer tabel")').isEnabled());
  const ax = page.locator('[data-pro-axis="x"] input').nth(3);
  await ax.fill('2600'); await ax.press('Enter');
  await page.waitForFunction(() => /aspunt/.test(document.querySelector('[data-pro-editor]').innerText), null, { timeout: 6000 }).catch(() => {});
  ok('[closer] an axis point counts as a change', /1 aspunt/.test(await page.textContent('[data-pro-editor]')));
  await page.click('[data-pro-editor] button:has-text("nieuw beeld")');
  try { await page.waitForSelector('[data-pro-axis-confirm]', { timeout: 6000 }); ok('[closer] an axis shift over 10 % asks the human to confirm before apply', true); }
  catch { ok('[closer] an axis shift over 10 % asks the human to confirm before apply', false, (await page.textContent('[data-pro-editor]')).slice(-300)); }
  await page.click('[data-pro-editor] button:has-text("Tabel terugzetten")');
  await page.click('[data-pro-grid] td[data-rc="0,0"]');
  await page.selectOption('[data-pro-editor] select[aria-label="Bewerking"]', 'set');
  await page.fill('[data-pro-editor] input[aria-label="Waarde"]', '99');
  await page.click('[data-pro-editor] button:has-text("Toepassen")');
  // wait until the operation has really landed in the grid before asking for a new image (race seen ~1 in 4 runs)
  await page.waitForFunction(() => /\b99\b/.test(document.querySelector('[data-pro-grid] td[data-rc="0,0"]')?.innerText || ''), null, { timeout: 15000 }).catch(() => {});
  await page.click('[data-pro-editor] button:has-text("nieuw beeld")');
  await page.waitForFunction(() => { const t = document.querySelector('[data-pro-editor]').innerText; return /Geblokkeerd/.test(t) && /buiten/.test(t); }, null, { timeout: 15000 }).catch(() => {});
  ok('[closer] the range check runs before apply and blocks 99° (max 45)', /Geblokkeerd/.test(await page.textContent('[data-pro-editor]')) && /buiten/.test(await page.textContent('[data-pro-editor]')));
  // Logs: sensor forms per type (JSON only for experts), dyno runs, road load, column mapping, sheet delete
  await go('tune?tab=logs');
  await page.click('button.disc-b:has-text("Sensoren en Dyno")');
  await page.waitForSelector('[data-tune-sensors]');
  ok('[closer] eenvoudig: no JSON editor for sensors', (await page.$$('button:has-text("als JSON")')).length === 0);
  await page.click('[data-tune-sensors] button:has-text("Sensor toevoegen")');
  await page.selectOption('[data-sensor-form] select[aria-label="Soort sensor"]', 'dbc_analog');
  ok('[closer] a form per sensor type (0-5 V asks for the volt signal and two calibration points)', (await page.$('[data-sensor-form="dbc_analog"] input[aria-label="Volt-signaal (sleutel)"]')) !== null
    && (await page.$('[data-sensor-form="dbc_analog"] input[aria-label="Waarde bij hoog"]')) !== null);
  await page.waitForSelector('[data-tune-dyno-pro]');
  const dt = await page.textContent('[data-tune-dyno-pro]');
  ok('[closer] dyno: road load, saved runs, column mapping and sheet delete are there', /uitrollen/.test(dt) && /Bewaarde runs/.test(dt) && /Kolommen zelf kiezen/.test(dt) && /Blad wissen/.test(dt));
  ok('[closer] no page errors in the pro parts', errors.length === before, errors.slice(before).join(' | '));
  await ctx.close();
}
{
  const { ctx, page, go } = await open('expert', 390);
  await go('tune?tab=kaarten');
  await page.waitForSelector('[data-tune-list] .s');
  const cut = await page.$$eval('[data-tune-list] .s', (l) => l.filter((x) => x.scrollWidth > x.clientWidth + 1).length);
  ok('[closer 390] map list subtitles wrap instead of being cut off', cut === 0, `cut=${cut}`);
  await go('tune?tab=logs');
  await page.click('button.disc-b:has-text("Sensoren en Dyno")');
  await page.waitForSelector('[data-tune-sensors]');
  ok('[closer expert] JSON channel editor is available for experts', (await page.$$('button:has-text("als JSON")')).length === 1);
  ok('[closer 390] no horizontal page scroll in Logs pro', await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
  await ctx.close();
}

// ---------------------------------------------------------------- phone: no sideways scroll, nothing cut
for (const mode of ['eenvoudig', 'expert']) {
  const { ctx, page, go } = await open(mode, 360);
  for (const h of ['tune', 'tune?tab=kaarten', 'tune?tab=kaarten&kaart=Ontsteking_basis', 'tune?tab=profielen', 'tune?tab=logs', 'tune?tab=ai', ...(mode === 'expert' ? ['tune?tab=schrijven'] : [])]) {
    await go(h);
    await page.waitForTimeout(500);
    ok(`[360 ${mode}] ${h}: no horizontal page scroll`, await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
    const cut = await page.$$eval('main > .tabsbar .tabsbtn', (b) => b.filter((x) => x.scrollWidth > x.clientWidth + 1).length);
    ok(`[360 ${mode}] ${h}: no tab label cut off`, cut === 0);
  }
  await ctx.close();
}

ok('no console or page errors', errors.length === 0, errors.slice(0, 4).join(' | '));
await browser.close();
process.exit(failed ? 1 : 0);
