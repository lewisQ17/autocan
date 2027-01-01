// Accessibility of the REAL screens (WCAG 2.2 AA, EN 301 549): contrast, names, focus order and focus mark, target size, reflow at 320 px,
// reduced motion and forced colours. usage: node a11y.mjs <base-url> <json list of addresses>   prints {address: [problem]}   (exit 77 = no playwright)
import { createRequire } from 'module';
import { existsSync } from 'fs';

function playwright() {
  for (const r of [process.env.PLAYWRIGHT_ROOT, `${process.cwd()}/node_modules/`, `${process.env.HOME}/node_modules/`, `${process.env.HOME}/offload/browser/node_modules/`].filter(Boolean)) {
    for (const n of ['playwright-core', 'playwright']) { try { return createRequire(r.endsWith('/') ? r : `${r}/`)(n); } catch { /* next */ } }
  }
  return null;
}
const pw = playwright();
if (!pw) { console.log('SKIP playwright niet gevonden'); process.exit(77); }
const CHROME = process.env.CHROME_PATH || '';
const [, , base, list, proof] = process.argv;
const routes = JSON.parse(list);
const browser = await pw.chromium.launch({ headless: true, args: ['--no-sandbox', '--use-gl=swiftshader'], ...(CHROME && existsSync(CHROME) ? { executablePath: CHROME } : {}) });

/** Runs in the page: everything that can be seen without touching it. */
function look({ small }) {
  const out = [];
  const say = (kind, el, more) => out.push(`${kind}: ${el.tagName.toLowerCase()}${el.id ? `#${el.id}` : ''}${typeof el.className === 'string' && el.className ? `.${el.className.trim().split(/\s+/).slice(0, 3).join('.')}` : ''} "${(el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 40).replace(/\s+/g, ' ')}" ${more || ''}`.trim());
  const visible = (el) => { const r = el.getBoundingClientRect(), s = getComputedStyle(el); return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && !el.closest('[aria-hidden="true"]') && Number(s.opacity) > 0; };
  const pen = Object.assign(document.createElement('canvas'), { width: 1, height: 1 }).getContext('2d', { willReadFrequently: true }), inks = new Map();
  const rgba = (c) => {                                       // any CSS colour (oklch, color-mix ...) through a pixel
    if (!inks.has(c)) { pen.clearRect(0, 0, 1, 1); pen.fillStyle = c; pen.fillRect(0, 0, 1, 1); const d = pen.getImageData(0, 0, 1, 1).data; inks.set(c, [d[0], d[1], d[2], d[3] / 255]); }
    return inks.get(c);
  };
  const over = (a, b) => { const al = a[3] + b[3] * (1 - a[3]); return al ? [0, 1, 2].map((i) => (a[i] * a[3] + b[i] * b[3] * (1 - a[3])) / al).concat(al) : [0, 0, 0, 0]; };
  const lum = (c) => { const [r, g, b] = c.slice(0, 3).map((x) => { const v = x / 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const ground = (el) => { let c = [0, 0, 0, 0]; for (let e = el; e; e = e.parentElement) { const s = getComputedStyle(e); if (s.backgroundImage !== 'none' && c[3] < 1) return null; c = over(c, rgba(s.backgroundColor)); if (c[3] >= 0.999) return c; } return over(c, [255, 255, 255, 1]); };
  const seen = new Set();
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const el = walk.currentNode.parentElement;
    if (!walk.currentNode.data.trim() || seen.has(el) || !visible(el) || el.closest('option,script,style,canvas,:disabled,[aria-disabled="true"]') || (el.closest('label') && el.closest('label').querySelector(':disabled'))) continue;
    seen.add(el);
    const s = getComputedStyle(el), bg = ground(el);
    if (!bg) continue;
    let op = 1;
    for (let e = el; e; e = e.parentElement) op *= Number(getComputedStyle(e).opacity);
    const ink = rgba(el instanceof SVGElement ? s.fill : s.color);
    const fg = over([ink[0], ink[1], ink[2], ink[3] * op], bg);
    const [a, b] = [lum(fg), lum(bg)].sort((x, y) => y - x), ratio = (a + 0.05) / (b + 0.05);
    const px = parseFloat(s.fontSize), need = px >= 24 || (px >= 18.66 && Number(s.fontWeight) >= 700) ? 3 : 4.5;
    if (ratio < need - 0.02) say('contrast', el, `${ratio.toFixed(2)} (nodig ${need}) in ${el.parentElement.className}`);
  }
  const name = (el) => (el.getAttribute('aria-label') || (el.getAttribute('aria-labelledby') || '').split(/\s+/).map((i) => i && document.getElementById(i) && document.getElementById(i).textContent).join(' ') ||
    (el.labels && [...el.labels].map((l) => l.textContent).join(' ')) || (/^(input|select|textarea)$/i.test(el.tagName) ? '' : el.textContent) || el.getAttribute('title') || el.querySelector && [...el.querySelectorAll('img[alt],[aria-label]')].map((x) => x.alt || x.getAttribute('aria-label')).join('') || '').trim();
  const targets = [...document.querySelectorAll('button,a[href],input:not([type=hidden]),select,textarea,[role=button],[role=tab]')].filter(visible).map((e) => [e, e.getBoundingClientRect()]);
  // WCAG 2.5.8: a smaller target is fine when a circle of 24 px around its middle touches no other target
  const roomy = (el, b) => { const x = b.x + b.width / 2, y = b.y + b.height / 2; return !targets.some(([e, r]) => e !== el && !e.contains(el) && !el.contains(e) && Math.hypot(Math.max(r.left - x, 0, x - r.right), Math.max(r.top - y, 0, y - r.bottom)) < 12); };
  for (const el of document.querySelectorAll('button,a[href],input:not([type=hidden]),select,textarea,[role=button],[role=tab],[role=switch],[role=slider],[role=checkbox]')) {
    if (!visible(el) && !(el.matches('input') && el.closest('label') && visible(el.closest('label')))) continue;
    if (!name(el)) say('naam', el);
    const r = el.getBoundingClientRect(), line = getComputedStyle(el).display === 'inline' && el.parentElement && el.parentElement.textContent.trim().length > el.textContent.trim().length;
    const box = el.matches('input') && el.closest('label') ? el.closest('label').getBoundingClientRect() : r;
    if (el.closest('.cv-svg, .cv-sr')) continue;      // parts of the drawn car have the size of that part (WCAG 2.5.8: essential), and .cv-sr is the same list for screen readers only
    if (!line && !el.disabled && (box.width < 23.5 || box.height < 23.5) && !roomy(el, box)) say('klein', el, `${Math.round(box.width)}x${Math.round(box.height)} in ${el.parentElement.className}`);
  }
  for (const el of document.querySelectorAll('svg[role=img],img')) if (visible(el) && !(el.getAttribute('aria-label') || el.getAttribute('alt') != null || el.querySelector('title'))) say('naam', el, 'beeld');
  for (const el of document.querySelectorAll('[tabindex]')) if (el.tabIndex > 0) say('volgorde', el, `tabindex ${el.tabIndex}`);
  const ids = new Map();
  for (const el of document.querySelectorAll('[id]')) ids.set(el.id, (ids.get(el.id) || 0) + 1);
  for (const [id, n] of ids) if (n > 1) out.push(`dubbel id: ${id}`);
  const across = Math.max(document.documentElement.scrollWidth, ...[...document.querySelectorAll('main, main > .page')].map((e) => e.scrollWidth));
  if (small && across > innerWidth + 1) {
    const who = [...document.querySelectorAll('main *')].filter((e) => e.getBoundingClientRect().right > innerWidth + 1).pop();
    out.push(`te breed op 320 px: ${across} ${who ? `${who.tagName.toLowerCase()}.${who.className} in ${who.parentElement.className} "${(who.textContent || '').trim().slice(0, 40)}"` : ''}`);
  }
  return out;
}

/** Runs in the page after every Tab: where the focus is and whether it can be seen. */
function focused() {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  window.__order = window.__order || [];
  const back = window.__order.length && (window.__order[window.__order.length - 1].compareDocumentPosition(el) & Node.DOCUMENT_POSITION_PRECEDING) && !window.__order.includes(el);
  const again = window.__order.includes(el);
  window.__order.push(el);
  const ring = (e) => { const s = getComputedStyle(e); return `${s.outlineStyle === 'none' || parseFloat(s.outlineWidth) === 0 ? '' : s.outline}|${s.boxShadow}|${s.borderColor}|${s.backgroundColor}|${s.textDecorationLine}`; };
  const parts = [el, el.parentElement, el.nextElementSibling, el.firstElementChild].filter(Boolean);
  const on = parts.map(ring);
  const r = el.getBoundingClientRect(), box = r.width ? r : (el.closest('label') || el).getBoundingClientRect();
  const mid = document.elementFromPoint(Math.min(innerWidth - 1, Math.max(0, box.x + box.width / 2)), Math.min(innerHeight - 1, Math.max(0, box.y + box.height / 2)));
  const hidden = box.bottom <= 0 || box.top >= innerHeight || (mid && !(el.contains(mid) || mid.contains(el) || (el.closest('label') || el).contains(mid)) && !mid.closest('.toasts'));
  el.blur();
  const off = parts.map(ring);
  el.focus({ preventScroll: true });
  return { again, back: !!back, mark: on.some((x, i) => x !== off[i]), hidden: !!hidden, text: `${el.tagName.toLowerCase()}.${String(el.className.baseVal ?? el.className).split(' ')[0]} "${(el.innerText || el.getAttribute('aria-label') || el.id || '').trim().slice(0, 40)}"` };
}

const result = {};
const add = (route, list_) => { result[route] = [...new Set([...(result[route] || []), ...list_])]; };
async function open(opts, theme, route, settle = 1500, size = null) {
  const ctx = await browser.newContext(opts);
  const page = await ctx.newPage(), errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('requestfailed', (r) => errors.push(`${r.url()} ${(r.failure() || {}).errorText}`));
  await page.addInitScript(([th, sz]) => { if (sz) localStorage.setItem('autocan.tekstgrootte', JSON.stringify(sz)); localStorage.setItem('autocan.lang', 'nl'); localStorage.setItem('autocan.mode', '"expert"'); localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.theme', JSON.stringify(th)); }, [theme, size]);
  await page.goto(`${base}/#${route}`);
  await page.waitForSelector('main > *', { timeout: 30000 }).catch(async (e) => {
    throw new Error(`${route}: geen scherm. ${errors.slice(0, 5).join(' | ')} Te zien: ${(await page.evaluate(() => document.body.innerText)).slice(0, 300)} (${e.message.split('\n')[0]})`);
  });
  await page.evaluate((th) => { document.documentElement.dataset.theme = th; }, theme);
  await page.waitForTimeout(settle);
  // --proof: the same checks on things that are wrong on purpose, so a silent checker is noticed
  if (proof) await page.evaluate(() => {
    const main = document.querySelector('main > *');
    main.insertAdjacentHTML('afterbegin', `<style>@keyframes wrong { to { opacity: .9 } } #wrong-b:focus-visible { outline: none } #wrong-m { animation: wrong 2s infinite !important; animation-duration: 2s !important; animation-iteration-count: infinite !important }</style>
      <p id="wrong-c" style="color:#777;background:#888">te flets</p><div><button id="wrong-n" style="width:12px;height:12px;padding:0;min-width:0;min-height:0;border:0"></button><button id="wrong-b" tabindex="3" style="width:12px;height:12px;padding:0;min-width:0;min-height:0;border:0;outline:none">x</button></div>
      <p id="wrong-m">beweegt</p><div style="width:2000px;height:4px"></div><div><button aria-pressed="true" style="forced-color-adjust:none !important;background:red !important;color:black !important">aan</button><button aria-pressed="false" style="forced-color-adjust:none !important;background:red !important;color:black !important">uit</button></div>`);
  });
  return [page, ctx];
}
for (const route of routes) {
  for (const [w, h, theme] of [[1280, 900, 'dark'], [320, 800, 'light']]) {
    const [page, ctx] = await open({ viewport: { width: w, height: h } }, theme, route);
    add(route, (await page.evaluate(look, { small: w === 320 })).map((x) => `${theme} ${x}`));
    if (w === 1280) {
      // start in the content: the menu is the same on every screen and is checked once, with the first address
      if (route !== routes[0]) await page.evaluate(() => { const m = document.querySelector('main'); m.tabIndex = -1; m.focus({ preventScroll: true }); });
      for (let i = 0; i < 90; i += 1) {
        await page.keyboard.press('Tab');
        const f = await page.evaluate(focused);
        if (!f || f.again) break;
        if (!f.mark) add(route, [`geen focusrand: ${f.text}`]);
        if (f.back) add(route, [`volgorde springt terug: ${f.text}`]);
        if (f.hidden) add(route, [`focus buiten beeld: ${f.text}`]);
      }
    }
    await ctx.close();
  }
  // the largest text: the shell still fits in the window and no label of the bar at the bottom is cut off
  const [big, c0] = await open({ viewport: { width: 390, height: 844 } }, 'dark', route, 900, '130');
  add(route, await big.evaluate(() => {
    const out = [], app = document.querySelector('.b-app').getBoundingClientRect();
    if (document.documentElement.dataset.text !== '130') out.push('grote tekst: niet toegepast');
    if (app.bottom > innerHeight + 2) out.push(`grote tekst: ${Math.round(app.bottom - innerHeight)} px valt onder het scherm`);
    if (document.documentElement.scrollWidth > innerWidth + 1) out.push(`grote tekst: te breed ${document.documentElement.scrollWidth}`);
    for (const b of document.querySelectorAll('.tabbar button')) {
      const r = document.createRange(); r.selectNodeContents(b);
      const t = r.getBoundingClientRect(), box = b.getBoundingClientRect();
      if (t.width && (t.bottom > innerHeight + 1 || t.left < box.left - 3 || t.right > box.right + 3)) out.push(`grote tekst: afgesneden "${b.innerText}"`);
    }
    return out;
  }));
  await c0.close();
  const [calm, c1] = await open({ viewport: { width: 1280, height: 900 }, reducedMotion: 'reduce' }, 'dark', route);
  add(route, await calm.evaluate(() => document.getAnimations().filter((a) => a.playState === 'running' && a.effect && a.effect.getComputedTiming().endTime > 400)
    .map((a) => `beweegt ondanks minder beweging: ${a.animationName || a.transitionProperty || 'animatie'} op ${a.effect.target ? a.effect.target.className : ''}`)));
  await c1.close();
  const [plain, c2] = await open({ viewport: { width: 1280, height: 900 }, forcedColors: 'active' }, 'dark', route);
  add(route, await plain.evaluate(() => {
    const out = [], look_ = (e) => { const s = getComputedStyle(e); return [s.borderColor, s.borderWidth, s.backgroundColor, s.color, s.outlineStyle, s.textDecorationLine, s.fontWeight].join('|'); };
    for (const on of document.querySelectorAll('[aria-pressed="true"],[aria-selected="true"]')) {
      const off = [...on.parentElement.children].find((e) => e.matches('[aria-pressed="false"],[aria-selected="false"]'));
      if (off && on.getBoundingClientRect().width && look_(on) === look_(off)) out.push(`keuze niet te zien met vaste kleuren: ${on.className} "${on.innerText.slice(0, 30)}"`);
    }
    return out;
  }));
  await c2.close();
}
await browser.close();
console.log(JSON.stringify(result));
