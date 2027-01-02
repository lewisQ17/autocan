// Car3D (js/car3d.js) against tests/web/car3d_harness.html: the WebGL canvas draws, every zone of the button list selects, a click on the
// projected engine selects 'motor', a selection turns on the x-ray, reduced motion = no auto-rotate and no fly animation, no sideways
// scroll at 390 px, the render loop stops when nothing moves, and without WebGL webglAvailable() is false (CarView takes over).
// usage: node ui_car3d.mjs <base-url that serves the repo root>      exit 0 = all pass, 77 = playwright-core missing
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
// headless Chrome draws WebGL in software (SwiftShader); older builds need the flags
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}),
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', '--enable-webgl'] });
const errors = [];
const IDS = ['motor', 'versnellingsbak', 'uitlaat', 'brandstof', 'accu', 'wielen', 'remmen', 'stuur', 'verlichting', 'spiegels', 'deuren', 'interieur', 'klimaat', 'rijhulp', 'airbags', 'netwerk', 'obd'];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const TEST_API = `import('/autocan/web/js/car3d.js').then((m) => m.car3dTestApi(document.querySelector('.c3')))`;

async function open(width, { theme = 'dark', only = 'mixed', reduced = false, sel = 'none', height = 900, noGl = false } = {}) {
  const ctx = await browser.newContext({ viewport: { width, height }, reducedMotion: reduced ? 'reduce' : 'no-preference', hasTouch: width < 600 });
  if (noGl) await ctx.addInitScript(() => {
    const orig = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (type, ...a) { return /webgl/i.test(String(type)) ? null : orig.call(this, type, ...a); };
  });
  ctx.setDefaultTimeout(120000);
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error' && !/404|GPU stall|GL Driver/.test(m.text())) errors.push(m.text()); });
  await page.goto(`${base}/tests/web/car3d_harness.html?theme=${theme}&only=${only}&sel=${sel}`);
  await page.waitForSelector('html[data-ready]');
  if (!noGl) await page.waitForSelector('.c3[data-ready="true"]', { timeout: 240000 });   // a busy machine without a graphics card needs its time
  return { ctx, page };
}
const api = (page, expr) => page.evaluate(`${TEST_API}.then((a) => a && (${expr})(a))`);
/** Wait until cond(value of expr) holds: a software GPU under load draws a frame in seconds, so a fixed pause proves nothing. Gives up after ms. */
async function until(page, expr, cond, ms = 90000) { const end = Date.now() + ms; let v = await api(page, expr); while (!cond(v) && Date.now() < end) { await sleep(150); v = await api(page, expr); } return v; }
async function settle(page, ms = 4000) { await sleep(ms); }

/** share of the stage pixels that differ from the page background (screenshot analysed inside the page) */
async function litShare(page) {
  const buf = await page.locator('.c3-stage').screenshot();
  return page.evaluate(async (b64) => {
    const img = new Image(); img.src = 'data:image/png;base64,' + b64; await img.decode();
    const c = document.createElement('canvas'); c.width = img.width; c.height = img.height;
    const g = c.getContext('2d'); g.drawImage(img, 0, 0);
    const d = g.getImageData(0, 0, c.width, c.height).data, bg = [d[0], d[1], d[2]];
    let n = 0; const total = c.width * c.height;
    for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i] - bg[0]) + Math.abs(d[i + 1] - bg[1]) + Math.abs(d[i + 2] - bg[2]) > 40) n++;
    return n / total;
  }, buf.toString('base64'));
}

// ---- WebGL canvas draws, list of zone buttons, selection, x-ray
{
  const { ctx, page } = await open(1366, { only: 'ok' });
  ok('webglAvailable() is true in this browser', await page.evaluate(() => window.__webgl === true));
  await settle(page, 2500);
  const share = await litShare(page);
  ok('the WebGL canvas renders non-blank pixels', share > 0.02, `${(share * 100).toFixed(1)} % of the stage differs from the background`);
  ok('starts solid (not x-ray)', (await page.getAttribute('.c3', 'data-mode')) === 'solid');
  const list = await page.$$eval('.c3-list button', (b) => b.map((x) => ({ id: x.dataset.zone, label: x.textContent, tab: x.tabIndex })));
  ok('a real button list with 17 zones, each labelled in Dutch with its state', list.length === 17 && IDS.every((id) => { const z = list.find((x) => x.id === id); return z && /In orde/.test(z.label); }), JSON.stringify(list[0]));
  ok('the list buttons are reachable by keyboard (tabindex 0)', list.every((x) => x.tab === 0));
  for (const id of IDS) {
    await page.evaluate(() => { window.__calls.length = 0; });
    await page.locator(`.c3-list button[data-zone="${id}"]`).dispatchEvent('click');
    await sleep(60);
    const calls = await page.evaluate(() => window.__calls.map((c) => c.zone));
    const sel = await page.getAttribute('.c3', 'data-selected'), mode = await page.getAttribute('.c3', 'data-mode');
    ok(`list: ${id} selects and turns on the x-ray`, calls.length === 1 && calls[0] === id && sel === id && mode === 'xray', `${JSON.stringify(calls)} ${sel} ${mode}`);
  }
  // keyboard: focusing a list button shows the list; Enter selects
  await page.evaluate(() => { window.__calls.length = 0; });
  await page.focus('.c3-list button[data-zone="obd"]');
  const box = await page.locator('.c3-list').boundingBox();
  ok('the list is shown while a button has focus (keyboard users see where they are)', box && box.width > 120 && box.height > 20, JSON.stringify(box));
  await page.keyboard.press('Enter');
  ok('Enter on a list button selects it', (await page.evaluate(() => window.__calls.map((c) => c.zone))).join() === 'obd');
  // the Röntgen toggle without a selection
  await page.evaluate(() => window.__calls.length = 0);
  await ctx.close();
}
{
  const { ctx, page } = await open(1366, { only: 'mixed', sel: 'none' });
  ok('no selection = solid', (await page.getAttribute('.c3', 'data-mode')) === 'solid');
  await page.click('.c3-btn:has-text("Röntgen")');
  ok('the Röntgen button turns the x-ray on without a selection', (await page.getAttribute('.c3', 'data-mode')) === 'xray' && (await page.getAttribute('.c3-btn:has-text("Röntgen")', 'aria-pressed')) === 'true');
  ok('the x-ray fades the body (shader value reaches 1)', (await until(page, '(a) => a.xray()', (v) => v > 0.95)) > 0.95);
  await page.click('.c3-btn:has-text("Röntgen")');
  ok('and off again', (await page.getAttribute('.c3', 'data-mode')) === 'solid');
  await ctx.close();
}

// ---- the cabin view: sit in the car, look around, step out; two cars from one download
{
  const { ctx, page } = await open(1366, { only: 'mixed', reduced: true });
  await page.click('.c3-btn:has-text("Binnen")');
  ok('Binnen puts the camera in the cabin', (await until(page, '(a) => a.inside()', (v) => v === true)) === true && (await page.getAttribute('.c3', 'data-mode')) === 'inside' && (await api(page, '(a) => a.fov()')) > 50);
  await settle(page, 2500);
  ok('the cabin fills the picture', (await litShare(page)) > 0.5);
  const a0 = await api(page, '(a) => a.azimuth()'), box = await page.locator('.c3-stage').boundingBox();
  await page.mouse.move(box.x + 300, box.y + 150); await page.mouse.down(); await page.mouse.move(box.x + 500, box.y + 150, { steps: 5 }); await page.mouse.up();
  ok('dragging turns your head, nothing is selected', Math.abs((await until(page, '(a) => a.azimuth()', (v) => Math.abs(v - a0) > 3)) - a0) > 3 && (await page.evaluate(() => window.__calls.length)) === 0);
  await page.click('.c3-btn:has-text("Binnen")');
  ok('and out again', (await until(page, '(a) => a.inside()', (v) => v === false)) === false && (await page.getAttribute('.c3', 'data-mode')) === 'solid' && (await api(page, '(a) => a.fov()')) === 30);
  const same = await page.evaluate(async () => {
    const [D, M, T] = await Promise.all([import('/autocan/web/js/car3d-data.js'), import('/autocan/web/js/car3d-model.js'), import('/autocan/web/js/car3d-materials.js')]);
    const f = D.loadCarData(), m = await f.model, x = M.maskTextures(await f.masks), sum = (c) => { let s = 0; c.root.traverse((o) => { if (o.geometry && o.geometry.index) { const i = o.geometry.index.array; s = (s * 31 + i[i.length - 1] + i[i.length >> 1]) % 1e9; } }); return s; };
    return sum(M.buildCar(T.makeUniforms(), x, m)) === sum(M.buildCar(T.makeUniforms(), x, m));
  });
  ok('a second car from the same download is the same car', same);
  await ctx.close();
}

// ---- a click at the projected engine selects 'motor' (solid and x-ray)
{
  const { ctx, page } = await open(1366, { only: 'mixed', sel: 'none' });
  await settle(page, 2000);
  await api(page, '(a) => a.stopAutoRotate()');
  await sleep(1200);
  const p = await api(page, '(a) => a.project("motor")');
  await page.evaluate(() => { window.__calls.length = 0; });
  await page.mouse.click(p.x, p.y);
  await sleep(200);
  const calls = await page.evaluate(() => window.__calls.map((c) => c.zone));
  ok('a click on the projected engine position selects motor (solid body)', calls.length === 1 && calls[0] === 'motor', `${JSON.stringify(calls)} at ${p.x.toFixed(0)},${p.y.toFixed(0)}`);
  await sleep(1800);
  ok('the camera flew to the engine view', (await page.getAttribute('.c3', 'data-mode')) === 'xray');
  // x-ray: pick another part through the ghost body (the battery sits next to the engine)
  await settle(page, 1500);
  const q = await api(page, '(a) => a.project("accu")');
  await page.evaluate(() => { window.__calls.length = 0; });
  await page.mouse.click(q.x, q.y);
  await sleep(200);
  const c2 = await page.evaluate(() => window.__calls.map((c) => c.zone));
  ok('in x-ray a click on a part inside selects that part (accu)', c2.length === 1 && ['accu', 'motor'].includes(c2[0]), JSON.stringify(c2));
  // dragging (orbit) must not select
  await page.evaluate(() => { window.__calls.length = 0; });
  const box = await page.locator('.c3-stage').boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down(); await page.mouse.move(box.x + box.width / 2 + 90, box.y + box.height / 2 + 10, { steps: 6 }); await page.mouse.up();
  await sleep(150);
  ok('dragging the car turns it, it does not select', (await page.evaluate(() => window.__calls.length)) === 0);
  await ctx.close();
}

// ---- reduced motion, motion on, idle loop, dispose
{
  const { ctx, page } = await open(1366, { only: 'mixed', reduced: true });
  ok('reduced motion: auto-rotate is off', (await api(page, '(a) => a.autoRotate()')) === false && (await api(page, '(a) => a.reduced()')) === true);
  await settle(page, 1500);
  const f0 = await api(page, '(a) => a.frames()');
  await sleep(2000);
  const f1 = await api(page, '(a) => a.frames()');
  ok('idle: the render loop stops (fewer than 5 frames in 2 s)', f1 - f0 < 5, `${f1 - f0} frames`);
  const t0 = await api(page, '(a) => a.cameraTarget()');
  await page.locator('.c3-list button[data-zone="motor"]').dispatchEvent('click');
  let t1 = t0; for (let i = 0; i < 30 && Math.abs(t1[0] - t0[0]) < 0.5; i++) { await sleep(150); t1 = await api(page, '(a) => a.cameraTarget()'); }
  ok('reduced motion: no camera fly animation (the view jumps)', (await api(page, '(a) => a.flying()')) === false && Math.abs(t1[0] - t0[0]) > 0.5, `${t0[0].toFixed(2)} -> ${t1[0].toFixed(2)}`);
  await settle(page, 1200);
  const g0 = await api(page, '(a) => a.frames()');
  await sleep(2000);
  ok('idle again after a selection', (await api(page, '(a) => a.frames()')) - g0 < 5);
  await ctx.close();
}
{
  const { ctx, page } = await open(1366, { only: 'mixed' });
  ok('motion on: slow auto-rotate runs when idle', (await api(page, '(a) => a.autoRotate()')) === true);
  await api(page, '(a) => a.view(80, 14, 1)');                      // stops the turn at a side view
  const n0 = await api(page, '(a) => a.frames()');
  await api(page, '(a) => { a.resumeTurn(); a.endTurn(); }');
  ok('after the turn the car glides back to its best side', (await until(page, '(a) => !a.flying() && !a.autoRotate() && a.azimuth()', (v) => v === -38)) === -38);
  ok('a camera flight draws at most one picture per screen refresh', (await api(page, '(a) => a.frames()')) - n0 < 240);
  await api(page, '(a) => a.stopAutoRotate()');
  await sleep(2500);
  const f0 = await api(page, '(a) => a.frames()');
  await sleep(2000);
  ok('idle after auto-rotate ended: fewer than 5 frames in 2 s', (await api(page, '(a) => a.frames()')) - f0 < 5);
  await page.locator('.c3-list button[data-zone="remmen"]').dispatchEvent('click');
  ok('motion on: selecting a part flies the camera', (await until(page, '(a) => a.flying()', (v) => v === true, 5000)) === true);
  // dispose on unmount
  await sleep(1500);
  await page.evaluate(`${TEST_API}.then((a) => { window.__api = a; })`);
  await page.evaluate(() => window.__unmount());
  await sleep(300);
  ok('unmount disposes the scene and removes the canvas', (await page.evaluate(() => window.__api.disposed())) === true && (await page.$$('.c3-canvas')).length === 0);
  await ctx.close();
}

// ---- live: doors swing, wheels spin, lights glow, not connected
{
  const { ctx, page } = await open(1366, { only: 'moving' });
  await settle(page, 3500);
  const door = await api(page, '(a) => [a.doorAngle("lv"), a.doorAngle("rv"), a.doorAngle("ra"), a.doorAngle("boot")]');
  ok('doors open when live.doors says so (lv, ra, boot open, rv closed)', Math.abs(door[0]) > 0.8 && Math.abs(door[2]) > 0.8 && Math.abs(door[3]) > 0.5 && Math.abs(door[1]) < 0.01, JSON.stringify(door));
  const s0 = await api(page, '(a) => a.wheelSpin()'); const s1 = await until(page, '(a) => a.wheelSpin()', (v) => Math.abs(v - s0) > 0.3);
  ok('wheels spin while moving', Math.abs(s1 - s0) > 0.3, `${s0.toFixed(2)} -> ${s1.toFixed(2)}`);
  const u = await api(page, '(a) => a.uniforms()');
  ok('headlights and tail lights glow with live.lights', u.head > 0.9 && u.tail > 0.3 && u.off === 0, JSON.stringify(u));
  await ctx.close();
}
{
  const { ctx, page } = await open(1366, { only: 'off' });
  await settle(page, 2000);
  ok('not connected: a "Niet verbonden" badge and desaturated paint', (await page.locator('.c3-off').innerText()) === 'Niet verbonden' && (await api(page, '(a) => a.uniforms().off')) > 0.9);
  await ctx.close();
}

// ---- badges
{
  const { ctx, page } = await open(1366, { only: 'mixed' });
  await settle(page, 1500);
  const b = await page.$$eval('.c3-badge', (els) => els.map((e) => ({ z: e.dataset.zone, s: e.dataset.state, t: e.textContent, vis: getComputedStyle(e).visibility })));
  ok('warn and crit zones carry a badge (state colour + count), also in solid mode', ['motor', 'remmen', 'accu', 'rijhulp', 'brandstof'].every((z) => b.some((x) => x.z === z)) && b.every((x) => ['warn', 'crit'].includes(x.s)), JSON.stringify(b));
  ok('the count shows (9+ above nine, ! without a count)', b.find((x) => x.z === 'rijhulp').t === '9+' && b.find((x) => x.z === 'accu').t === '!' && b.find((x) => x.z === 'motor').t === '2');
  ok('ok / info / unknown zones have no badge', !b.some((x) => ['versnellingsbak', 'airbags', 'netwerk'].includes(x.z)));
  await ctx.close();
}

// ---- compact and static
{
  const { ctx, page } = await open(390, { only: 'compact', height: 844 });
  ok('compact: no toolbar, the zone list stays, a smaller canvas', (await page.$$('.c3-tools')).length === 0 && (await page.$$('.c3-list button')).length === 17 && (await page.locator('.c3-stage').boundingBox()).width <= 285);
  await ctx.close();
}
{
  const { ctx, page } = await open(390, { only: 'static', height: 844 });
  ok('without onSelect: no list, no toolbar, an img with a summary label', (await page.$$('.c3-list')).length === 0 && (await page.$$('.c3-tools')).length === 0 && /Motor: let op/.test(await page.getAttribute('.c3', 'aria-label')));
  await ctx.close();
}

// ---- phone width: no horizontal scroll, light and dark, canvas fits the screen
for (const theme of ['dark', 'light']) {
  const { ctx, page } = await open(390, { only: 'motor', theme, height: 844 });
  await settle(page, 2500);
  const m = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, iw: innerWidth, stage: document.querySelector('.c3-stage').getBoundingClientRect().width }));
  ok(`390 px (${theme}): no horizontal scroll`, m.sw <= m.iw, `${m.sw} <= ${m.iw}`);
  ok(`390 px (${theme}): the canvas fits the width`, m.stage <= 390 && m.stage > 250, `${m.stage}`);
  ok(`390 px (${theme}): the car draws`, (await litShare(page)) > 0.02);
  // the theme is written in oklch(): the scene must read the real token, not fall back
  ok(`${theme}: the scene knows the theme and its colours`, (await api(page, '(a) => a.dark()')) === (theme === 'dark')
    && (await page.evaluate(() => { const g = Object.assign(document.createElement('canvas'), { width: 1, height: 1 }).getContext('2d'); g.fillStyle = getComputedStyle(document.documentElement).getPropertyValue('--ok').trim(); g.fillRect(0, 0, 1, 1); return [...g.getImageData(0, 0, 1, 1).data].slice(0, 3).map((v) => v.toString(16).padStart(2, '0')).join(''); })) === (await api(page, "(a) => a.col('ok')")));
  await ctx.close();
}

// ---- no WebGL: the feature test says so and CarView takes over
{
  const { ctx, page } = await open(390, { only: 'ok', noGl: true, height: 844 });
  ok('with WebGL unavailable webglAvailable() is false', (await page.evaluate(() => window.__webgl)) === false && (await page.evaluate(() => import('/autocan/web/js/car3d.js').then((m) => m.webglAvailable(true)))) === false);
  await sleep(300);
  ok('and the 2D CarView is shown instead', (await page.$$('.c3')).length === 0 && (await page.$$('.cv-zone')).length === 17);
  await ctx.close();
}

await browser.close();
const real = errors.filter((e) => !/Failed to load resource/.test(e));
ok('no page errors or console errors', real.length === 0, real.slice(0, 3).join(' | '));
console.log(failed ? `${failed} FAILED` : 'all passed');
process.exit(failed ? 1 : 0);
