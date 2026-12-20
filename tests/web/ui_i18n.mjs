// English UI: every route of NAV_GROUPS, Eenvoudig and Expert, at 1440 and 360 px, in ?mock=1 with language en.
// Asserts: no horizontal overflow, no frequent Dutch words in the visible text, switching back to nl works.
// usage: node ui_i18n.mjs <base-url> [screenshot-dir]    exit 0 = all pass; 77 = playwright-core missing.
import { createRequire } from 'module';
import { existsSync, mkdirSync, readFileSync } from 'fs';
import { dirname, join } from 'path';
import { fileURLToPath } from 'url';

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
const here = dirname(fileURLToPath(import.meta.url));

// Routes: every item of NAV_GROUPS (string id, or an object with its own hash).
const appSrc = readFileSync(join(here, '..', '..', 'autocan', 'web', 'js', 'app.js'), 'utf8');
const block = appSrc.split('export const NAV_GROUPS')[1].split('\n];')[0];
const HASHES = new Set();
for (const m of block.matchAll(/items: \[(.*)\] \}/g)) {
  for (const it of m[1].matchAll(/'([a-z0-9_]+)'(?=\s*[,\]]|$)|\{[^}]*?\bhash: '([^']+)'[^}]*\}|\{ id: '([a-z0-9_]+)'[^}]*\}/g)) {
    const h = it[1] || it[2]; if (h) HASHES.add(h);
  }
}
const SKIP_ACTIONS = new Set();   // tour / udslog are actions, they have no hash and are not matched above
const ROUTES = [...HASHES];

// Frequent Dutch words (whole words, case-insensitive). Proper names are removed from the text first.
const DUTCH = ['de', 'het', 'een', 'niet', 'geen', 'je', 'jouw', 'jij', 'van', 'voor', 'met', 'naar', 'wordt', 'worden', 'bij', 'nog', 'maar',
  'ook', 'dit', 'deze', 'alle', 'opslaan', 'annuleren', 'bekijk', 'bekijken', 'foutcode', 'foutcodes', 'instellingen', 'verbinden', 'zoeken',
  'kilometerstand', 'bandenspanning', 'ritten', 'meldingen', 'wachtwoord', 'sluiten', 'terug', 'volgende', 'vorige', 'verwijderen', 'toevoegen',
  'uitleg', 'hulp', 'waarde', 'waarden', 'geen', 'controleren', 'starten', 'stoppen', 'opnieuw', 'bezig', 'klaar', 'fout', 'onbekend'];
const ALLOW = ['AutoCAN', 'Giulia', 'Flipper CAN3', 'Alfa Romeo', 'Eenvoudig', 'Nederlands'];   // Eenvoudig/Expert is the stored mode name, shown as is
const RE = new RegExp(`(?<![\\p{L}\\p{N}_-])(${DUTCH.join('|')})(?![\\p{L}\\p{N}_-])`, 'giu');

let failed = 0;
const ok = (name, cond, extra = '') => { console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${extra ? ' - ' + extra : ''}`); if (!cond) failed++; };
const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const errors = [];

async function newPage(mode, width, lang) {
  const ctx = await browser.newContext({ viewport: { width, height: 900 } });
  await ctx.addInitScript(([m, l]) => { try {
    localStorage.setItem('autocan.tourDone', 'true');
    localStorage.setItem('autocan.mode', JSON.stringify(m));
    localStorage.setItem('autocan.lang', l);
  } catch { /* private mode */ } }, [mode, lang]);
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
  page.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
  return { ctx, page };
}
const open = async (page, hash) => {
  await page.goto('about:blank');
  await page.goto(`${base}/index.html?mock=1&scripts=0#${hash}`);
  await page.waitForSelector('main h1, main .page, main [class]', { timeout: 20000 * SLOW });
  await page.waitForTimeout(500);
};
const overflow = (page) => page.evaluate(() => {
  const w = innerWidth; const bad = [];
  for (const e of document.querySelectorAll('main *')) { const r = e.getBoundingClientRect(); if (r.width > 0 && r.right > w + 1) { let p = e.parentElement, clipped = false; while (p && p !== document.body) { const o = getComputedStyle(p).overflowX; if (o === 'auto' || o === 'scroll' || o === 'hidden') { clipped = true; break; } p = p.parentElement; } if (!clipped) bad.push(`${e.tagName}.${String(e.className).slice(0, 30)}`); } }
  return { doc: document.documentElement.scrollWidth - w, bad: bad.slice(0, 4) };
});
// Text that the demo backend (mock*.js) hands out stands in for server text: the real server translates it (X-AutoCAN-Lang), so it is skipped here.
import { readdirSync } from 'fs';
const WEBDIR = join(here, '..', '..', 'autocan', 'web');
const MOCK = readdirSync(WEBDIR).filter((f) => /^mock.*\.js$/.test(f)).map((f) => readFileSync(join(WEBDIR, f), 'utf8')).join('\n').toLowerCase();
const WORDS = new Set(DUTCH);
const norm = (x) => x.toLowerCase().replace(/\\'/g, "'").replace(/\s+/g, ' ');
const MOCKN = norm(MOCK);
const clean = (w) => w.toLowerCase().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '');
const dutchIn = (txt) => {
  const s = txt;   // proper names (ALLOW) are no Dutch words, so they need no stripping; stripping would break the mock-text lookup
  const hits = new Map(); const ctx = [];
  for (const line of s.split(/[\n\t]/)) {
    if (line.trim() && (MOCKN.includes(`'${norm(line.trim())}'`) || MOCKN.includes(`"${norm(line.trim())}"`))) continue;   // a whole cell that is a mock literal
    const tok = line.split(/\s+/).filter(Boolean);
    tok.forEach((w, i) => {
      const c = clean(w);
      if (!WORDS.has(c)) return;
      const wins = [[i - 2, i + 1], [i - 1, i + 2], [i, i + 3]].map(([a, b]) => tok.slice(Math.max(0, a), Math.min(tok.length, b)));
      if (wins.some((x) => x.length >= 2 && MOCKN.includes(norm(x.join(' '))))) return;
      hits.set(c, (hits.get(c) || 0) + 1);
      if (ctx.length < 3) ctx.push(tok.slice(Math.max(0, i - 4), i + 4).join(' '));
    });
  }
  return hits.size ? [...hits].map(([k, n]) => `${k}x${n}`).join(',') + ' @ ' + ctx.join(' | ') : '';
};

ok(`routes found (${ROUTES.length})`, ROUTES.length >= 25, ROUTES.join(' '));
const SHOTS = { home: 'home', dtc: 'dtc', connect: 'connect', settings: 'settings' };
for (const mode of ['eenvoudig', 'expert']) {
  for (const width of [1440, 360]) {
    const { ctx, page } = await newPage(mode, width, 'en');
    for (const hash of ROUTES) {
      await open(page, hash);
      const lang = await page.evaluate(() => document.documentElement.lang);
      const txt = await page.evaluate(() => document.body.innerText);
      const dutch = dutchIn(txt);
      const o = await overflow(page);
      ok(`[${mode} ${width}] #${hash} en: no Dutch, no overflow`, lang === 'en' && !dutch && o.doc <= 1 && !o.bad.length, `lang=${lang} dutch=${dutch} overflow=${JSON.stringify(o)}`);
      if (shots && width === 1440 && mode === 'expert' && SHOTS[hash]) await page.screenshot({ path: join(shots, `en-${SHOTS[hash]}.png`) });
      if (shots && width === 360 && mode === 'eenvoudig' && SHOTS[hash]) await page.screenshot({ path: join(shots, `en-${SHOTS[hash]}-360.png`) });
    }
    await ctx.close();
  }
}

// Switching back to Dutch works (live, no reload) and Dutch stays the default.
{
  const { ctx, page } = await newPage('expert', 1440, 'en');
  await open(page, 'home');
  const en = await page.evaluate(() => document.body.innerText);
  await page.evaluate(async () => { const m = await import('/js/i18n.js'); await m.setLang('nl'); });
  await page.waitForTimeout(500);
  const nl = await page.evaluate(() => ({ t: document.body.innerText, lang: document.documentElement.lang, stored: localStorage.getItem('autocan.lang') }));
  ok('switch en -> nl changes the text and the page language', nl.t !== en && /nl/.test(nl.lang) && /nl/.test(nl.stored || ''), `lang=${nl.lang} stored=${nl.stored}`);
  ok('nl text has Dutch words', !!dutchIn(nl.t), dutchIn(nl.t));
  await ctx.close();
  const d = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'nl-BE' });
  await d.addInitScript(() => { try { localStorage.setItem('autocan.tourDone', 'true'); } catch { /* */ } });
  const p = await d.newPage();
  await open(p, 'home');
  ok('default (nothing stored, nl browser) is Dutch', /nl/.test(await p.evaluate(() => document.documentElement.lang)));
  await d.close();
}

ok('no console/page errors', errors.length === 0, errors.slice(0, 5).join(' | '));
await browser.close();
console.log(failed ? `${failed} FAILED` : 'ALL PASS');
process.exit(failed ? 1 : 0);
