// v7 screens in the browser, demo backend (?mock=1): Kilometerstand-check, Bandenspanning, Recepten delen, Eigen methode en sleutel,
// the second confirmation for drive-critical modules (wizard + coding), PDF report button, J2534 in the adapter choice, Checksum zoeken.
// Both modes at 1440 px and every new screen at 360 px without horizontal overflow.
// usage: node ui_v7.mjs <base-url> [screenshot-dir]     exit 0 = all pass; 77 = playwright-core missing.
import { createRequire } from 'module';
import { existsSync, mkdirSync } from 'fs';

function loadPlaywright() {
  const roots = [process.env.PLAYWRIGHT_ROOT, process.cwd() + '/node_modules/', process.env.HOME + '/node_modules/'].filter(Boolean);
  for (const r of roots) { try { return createRequire(r.endsWith('/') ? r : r + '/')('playwright-core'); } catch { /* next */ } }
  return null;
}
const pw = loadPlaywright();
if (!pw) { console.log('SKIP playwright-core not found'); process.exit(77); }
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const [, , base, shots] = process.argv;
const SLOW = Number(process.env.E2E_SLOW || 3);
if (shots) mkdirSync(shots, { recursive: true });

let failed = 0;
const ok = (name, cond, extra = '') => { console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${extra ? ' - ' + extra : ''}`); if (!cond) failed++; };
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const errors = [];
const T = 6000 * SLOW;

async function newPage(mode, width = 1440, height = 900) {
  const ctx = await browser.newContext({ viewport: { width, height }, acceptDownloads: true });
  await ctx.addInitScript((m) => { try {
    localStorage.setItem('autocan.tourDone', 'true');
    if (localStorage.getItem('autocan.mode') === null) localStorage.setItem('autocan.mode', JSON.stringify(m));
  } catch { /* private mode */ } }, mode);
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
  page.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
  return { ctx, page };
}
const open = async (page, hash, sel = 'main .v7, main .v6, main .v6t') => {
  await page.goto(`${base}/index.html?mock=1&scripts=0#${hash}`);
  await page.waitForSelector(sel, { timeout: 20000 * SLOW });
  await page.waitForTimeout(300);
};
const text = (page, sel = 'main') => page.evaluate((s) => document.querySelector(s).innerText, sel);
const overflow = (page) => page.evaluate(() => {
  const w = innerWidth; const bad = [];
  for (const e of document.querySelectorAll('main *')) { const r = e.getBoundingClientRect(); if (r.width > 0 && r.right > w + 1) { let p = e.parentElement, clipped = false; while (p && p !== document.body) { const o = getComputedStyle(p).overflowX; if (o === 'auto' || o === 'scroll' || o === 'hidden') { clipped = true; break; } p = p.parentElement; } if (!clipped) bad.push(`${e.tagName}.${String(e.className).slice(0, 30)}`); } }
  return { doc: document.documentElement.scrollWidth - w, bad: bad.slice(0, 4) };
});

// ---------------------------------------------------------------- the four screens, both modes, 1440 px
for (const mode of ['eenvoudig', 'expert']) {
  { // Kilometerstand-check
    const { ctx, page } = await newPage(mode);
    await open(page, 'kilometer');
    ok(`[${mode}] Kilometerstand-check: title and honest note`, /Kilometerstand-check/.test(await text(page)) && /op een echte auto getest/.test(await text(page)));
    await page.click('main button:has-text("Kilometerstanden lezen")');
    await page.waitForSelector('.v7-verdict', { timeout: T });
    const t = await text(page);
    ok(`[${mode}] verdict with word and shape, never "veilig"`, /Klopt/.test(t) && !!(await page.$('.v7-verdict i')) && !/\bveilig\b/i.test(t), t.slice(0, 120));
    ok(`[${mode}] unknown modules say "Leren nodig", no invented number`, /Leren nodig/.test(t));
    ok(`[${mode}] lists what AutoCAN cannot see`, /niet kan zien/.test(t) && /Car-Pass/.test(t));
    ok(`[${mode}] Expert-only columns`, mode === 'expert' ? /Gelezen om/.test(t) && /Bronnen/.test(t) : !/Gelezen om/.test(t) && !/Bronnen/.test(t));
    if (shots) await page.screenshot({ path: `${shots}/kilometer-${mode}.png` });
    await ctx.close();
  }
  { // Bandenspanning
    const { ctx, page } = await newPage(mode);
    await open(page, 'banden');
    await page.click('main button:has-text("Bandenspanning lezen")');
    await page.waitForSelector('main table.b-t tbody tr', { timeout: T });
    const t = await text(page);
    ok(`[${mode}] Bandenspanning: four wheels with bar`, ['Linksvoor', 'Rechtsvoor', 'Linksachter', 'Rechtsachter'].every((w) => t.includes(w)) && /\d,\d\d bar/.test(t));
    ok(`[${mode}] sensor id only in Expert`, mode === 'expert' ? /Sensor-id/.test(t) : !/Sensor-id/.test(t));
    ok(`[${mode}] relearn is a description, not a button`, mode === 'expert' ? /kan niet gestart worden/.test(t) : true);
    if (shots) await page.screenshot({ path: `${shots}/banden-${mode}.png` });
    await ctx.close();
  }
  { // Recepten delen
    const { ctx, page } = await newPage(mode);
    await open(page, 'delen');
    await page.check('main input[aria-label^="Kies Olie"]');
    const dl = page.waitForEvent('download', { timeout: T });
    await page.click('main button:has-text("Bewaar als bestand")');
    const d = await dl.catch(() => null);
    ok(`[${mode}] export downloads a .autocan-recipes.json`, !!d && /\.autocan-recipes\.json$/.test(d.suggestedFilename()), d ? d.suggestedFilename() : 'no download');
    const pack = JSON.stringify({ format: 'autocan-recipes', schema: 1, author: 'Vriend', recipes: [{ sha256: 'a'.repeat(64), status: 'klaar', recipe: { id: 'vriend_x', name_nl: 'Recept van een vriend' } }] });
    await page.setInputFiles('main input[type=file]', { name: 'x.autocan-recipes.json', mimeType: 'application/json', buffer: Buffer.from(pack) });
    await page.waitForFunction(() => /Recept van een vriend/.test(document.querySelector('main').innerText), null, { timeout: T });
    ok(`[${mode}] imported recipe waits as onbevestigd`, /Onbevestigd/.test(await text(page)) && /Niets kan draaien/.test(await text(page)));
    await page.setInputFiles('main input[type=file]', { name: 'x.autocan-recipes.json', mimeType: 'application/json', buffer: Buffer.from(pack) });
    await page.waitForSelector('main .b-note.err', { timeout: T });
    ok(`[${mode}] a duplicate id refuses the whole file`, /bestaat al/.test(await text(page)));
    await page.click('main button:has-text("Bevestigen")');
    await page.waitForFunction(() => /Er wacht niets/.test(document.querySelector('main').innerText), null, { timeout: T });
    ok(`[${mode}] confirm moves it to my recipes`, /Bevestigd/.test(await text(page)));
    if (shots) await page.screenshot({ path: `${shots}/delen-${mode}.png` });
    await ctx.close();
  }
  { // Eigen methode en sleutel
    const { ctx, page } = await newPage(mode);
    await open(page, 'eigen');
    const t = await text(page);
    ok(`[${mode}] Eigen methode: clear warnings`, /programmacode/.test(t) && /alle rechten van AutoCAN/.test(t) && /geen sleutels/.test(t) && /alleen als mens in de app/.test(t));
    const blk = 'main [data-owner-block=methods]';
    ok(`[${mode}] add button disabled until the checkbox and a 64-char sha256`, await page.locator(`${blk} button:has-text("Vastpinnen")`).isDisabled());
    await page.fill(`${blk} label:has-text("Naam") input`, 'Mijn methode');
    await page.fill(`${blk} label:has-text("Pad") input`, '/tmp/methode.py');
    await page.fill(`${blk} label:has-text("sha256") input`, 'abc');
    await page.check(`${blk} input[type=checkbox]`);
    ok(`[${mode}] short sha256 is refused in the form`, (await page.locator(`${blk} button:has-text("Vastpinnen")`).isDisabled()) && /precies 64 tekens/.test(await text(page)));
    await page.fill(`${blk} label:has-text("sha256") input`, 'a1'.repeat(32));
    await page.click(`${blk} button:has-text("Vastpinnen")`);
    await page.waitForFunction(() => /Mijn methode/.test(document.querySelector('main [data-owner-block=methods]').innerText), null, { timeout: T });
    ok(`[${mode}] pinned plug-in is listed as on`, /Aan/.test(await text(page, 'main [data-owner-block=methods]')) && (mode === 'expert' ? /a1a1a1/.test(await text(page)) : !/a1a1a1/.test(await text(page))));
    if (shots) await page.screenshot({ path: `${shots}/eigen-${mode}.png` });
    await ctx.close();
  }
}

// ---------------------------------------------------------------- body module: no second confirmation
// The server always sends critical_confirm as an object {needed, module_nl, text_nl}; a normal recipe must not open the dialog.
{
  const { ctx, page } = await newPage('eenvoudig');
  await page.goto(`${base}/index.html?mock=1&scripts=0#service?recipe=demo_lampen_test&ecu=${encodeURIComponent('sim:1:18DA40F1:BCM')}`);
  await page.waitForSelector('.v6-wizard', { timeout: 20000 * SLOW });
  await page.click('.v6-wizard button:has-text("Verder")');
  await page.click('.v6-wizard button:has-text("Controles uitvoeren")');
  await page.waitForSelector('.v6-wizard label:has-text("Ik keur deze ene run goed") input', { timeout: T });
  ok('body module: no rijkritisch note', (await page.locator('[data-critical-note]').count()) === 0);
  await page.check('.v6-wizard label:has-text("Ik keur deze ene run goed") input');
  await page.check('.v6-wizard label:has-text("toch proberen") input').catch(() => {});
  await page.click('.v6-wizard button:has-text("Starten")');
  ok('body module: run starts without the dialog', await page.waitForSelector('.v6-runhead', { timeout: T }).then(() => true, () => false)
    && (await page.locator('[data-critical-dialog]').count()) === 0);
  await ctx.close();
}

// ---------------------------------------------------------------- second confirmation, drive-critical
{
  const { ctx, page } = await newPage('eenvoudig');
  await page.goto(`${base}/index.html?mock=1&scripts=0#service?recipe=demo_epb_open&ecu=${encodeURIComponent('sim:0:18DA32F1:EPB')}`);
  await page.waitForSelector('.v6-wizard', { timeout: 20000 * SLOW });
  await page.click('.v6-wizard button:has-text("Verder")');
  await page.click('.v6-wizard button:has-text("Controles uitvoeren")');
  await page.waitForSelector('[data-critical-note]', { timeout: T });
  ok('wizard announces the extra confirmation for a critical module', /Rijkritisch/.test(await text(page, '[data-critical-note]')));
  await page.check('.v6-wizard label:has-text("Ik keur deze ene run goed") input');
  await page.check('.v6-wizard label:has-text("toch proberen") input').catch(() => {});
  await page.click('.v6-wizard button:has-text("Starten")');
  await page.waitForSelector('[data-critical-dialog]', { timeout: T });
  const go = page.locator('[data-critical-dialog] button:has-text("Ja, uitvoeren")');
  ok('dialog: confirm disabled at first', await go.isDisabled());
  await page.fill('[data-critical-dialog] input.mono', 'Parkeerrem');
  ok('dialog: typing the name alone is not enough (checkboxes)', await go.isDisabled());
  for (const c of await page.locator('[data-critical-dialog] input[type=checkbox]').all()) await c.check();
  await page.fill('[data-critical-dialog] input.mono', 'verkeerd');
  ok('dialog: a wrong name keeps it disabled', await go.isDisabled());
  await page.fill('[data-critical-dialog] input.mono', ' parkeerrem ');
  ok('dialog: the right name (any case) enables it', await go.isEnabled());
  await page.click('[data-critical-dialog] button:has-text("Annuleren")');
  ok('dialog: cancel starts nothing', (await page.locator('.v6-runhead').count()) === 0 && (await page.locator('[data-critical-dialog]').count()) === 0);
  await page.click('.v6-wizard button:has-text("Starten")');
  await page.waitForSelector('[data-critical-dialog]', { timeout: T });
  for (const c of await page.locator('[data-critical-dialog] input[type=checkbox]').all()) await c.check();
  await page.fill('[data-critical-dialog] input.mono', 'Parkeerrem');
  if (shots) await page.screenshot({ path: `${shots}/rijkritisch-dialoog.png` });
  await page.click('[data-critical-dialog] button:has-text("Ja, uitvoeren")');
  ok('after the second confirmation the run starts', await page.waitForSelector('.v6-runhead', { timeout: T }).then(() => true, () => false));
  await ctx.close();
}
{
  const { ctx, page } = await newPage('expert');
  await open(page, `module?key=${encodeURIComponent('sim:0:7E0:ECM')}&tab=coderen`, '[data-critical-coding]');
  ok('critical module coding: honest warning, never-list', /eigen risico/.test(await text(page)) && /startonderbreker/.test(await text(page)));
  const mk = page.locator('[data-critical-coding] button:has-text("Voorstel maken")');
  ok('plan button needs a valid DID and hex', await mk.isDisabled());
  await page.fill('[data-critical-coding] input[placeholder^="bijv. 0x"]', '0x0102');
  await page.fill('[data-critical-coding] input[placeholder^="bijv. 01"]', '01 02 03');
  await mk.click();
  await page.waitForSelector('[data-critical-coding] .v7-result', { timeout: T });
  await page.click('[data-critical-coding] button:has-text("Uitvoeren")');
  await page.waitForSelector('[data-critical-dialog]', { timeout: T });
  for (const c of await page.locator('[data-critical-dialog] input[type=checkbox]').all()) await c.check();
  await page.fill('[data-critical-dialog] input.mono', 'Motor');
  await page.click('[data-critical-dialog] button:has-text("Ja, uitvoeren")');
  await page.waitForFunction(() => /Geschreven en teruggelezen/.test(document.querySelector('main').innerText), null, { timeout: T });
  ok('coding: written, read back, back-up id shown, restore offered', /Back-up/.test(await text(page)) && (await page.locator('[data-critical-coding] button:has-text("Terugzetten")').count()) === 1);
  // a VIN did stays closed
  await page.fill('[data-critical-coding] input[placeholder^="bijv. 0x"]', 'F190');
  await page.click('[data-critical-coding] button:has-text("Voorstel maken")');
  await page.waitForSelector('main .b-note.err', { timeout: T });
  ok('chassis number DID stays closed', /blijft altijd dicht/.test(await text(page)));
  await ctx.close();
}

// ---------------------------------------------------------------- Rapport pdf, J2534, checksum zoeken
{
  const { ctx, page } = await newPage('eenvoudig');
  await open(page, 'rapport');
  await page.fill('main input[placeholder^="bijv. Motor"]', 'Test');
  await page.click('main button:has-text("Voor-meting starten")');
  await page.waitForSelector('main button:has-text("Pdf-rapport")', { timeout: T });
  const dl = page.waitForEvent('download', { timeout: T });
  await page.click('main button:has-text("Pdf-rapport")');
  const d = await dl.catch(() => null);
  ok('Rapport: pdf button downloads a .pdf', !!d && /\.pdf$/.test(d.suggestedFilename()), d ? d.suggestedFilename() : 'no download');
  await ctx.close();
}
{
  const { ctx, page } = await newPage('expert');
  await open(page, 'connect', 'main');
  const opts = await page.evaluate(() => [...document.querySelectorAll('main select option')].map((o) => o.textContent.trim()));
  ok('Verbinden: J2534 is in the adapter choice', opts.some((o) => /J2534 PassThru/.test(o)), opts.join('|').slice(0, 200));
  const sel = page.locator('main select', { has: page.locator('option', { hasText: 'J2534 PassThru' }) }).first();
  await sel.selectOption({ label: 'J2534 PassThru' });
  const t = await text(page);
  ok('J2534: library path field warns about code and humans only', /Pad naar het stuurprogramma/.test(t) && /programmacode/.test(t));
  ok('J2534: connection switches to the J2534 driver', /J2534-stuurprogramma/.test(await page.evaluate(() => [...document.querySelectorAll('main select')].map((s) => s.selectedOptions[0].textContent).join('|'))));
  await ctx.close();
}
{
  const { ctx, page } = await newPage('expert');
  await open(page, 'tune?tab=overzicht', 'main');
  await page.waitForTimeout(1500);
  const has = await page.locator('main [data-cks-find]').count();
  if (has) {
    await page.click('main [data-cks-find] button:has-text("Zoeken")');
    await page.waitForSelector('main [data-cks-find-result]', { timeout: T });
    const t = await text(page, 'main [data-cks-find-result]');
    ok('Checksum zoeken: ranked hypotheses with strength, signature warning', /sterk/.test(t) && /zwak/.test(t) && /Handtekening/.test(t) && /kan niet nagemaakt worden/.test(t), t.slice(0, 100));
    await page.click('main [data-cks-find] button:has-text("Bewaar als eigen definitie")');
    await page.waitForFunction(() => /Bewaard:/.test(document.querySelector('main').innerText), null, { timeout: T });
    ok('Checksum zoeken: saving a definition works', true);
  } else {
    ok('Checksum zoeken: card is present on Tunen (needs an image in the demo)', false, 'no [data-cks-find] on #tune?tab=overzicht');
  }
  await ctx.close();
}

// ---------------------------------------------------------------- 360 px: no horizontal overflow, both modes
for (const mode of ['eenvoudig', 'expert']) {
  for (const hash of ['kilometer', 'banden', 'delen', 'eigen', 'rapport', 'connect']) {
    const { ctx, page } = await newPage(mode, 360, 740);
    await open(page, hash, 'main');
    if (hash === 'kilometer') await page.click('main button:has-text("Kilometerstanden lezen")').then(() => page.waitForSelector('.v7-verdict', { timeout: T })).catch(() => {});
    if (hash === 'banden') await page.click('main button:has-text("Bandenspanning lezen")').then(() => page.waitForSelector('main table.b-t tbody tr', { timeout: T })).catch(() => {});
    await page.waitForTimeout(300);
    const o = await overflow(page);
    ok(`[${mode}] 360px #${hash}: no horizontal overflow`, o.doc <= 0 && o.bad.length === 0, JSON.stringify(o));
    if (shots && mode === 'expert') await page.screenshot({ path: `${shots}/${hash}-360.png` });
    await ctx.close();
  }
}
{ // the critical dialog on a phone
  const { ctx, page } = await newPage('eenvoudig', 360, 740);
  await page.goto(`${base}/index.html?mock=1&scripts=0#service?recipe=demo_epb_open&ecu=${encodeURIComponent('sim:0:18DA32F1:EPB')}`);
  await page.waitForSelector('.v6-wizard', { timeout: 20000 * SLOW });
  await page.click('.v6-wizard button:has-text("Verder")');
  await page.click('.v6-wizard button:has-text("Controles uitvoeren")');
  await page.waitForSelector('[data-critical-note]', { timeout: T });
  await page.check('.v6-wizard label:has-text("Ik keur deze ene run goed") input');
  await page.check('.v6-wizard label:has-text("toch proberen") input').catch(() => {});
  await page.click('.v6-wizard button:has-text("Starten")');
  await page.waitForSelector('[data-critical-dialog]', { timeout: T });
  const r = await page.evaluate(() => { const e = document.querySelector('[data-critical-dialog]').getBoundingClientRect(); return { right: e.right, w: innerWidth, doc: document.documentElement.scrollWidth - innerWidth }; });
  ok('360px: critical dialog fits', r.right <= r.w + 1 && r.doc <= 0, JSON.stringify(r));
  await ctx.close();
}

// ---------------------------------------------------------------- the tree lists the new screens
{
  const { ctx, page } = await newPage('eenvoudig', 1440, 900);
  await open(page, 'home', 'main');
  const ids = await page.evaluate(() => [...document.querySelectorAll('.b-tree [data-id]')].map((e) => e.getAttribute('data-id')));
  ok('tree lists Kilometerstand-check, Bandenspanning, Recepten delen, Eigen methode', ['route:kilometer', 'route:banden', 'route:delen', 'route:eigen'].every((k) => ids.includes(k)), ids.join(',').slice(0, 300));
  await ctx.close();
}

ok('no console or page errors', errors.filter((e) => !/Failed to load resource|WebSocket/.test(e)).length === 0, errors.slice(0, 5).join(' | '));
await browser.close();
process.exit(failed ? 1 : 0);
