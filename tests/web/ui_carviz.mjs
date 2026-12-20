// CarView (js/carviz.js) against tests/web/carviz_harness.html: every zone is a focusable button with an aria-label, a click and
// Enter/Space select it, hit areas are >= 44 px on a phone, no horizontal scroll at 390 px, live states draw, reduced motion stops the animation.
// usage: node ui_carviz.mjs <base-url that serves the repo root>      exit 0 = all pass, 77 = playwright-core missing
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
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const errors = [];

async function open(width, { theme = 'dark', only = 'mixed', reduced = false } = {}) {
  const ctx = await browser.newContext({ viewport: { width, height: 900 }, reducedMotion: reduced ? 'reduce' : 'no-preference', hasTouch: width < 600 });
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error' && !/404/.test(m.text())) errors.push(m.text()); });
  await page.goto(`${base}/tests/web/carviz_harness.html?theme=${theme}&only=${only}&sel=none`);
  await page.waitForSelector('html[data-ready]');
  await page.waitForTimeout(300);
  return { ctx, page };
}

const IDS = ['motor', 'versnellingsbak', 'uitlaat', 'brandstof', 'accu', 'wielen', 'remmen', 'stuur', 'verlichting', 'spiegels', 'deuren', 'interieur', 'klimaat', 'rijhulp', 'airbags', 'netwerk', 'obd'];

// ---- buttons, labels, list, keyboard
{
  const { ctx, page } = await open(390, { only: 'ok' });
  const exported = await page.evaluate(() => window.__ZONE_IDS);
  ok('ZONE_IDS is the contract list in order', JSON.stringify(exported) === JSON.stringify(IDS));
  const info = await page.$$eval('.cv-zone', (els) => els.map((e) => ({ id: e.dataset.zone, role: e.getAttribute('role'), tab: e.getAttribute('tabindex'), label: e.getAttribute('aria-label') })));
  ok('17 zones, each a focusable button with an aria-label', info.length === 17 && IDS.every((id) => { const z = info.find((x) => x.id === id); return z && z.role === 'button' && z.tab === '0' && z.label && z.label.length > 4; }), JSON.stringify(info.filter((z) => z.role !== 'button' || !z.label)));
  ok('aria-label names the zone and its state in Dutch', info.every((z) => /In orde/.test(z.label)), info[0].label);
  ok('a text list of zones exists for screen readers', (await page.$$eval('.cv-sr li', (l) => l.length)) === 17);

  for (const id of ['motor', 'obd', 'netwerk']) {
    await page.evaluate(() => { window.__calls.length = 0; });
    await page.focus(`.cv-zone[data-zone="${id}"]`);
    await page.keyboard.press('Enter');
    await page.keyboard.press(' ');
    const calls = await page.evaluate(() => window.__calls.map((c) => c.zone));
    ok(`keyboard: Enter and Space select ${id}`, calls.length === 2 && calls.every((c) => c === id), JSON.stringify(calls));
  }
  await ctx.close();
}

// ---- touch targets and real clicks at phone width
{
  const { ctx, page } = await open(390, { only: 'ok' });
  const geo = await page.evaluate(() => {
    const out = {};
    for (const z of document.querySelectorAll('.cv-zone')) {
      const hits = [...z.querySelectorAll('.cv-h')].map((h) => {
        const r = h.getBoundingClientRect(), sw = parseFloat(getComputedStyle(h).strokeWidth) || 0;
        const cx = r.x + r.width / 2, cy = r.y + r.height / 2, top = document.elementFromPoint(cx, cy);
        return { w: r.width + sw, h: r.height + sw, cx, cy, own: !!(top && top.closest('.cv-zone') === z) };
      });
      out[z.dataset.zone] = hits;
    }
    return out;
  });
  for (const id of IDS) {
    const best = Math.max(...geo[id].map((s) => Math.min(s.w, s.h)));
    ok(`hit area of ${id} is >= 44 px at 390 wide`, best >= 43.5, `${best.toFixed(1)} px`);
  }
  for (const id of IDS) {
    const spot = geo[id].find((s) => s.own);
    if (!spot) { ok(`a tap in the middle of ${id} lands on ${id}`, false, 'covered by another zone'); continue; }
    await page.evaluate(() => { window.__calls.length = 0; });
    await page.mouse.click(spot.cx, spot.cy);
    const calls = await page.evaluate(() => window.__calls.map((c) => c.zone));
    ok(`a click on ${id} selects ${id}`, calls.length === 1 && calls[0] === id, JSON.stringify(calls));
  }
  await ctx.close();
}

// ---- layout: no sideways scroll, selected zone shows a label, in both themes and both widths
for (const theme of ['dark', 'light']) {
  for (const width of [390, 1366]) {
    const { ctx, page } = await open(width, { theme, only: 'mixed' });
    const over = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }));
    ok(`[${theme} ${width}] no horizontal overflow`, over.sw <= over.cw, `${over.sw} > ${over.cw}`);
    await page.click('.cv-zone[data-zone="motor"] .cv-h');
    await page.waitForTimeout(200);
    ok(`[${theme} ${width}] a selected zone gets a leader line and a label`, (await page.$$eval('.cv-leader .cv-chip-name', (l) => l.map((x) => x.textContent))).join() === 'Motor');
    ok(`[${theme} ${width}] the selected zone says aria-pressed`, (await page.getAttribute('.cv-zone[data-zone="motor"]', 'aria-pressed')) === 'true');
    await ctx.close();
  }
}

// ---- counts and states
{
  const { ctx, page } = await open(390, { only: 'mixed' });
  const badge = await page.$eval('.cv-zone[data-zone="rijhulp"] .cv-badge text', (t) => t.textContent);
  ok('a count above 9 shows 9+', badge === '9+', badge);
  ok('a zone without count has no badge', (await page.$$('.cv-zone[data-zone="accu"] .cv-badge')).length === 0);
  ok('aria-label has the count', /1 foutcode\b/.test(await page.getAttribute('.cv-zone[data-zone="remmen"]', 'aria-label')));
  ok('unknown zones are grey (state none)', (await page.getAttribute('.cv-zone[data-zone="klimaat"]', 'data-state')) === 'none');
  await ctx.close();
}

// ---- live: not connected, moving + doors + lights, reverse, compact
{
  let { ctx, page } = await open(390, { only: 'off' });
  ok('not connected: "Niet verbonden" at the OBD port and a dim car', (await page.textContent('.cv')).includes('Niet verbonden') && (await page.getAttribute('.cv', 'data-connected')) === 'false');
  ok('not connected: no readout, no beams', (await page.$$('.cv-readout, .cv-beams')).length === 0);
  await ctx.close();

  ({ ctx, page } = await open(390, { only: 'moving' }));
  ok('moving: readout shows the speed', (await page.textContent('.cv-speed')) === '87');
  ok('moving: wheels roll', (await page.$eval('.cv-zone[data-zone="wielen"] .cv-tread', (e) => getComputedStyle(e).animationName)) !== 'none');
  const doors = await page.$$eval('.cv-door.is-open', (d) => d.map((x) => x.dataset.door).sort().join());
  ok('moving: open doors are drawn swung open', doors === 'lv,ra', doors);
  ok('moving: an open door is rotated', (await page.$eval('.cv-door.is-open', (e) => getComputedStyle(e).transform)) !== 'none');
  ok('moving: boot open is drawn', (await page.$$('.cv-boot-open')).length === 1);
  ok('moving: headlight beams, no reverse beams', (await page.$$('.cv-beams-head')).length === 1 && (await page.$$('.cv-beams-rev')).length === 0);
  await ctx.close();

  ({ ctx, page } = await open(390, { only: 'reverse' }));
  ok('reverse: rear beams are drawn', (await page.$$('.cv-beams-rev')).length === 1);
  await ctx.close();

  ({ ctx, page } = await open(390, { only: 'compact' }));
  ok('compact: not interactive without onSelect (no buttons, role img)', (await page.$$('.cv-zone[role="button"]')).length === 0 && (await page.getAttribute('.cv-svg', 'role')) === 'img');
  const w = await page.$eval('.cv-svg', (e) => e.getBoundingClientRect().width);
  ok('compact is small', w <= 160, `${w}px`);
  await ctx.close();
}

// ---- reduced motion
{
  const anim = (page, sel) => page.$eval(sel, (e) => getComputedStyle(e).animationName);
  let { ctx, page } = await open(390, { only: 'moving' });
  const base = { pulse: await anim(page, '.cv-zone[data-state="crit"] .cv-art'), roll: await anim(page, '.cv-zone[data-zone="wielen"] .cv-tread'), flow: await anim(page, '.cv-zone[data-zone="netwerk"] .cv-flow') };
  ok('motion on: crit pulse, wheel roll and data flow animate', Object.values(base).every((n) => n !== 'none'), JSON.stringify(base));
  await ctx.close();
  ({ ctx, page } = await open(390, { only: 'moving', reduced: true }));
  const red = { pulse: await anim(page, '.cv-zone[data-state="crit"] .cv-art'), roll: await anim(page, '.cv-zone[data-zone="wielen"] .cv-tread'), flow: await anim(page, '.cv-zone[data-zone="netwerk"] .cv-flow') };
  ok('reduced motion: no pulse, no wheel roll, no data flow', Object.values(red).every((n) => n === 'none'), JSON.stringify(red));
  const tr = await page.$eval('.cv-door', (e) => getComputedStyle(e).transitionDuration);
  ok('reduced motion: no transitions', /^0s(, 0s)*$/.test(tr), tr);
  await ctx.close();
}

ok('no page or console errors', errors.length === 0, errors.slice(0, 3).join(' | '));
await browser.close();
process.exit(failed ? 1 : 0);
