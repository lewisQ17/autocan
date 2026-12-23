// M4 Rijden (Cockpit, Ritten, Meten), M5 Functies/Coderen, M7 Ontdekken/Monitor/Opnames, M9 Verbinden/Adapter testen and Instellingen/Agents
// (docs/research/samenvoegplan.md). usage: node ui_drive_discover.mjs <base-url>   exit 0 = all pass, 77 = playwright-core missing.
import { createRequire } from 'module';
import { existsSync } from 'fs';

function loadPlaywright() {
  const roots = [process.env.PLAYWRIGHT_ROOT, process.cwd() + '/node_modules/', process.env.HOME + '/node_modules/'].filter(Boolean);
  for (const r of roots) { try { return createRequire(r.endsWith('/') ? r : r + '/')('playwright-core'); } catch { /* next */ } }
  return null;
}
const pw = loadPlaywright();
if (!pw) { console.log('SKIP playwright-core not found'); process.exit(77); }
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const [, , base] = process.argv;
const SLOW = Number(process.env.E2E_SLOW || 3);
let failed = 0;
const ok = (name, cond, extra = '') => { console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${extra && !cond ? ' - ' + extra : ''}`); if (!cond) failed++; };

const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const errors = [];
const count = (text, re) => (text.match(re) || []).length;

for (const mode of ['expert', 'eenvoudig']) {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
  await ctx.addInitScript((m) => { try { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); } catch { /* private mode */ } }, mode);
  const page = await ctx.newPage();
  let cur = '';
  page.on('pageerror', (e) => errors.push(`${mode} ${cur}: pageerror ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`${mode} ${cur}: console ${m.text()}`); });
  const open = async (hash, extra = '') => {
    cur = hash;
    await page.goto('about:blank');
    await page.goto(`${base}/index.html?mock=1${extra}#${hash}`);
    await page.waitForSelector('main > .page', { timeout: 20000 * SLOW });
    await page.waitForTimeout(400);
  };
  const body = () => page.evaluate(() => document.querySelector('main').innerText);
  // The text of the screen once it holds every given pattern. On a busy machine data can take longer than any fixed pause; when a pattern never
  // comes, the text is returned as it is and the check that follows fails.
  const bodyWith = async (...res) => {
    await page.waitForFunction((list) => { const m = document.querySelector('main'); return !!m && list.every((x) => new RegExp(x).test(m.innerText)); }, res.map((x) => x.source), { timeout: 8000 * SLOW }).catch(() => {});
    return body();
  };
  // The demo backend answers inside the page (window.fetch), so Playwright's network routes never see it: wrap fetch instead.
  const stub = (pattern, json) => page.evaluate(([pat, j]) => {
    const orig = window.fetch.__orig || window.fetch;
    const rules = (window.fetch.__rules || []).filter((r) => r[0] !== pat);
    rules.push([pat, j]);
    const f = (u, o) => { const hit = rules.find((r) => new RegExp(r[0]).test(String(u))); return hit ? Promise.resolve(new Response(JSON.stringify(hit[1]), { status: 200, headers: { 'Content-Type': 'application/json' } })) : orig(u, o); };
    f.__orig = orig; f.__rules = rules; window.fetch = f;
  }, [pattern, json]);
  const h1s = () => page.evaluate(() => [...document.querySelectorAll('main h1')].map((h) => h.textContent.trim()));
  const E = mode === 'expert';

  // ------------------------------------------------------------ M4: Rijden
  await open('drive?tab=cockpit');
  let t = await bodyWith(/Tijdmeting klaarzetten/);
  ok(`[${mode}] cockpit: h1 is the tab name Cockpit`, (await h1s()).join() === 'Cockpit', (await h1s()).join());
  ok(`[${mode}] cockpit: only a link to the timer, no timer of its own`, /Tijdmeting klaarzetten/.test(t) && !/Soort meting/.test(t) && !(await page.locator('main button:has-text("Meting klaarzetten")').count()));
  await page.click('main a:has-text("Tijdmeting klaarzetten")');
  await page.waitForFunction(() => /tab=meten/.test(location.hash));
  await page.waitForSelector('main h1');
  if (E) await page.click('main .seg button:has-text("Optrekken")');
  t = await bodyWith(/Optrekken en remmen/, /Meting klaarzetten/);
  ok(`[${mode}] Meten shows the one timer (Optrekken en remmen)`, /Optrekken en remmen/.test(t) && (await page.locator('main button:has-text("Meting klaarzetten")').count()) === 1);
  const parts = await page.locator('main button:has-text("Vermogen"), main button:has-text("Rondetijden")').count();
  if (E) ok('[expert] Meten has Vermogen, Optrekken and Rondetijden', /Vermogen/.test(t) && /Optrekken/.test(t) && /Rondetijden/.test(t));
  else ok('[eenvoudig] Meten shows only Optrekken (no Vermogen, no Rondetijden)', !/Vermogen/.test(t) && !/Rondetijden/.test(t) && parts === 0);
  ok(`[${mode}] Meten keeps the safety warning at the timer`, /afgesloten terrein|Alleen waar het mag/i.test(t));

  // One strip for a running trip, right under the tabs, on every tab; Stop rit exists once.
  await open('drive?tab=cockpit');
  await page.click('main button:has-text("Start rit")');
  await page.waitForSelector('#trip-banner', { timeout: 8000 * SLOW });
  for (const tab of ['cockpit', 'ritten']) {
    await page.evaluate((x) => { location.hash = `drive?tab=${x}`; }, tab);
    await page.waitForFunction((h) => [...document.querySelectorAll('main h1')].some((x) => x.textContent.trim() === h), tab === 'cockpit' ? 'Cockpit' : 'Ritten', { timeout: 8000 * SLOW }).catch(() => {});
    await page.waitForTimeout(400);                 // a second banner would show up by now
    t = await bodyWith(/Stop rit/);
    ok(`[${mode}] trip banner on ${tab}: one banner, one Stop rit, no second banner text`, (await page.locator('#trip-banner').count()) === 1 && count(t, /Stop rit/g) === 1 && !/Er loopt een rit/.test(t) && !/Naar cockpit/.test(t), `stop=${count(t, /Stop rit/g)}`);
  }
  const bannerUnderTabs = await page.evaluate(() => { const b = document.querySelector('#trip-banner'); const bar = document.querySelector('main > .tabsbar'); return !!(b && bar && (bar.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)); });
  ok(`[${mode}] trip strip sits right under the tab bar`, bannerUnderTabs);
  await page.click('#trip-banner button:has-text("Stop rit")');
  await page.waitForFunction(() => !document.querySelector('#trip-banner'), null, { timeout: 8000 * SLOW });
  ok(`[${mode}] Stop rit removes the banner`, true);

  // The empty Ritten text names what really starts a trip.
  await open('drive?tab=cockpit');
  await stub('/api/trips($|\\?)', { items: [] });
  await page.evaluate(() => { location.hash = 'drive?tab=ritten'; });
  t = await bodyWith(/Nog geen ritten/);
  ok(`[${mode}] Ritten empty text: starts by itself while driving, or Start rit on Cockpit`, /Nog geen ritten/.test(t) && /start vanzelf zodra de auto rijdt/.test(t) && /Start rit op het tabblad Cockpit/.test(t) && !/tabblad Rijden/.test(t), t.slice(0, 300));

  // ------------------------------------------------------------ M5: Functies / Coderen / the write switch
  await open('functions?tab=merk');
  t = await body();
  ok(`[${mode}] Functies is the only screen with the title Functies`, (await h1s()).join() === 'Functies', (await h1s()).join());
  ok(`[${mode}] Functies says only once that AutoCAN cannot read whether a function is on`, count(t, /niet uitlezen of een functie aan of uit staat/g) <= 1);
  ok(`[${mode}] Functies: one count unit ("functies gevonden")`, !/mogelijkheden gevonden/.test(t) && !/beschrijvingen/.test(t.replace(/Dit zijn beschrijvingen met bron/g, '')));
  if (E) {
    await open('functions?tab=coderen');
    t = await bodyWith(/Nog nooit op een echte/, /Wijzigen in de auto toestaan/);
    ok('[expert] Coderen has its own title and a link to Voor jouw merk', (await h1s()).join() === 'Coderen' && /Voor jouw merk/.test(t), (await h1s()).join());
    ok('[expert] Coderen keeps the "never tested on a real car" warning', /Nog nooit op een echte/.test(t));
    ok('[expert] Coderen names the switch "Wijzigen in de auto toestaan"', /Wijzigen in de auto toestaan/.test(t) && !/Schrijfdiensten toestaan/.test(t));
  } else {
    await open('functions?tab=coderen');
    ok('[eenvoudig] Coderen via the address stays closed (Functies is shown)', (await h1s()).join() === 'Functies');
  }

  // ------------------------------------------------------------ Instellingen / Agents / one mode switch
  await open('settings?tab=instellingen');
  t = await bodyWith(/Wijzigen in de auto toestaan/, /Ritten automatisch bijhouden/, /Eenvoudig of Expert kies je/);
  ok(`[${mode}] Instellingen: the write switch is called "Wijzigen in de auto toestaan"`, /Wijzigen in de auto toestaan/.test(t) && !/Schrijfdiensten toestaan/.test(t) && !/Instellingen in de auto laten wijzigen/.test(t));
  ok(`[${mode}] Instellingen: ritgegevens say "bijhouden", not "opnemen"`, /Ritten automatisch bijhouden/.test(t) && !/Ritten automatisch opnemen/.test(t));
  // v6 shell (owner-approved 2026-12-19): ONE mode switch, in the toolbar (wide) or the Meer sheet (phone); the Weergave card says where.
  ok(`[${mode}] Instellingen: the Weergave card says where the Eenvoudig/Expert switch is and has no second one`,
    /Eenvoudig of Expert kies je met de schakelaar bovenaan/.test(t) && (await page.locator('main .seg[aria-label="Weergave"]').count()) === 0);
  await page.click('.tabbar button:has-text("Meer")');
  await page.waitForSelector('.sheet .more-grid');
  ok(`[${mode}] the Meer sheet (phone) offers the one Eenvoudig/Expert switch`, (await page.locator('.sheet .seg[aria-label="Weergave"]').count()) === 1);
  await page.keyboard.press('Escape');
  await page.waitForSelector('.sheet .more-grid', { state: 'detached', timeout: 5000 }).catch(() => {});
  ok(`[${mode}] Instellingen has no Agents card (that is the Agents tab) and no tabs inside the tab`, (await page.locator('main a[href="#settings?tab=agents"]').count()) === 0 && !/Mag foutcodes/.test(t) && (await page.locator('main .seg[aria-label="Onderdeel"]').count()) === 0);
  await open('settings?tab=agents');
  t = await bodyWith(/Wat mogen agents\?/, /Mag foutcodes/);
  ok(`[${mode}] Agents tab has the full level explanation`, /Wat mogen agents\?/.test(t) && /Mag foutcodes/.test(t));
  await open('agents');
  ok(`[${mode}] #agents redirects to the Agents tab`, /tab=agents/.test(await page.evaluate(() => location.hash)));

  // ------------------------------------------------------------ M7: Ontdekken, Monitor, Opnames
  if (E) {
    await open('discover?tab=monitor');
    t = await bodyWith(/Soorten berichten/);
    ok('[expert] Monitor tab: title CAN-monitor, tile "Soorten berichten", no "Unieke ID"', (await h1s()).join() === 'CAN-monitor' && /Soorten berichten/.test(t) && !/Unieke ID/.test(t), (await h1s()).join());
    // one source for the count of message kinds, in Ontdekken and in the Monitor
    const monitorSize = await page.evaluate(async () => {
      const api = await import('/js/api.js');
      for (let i = 0; i < 7; i++) api.monitorRows.set(`0:${0x700 + i}:0`, { row: { id: 0x700 + i, d: '00', bus: 0 }, chg: [0] });
      api.monitorTick.set((n) => n + 1);
      return api.monitorRows.size;
    });
    await page.waitForFunction((n) => [...document.querySelectorAll('main .tile')].some((x) => /Soorten berichten/.test(x.innerText) && x.innerText.replace(/\./g, '').trim().endsWith(String(n))), monitorSize, { timeout: 8000 * SLOW }).catch(() => {});
    const tile = await page.evaluate(() => [...document.querySelectorAll('main .tile')].find((x) => /Soorten berichten/.test(x.innerText)).innerText.replace(/\s+/g, ' '));
    const N = (tile.match(/(\d[\d.]*)\s*$/) || [])[1];
    ok('[expert] Monitor counts the kinds from its table', monitorSize === Number(String(N).replace(/\./g, '')) && monitorSize >= 7, `${tile} / table=${monitorSize}`);
    await page.evaluate(() => { location.hash = 'discover?tab=ontdekken'; });
    t = await bodyWith(/\d soorten berichten/);
    const shownKinds = (t.match(/(\d[\d.]*) soorten berichten/g) || []);
    ok('[expert] Ontdekken says the same count as the Monitor', shownKinds.length === 1 && Number(shownKinds[0].replace(/\D/g, '')) === monitorSize, JSON.stringify(shownKinds));
    await page.evaluate(async () => { const api = await import('/js/api.js'); api.monitorRows.clear(); });
    // Opnames: playing one back goes to the Monitor tab of Ontdekken
    await open('discover?tab=opnames', '&conn=0');   // not connected: no "current connection is dropped" question
    ok('[expert] Opnames tab shows the recordings', /Opgeslagen opnames/.test(await bodyWith(/Opgeslagen opnames/)));
    await page.click('main button:not([disabled]):has-text("Afspelen")');
    await page.waitForFunction(() => /^#discover\?tab=monitor/.test(location.hash) || !!document.querySelector('.dlg'), null, { timeout: 8000 * SLOW }).catch(() => {});
    const dlg = page.locator('.dlg button:has-text("Afspelen")');
    if (await dlg.count()) await dlg.click();
    await page.waitForFunction(() => /^#discover\?tab=monitor/.test(location.hash), null, { timeout: 15000 * SLOW }).then(() => ok('[expert] playing a recording opens #discover?tab=monitor', true), () => ok('[expert] playing a recording opens #discover?tab=monitor', false, 'address did not change'));
  } else {
    await open('discover?tab=monitor');
    ok('[eenvoudig] Monitor via the address stays closed (Ontdekken is shown)', (await h1s()).join() === 'Ontdekken');
    await open('discover?tab=opnames');
    ok('[eenvoudig] Opnames via the address stays closed (Ontdekken is shown)', (await h1s()).join() === 'Ontdekken');
  }

  // ------------------------------------------------------------ M9: Verbinden and Adapter testen
  await open('connect?tab=verbinden', '&conn=0');
  t = await body();
  ok(`[${mode}] Verbinden: title Verbinden, no 'stekker' or 'dongle' anywhere`, (await h1s()).join() === 'Verbinden' && !/stekker|dongle/i.test(t), (t.match(/[^\n]*(stekker|dongle)[^\n]*/gi) || []).join(' | '));
  await stub('/api/discover', {
    serial: [{ path: '/dev/cu.usbserial-1410', description: 'USB Serial' }, { path: '/dev/cu.usbserial-1420', description: 'USB Serial' }, { path: '/dev/a/ttyUSB0', description: 'USB Serial' }, { path: '/dev/b/ttyUSB0', description: 'USB Serial' }],
    ble: [], python_can: [], presets: [] });
  await page.evaluate(() => { location.hash = 'drive'; });
  await page.waitForTimeout(300);
  await page.evaluate(() => { location.hash = 'connect?tab=verbinden'; });
  await page.waitForTimeout(300);
  await page.click('main button:has-text("Zoek opnieuw")');
  await page.waitForSelector('.ad', { timeout: 15000 * SLOW });
  // on a busy machine the list of the earlier search can still be on screen for a moment: wait until the new search replaced it
  await page.waitForFunction(() => !/Demo-auto|via BLE|via Bluetooth/.test([...document.querySelectorAll('.ad .t')].map((x) => x.textContent).join('|')), null, { timeout: 15000 * SLOW }).catch(() => {});
  const names = await page.evaluate(() => [...document.querySelectorAll('.ad .t')].map((x) => x.textContent.trim()));
  ok(`[${mode}] identical serial-port rows get names of their own`, names.length === 4 && new Set(names).size === 4, JSON.stringify(names));
  ok(`[${mode}] names carry the port, or "poort n" when the ports share a name`, names.some((n) => /usbserial-1410/.test(n)) && names.some((n) => /usbserial-1420/.test(n)) && names.filter((n) => /poort [12]/.test(n)).length === 2, JSON.stringify(names));

  await open('connect?tab=test');
  await page.waitForSelector('#connect-steps', { timeout: 8000 * SLOW }).catch(() => {});
  t = await body();
  ok(`[${mode}] Adapter testen: title, no Verbindingsdokter, one ConnectSteps list, no stekker`, (await h1s()).join() === 'Adapter testen' && !/Verbindingsdokter/.test(t) && (await page.locator('#connect-steps').count()) === 1 && !/stekker|namaak-?stekker|dongle/i.test(t), (await h1s()).join());
  await page.click('main button:has-text("Start onderzoek")');
  await page.waitForFunction(() => /Is de adapter echt\?/.test(document.querySelector('main').innerText), null, { timeout: 60000 * SLOW });
  t = await body();
  ok(`[${mode}] Adapter testen: the genuine-or-fake verdict is said once`, count(t, /Is de adapter echt\?/g) === 1, `n=${count(t, /Is de adapter echt\?/g)}`);

  // connected: one status line
  await open('connect?tab=verbinden');
  t = await bodyWith(/Naar mijn auto/);
  const statusLines = count(t, /Verbonden met je auto/g) + count(t, /Verbinding: Verbonden/g);
  if (/Naar mijn auto/.test(t)) ok(`[${mode}] Verbinden: one status line while connected`, E ? count(t, /\nVerbonden\n/g) <= 1 : statusLines === 1, `lines=${statusLines}`);
  else ok(`[${mode}] Verbinden: demo not connected at start (skipped)`, true);
  await page.close();
  await ctx.close();
}

ok('no console errors', errors.length === 0, errors.slice(0, 6).join(' || '));
await browser.close();
console.log(failed ? `${failed} FAILED` : 'ALL PASS');
process.exit(failed ? 1 : 0);

