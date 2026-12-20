// E4 in the REAL app (no demo backend): the "Eigen waarden" card takes a plain condition and two outcomes, shows them in plain Dutch,
// keeps them in the AutoCAN file, and lets you change/remove the condition. usage: node ui_custom_conditions.mjs <base-url> <out-dir>
import { createRequire } from 'module';
import { existsSync, mkdirSync, readFileSync } from 'fs';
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
const errors = [], fails = [];
const check = (ok, msg) => { if (!ok) fails.push(msg); console.log(`${ok ? 'ok  ' : 'FAIL'} ${msg}`); };

for (const [prefix, w, h] of [['phone', 390, 844], ['desktop', 1366, 900]]) {
  const ctx = await browser.newContext({ acceptDownloads: true });
  await ctx.addInitScript(() => { try { localStorage.setItem('autocan.mode', '"expert"'); localStorage.setItem('autocan.tourDone', 'true'); } catch (e) { /* ignore */ } });
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push(`${prefix}: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push(`${prefix}: ${m.text()}`); });
  await page.setViewportSize({ width: w, height: h });
  await page.goto(`${base}/#live`);
  await page.waitForSelector('text=Eigen waarden', { timeout: 15000 });
  const card = page.locator('section.card', { has: page.locator(':text("Eigen waarden")') }).last();
  await card.scrollIntoViewIfNeeded();
  const shot = async (name) => {
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(out, `${prefix}-${name}.png`), fullPage: true });
    check((await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)) <= 1, `${prefix}-${name}: geen horizontale scroll`);
  };
  const text = () => card.evaluate((el) => el.innerText);
  check(/Alleen lezen als/.test(await text()) && /Altijd lezen/.test(await text()), `${prefix}: de voorwaarde-velden staan in gewone taal in de kaart`);
  check(!/simulat|demo/i.test(await text()), `${prefix}: geen simulator- of demo-woord in de kaart`);

  // fill the form: a value that is read only while the engine runs, with a formula that picks between two results
  const inputs = card.locator('input.inp');
  await card.locator('label.field', { hasText: 'Naam' }).first().locator('input').fill('Oliedruk');
  await card.locator('label.field', { hasText: 'Eenheid' }).first().locator('input').fill('bar');
  await card.locator('label.field', { hasText: 'Module' }).first().locator('input').fill('7E0');
  await card.locator('label.field', { hasText: 'Vraag (hex)' }).first().locator('input').fill('221940');
  await card.locator('button.disc-b', { hasText: 'twee uitkomsten' }).click();
  await card.locator('input[placeholder="A>127"]').fill('A>127');
  await card.locator('input[placeholder="A-256"]').fill('A-256');
  await card.locator('input[placeholder="A"]').fill('A');
  check(/if\(A>127, A-256, A\)/.test(await text()), `${prefix}: de twee uitkomsten tonen de samengestelde formule`);
  await card.locator('label.field', { hasText: 'Alleen lezen als' }).locator('select').selectOption({ label: 'Motortoerental' }).catch(async () => {
    const opts = await card.locator('label.field', { hasText: 'Alleen lezen als' }).locator('option').allTextContents();
    check(false, `${prefix}: keuze "Motortoerental" bestaat (opties: ${opts.slice(0, 6).join('|')})`);
  });
  await card.locator('input[placeholder="500"]').fill('500');
  await shot('formulier');
  await card.locator('button:has-text("Toevoegen")').click();
  await page.waitForFunction(() => /alleen als .* boven 500 is/.test(document.body.innerText), null, { timeout: 8000 }).catch(() => {});
  let t = await text();
  check(/alleen als Motortoerental boven 500 is/.test(t), `${prefix}: de lijst zegt "alleen als Motortoerental boven 500 is"`);
  check(/vraagt AutoCAN niets aan de auto/.test(t), `${prefix}: de lijst zegt dat er niets gevraagd wordt als de waarde onbekend is`);
  check(/if\(A>127, A-256, A\)/.test(t), `${prefix}: de formule met twee uitkomsten staat in de lijst`);
  await shot('toegevoegd');

  // the AutoCAN file keeps the condition; the Torque file leaves the value out and says why
  const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 30000 }), card.locator('button:has-text("AutoCAN-bestand")').click()]);
  const json = JSON.parse(readFileSync(await dl.path(), 'utf8'));
  const mine = json.pids.find((p) => p.name === 'Oliedruk');
  check(mine && mine.condition && mine.condition.signal === 'rpm' && mine.condition.op === '>' && mine.condition.value === 500, `${prefix}: het AutoCAN-bestand bewaart de voorwaarde (${JSON.stringify(mine && mine.condition)})`);

  // change the condition on the existing value, then remove it
  const editor = () => card.locator('div.col').filter({ has: page.locator('button:has-text("Bewaar")') }).last();
  await card.locator('button[title="Voorwaarde"]').first().click();
  await editor().locator('select').nth(1).selectOption('<');
  await editor().locator('input[placeholder="500"]').fill('3000');
  await card.locator('button:has-text("Bewaar")').click();
  await page.waitForFunction(() => /onder 3000 is/.test(document.body.innerText), null, { timeout: 8000 }).catch(() => {});
  check(/alleen als Motortoerental onder 3000 is/.test(await text()), `${prefix}: de voorwaarde is aangepast naar "onder 3000"`);
  await card.locator('button[title="Voorwaarde"]').first().click();
  await editor().locator('select').first().selectOption('');
  await card.locator('button:has-text("Bewaar")').click();
  await page.waitForFunction(() => !/alleen als Motortoerental/.test(document.body.innerText), null, { timeout: 8000 }).catch(() => {});
  check(!/alleen als Motortoerental/.test(await text()), `${prefix}: de voorwaarde is weggehaald`);
  await shot('weggehaald');
  // remove the test value again
  await card.locator('button[title="Verwijder"]').first().click();
  await page.locator('button:has-text("Verwijder")').last().click();
  await ctx.close();
}
await browser.close();
if (errors.length) { console.log('PAGE ERRORS', errors.slice(0, 8)); fails.push('pagina-fouten'); }
process.exit(fails.length ? 1 : 0);
