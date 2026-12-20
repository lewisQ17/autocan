// Every old route hash must land on a valid route and tab, in both modes, without console errors (samenvoegplan, Stap 0).
// usage: node ui_routes.mjs <base-url>      Exits 0 when everything passes; exit 77 when playwright-core is missing.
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
const ok = (name, cond, extra = '') => { console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${extra ? ' - ' + extra : ''}`); if (!cond) failed++; };

// The 26 screens the app had before the merge. [old hash id, expected route, expected tab when expert, expected tab when eenvoudig]
const OLD = [
  ['home', 'home', 'thuis', 'thuis'], ['dtc', 'dtc', 'codes', 'codes'], ['drive', 'drive', 'cockpit', 'cockpit'], ['dash', 'dash', 'scherm', 'scherm'],
  ['functions', 'functions', 'merk', 'merk'], ['scripts', 'scripts', 'eigen', 'eigen'], ['library', 'scripts', 'bibliotheek', 'bibliotheek'],
  ['discover', 'discover', 'ontdekken', 'ontdekken'], ['trips', 'drive', 'ritten', 'ritten'], ['buying', 'buying', null, null],
  ['alerts', 'scripts', 'meldingen', 'meldingen'], ['perf', 'drive', 'meten', 'meten'], ['selftests', 'dtc', 'zelftests', 'codes'],
  ['live', 'dash', 'waarden', 'waarden'], ['garage', 'garage', null, null], ['export', 'export', null, null], ['agents', 'settings', 'agents', 'agents'],
  ['connect', 'connect', 'verbinden', 'verbinden'], ['doctor', 'connect', 'test', 'test'], ['woorden', 'woorden', null, null],
  ['settings', 'settings', 'instellingen', 'instellingen'], ['overview', 'home', 'details', 'details'], ['can', 'discover', 'monitor', 'ontdekken'],
  ['ecus', 'ecus', null, null], ['rec', 'discover', 'opnames', 'ontdekken'], ['coding', 'functions', 'coderen', 'merk'],
];
ok('26 old routes listed', OLD.length === 26 && new Set(OLD.map((o) => o[0])).size === 26);
// Tab ids and labels per route, [id, label, expert] (must match nav.js TABS).
const TAB_LABELS = {
  home: [['thuis', 'Thuis'], ['details', 'Details van de scan']], dash: [['scherm', 'Mijn scherm'], ['waarden', 'Alle waarden']],
  drive: [['cockpit', 'Cockpit'], ['ritten', 'Ritten'], ['meten', 'Meten']], dtc: [['codes', 'Foutcodes'], ['zelftests', 'Zelftests motor', true]],
  scripts: [['meldingen', 'Meldingen'], ['bibliotheek', 'Bibliotheek'], ['eigen', 'Eigen scripts'], ['uitgevoerd', 'Uitgevoerd']],
  functions: [['merk', 'Voor jouw merk'], ['coderen', 'Coderen', true]], discover: [['ontdekken', 'Ontdekken'], ['monitor', 'CAN-monitor', true], ['opnames', 'Opnames', true]],
  connect: [['verbinden', 'Verbinden'], ['test', 'Adapter testen']], settings: [['instellingen', 'Instellingen'], ['agents', 'Agents']],
};
// Entries of TABS that are a folded section of the first tab (nav.js SECTIONS): no tab bar for them.
const SECTIONS = { home: ['details'], dtc: ['zelftests'] };
const NEW_ROUTES = ['home', 'dtc', 'drive', 'dash', 'connect', 'garage', 'buying', 'export', 'scripts', 'functions', 'discover', 'settings', 'woorden', 'ecus', 'tune'];

const browser = await pw.chromium.launch({ headless: true, ...(existsSync(CHROME) ? { executablePath: CHROME } : {}) });
const errors = [];

for (const mode of ['expert', 'eenvoudig']) {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
  await ctx.addInitScript((m) => { try { localStorage.setItem('autocan.tourDone', 'true'); localStorage.setItem('autocan.mode', JSON.stringify(m)); } catch { /* private mode */ } }, mode);
  const page = await ctx.newPage();
  let cur = '';
  page.on('pageerror', (e) => errors.push(`${mode} ${cur}: pageerror ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`${mode} ${cur}: console ${m.text()}`); });
  const state = () => page.evaluate(() => {
    const raw = location.hash.replace(/^#\/?/, '');
    const [route, q = ''] = raw.split('?');
    const params = Object.fromEntries(new URLSearchParams(q));
    const bar = document.querySelector('main > .tabsbar');
    const tabs = bar ? [...bar.querySelectorAll('[role=tab]')].map((b) => ({ label: b.textContent.trim(), on: b.getAttribute('aria-selected') === 'true' })) : [];
    const h1 = document.querySelector('main > .page h1');
    const detailsOpen = !!document.querySelector('#scan-details [aria-expanded=true]');   // Thuis: folded section "Details van de scan"
    const selftests = !!document.querySelector('[data-section=zelftests]');            // Foutcodes: Expert section "Zelftests motor"
    return { route, params, tabs, h1: h1 ? h1.textContent.trim() : '', page: !!document.querySelector('main > .page'), detailsOpen, selftests };
  });
  for (const [old, route, tabExpert, tabSimple] of OLD) {
    cur = `#${old}`;
    await page.goto('about:blank');
    await page.goto(`${base}/index.html?mock=1#${old}`);
    await page.waitForSelector('main > .page', { timeout: 20000 * SLOW });
    await page.waitForTimeout(250);
    const s = await state();
    const wantTab = mode === 'expert' ? tabExpert : tabSimple;
    ok(`[${mode}] #${old} -> route ${route}`, s.route === route && NEW_ROUTES.includes(s.route), `got #${s.route}`);
    ok(`[${mode}] #${old} -> a screen is shown`, s.page && s.h1.length > 0, `h1="${s.h1}"`);
    if (wantTab && (SECTIONS[route] || []).includes(wantTab)) {
      // A folded section of the first tab (not a tab of its own): Thuis "Details van de scan", Foutcodes "Zelftests motor" (Expert).
      ok(`[${mode}] #${old} -> section ${wantTab} is open, no tab bar`, s.tabs.length === 0 && (wantTab === 'details' ? s.detailsOpen : s.selftests), JSON.stringify([s.tabs, s.detailsOpen, s.selftests]));
      if (old !== route && tabExpert) ok(`[${mode}] #${old} -> address says tab=${tabExpert}`, s.params.tab === tabExpert, JSON.stringify(s.params));
    } else if (wantTab) {
      // Which tabs a mode offers for this route (labels as the user reads them).
      const offered = TAB_LABELS[route].filter(([id, , exp]) => (mode === 'expert' || !exp) && !(SECTIONS[route] || []).includes(id));
      const label = TAB_LABELS[route].find(([id]) => id === wantTab)[1];
      if (offered.length > 1) {
        const on = s.tabs.filter((t) => t.on);
        ok(`[${mode}] #${old} -> tab bar offers ${offered.map((o) => o[1]).join(', ')}`, JSON.stringify(s.tabs.map((t) => t.label)) === JSON.stringify(offered.map((o) => o[1])), JSON.stringify(s.tabs));
        ok(`[${mode}] #${old} -> active tab is ${label}`, on.length === 1 && on[0].label === label, JSON.stringify(s.tabs));
      } else ok(`[${mode}] #${old} -> single-tab route shows no tab bar`, s.tabs.length === 0, JSON.stringify(s.tabs));
      if (old !== route && tabExpert) ok(`[${mode}] #${old} -> address says tab=${tabExpert}`, s.params.tab === tabExpert, JSON.stringify(s.params));
    }
  }

  // An Expert tab typed in the address stays closed in Eenvoudig (it falls back to the first tab).
  cur = 'expert-tab via URL';
  for (const [hash, label] of [['dtc?tab=zelftests', 'Zelftests motor'], ['discover?tab=monitor', 'CAN-monitor'], ['discover?tab=opnames', 'Opnames'], ['functions?tab=coderen', 'Coderen']]) {
    await page.goto('about:blank');
    await page.goto(`${base}/index.html?mock=1#${hash}`);
    await page.waitForSelector('main > .page', { timeout: 20000 * SLOW });
    await page.waitForTimeout(200);
    const s = await state();
    const shown = hash.startsWith('dtc') ? (s.selftests ? { on: true } : null) : s.tabs.find((t) => t.label === label);   // Zelftests motor is a section, not a tab
    if (mode === 'expert') ok(`[expert] #${hash} opens ${label}`, !!shown && shown.on, JSON.stringify([s.tabs, s.selftests]));
    else ok(`[eenvoudig] #${hash} does not offer or open ${label}`, !shown && !s.selftests, JSON.stringify([s.tabs, s.selftests]));
  }

  // The query of an old address survives the redirect, and an explicit tab wins over the redirect default.
  cur = 'query kept';
  await page.goto('about:blank');
  await page.goto(`${base}/index.html?mock=1#library?leer=spiegels_omlaag`);
  await page.waitForSelector('main > .page', { timeout: 20000 * SLOW });
  let s = await state();
  ok(`[${mode}] #library?leer=... keeps leer and lands on Bibliotheek`, s.route === 'scripts' && s.params.leer === 'spiegels_omlaag' && s.params.tab === 'bibliotheek', JSON.stringify(s.params));
  await page.goto('about:blank');
  await page.goto(`${base}/index.html?mock=1#scripts?tab=bibliotheek`);
  await page.waitForSelector('main > .page', { timeout: 20000 * SLOW });
  s = await state();
  ok(`[${mode}] #scripts?tab=bibliotheek stays on Bibliotheek`, s.route === 'scripts' && s.params.tab === 'bibliotheek', JSON.stringify(s.params));

  // Navigation: Meer lists 9 buttons in Eenvoudig and 10 in Expert; tabs switch by click; the menu opens Meldingen first.
  cur = 'menu';
  await page.goto('about:blank');
  await page.goto(`${base}/index.html?mock=1#home`);
  await page.waitForSelector('main > .page', { timeout: 20000 * SLOW });
  await page.click('.tabbar button:has-text("Meer")');
  await page.waitForSelector('.sheet .more-grid');
  const n = await page.evaluate(() => document.querySelectorAll('.sheet .more-grid button').length);
  // 10 menu buttons (9 + Tunen) + the Rondleiding button in the Hulp group (it is not a screen)
  ok(`[${mode}] Meer lists the whole navigation (>= 10 screens)`, n - 1 >= 10, `buttons=${n}`);
  await page.click('.sheet .more-grid button:has-text("Scripts")');
  await page.waitForSelector('main > .tabsbar');
  s = await state();
  ok(`[${mode}] menu Scripts opens Meldingen first`, s.route === 'scripts' && s.params.tab === 'meldingen', JSON.stringify(s.params));
  await page.click('main > .tabsbar [role=tab]:has-text("Bibliotheek")');
  await page.waitForFunction(() => /tab=bibliotheek/.test(location.hash));
  await page.waitForFunction(() => document.querySelector('main > .tabsbar [aria-selected=true]')?.textContent.trim() === 'Bibliotheek', null, { timeout: 5000 * SLOW });
  s = await state();
  ok(`[${mode}] clicking a tab changes the address`, s.params.tab === 'bibliotheek' && s.tabs.find((t) => t.label === 'Bibliotheek').on, JSON.stringify([s.params, s.tabs]));

  // One battery value in the status bar.
  cur = 'accu';
  await page.goto('about:blank');
  await page.goto(`${base}/index.html?mock=1#home`);
  await page.waitForSelector('main > .page', { timeout: 20000 * SLOW });
  await page.waitForTimeout(1200);
  const batt = await page.evaluate(() => [...document.querySelectorAll('.b-stat > span')].map((e) => e.textContent.trim()).filter((t) => /\bV$/.test(t)));   // v6 shell status bar
  ok(`[${mode}] status bar shows one accu voltage`, batt.length <= 1, JSON.stringify(batt));

  // Old search words find the new place.
  cur = 'search';
  await page.click('.b-msearch');   // v6 shell: the search button in the menu bar (phone width)
  await page.fill('.sr-input', 'mode 06');
  await page.waitForTimeout(500);
  const rows = await page.evaluate(() => [...document.querySelectorAll('.sr-row')].map((r) => r.textContent));
  const hit = rows.some((r) => /Zelftests motor/.test(r));
  ok(`[${mode}] search "mode 06" ${mode === 'expert' ? 'finds' : 'does not offer'} Zelftests motor`, mode === 'expert' ? hit : !hit, JSON.stringify(rows));
  await page.fill('.sr-input', 'live');
  await page.waitForTimeout(500);
  const rows2 = await page.evaluate(() => [...document.querySelectorAll('.sr-row')].map((r) => r.textContent));
  ok(`[${mode}] search "live" finds Alle waarden`, rows2.some((r) => /Alle waarden/.test(r)), JSON.stringify(rows2));
  await page.keyboard.press('Escape');
  await ctx.close();
}

ok('no console errors', errors.length === 0, errors.slice(0, 6).join(' | '));
await browser.close();
process.exit(failed ? 1 : 0);
