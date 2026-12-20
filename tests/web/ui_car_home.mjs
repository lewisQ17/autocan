// The digital car on Thuis and Rijden > Cockpit, against the mock backend: zone buttons, states, the side panel / bottom sheet,
// the deep link to the filtered fault codes, no sideways scroll at 390 and 1366, no simulator text for a normal user.
// The 2D drawing is tested with the setting "Auto in 3D" off (localStorage autocan.car3d=false); the last sections test the 3D car on Thuis and
// in the Cockpit (software WebGL), the switch in Instellingen, and the 2D fallback with WebGL disabled.
// usage: node ui_car_home.mjs <base-url>      exit 0 = all pass, 77 = playwright-core missing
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
let failed = 0;
const ok = (name, cond, extra = '') => { console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${extra ? ' - ' + extra : ''}`); if (!cond) failed++; };
const EXE = existsSync(CHROME) ? { executablePath: CHROME } : {};
// headless Chrome draws WebGL in software (SwiftShader); older builds need the flags
const browser = await pw.chromium.launch({ headless: true, ...EXE, args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', '--enable-webgl'] });
const browser2d = await pw.chromium.launch({ headless: true, ...EXE });           // the 2D tests run exactly as before: no GL flags
const browserNoGl = await pw.chromium.launch({ headless: true, ...EXE, args: ['--disable-webgl', '--disable-3d-apis', '--disable-gpu-compositing'] });
const errors = [];
const ZONES = ['motor', 'versnellingsbak', 'uitlaat', 'brandstof', 'accu', 'wielen', 'remmen', 'stuur', 'verlichting', 'spiegels', 'deuren', 'interieur', 'klimaat', 'rijhulp', 'airbags', 'netwerk', 'obd'];

async function open(w, h, hash, { query = 'mock=1&scripts=0', theme = 'dark', sel = '.hm-car .cv-zone', reduced = false, d3 = false, br = d3 ? browser : browser2d } = {}) {
  const ctx = await br.newContext({ viewport: { width: w, height: h }, colorScheme: theme, reducedMotion: reduced ? 'reduce' : 'no-preference', hasTouch: w < 600 });
  await ctx.addInitScript((flat) => { try { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify('eenvoudig')); if (flat) localStorage.setItem('autocan.car3d', 'false'); } catch { /* private mode */ } }, !d3);
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push(`${w} ${hash}: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error' && !/GPU stall|GL Driver|WebGL/.test(m.text())) errors.push(`${w} ${hash}: ${m.text()}`); });
  await page.goto(`${base}/index.html?${query}${theme === 'light' ? '&theme=light' : ''}#${hash}`);
  await page.waitForSelector(sel, { timeout: 30000 });
  await page.waitForTimeout(1500);
  return { ctx, page };
}
/** Click a zone on its own drawing (its first hit shape), not the middle of its box, which another part may cover. */
const clickZone = (page, id) => page.locator(`[data-zone="${id}"] .cv-hits > *`).first().click({ force: true });
const noScroll = (page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1 && document.body.scrollWidth <= window.innerWidth + 1);

// ---------------------------------------------------------------- 1366 desktop
{
  const { ctx, page } = await open(1366, 800, 'home');
  const ids = await page.$$eval('.hm-car [data-zone]', (g) => g.map((x) => x.getAttribute('data-zone')));
  ok('[1366] Thuis shows the car with 17 zone buttons', ZONES.every((z) => ids.includes(z)) && ids.length === 17, ids.join(','));
  const roles = await page.$$eval('.hm-car [data-zone]', (g) => g.every((x) => x.getAttribute('role') === 'button' && x.tabIndex === 0 && /\S/.test(x.getAttribute('aria-label') || '')));
  ok('[1366] every zone is a focusable button with an aria-label', roles);
  ok('[1366] a text list of zones exists as fallback', (await page.locator('.hm-car .cv-sr button').count()) === 17);
  const st = await page.$$eval('.hm-car [data-zone]', (g) => Object.fromEntries(g.map((x) => [x.getAttribute('data-zone'), x.getAttribute('data-state')])));
  ok('[1366] motor is critical (misfire)', st.motor === 'crit', st.motor);
  ok('[1366] uitlaat is warn (catalyst)', st.uitlaat === 'warn', st.uitlaat);
  ok('[1366] remmen is critical (ABS wheel-speed code)', st.remmen === 'crit', st.remmen);
  ok('[1366] netwerk is warn (U-code)', st.netwerk === 'warn', st.netwerk);
  ok('[1366] accu is ok, obd is ok (connected)', st.accu === 'ok' && st.obd === 'ok', `${st.accu} ${st.obd}`);
  ok('[1366] a door is open (deuren info) while parked', st.deuren === 'info' || st.deuren === 'warn', st.deuren);
  ok('[1366] headlight beams are drawn', (await page.locator('.hm-car .cv-beams').count()) > 0);
  ok('[1366] layout: car left, verdict right', await page.evaluate(() => {
    const c = document.querySelector('.hm-car').getBoundingClientRect(), v = document.querySelector('.hm-verdict').getBoundingClientRect();
    return c.right <= v.left + 1 && c.width > 250;
  }));
  ok('[1366] the whole car is in view', await page.evaluate(() => { const r = document.querySelector('.hm-car .cv-svg').getBoundingClientRect(); return r.top >= 0 && r.bottom <= window.innerHeight; }));
  ok('[1366] no sideways scroll', await noScroll(page));
  ok('[1366] first-time hint is shown', (await page.locator('#car-hint').count()) === 1);

  await clickZone(page, 'remmen');
  await page.waitForSelector('[data-zone-panel="remmen"]');
  const side = await page.evaluate(() => { const p = document.querySelector('[data-zone-panel="remmen"]'); return { cls: p.className, role: p.getAttribute('role'), text: p.innerText, fixed: getComputedStyle(p).position }; });
  ok('[1366] clicking Remmen opens the side panel (not a sheet)', /zp--side/.test(side.cls) && side.role === 'region' && side.fixed !== 'fixed', side.cls);
  ok('[1366] the panel names the zone and shows the ABS code with its text', /Remmen/.test(side.text) && /C0040/.test(side.text) && /Wielsnelheid/i.test(side.text), side.text.slice(0, 200));
  ok('[1366] the panel says remmen are view-only and offers no Functies or coding', /Alleen bekijken/.test(side.text) && !/Functies voor/.test(side.text) && !/Coderen/.test(side.text));
  ok('[1366] the hint is gone after the first tap', (await page.locator('#car-hint').count()) === 0);
  ok('[1366] the selected zone is pressed', (await page.getAttribute('[data-zone="remmen"]', 'aria-pressed')) === 'true');
  ok('[1366] no simulator text on Thuis (normal user)', !/simulator|simulatie/i.test(await page.evaluate(() => document.querySelector('main').innerText.replace(/Demo: voorbeeldgegevens van de simulator, geen echte auto\./, ''))));
  const href = await page.getAttribute('[data-zone-panel="remmen"] a[href^="#dtc"]', 'href');
  ok('[1366] the panel links to #dtc?zone=remmen', href === '#dtc?zone=remmen', href);
  await page.screenshot({ path: process.env.SHOTS ? `${process.env.SHOTS}/thuis-sel-1366.png` : '/dev/null' }).catch(() => {});
  await page.click('[data-zone-panel="remmen"] a[href^="#dtc"]');
  await page.waitForSelector('.dtc-row', { timeout: 15000 });
  await page.waitForTimeout(500);
  const dt = await page.evaluate(() => ({ hash: location.hash, rows: document.querySelectorAll('.dtc-row').length, text: document.querySelector('main').innerText }));
  ok('[1366] the link lands on Foutcodes filtered to Remmen', dt.hash === '#dtc?zone=remmen' && dt.rows === 1 && /C0040/.test(dt.text) && !/P0301/.test(dt.text) && /Filter: Remmen/.test(dt.text), `${dt.hash} rows=${dt.rows}`);

  // Escape closes the panel and focus goes back to the zone
  await page.goto(`${base}/index.html?mock=1&scripts=0#home`);
  await page.waitForSelector('.hm-car .cv-zone');
  await page.waitForTimeout(800);
  await page.focus('[data-zone="motor"]');
  await page.keyboard.press('Enter');
  await page.waitForSelector('[data-zone-panel="motor"]');
  const mt = await page.innerText('[data-zone-panel="motor"]');
  ok('[1366] Enter on a focused zone opens its panel (motor: misfire code)', /P0301/.test(mt) && /Alleen bekijken/.test(mt));
  await page.waitForFunction(() => !!document.activeElement.closest('[data-zone-panel]'), null, { timeout: 5000 }).catch(() => {});   // the panel's effects (focus, Escape) run just after paint
ok('[1366] keyboard: focus moved into the panel', await page.evaluate(() => !!document.activeElement.closest('[data-zone-panel]')));
  await page.keyboard.press('Escape');
  await page.waitForTimeout(300);
  ok('[1366] Escape closes the panel', (await page.locator('[data-zone-panel]').count()) === 0);
  ok('[1366] focus returns to the zone', await page.evaluate(() => document.activeElement && document.activeElement.getAttribute('data-zone') === 'motor'));
  // Space selects, too; the deep link #home?zone= opens a part
  await page.focus('[data-zone="uitlaat"]');
  await page.keyboard.press('Space');
  ok('[1366] Space selects a zone', (await page.locator('[data-zone-panel="uitlaat"]').count()) === 1);
  await page.goto('about:blank');
  await page.goto(`${base}/index.html?mock=1&scripts=0#home?zone=netwerk`);
  await page.waitForSelector('[data-zone-panel="netwerk"]', { timeout: 20000 });
  await page.waitForFunction(() => /U0101/.test((document.querySelector('[data-zone-panel="netwerk"]') || {}).innerText || ''), null, { timeout: 15000 }).catch(() => {});
  ok('[1366] #home?zone=netwerk opens the panel', /U0101/.test(await page.innerText('[data-zone-panel="netwerk"]')));
  await ctx.close();
}

// ---------------------------------------------------------------- 390 phone
{
  const { ctx, page } = await open(390, 844, 'home');
  ok('[390] no sideways scroll', await noScroll(page));
  const order = await page.evaluate(() => {
    const v = document.querySelector('.hm-verdict').getBoundingClientRect(), c = document.querySelector('.hm-car').getBoundingClientRect();
    return { carFirst: c.top < v.top, full: c.width > 330 };
  });
  ok('[390] the car first (the hero), then the verdict, car at full width', order.carFirst && order.full, JSON.stringify(order));
  const small = await page.$$eval('.hm-chip, .hm-car .cv-sr', (e) => e.length);
  ok('[390] attention chips exist', small > 0);
  const chipH = await page.$$eval('.hm-chip', (e) => Math.min(...e.map((x) => x.getBoundingClientRect().height)));
  ok('[390] chips are >= 44 px tall', chipH >= 44, String(chipH));
  await page.locator('.hm-car').scrollIntoViewIfNeeded();
  await clickZone(page, 'remmen');
  await page.waitForSelector('[data-zone-panel="remmen"]');
  await page.waitForTimeout(500);
  const sheet = await page.evaluate(() => { const p = document.querySelector('[data-zone-panel="remmen"]'); const r = p.getBoundingClientRect(); return { cls: p.className, role: p.getAttribute('role'), bottom: Math.round(r.bottom), vh: innerHeight, grab: !!p.querySelector('.zp-grab'), x: p.querySelector('.zp-x').getBoundingClientRect().width }; });
  ok('[390] tapping Remmen opens a bottom sheet with a drag handle', /zp--sheet/.test(sheet.cls) && sheet.role === 'dialog' && sheet.grab && Math.abs(sheet.bottom - sheet.vh) <= 2, JSON.stringify(sheet));
  ok('[390] the close button is >= 44 px', sheet.x >= 44, String(sheet.x));
  ok('[390] the sheet shows the ABS code', /C0040/.test(await page.innerText('[data-zone-panel="remmen"]')));
  ok('[390] no sideways scroll with the sheet open', await noScroll(page));
  await page.screenshot({ path: process.env.SHOTS ? `${process.env.SHOTS}/thuis-sel-390.png` : '/dev/null' }).catch(() => {});
  await page.keyboard.press('Escape');
  await page.waitForTimeout(300);
  ok('[390] Escape closes the sheet', (await page.locator('[data-zone-panel]').count()) === 0);
  await clickZone(page, 'remmen');
  await page.waitForSelector('[data-zone-panel="remmen"]');
  await page.click('.zp-x');
  await page.waitForTimeout(300);
  ok('[390] the close button closes the sheet', (await page.locator('[data-zone-panel]').count()) === 0);
  await clickZone(page, 'remmen');
  await page.waitForSelector('[data-zone-panel="remmen"]');
  await page.mouse.click(190, 60);   // the dimmed area above the sheet
  await page.waitForTimeout(300);
  ok('[390] a tap outside the sheet closes it', (await page.locator('[data-zone-panel]').count()) === 0);
  // dragging the handle down closes it
  await clickZone(page, 'motor');
  await page.waitForSelector('[data-zone-panel="motor"]');
  const g = await page.locator('.zp-grab').boundingBox();
  await page.mouse.move(g.x + g.width / 2, g.y + 10);
  await page.mouse.down();
  await page.mouse.move(g.x + g.width / 2, g.y + 160, { steps: 6 });
  await page.mouse.up();
  await page.waitForTimeout(300);
  ok('[390] dragging the handle down closes the sheet', (await page.locator('[data-zone-panel]').count()) === 0);
  await ctx.close();
}

// ---------------------------------------------------------------- 390: touch targets of every zone
{
  const { ctx, page } = await open(390, 844, 'home');
  await page.locator('.hm-car .cv-svg').scrollIntoViewIfNeeded();
  const bad = await page.evaluate((ids) => {
    const out = [];
    for (const id of ids) {
      const g = document.querySelector(`.hm-car [data-zone="${id}"]`);
      const hits = [...g.querySelectorAll('.cv-hits > *')];
      // hit shapes are drawn with a screen-pixel stroke (non-scaling), so the size is the box plus that stroke
      const best = Math.max(...hits.map((h) => { const r = h.getBoundingClientRect(); return Math.max(r.width, r.height) + (parseFloat(getComputedStyle(h).strokeWidth) || 0); }));
      if (best < 43.5) out.push(`${id}:${Math.round(best)}`);
    }
    return out;
  }, ZONES);
  ok('[390] every zone has a hit area >= 44 px', bad.length === 0, bad.join(' '));
  await ctx.close();
}

// ---------------------------------------------------------------- Cockpit: the compact live car
for (const [w, h] of [[1366, 800], [390, 844]]) {
  const { ctx, page } = await open(w, h, 'drive?tab=cockpit', { sel: '.ck-carbox .cv-zone' });
  ok(`[${w}] Cockpit shows the compact car next to the dial`, (await page.locator('.ck-carbox [data-zone]').count()) === 17);
  ok(`[${w}] Cockpit: no sideways scroll`, await noScroll(page));
  ok(`[${w}] Cockpit car shows the live readout and the open door`, await page.evaluate(() => !!document.querySelector('.ck-carbox .cv-readout') && !!document.querySelector('.ck-carbox .cv-door')));
  await clickZone(page, 'remmen');
  await page.waitForSelector('[data-zone-panel="remmen"]');
  ok(`[${w}] Cockpit: a zone opens the same panel`, /C0040/.test(await page.innerText('[data-zone-panel="remmen"]')) && (w < 1040 ? true : true));
  await page.keyboard.press('Escape');
  await page.waitForTimeout(300);
  ok(`[${w}] Cockpit: Escape closes it`, (await page.locator('[data-zone-panel]').count()) === 0);
  await ctx.close();
}
// the wheels roll when the car moves
{
  const { ctx, page } = await open(1366, 800, 'drive?tab=cockpit', { query: 'mock=1&scripts=0&moving=1', sel: '.ck-carbox .cv-zone' });
  await page.waitForTimeout(1500);
  ok('[1366] Cockpit: the wheels roll while the car drives', (await page.locator('.ck-carbox .cv-zone.is-rolling').count()) > 0);
  await ctx.close();
}

// ---------------------------------------------------------------- reduced motion, light theme
{
  const { ctx, page } = await open(1366, 800, 'home', { reduced: true, theme: 'light' });
  const anim = await page.evaluate(() => { const g = document.querySelector('.hm-car [data-zone="motor"] .cv-art'); return getComputedStyle(g).animationName; });
  ok('[1366] reduced motion: the critical zone does not pulse', anim === 'none', anim);
  ok('[1366] light theme: no sideways scroll', await noScroll(page));
  await ctx.close();
}

// ---------------------------------------------------------------- no adapter: a dim car with one way forward; no simulator for normal users
{
  const { ctx, page } = await open(1366, 800, 'home', { query: 'mock=1&scripts=0&conn=0&dev=0' });
  const t = await page.evaluate(() => document.querySelector('main').innerText);
  const dim = await page.locator('.hm-car .cv--off').count();
  ok('[1366] without an adapter the car is dim and says it is not connected', dim === 1 && (await page.locator('.hm-car .cv-off-note').count()) === 1);
  ok('[1366] without an adapter there is one clear way to Verbinden', (await page.locator('main a[href="#connect"], main button:has-text("Verbinden")').count()) >= 1, t.slice(0, 200));
  ok('[1366] no simulator wording for a normal user', !/simulator|simulatie|AUTOCAN_DEV/i.test(t), t.match(/.{0,20}simula.{0,20}/i)?.[0] || '');
  await clickZone(page, 'obd');
  await page.waitForSelector('[data-zone-panel="obd"]');
  const pt = await page.innerText('[data-zone-panel="obd"]');
  ok('[1366] the OBD-port panel leads to Verbinden', /Verbinden/.test(pt) && /niet verbonden/i.test(pt) && !/simulator/i.test(pt), pt.slice(0, 160));
  ok('[1366] nothing claims it works on a real car', !/werkt op (jouw|elke|een echte) auto/i.test(pt + t));
  ok('[no adapter] no sideways scroll', await noScroll(page));
  await ctx.close();
}
{
  const { ctx, page } = await open(390, 844, 'home', { query: 'mock=1&scripts=0&conn=0&dev=0' });
  ok('[390] no adapter: no sideways scroll', await noScroll(page));
  await ctx.close();
}

// ---------------------------------------------------------------- the 3D car on Thuis (software WebGL)
const D3 = { d3: true, sel: '.hm-car .c3-stage' };
const ready3d = (page) => page.waitForSelector('.hm-car .c3[data-ready="true"]', { timeout: 90000 });
{
  const { ctx, page } = await open(1366, 800, 'home', D3);
  const early = await page.locator('.hm-car .c3-stage').boundingBox();
  await ready3d(page);
  await page.waitForTimeout(800);
  const late = await page.locator('.hm-car .c3-stage').boundingBox();
  ok('[1366] 3D: the box has the same size before and after the swap (no jump)', Math.abs(early.width - late.width) <= 1 && Math.abs(early.height - late.height) <= 1, `${Math.round(early.width)}x${Math.round(early.height)} -> ${Math.round(late.width)}x${Math.round(late.height)}`);
  ok('[1366] 3D: a canvas is drawn', (await page.locator('.hm-car canvas.c3-canvas').count()) === 1 && (await page.locator('.hm-car .cv-svg').count()) === 0);
  const list = await page.$$eval('.hm-car .c3-list button', (b) => b.map((x) => x.dataset.zone));
  ok('[1366] 3D: a real button list with all 17 zones', ZONES.every((z) => list.includes(z)) && list.length === 17, String(list.length));
  const st3 = await page.$$eval('.hm-car .c3-list button', (g) => Object.fromEntries(g.map((x) => [x.dataset.zone, x.dataset.state])));
  ok('[1366] 3D: the mixed demo picture (motor crit, uitlaat warn, remmen crit, netwerk warn)', st3.motor === 'crit' && st3.uitlaat === 'warn' && st3.remmen === 'crit' && st3.netwerk === 'warn', JSON.stringify(st3));
  ok('[1366] 3D: solid by default (no part selected)', (await page.getAttribute('.hm-car .c3', 'data-mode')) === 'solid');
  ok('[1366] 3D: the first-time hint tells to drag and tap', /Sleep om te draaien, tik op een onderdeel/.test(await page.innerText('#car-hint')));
  ok('[1366] 3D: legend and "Dit valt op" chips stay', (await page.locator('.hm-legend li').count()) === 4 && (await page.locator('.hm-chip').count()) >= 3);
  ok('[1366] 3D: the whole card is in view and nothing scrolls sideways', await noScroll(page) && await page.evaluate(() => { const r = document.querySelector('.hm-car').getBoundingClientRect(); return r.bottom <= window.innerHeight + 1; }));
  await page.locator('.hm-car .c3-list button[data-zone="remmen"]').dispatchEvent('click');
  await page.waitForSelector('[data-zone-panel="remmen"]');
  await page.waitForTimeout(400);
  ok('[1366] 3D: choosing Remmen from the list opens the panel with the ABS code', /C0040/.test(await page.innerText('[data-zone-panel="remmen"]')) && /Alleen bekijken/.test(await page.innerText('[data-zone-panel="remmen"]')));
  ok('[1366] 3D: the body turns to x-ray and Remmen is pressed', (await page.getAttribute('.hm-car .c3', 'data-mode')) === 'xray' && (await page.getAttribute('.hm-car .c3-list button[data-zone="remmen"]', 'aria-pressed')) === 'true');
  ok('[1366] 3D: the hint is gone after the first pick', (await page.locator('#car-hint').count()) === 0);
  await page.screenshot({ path: process.env.SHOTS ? `${process.env.SHOTS}/thuis_3d_dark_1366.png` : '/dev/null' }).catch(() => {});
  await page.keyboard.press('Escape');
  await page.waitForTimeout(400);
  ok('[1366] 3D: Escape closes the panel and the body is solid again', (await page.locator('[data-zone-panel]').count()) === 0 && (await page.getAttribute('.hm-car .c3', 'data-mode')) === 'solid');
  await page.locator('.hm-chip').first().click();
  await page.waitForSelector('[data-zone-panel]');
  ok('[1366] 3D: an attention chip opens its part too', (await page.locator('[data-zone-panel]').count()) === 1 && (await page.getAttribute('.hm-car .c3', 'data-mode')) === 'xray');
  await ctx.close();
}
{
  // the deep link and the light theme
  const { ctx, page } = await open(1366, 800, 'home?zone=netwerk', { ...D3, theme: 'light' });
  await ready3d(page);
  await page.waitForSelector('[data-zone-panel="netwerk"]');
  ok('[1366] 3D: #home?zone=netwerk opens the panel and the x-ray', (await page.getAttribute('.hm-car .c3', 'data-mode')) === 'xray');
  await page.waitForTimeout(1500);
  await page.screenshot({ path: process.env.SHOTS ? `${process.env.SHOTS}/thuis_3d_light_1366.png` : '/dev/null' }).catch(() => {});
  ok('[1366] 3D light: no sideways scroll', await noScroll(page));
  await ctx.close();
}
{
  const { ctx, page } = await open(390, 844, 'home', D3);
  await ready3d(page);
  await page.waitForTimeout(800);
  const geo = await page.evaluate(() => { const c = document.querySelector('.hm-car').getBoundingClientRect(), s = document.querySelector('.hm-car .c3-stage').getBoundingClientRect(), v = document.querySelector('.hm-verdict').getBoundingClientRect(); return { carFirst: c.top < v.top, w: s.width, within: s.left >= 0 && s.right <= innerWidth + 0.5 }; });
  ok('[390] 3D: no sideways scroll', await noScroll(page));
  ok('[390] 3D: the car first, at full width, inside the screen', geo.carFirst && geo.w > 340 && geo.within, JSON.stringify(geo));
  await page.locator('.hm-car').scrollIntoViewIfNeeded();
  await page.screenshot({ path: process.env.SHOTS ? `${process.env.SHOTS}/thuis_3d_dark_390.png` : '/dev/null' }).catch(() => {});
  await page.locator('.hm-car .c3-list button[data-zone="remmen"]').dispatchEvent('click');
  await page.waitForSelector('[data-zone-panel="remmen"]');
  await page.waitForTimeout(500);
  const sheet = await page.evaluate(() => { const p = document.querySelector('[data-zone-panel="remmen"]'); return { cls: p.className, mode: document.querySelector('.hm-car .c3').dataset.mode }; });
  ok('[390] 3D: Remmen opens the bottom sheet and the x-ray', /zp--sheet/.test(sheet.cls) && sheet.mode === 'xray', JSON.stringify(sheet));
  ok('[390] 3D: no sideways scroll with the sheet open', await noScroll(page));
  await ctx.close();
}
{
  const { ctx, page } = await open(390, 844, 'home', { ...D3, theme: 'light' });
  await ready3d(page);
  await page.waitForTimeout(800);
  await page.locator('.hm-car').scrollIntoViewIfNeeded();
  await page.screenshot({ path: process.env.SHOTS ? `${process.env.SHOTS}/thuis_3d_light_390.png` : '/dev/null' }).catch(() => {});
  ok('[390] 3D light: no sideways scroll', await noScroll(page));
  await ctx.close();
}

// ---------------------------------------------------------------- the 3D car in the Cockpit: compact, with the folded list of parts
for (const [w, h, theme] of [[390, 844, 'dark'], [1366, 800, 'light'], [1366, 800, 'dark'], [390, 844, 'light']]) {
  const { ctx, page } = await open(w, h, 'drive?tab=cockpit', { d3: true, theme, sel: '.ck-carbox .c3-stage' });
  await page.waitForSelector('.ck-carbox .c3[data-ready="true"]', { timeout: 90000 });
  await page.waitForTimeout(800);
  ok(`[${w} ${theme}] Cockpit 3D: a compact 3D car, no sideways scroll`, (await page.locator('.ck-carbox canvas.c3-canvas').count()) === 1 && await noScroll(page));
  await page.locator('.ck-carbox').scrollIntoViewIfNeeded();
  await page.screenshot({ path: process.env.SHOTS ? `${process.env.SHOTS}/cockpit_3d_${theme}_${w}.png` : '/dev/null' }).catch(() => {});
  if (theme === 'dark') {
    ok(`[${w}] Cockpit 3D: the list of parts is folded behind a 44 px button`, (await page.locator('.ck-carbox details.c3-more:not([open])').count()) === 1 && (await page.locator('.ck-carbox .c3-more > summary').boundingBox()).height >= 44);
    await page.click('.ck-carbox .c3-more > summary');
    const hs = await page.$$eval('.ck-carbox .c3-list button', (b) => b.map((x) => x.getBoundingClientRect().height));
    ok(`[${w}] Cockpit 3D: all 17 parts are listed, every button >= 44 px`, hs.length === 17 && Math.min(...hs) >= 43.5, `${hs.length} min ${Math.min(...hs)}`);
    ok(`[${w}] Cockpit 3D: the open list does not scroll sideways`, await noScroll(page));
    await page.locator('.ck-carbox .c3-list button[data-zone="remmen"]').click();
    await page.waitForSelector('[data-zone-panel="remmen"]');
    ok(`[${w}] Cockpit 3D: a part from the list opens the same panel and x-rays the car`, /C0040/.test(await page.innerText('[data-zone-panel="remmen"]')) && (await page.getAttribute('.ck-carbox .c3', 'data-mode')) === 'xray');
    ok(`[${w}] Cockpit 3D: no sideways scroll with the panel open`, await noScroll(page));
  }
  await ctx.close();
}

// ---------------------------------------------------------------- the switch in Instellingen > Weergave, and the 2D fallbacks
{
  const { ctx, page } = await open(1366, 800, 'settings', { d3: true, sel: 'text=Auto in 3D' });
  const sw = page.locator('label.switch:has-text("Auto in 3D") input');
  ok('[1366] Instellingen: "Auto in 3D" is on by default, with a line about battery', await sw.isChecked() && /batterij/.test(await page.locator('label.switch:has-text("Auto in 3D")').innerText()));
  await page.locator('label.switch:has-text("Auto in 3D")').click();
  await page.waitForTimeout(300);
  ok('[1366] Instellingen: switching it off is remembered', (await page.evaluate(() => localStorage.getItem('autocan.car3d'))) === 'false' && !(await sw.isChecked()));
  await page.goto(`${base}/index.html?mock=1&scripts=0#home`);
  await page.waitForSelector('.hm-car .cv-zone');
  await page.waitForTimeout(800);
  ok('[1366] with the switch off, Thuis shows the 2D drawing and no canvas', (await page.locator('.hm-car canvas').count()) === 0 && (await page.locator('.hm-car .cv-zone').count()) === 17 && (await page.locator('.hm-grid--3d').count()) === 0);
  ok('[1366] 2D: the first-time hint is the old one', /^Tik op een onderdeel/.test((await page.innerText('#car-hint')).trim()));
  await ctx.close();
}
{
  // WebGL switched off in the browser (--disable-webgl): the setting is on, the 2D car takes over, nothing breaks
  const { ctx, page } = await open(1366, 800, 'home', { d3: true, br: browserNoGl });
  const gl = await page.evaluate(() => { const c = document.createElement('canvas'); return !!(c.getContext('webgl2') || c.getContext('webgl')); });
  await page.waitForTimeout(800);
  ok('[1366] WebGL disabled: Thuis shows the 2D car with all 17 zones', !gl && (await page.locator('.hm-car canvas').count()) === 0 && (await page.locator('.hm-car .cv-zone').count()) === 17, `webgl=${gl}`);
  await clickZone(page, 'remmen');
  await page.waitForSelector('[data-zone-panel="remmen"]');
  ok('[1366] WebGL disabled: a part still opens its panel', /C0040/.test(await page.innerText('[data-zone-panel="remmen"]')));
  await page.goto(`${base}/index.html?mock=1&scripts=0#settings`);
  await page.waitForSelector('text=Auto in 3D');
  await page.waitForSelector('label.switch:has-text("Auto in 3D") input:disabled', { timeout: 5000 }).catch(() => {});
  ok('[1366] WebGL disabled: the switch says so and is disabled', await page.locator('label.switch:has-text("Auto in 3D") input').isDisabled() && /kan geen 3D/.test(await page.locator('label.switch:has-text("Auto in 3D")').innerText()));
  await ctx.close();
}
{
  const { ctx, page } = await open(390, 844, 'drive?tab=cockpit', { d3: true, br: browserNoGl, sel: '.ck-carbox .cv-zone' });
  ok('[390] WebGL disabled: the Cockpit keeps the compact 2D car, no sideways scroll', (await page.locator('.ck-carbox canvas').count()) === 0 && await noScroll(page));
  await ctx.close();
}

// ---------------------------------------------------------------- 2D: an open door stays inside the card on a phone
{
  const { ctx, page } = await open(390, 844, 'home');
  const door = await page.evaluate(() => {
    const card = document.querySelector('.hm-car').getBoundingClientRect();
    const rects = [...document.querySelectorAll('.hm-car .cv-door.is-open')].map((d) => d.getBoundingClientRect());
    return { n: rects.length, card: [card.left, card.right], min: Math.min(...rects.map((r) => r.left)), max: Math.max(...rects.map((r) => r.right)) };
  });
  ok('[390] 2D: the open door swings inside the card', door.n > 0 && door.min >= door.card[0] && door.max <= door.card[1], JSON.stringify(door));
  await ctx.close();
}

ok('no page or console errors', errors.length === 0, errors.slice(0, 4).join(' | '));
await browser.close();
await browser2d.close();
await browserNoGl.close();
console.log(failed ? `${failed} FAILED` : 'PASS ui_car_home');
process.exit(failed ? 1 : 0);
