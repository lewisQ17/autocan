// Browser checks for autocan/web, driven by tests/web/test_web.py.
// usage: node ui_e2e.mjs <base-url> <mode>   mode = "mock" | "real"
// Exits 0 when all checks pass; prints one line per check.
import { createRequire } from 'module';
import { existsSync } from 'fs';

function loadPlaywright() {
  const roots = [process.env.PLAYWRIGHT_ROOT, process.cwd() + '/node_modules/', process.env.HOME + '/node_modules/'].filter(Boolean);
  for (const r of roots) {
    try { return createRequire(r.endsWith('/') ? r : r + '/')('playwright-core'); } catch { /* try next */ }
  }
  return null;
}
const pw = loadPlaywright();
if (!pw) { console.log('SKIP playwright-core not found'); process.exit(77); }
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const [, , base, mode] = process.argv;

let failed = 0;
const ok = (name, cond, extra = '') => { console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${extra ? ' — ' + extra : ''}`); if (!cond) failed++; };

const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
// The first-run tour has its own check below; here every page starts as a returning user.
await ctx.addInitScript(() => { try {
  localStorage.setItem('autocan.tourDone', 'true');
  // Most checks below are about the full (Expert) screens; the v3 Eenvoudig sections switch explicitly with setMode().
  if (localStorage.getItem('autocan.mode') === null) localStorage.setItem('autocan.mode', '"expert"');
} catch { /* private mode */ } });
const page = await ctx.newPage();
const errors = [];
page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
page.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
const text = () => page.evaluate(() => document.body.innerText);
const wait = (ms) => page.waitForTimeout(ms);

// Generous defaults: the whole suite runs other CPU-heavy tests at the same time, and a loaded machine must not
// make a correct UI fail. Every wait polls a condition, so a fast machine is not slowed down.
const SLOW = Number(process.env.E2E_SLOW || 3);
const setMode = (m) => page.evaluate((v) => localStorage.setItem('autocan.mode', JSON.stringify(v)), m);
async function waitText(re, ms = 6000) {
  ms *= SLOW;
  const t0 = Date.now();
  while (Date.now() - t0 < ms) { if (re.test(await text())) return true; await wait(100); }
  return false;
}
async function waitFor(fn, ms = 10000, arg = null) {
  try { await page.waitForFunction(fn, arg, { timeout: ms * SLOW, polling: 100 }); return true; } catch { return false; }
}
async function settleTab() {   // a screen is rendered when its page container exists and the layout stopped moving
  await page.waitForSelector('main > .page', { timeout: 20000 * SLOW });
  await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
}

if (mode === 'mock') {
  // Start disconnected; connect to the demo car via the discovered presets.
  await page.goto(`${base}/index.html?mock=1&scripts=0&conn=0#connect`);
  ok('connect screen renders', await waitText(/Gevonden adapters/));
  ok('discovery groups shown', await waitText(/Eigen adapter — Flipper CAN3/) && /Simulator \/ demo/.test(await text()));
  ok('macOS incoming port hidden', !/Bluetooth-Incoming-Port/.test(await text()));
  await page.click('.ad:has-text("Demo-auto") button');
  ok('connects to demo car', await waitText(/Naar mijn auto/, 8000));

  await page.goto(`${base}/index.html?mock=1&scripts=0&conn=0#overview`);   // the old Overzicht address opens the folded details of Thuis
  ok('thuis empty state (no adapter, no scan)', await waitText(/nog geen adapter verbonden|nog niet gescand/i));
  ok('#overview opens the scan details on Thuis', await waitText(/Details van de scan/) && await waitText(/Na een scan staan hier/));

  // Connected session: scan job progress
  await page.goto(`${base}/index.html?mock=1&scripts=0#overview`);
  await waitText(/Hoe gaat het met mijn auto/);
  await page.click('main button:text-is("Scan")');   // the v6 toolbar has its own Scan (hidden on a phone)
  ok('scan job shows progress', await waitText(/Scan: Bezig|Bezig/, 4000));
  ok('scan job finishes', await waitText(/Scan klaar/, 15000));

  // DTCs: expand, clear with confirm
  await page.goto(`${base}/index.html?mock=1&scripts=0#dtc`);
  await waitText(/P0420/);
  await page.click('.dtc-row >> nth=0');
  ok('dtc expands with explanation', await waitText(/Wat betekent dit/i));
  ok('freeze frame shown', await waitText(/Momentopname bij de fout/i, 4000));
  await page.click('main button:has-text("Wissen")');
  ok('clear asks for confirmation', await waitText(/keuringstests beginnen opnieuw/));
  await page.click('button:has-text("Annuleren")');
  ok('cancel keeps codes', /P0420/.test(await text()));
  await page.click('main button:has-text("Wissen")');
  await page.click('button:has-text("Ja, wis de codes")');
  ok('clear result shown', await waitText(/Codes gewist|Gedeeltelijk gewist/, 6000));
  await page.click('.dlg button:has-text("Sluiten")');

  // KB search
  await page.click('button:has-text("Opzoeken")');
  await page.fill('input[type=search]', 'P0301');
  ok('kb exact code lookup', await waitText(/Ontstekingsfout cilinder 1/));
  await page.fill('input[type=search]', 'Z9999');
  ok('kb not found message', await waitText(/Niets gevonden/));

  // Live: values arrive, explanation on tap
  await page.goto(`${base}/index.html?mock=1&scripts=0#live`);
  ok('live gauges', await waitText(/Toerental/));
  await page.click('.lv-row >> nth=0');
  ok('live value explanation', await waitText(/Normaal:/));
  await page.click('.ph .actions button:has-text("Stop")');
  ok('live stops', await waitText(/Start/));

  // CAN monitor: rows, expand bits
  await page.goto(`${base}/index.html?mock=1&scripts=0#can`);
  await waitFor(() => document.querySelectorAll('.can-row').length > 10, 10000);
  const rows = await page.locator('.can-row').count();
  ok('can rows present', rows > 10, `${rows} rows`);
  await page.click('.can-row >> nth=2');
  ok('can bit grid', await waitText(/veranderde in de laatste 2 s/));
  await page.click('button:has-text("Zenden")');
  ok('send panel locked by default', await waitText(/Zenden staat uit/));

  // ECU console: quick button + locked write service
  await page.goto(`${base}/index.html?mock=1&scripts=0#ecus`);
  await waitText(/Motor \(ECM\)/);
  await page.selectOption('#uds-console select', '7e0');
  await page.click('.chip:has-text("VIN")');
  ok('uds VIN decoded', await waitText(/VIN: ZARFAEBN6K7612345/));
  await page.fill('#uds-console form input', '2e f1 90 00');
  ok('write service locked', await waitText(/Schrijfdienst geblokkeerd/));
  await page.fill('#uds-console form input', '22 12 34');
  await page.click('#uds-console button[type=submit]');
  ok('nrc text shown', await waitText(/requestOutOfRange/));

  // Settings: allow_send needs confirmation
  await page.goto(`${base}/index.html?mock=1&scripts=0#settings`);
  await waitText(/Veiligheid/);
  await page.click('label.switch:has-text("CAN-berichten zenden")');
  ok('allow_send confirm dialog', await waitText(/Nooit tijdens het rijden/));
  await page.click('.dlg button:has-text("Annuleren")');
  ok('allow_send still off', !(await page.locator('label.switch:has-text("CAN-berichten zenden") input').isChecked()));
  await page.click('button:has-text("Toon het logboek")');
  ok('log lines shown', await waitText(/AutoCAN 0\.1\.0 gestart/));

  // Recordings
  await page.goto(`${base}/index.html?mock=1&scripts=0#rec`);
  ok('recordings list', await waitText(/raam-open-dicht\.jsonl/));
  ok('recording shows elapsed time on the Opnames screen', await waitText(/Duur/) && /\b1[23]:\d{2}\b/.test(await text()));
  ok('recording shows elapsed time in the status bar',
    await waitFor(() => /\d+:\d{2} · /.test((document.querySelector('.b-stat [data-seg="opname"]') || {}).textContent || ''), 4000));
  await page.click('button:has-text("Stop opname")');
  ok('recording stops', await waitText(/Start opname/));

  ok('default theme is dark', (await page.evaluate(() => document.documentElement.dataset.theme)) === 'dark');

  // Desktop tree (v6 shell): only the workspace scrolls; the tree and the status bar stay in view at the bottom of a long page
  await page.setViewportSize({ width: 1366, height: 700 });
  await page.goto(`${base}/index.html?mock=1&scripts=0#dtc`);
  await settleTab();
  await page.evaluate(() => { const c = document.querySelector('.b-c'); c.scrollTop = 99999; window.scrollTo(0, 99999); });
  await wait(200);
  const rail = await page.evaluate(() => {
    const t = document.querySelector('.b-tree').getBoundingClientRect(); const st = document.querySelector('.b-stat').getBoundingClientRect(); const c = document.querySelector('.b-c');
    return { top: t.top, bottom: t.bottom, stat: st.bottom, vh: innerHeight, long: c.scrollHeight > c.clientHeight, scrolled: c.scrollTop > 0, page: document.documentElement.scrollHeight - innerHeight };
  });
  ok('tree and status bar stay in view while the workspace scrolls', rail.long && rail.scrolled && rail.page <= 0 && rail.top >= 0 && rail.bottom <= rail.vh + 1 && Math.abs(rail.stat - rail.vh) < 1.5, JSON.stringify(rail));

  // Every tab at both sizes: no horizontal overflow
  for (const [w, h] of [[390, 844], [1366, 900]]) {
    await page.setViewportSize({ width: w, height: h });
    for (const tab of ['home', 'dash', 'connect', 'overview', 'dtc', 'live', 'can', 'ecus', 'rec', 'settings', 'drive', 'trips', 'scripts', 'coding', 'woorden']) {
      await page.goto(`${base}/index.html?mock=1#${tab}`);
      await settleTab();
      await wait(300);                       // let async lists/charts of this screen settle before measuring
      const ov = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      ok(`no overflow ${tab} @${w}`, ov <= 0, `${ov}px`);
    }
  }

  // ---------------- v2 tabs (phone size)
  await page.setViewportSize({ width: 390, height: 844 });
  const V2 = `${base}/index.html?mock=1`;

  // Noodstop is on every screen while something can run; hidden when nothing can.
  // A script with a `doe` step can act on the car (?acting=1 turns on the mirror demo); a warn-only script cannot.
  for (const tab of ['home', 'dash', 'drive', 'trips', 'scripts', 'coding', 'overview', 'settings']) {
    await page.goto(`${base}/index.html?mock=1&acting=1#${tab}`);
    await settleTab();
    // the button follows the app state, which can arrive a moment after the screen: poll
    ok(`noodstop visible on ${tab}`, await waitFor(() => { const e = document.querySelector('.estop-fab'); return !!e && e.getBoundingClientRect().width > 0; }, 6000));
  }
  await page.goto(`${base}/index.html?mock=1&scripts=0#drive`);
  await settleTab();
  ok('noodstop hidden when nothing can run', !(await page.locator('.estop-fab').isVisible()));
  await page.goto(`${V2}#drive`);
  await settleTab();
  await waitFor(() => !!document.querySelector('.b-stat'), 6000);
  await wait(1500);                          // give the state time to arrive: the button must stay away, not just be late
  ok('noodstop hidden when only a warn-only script is on', !(await page.locator('.estop-fab').isVisible()));
  await page.goto(`${base}/index.html?mock=1&acting=1#scripts`);
  await settleTab();
  await page.click('.estop-fab');
  ok('noodstop trips with one tap', await waitText(/Noodstop actief/, 4000));
  ok('noodstop button gone while active', !(await page.locator('.estop-fab').isVisible()));
  await page.click('.estop-banner button:has-text("Opheffen")');
  ok('release asks confirmation', await waitText(/Noodstop opheffen\?/, 3000));
  await page.click('.dlg button:has-text("Ja, opheffen")');
  ok('release restores', await waitFor(() => !document.querySelector('.estop-banner'), 4000));

  // ---------------- v3: Thuis, Mijn scherm, zoeken, uitleg, modes (Eenvoudig is the default for a car owner)
  await setMode('eenvoudig');
  await page.goto(`${V2}#home`);
  await settleTab();
  ok('home verdict from fault codes', await waitText(/foutcodes? gevonden/, 8000));
  ok('home: kan ik rijden', await waitFor(() => /Voorzichtig|Liever niet/.test(document.querySelector('.hv-answer').textContent), 8000));
  ok('home: next action points to codes', await page.locator('.hv-next button:has-text("Bekijk foutcodes")').count() >= 1);
  ok('home: no claim about a real car', /nog nooit op een echte auto getest/.test(await text()));
  await page.click('.hv-next button:has-text("Bekijk foutcodes")');
  await page.waitForSelector('.dtc-row', { timeout: 8000 * SLOW });
  ok('home CTA navigates', page.url().endsWith('#dtc'));
  await page.goto(`${base}/index.html?mock=1&scripts=0&conn=0#home`);
  await settleTab();
  ok('home says unknown when disconnected', await waitText(/We weten het nog niet/, 6000) && /Naar Verbinden/.test(await text()));
  ok('home shows no invented values when disconnected: no tiles at all, only the way to Verbinden', (await page.locator('.tile').count()) === 0 && !/\d+,\d V/.test(await page.locator('main').innerText()));

  // Mijn scherm: live tiles, unknown stays a dash, per-channel rate in expert, reorder, add, persist, presets, full-screen, mirror
  await page.goto(`${V2}&moving=1&acting=1#dash`);   // acting=1: a script that can act, so the noodstop shows
  await page.waitForSelector('.dash-grid');
  ok('dashboard renders live values', await waitFor(() => /\d/.test(document.querySelector('.dtile .dt-arc svg.arc text').textContent), 8000));
  ok('dashboard: unknown value stays a dash', await waitFor(() => [...document.querySelectorAll('.dtile')].some((t) => /Brandstofniveau/.test(t.textContent) && /onbekend/.test(t.textContent)), 8000));
  await page.click('button:has-text("Aanpassen")');
  await page.waitForSelector('.dt-edit');
  const firstName = await page.locator('.dt-name').first().textContent();
  await page.click('.dtile >> nth=0 >> button[aria-label$="naar achteren"]');
  ok('reorder moves tile', await waitFor((n) => document.querySelectorAll('.dt-name')[1].textContent === n, 3000, firstName));
  await page.click('button:has-text("Waarde toevoegen")');
  await page.waitForSelector('.pick');
  ok('catalogue includes manufacturer values', await waitText(/Roetfilter vulling/, 6000));
  await page.fill('.sheet input[type=search]', 'Roetfilter');
  await page.click('.pick:has-text("Roetfilter") button:has-text("Toevoegen")');
  await page.keyboard.press('Escape');
  ok('tile added', await waitFor(() => [...document.querySelectorAll('.dt-name')].some((n) => /Roetfilter/.test(n.textContent)), 3000));
  await page.reload();
  await page.waitForSelector('.dash-grid');
  ok('layout persists after reload', await waitFor(() => [...document.querySelectorAll('.dt-name')].some((n) => /Roetfilter/.test(n.textContent)), 5000));
  await page.click('button.preset:has-text("Turbo")');
  ok('preset adds a page', await waitFor(() => document.querySelector('.dash-tabs .seg button[aria-pressed="true"]').textContent.includes('Turbo'), 3000));
  await setMode('expert');
  await page.reload();
  await page.waitForSelector('.dash-grid');
  ok('expert shows per-channel Hz', await waitFor(() => [...document.querySelectorAll('.dt-foot')].some((f) => /\d+,?\d*\/s/.test(f.textContent)), 8000));
  await page.evaluate(() => localStorage.removeItem('autocan.dashboards'));
  await setMode('eenvoudig');
  await page.reload();
  await page.waitForSelector('.dash-grid');
  await page.click('.ph button:has-text("Volledig scherm")');
  await page.waitForSelector('.dash-focus');
  ok('full-screen hides navigation', !(await page.locator('.tabbar').isVisible()));
  // the button follows the app state (something can run); on a loaded machine that state arrives a moment after the screen: poll
  ok('noodstop stays on full-screen', await waitFor(() => { const e = document.querySelector('.estop-fab'); return !!e && e.getBoundingClientRect().width > 0; }, 8000));
  await page.click('.dash-focus-bar button:has-text("Spiegel uit")');
  ok('mirror mode flips the tiles', await waitFor(() => getComputedStyle(document.querySelector('.dash-grid')).transform !== 'none', 3000));
  await page.click('.dash-focus-bar button:has-text("Spiegel aan")');
  await page.click('.dash-focus-bar button:has-text("Sluiten")');
  await page.waitForSelector('.tabbar button');

  // Export button: CSV of what is on screen
  await page.goto(`${V2}&moving=1&acting=1#dash`);   // acting=1: a script that can act, so the noodstop shows
  await page.waitForSelector('.dash-grid');
  await page.click('button:has-text("Aanpassen")');
  const [download] = await Promise.all([page.waitForEvent('download', { timeout: 8000 * SLOW }), page.click('main button:has-text("Exporteren")')]);
  ok('export button downloads a csv', /\.csv$/.test(download.suggestedFilename()));

  // Global search: codes, screens, signals; result opens the screen
  await page.goto(`${V2}#home`);
  await settleTab();
  await page.click('.b-msearch');   // v6 shell: search in the menu bar on a phone
  await page.fill('.sr-input', 'koelvloeistof');
  ok('search finds a value and glossary', await waitFor(() => document.querySelectorAll('.sr-row').length > 0, 6000) && /Waarde|Uitleg/.test(await text()));
  await page.fill('.sr-input', 'P0420');
  ok('search finds the fault code', await waitFor(() => [...document.querySelectorAll('.sr-row')].some((r) => /P0420/.test(r.textContent)), 8000));
  await page.fill('.sr-input', 'Instelling');
  await waitFor(() => [...document.querySelectorAll('.sr-row')].some((r) => /Instellingen/.test(r.textContent)), 6000);
  await page.keyboard.press('Enter');
  ok('search result navigates', await waitFor(() => location.hash === '#settings', 4000));

  // 'Wat betekent dit?': explanation sheet, and glossary screen
  await page.goto(`${V2}#home`);
  await settleTab();
  await page.click('button[aria-label="Wat betekent Accu?"]');
  ok('help sheet opens with plain explanation', await waitText(/Begrepen/, 3000) && /volt/.test(await text()));
  await page.click('.sheet button:has-text("Begrepen")');
  await page.goto(`${base}/index.html?mock=1#woorden`);
  await settleTab();
  ok('glossary lists terms', /Motorlampje/.test(await text()) && /OBD-poort/.test(await text()));

  // Old navigation is gone: a removed route falls back to the start screen. v6 shell (app.js `fallback`): Topologie once the car was
  // scanned (the demo car is), else Thuis.
  await page.goto(`${base}/index.html?mock=1#ai`);
  await settleTab();
  ok('removed AI route falls back to the start screen', await waitFor(() => /Topologie|Hoe gaat het met mijn auto/.test(document.querySelector('main').innerText), 6000));

  // Mock labels itself on Thuis too (never mistaken for a real car)
  await page.goto(`${base}/index.html?mock=1#home`);
  await settleTab();
  ok('demo data labelled on Thuis', await waitText(/Demo: voorbeeldgegevens/));

  // Rijden: labelled indirect knock, gear from live signals, unknown stays a dash.
  await page.goto(`${V2}&moving=1&trip=1#drive`);
  await page.waitForSelector('svg.ck-arc');
  ok('cockpit shows speed and gear', await waitFor(() => /km\/u/.test(document.querySelector('svg.ck-arc').textContent) && !/versnelling onbekend/.test(document.querySelector('svg.ck-arc').textContent), 8000));
  // Eenvoudig: no indirect knock estimate and no jargon; the pressure tile is "Inlaatdruk" with an explanation (not "Turbodruk": a car
  // without a turbo has the same value, v3.2). Expert keeps "Klop (indirect)" and "Inlaatdruk (boost)".
  ok('knock estimate is Expert only', !/Klop \(indirect\)/.test(await text()));
  ok('boost tile in plain words', /Inlaatdruk/.test(await text()) && !/\(boost\)/.test(await text()) && (await page.locator('button[aria-label="Wat betekent Inlaatdruk?"]').count()) === 1);
  await setMode('expert');
  await page.reload();
  await page.waitForSelector('svg.ck-arc');
  ok('expert: knock is labelled indirect', await waitFor(() => /Klop \(indirect\)/.test(document.querySelector('main').innerText), 6000));
  ok('expert: boost tile', /Inlaatdruk \(boost\)/.test(await text()));
  await setMode('eenvoudig');
  ok('demo note is not repeated on Rijden (only Thuis has it)', !/Demo: voorbeeldgegevens/.test(await text()));
  await page.goto(`${base}/index.html?mock=1&scripts=0&conn=0#drive`);
  await page.waitForSelector('svg.ck-arc');
  await wait(600);
  const arcTxt = await page.evaluate(() => document.querySelector('.ck-arc-card').textContent);   // the dial and the labelled engine-speed bar under it
  ok('no invented numbers when disconnected', /versnelling onbekend/.test(arcTxt) && /toerental\s*onbekend/i.test(arcTxt) && !/\d+ km\/u/.test(arcTxt));

  // Ritten: score, sub-scores, timeline, tips
  await page.goto(`${V2}#trips`);
  await page.waitForSelector('.trip-score');
  ok('trip list', /Leuven/.test(await text()));
  await page.click('.li.btnlike >> nth=0');
  ok('trip detail score + timeline', await waitText(/Tijdlijn/) && /Zuinig/.test(await text()) && /Tips/.test(await text()));
  ok('events labelled', /Koude motor te hard belast/.test(await text()));

  // Scripts: per-line errors, autocomplete, dry run
  await page.goto(`${V2}#scripts`);
  await page.waitForSelector('.ed-ta');
  await page.fill('.ed-ta', 'alls snelheid > 100');
  await page.waitForSelector('.ed-gutter .e', { timeout: 8000 });
  ok('error marked on the right line', (await page.locator('.ed-gutter .e').first().textContent()) === '1');
  ok('errors listed with line numbers', await waitText(/Regel 1:/));
  await page.fill('.ed-ta', 'script "x"\nals toer');
  ok('autocomplete offers names', await waitFor(() => [...document.querySelectorAll('.chips .chip')].some((c) => c.textContent === 'toerental'), 4000));
  await page.click('.chips .chip:has-text("toerental")');
  ok('autocomplete inserts', (await page.inputValue('.ed-ta')).endsWith('toerental'));
  await page.fill('.ed-ta', 'script "Demo proef"\nals snelheid > 1\n  melding "x"\n');
  await page.click('button:has-text("Droogtest")');
  ok('dry run reports', await waitText(/er is niets verzonden/, 8000));
  ok('editor links to the library instead of carrying its own examples', /Begin vanuit de bibliotheek/.test(await text()) && !/Gebruik dit voorbeeld/.test(await text()));
  ok('editor has no second log', !/Laatste acties van je scripts/.test(await text()));

  // Functies: plan shows the per-byte diff and the alignment steps; writing needs the acknowledgement.
  await setMode('expert');                // Coderen is an Expert tab of Functies: it stays closed in Eenvoudig, also by address
  await page.goto(`${base}/index.html?mock=1&scripts=0#coding`);
  await page.waitForSelector('.fn');
  ok('not-tested warning present', /Nog nooit op een echte auto/.test(await text()));
  await page.selectOption('.card select', '18da40f1');
  await page.fill('input.inp.mono', 'f1a5');
  await page.click('button:has-text("Blok lezen")');
  ok('block read', await waitText(/Gelezen: 220 bytes/, 6000));
  await page.click('.fn:has-text("Filepiloot") label.fn-head');
  await page.click('label.check:has-text("eigen verantwoordelijkheid")');   // driver assist: the extra safety confirmation
  await page.click('button:has-text("Maak plan")');
  ok('plan shows diff', await waitFor(() => document.querySelector('.diff-bits .chg') !== null, 6000));
  ok('plan says what follows: align the other modules, then the calibrations', /Andere modules afstemmen/.test(await text()) && /kalibre/i.test(await text()));
  await page.click('button:has-text("Schrijven")');
  ok('write dialog warns', await waitText(/Echt schrijven/, 4000));
  ok('write blocked without ack', await page.locator('.dlg .btns .btn.danger').isDisabled());
  await page.click('.dlg .btns .ghost');
  await page.evaluate(() => fetch('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ allow_write: true }) }));
  await page.goto(`${base}/index.html?mock=1&scripts=0#coding`);
  await page.waitForSelector('.fn');

  // Security Gateway: status + setting on Instellingen (Expert only: an owner does not need the word)
  await setMode('expert');
  await page.goto(`${V2}#settings`);
  ok('sgw status shown', await waitText(/Security Gateway: Waarschijnlijk/));
  await page.selectOption('select[aria-label="Security Gateway"]', 'bypass');
  ok('sgw setting changes', await waitText(/Bypass-kabel aangesloten/, 5000));

  // Navigation stays usable: grouped Meer sheet
  await setMode('eenvoudig');
  await page.goto(`${base}/index.html?mock=1&acting=1#drive`);   // acting=1: the noodstop is on screen for the overlap check
  await page.reload();                    // a hash-only goto keeps the old (Expert) page in memory
  await settleTab();
  await page.click('.tabbar button:has-text("Meer")');
  await page.waitForSelector('.more-grid');
  const meer = await page.evaluate(() => document.querySelector('.sheet').innerText);
  // Nine screens in three groups (Ritten, Live, Agents and the others are tabs of these screens now).
  for (const label of ['Verbinden', 'Garage', 'Aankoopcontrole', 'Exporteren', 'Scripts', 'Functies', 'Ontdekken', 'Instellingen', 'Woordenlijst'])
    ok(`meer lists ${label}`, meer.includes(label));
  for (const gone of ['Ritten', 'Live', 'Agents', 'Overzicht', 'Scriptbibliotheek', 'Adapter testen'])
    ok(`meer no longer lists ${gone} as a screen`, !meer.includes(gone));
  ok('meer has no Leren and no AI', !/Leren/.test(meer) && !/\bAI\b/.test(meer));
  ok('expert items hidden in Eenvoudig', !/Modules/.test(meer) && !/CAN-monitor/.test(meer) && !/Opnames/.test(meer));
  await page.click('.more-top button:has-text("Expert")');
  ok('expert toggle lists Modules (CAN-monitor and Opnames are Expert tabs of Ontdekken)', await waitFor(() => /Modules/.test(document.querySelector('.sheet').innerText) && !/CAN-monitor/.test(document.querySelector('.sheet').innerText), 3000));
  await page.click('.more-top button:has-text("Eenvoudig")');
  // The floating Noodstop button must never sit on top of a tile of the Meer sheet (tapping Instellingen once fired the noodstop).
  for (const [w, h] of [[390, 844], [390, 667], [360, 640]]) {
    await page.setViewportSize({ width: w, height: h });
    await wait(150);
    const hits = await page.evaluate(() => {
      const fab = document.querySelector('.estop-fab');
      const sheet = document.querySelector('.sheet');
      if (!fab || !sheet) return { fab: !!fab, bad: [] };
      document.querySelectorAll('.toasts').forEach((t) => { t.style.display = 'none'; });   // transient; the button is what is tested
      sheet.scrollTop = sheet.scrollHeight;                       // the user can scroll the sheet to its end
      const bad = [];
      for (const b of sheet.querySelectorAll('.more-grid button')) {
        const r = b.getBoundingClientRect();
        const sr = sheet.getBoundingClientRect();
        if (r.top < sr.top || r.bottom > sr.bottom) continue;      // scrolled out of the sheet: not visible at all
        const el = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        if (el && !b.contains(el)) bad.push(`${b.textContent.trim().slice(0, 14)} <- ${el.className || el.tagName}`);
      }
      return { fab: true, bad };
    });
    ok(`meer sheet: no tile under the noodstop (${w}x${h})`, hits.fab === false || hits.bad.length === 0, JSON.stringify(hits));
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.keyboard.press('Escape');

} else {
  // First-run tour (fresh profile) and the PWA behaviour need the real client path: no demo backend, no ?mock=1.
  {
    const c2 = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const p2 = await c2.newPage();
    await p2.goto(`${base}/index.html#connect`);
    ok('real: first-run tour shows once', await p2.waitForSelector('.tour', { timeout: 15000 * SLOW }).then(() => true, () => false));
    await p2.click('.tour .ghost');
    await p2.waitForSelector('.tour', { state: 'detached' });
    await p2.reload();
    await p2.waitForSelector('main > .page');
    ok('real: tour does not come back', !(await p2.locator('.tour').count()));
    await p2.close();
    await c2.close();
  }
  await page.goto(`${base}/index.html#connect`);
  ok('real: state loaded over HTTP/WS', await waitText(/Niet verbonden/));
  ok('real: mock.js never requested', !(await page.evaluate(() => performance.getEntriesByType('resource').some((e) => e.name.includes('mock.js')))));
  ok('real: 500 with traceback shown friendly', await waitText(/Zoeken lukte niet/, 8000) && !/Traceback|File "/.test(await text()));
  ok('real: friendly 500 text', /Er ging iets mis in AutoCAN/.test(await text()));
  // Server drops the WebSocket -> offline banner -> reconnect clears it.
  await fetch(`${base}/__drop_ws`);
  ok('real: offline banner after WS loss', await waitText(/Geen verbinding met de AutoCAN-server/, 9000));
  await fetch(`${base}/__allow_ws`);
  ok('real: reconnects and banner clears', await (async () => {
    const t0 = Date.now();
    while (Date.now() - t0 < 15000 * SLOW) { if (!/Geen verbinding met de AutoCAN-server/.test(await text())) return true; await wait(250); }
    return false;
  })());
  ok('real: sends the UI header', (await (await fetch(`${base}/__stats`)).json()).ui_header >= 1);
  ok('real: state re-fetched after reconnect', (await (await fetch(`${base}/__stats`)).json()).state_gets >= 2);

  // Service worker: app shell opens offline, nothing from /api/ is ever cached, the UI token never ends up in the cache.
  const swReady = await page.evaluate(async () => {
    if (!('serviceWorker' in navigator)) return false;
    const reg = await Promise.race([navigator.serviceWorker.ready, new Promise((r) => setTimeout(() => r(null), 20000))]);
    return !!(reg && reg.active);
  });
  ok('real: service worker active', swReady);
  await page.reload();   // now controlled by the worker: fills the cache on this load
  await settleTab();
  ok('real: shell is cached', await waitFor(async () => {
    const keys = await (await caches.open('autocan-shell-v5')).keys();
    return keys.some((k) => k.url.endsWith('/js/app.js')) && keys.some((k) => k.url.endsWith('/js/screens/home.js')) && keys.some((k) => k.url.endsWith('/index.html'));
  }, 20000));
  const cached = await page.evaluate(async () => (await (await caches.open('autocan-shell-v5')).keys()).map((k) => k.url));
  ok('real: no /api/ response in the cache', !cached.some((u) => u.includes('/api/')), cached.filter((u) => u.includes('/api/')).join(','));
  const shell = await page.evaluate(async () => (await (await (await caches.open('autocan-shell-v5')).match(new URL('index.html', location.href).href)).text()));
  ok('real: cached shell carries no UI token', !/autocan-ui-token/.test(shell) && /autocan-offline-shell/.test(shell));
  await ctx.setOffline(true);
  await page.reload();
  ok('real: app shell opens offline', await waitFor(() => !!document.querySelector('.b-menu') && !!document.querySelector('main'), 15000));
  ok('real: offline shows no invented verdict', await waitText(/We weten het nog niet|Geen verbinding/, 6000));
  await ctx.setOffline(false);
  await waitFor(() => !document.querySelector('meta[name="autocan-offline-shell"]'), 15000);
  ok('real: reloads to a fresh page once the server is back', await page.evaluate(() => !document.querySelector('meta[name="autocan-offline-shell"]')));
}

const real = errors.filter((e) => !/Failed to load resource|WebSocket/.test(e));
ok('no console errors', real.length === 0, real.slice(0, 5).join(' | '));
await browser.close();
process.exit(failed ? 1 : 0);
