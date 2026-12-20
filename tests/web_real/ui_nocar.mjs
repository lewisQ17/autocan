// A normal user without a car (no --sim, no AUTOCAN_DEV): no screen talks about a simulator or a demo car, and no screen is built
// around one make (Alfa/Giulia). Phone width, no 5xx, no console error, no horizontal scroll.
// usage: node ui_nocar.mjs <base-url> <output-dir>   (exit 77 = no playwright-core)
import { createRequire } from 'module';
import { existsSync, mkdirSync, writeFileSync } from 'fs';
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
mkdirSync(join(out, 'text'), { recursive: true });
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const page = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage();
const errors = [];
// "AudioContext … audio device": the Mac's sound output (alert beeps), not the app — seen when the audio device sleeps or changes
const noisy = /Failed to load resource|favicon|ERR_FAILED|status of 4\d\d|AudioContext encountered an error from the audio device/;
page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error' && !noisy.test(m.text())) errors.push(`console: ${m.text()}`); });
page.on('response', (r) => { if (new URL(r.url()).pathname.startsWith('/api/') && r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
const SIM = /\b(simulator|simulatie|gesimuleerd|demo-auto|demo auto|virtuele auto)\b/i;
const ALFA = /\b(giulia|stelvio|giulietta|alfa(\s|-)?romeo|alfaobd|alfa)\b/i;
const SCREENS = ['home', 'connect', 'dtc', 'drive', 'dash', 'functions', 'discover', 'trips', 'live', 'export', 'doctor', 'woorden', 'settings', 'overview', 'garage', 'agents', 'alerts', 'buying', 'scripts', 'library'];
try {
  for (const mode of ['eenvoudig', 'expert']) {
    await page.addInitScript((m) => { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); }, mode);
    for (const id of mode === 'expert' ? [...SCREENS, 'can', 'ecus', 'rec', 'coding'] : SCREENS) {
      await page.goto(`${base}/#${id}`);
      await page.evaluate((m) => localStorage.setItem('autocan.mode', JSON.stringify(m)), mode);
      await page.reload();
      await page.waitForSelector('main > .page', { timeout: 30000 });
      await page.waitForTimeout(id === 'connect' ? 4000 : 1200);
      const text = await page.evaluate(() => {
        // the option lists of the small selects (adapter kind, connection, interface...) are read too: a simulator hiding in
        // one would otherwise go unseen. Only the long make/model lists are skipped (they name every make, Alfa Romeo among them).
        const long = [...document.querySelectorAll('main select')].filter((x) => x.options.length > 25).map((x) => [x, x.style.display]);
        long.forEach(([x]) => { x.style.display = 'none'; });
        const small = [...document.querySelectorAll('main select')].filter((x) => x.options.length <= 25).map((x) => [...x.options].map((o) => o.textContent).join(' | '));
        const t = document.querySelector('main').innerText + '\n' + small.join('\n');
        long.forEach(([x, d]) => { x.style.display = d; });
        return t;
      });
      writeFileSync(join(out, 'text', `${mode}-${id}.txt`), text);
      const m1 = text.match(new RegExp('.{0,60}' + SIM.source + '.{0,60}', 'i'));
      if (m1) errors.push(`[${mode} ${id}] noemt een simulator: "${m1[0].replace(/\n/g, ' ')}"`);
      const m2 = text.match(new RegExp('.{0,60}' + ALFA.source + '.{0,60}', 'i'));
      if (m2) errors.push(`[${mode} ${id}] noemt Alfa/Giulia zonder auto: "${m2[0].replace(/\n/g, ' ')}"`);
      const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      if (wide > 1) errors.push(`[${mode} ${id}] horizontaal scrollen: ${wide}px`);
      const empties = await page.evaluate(() => [...document.querySelectorAll('main section.card')].filter((c) => {
        const clone = c.cloneNode(true); clone.querySelectorAll('.ch').forEach((x) => x.remove());
        return !clone.innerText.trim() && !clone.querySelector('canvas,svg,input,select,textarea,img,iframe,button');
      }).map((c) => (c.querySelector('h2') || {}).innerText || '(zonder titel)'));
      for (const t of empties) errors.push(`[${mode} ${id}] lege kaart zonder uitleg: ${t}`);
    }
  }
  // the tour text of the first start (not marked as done)
  const fresh = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage();
  await fresh.goto(`${base}/#home`);
  await fresh.waitForTimeout(2500);
  const tour = await fresh.evaluate(() => document.body.innerText);
  if (SIM.test(tour)) errors.push(`rondleiding noemt een simulator: ${(tour.match(SIM) || [''])[0]}`);
  if (ALFA.test(tour)) errors.push('rondleiding noemt Alfa/Giulia');
} catch (e) {
  errors.push(`flow: ${e.message}`);
}
await browser.close();
console.log(errors.length ? `FOUT\n${errors.join('\n')}` : 'OK');
process.exit(errors.length ? 1 : 0);
