// AutoCAN service worker: keeps the app shell available offline, so the app still opens when the server (or the wifi to it) is gone.
// It NEVER touches /api/ (live data, commands, the pairing cookie) and never stores the per-process UI token (see offlineCopy).
// Same-origin GET only; everything else goes straight to the network. Network-first, because the server is local and updates must show.
const CACHE = 'autocan-shell-v6';  // bumped for every change in the shell file list (v4: the digital car, css/carviz.css + js/carviz.js; v5: the 3D car, css/car3d.css + js/car3d*.js + vendor/three; v6: the car as data, assets/car3d-*.bin)
const CORE = ['index.html', 'css/app.css', 'css/screens-a.css', 'css/screens-b.css', 'css/laps.css', 'css/carviz.css', 'css/car3d.css', 'manifest.webmanifest', 'icons/icon-192.png', 'js/boot.js', 'js/main.js', 'js/app.js', 'js/lib.js', 'js/carviz.js', 'js/car3d.js', 'js/carauto.js', 'js/webgl.js',
  // the 3D car loads on first use; the files are listed here so it also works offline from the first visit
  'js/car3d-scene.js', 'js/car3d-data.js', 'js/car3d-model.js', 'js/car3d-materials.js', 'js/car3d-screens.js', 'js/car3d-env.js', 'assets/car3d-model.bin', 'assets/car3d-masks.bin',
  'vendor/three/three.module.min.js', 'vendor/three/OrbitControls.js', 'vendor/three/LICENSE'];
const TIMEOUT_MS = 4000;              // a server on a dropped LAN can hang; the shell must not
const NEVER = (p) => p.startsWith('/api/') || p.startsWith('/__');

function scoped(path) { return new URL(path, self.registration.scope).href; }

function net(request, opts) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), TIMEOUT_MS);
  return fetch(request, { ...opts, signal: ctl.signal }).finally(() => clearTimeout(t));
}

/** The cached shell must not keep this server process's secret UI token; the app reloads for a fresh one as soon as the server is back. */
async function offlineCopy(res) {
  const html = (await res.clone().text()).replace(/\s*<meta\s+name="autocan-ui-token"[^>]*>/i, '')
    .replace('<head>', '<head>\n  <meta name="autocan-offline-shell" content="1">');
  return new Response(html, { headers: { 'Content-Type': 'text/html; charset=utf-8' } });
}

async function storeShellPage(res) {
  const c = await caches.open(CACHE);
  await c.put(scoped('index.html'), await offlineCopy(res));
}

async function navigation() {
  try {
    const res = await net(scoped('index.html'), { cache: 'no-store', credentials: 'same-origin' });
    if (res.ok) { try { await storeShellPage(res); } catch (e) { console.warn('shell bewaren mislukt', e); } }
    return res;
  } catch (e) {
    const c = await caches.open(CACHE);
    return (await c.match(scoped('index.html'))) || new Response('<!doctype html><meta charset="utf-8"><p style="font-family:sans-serif;padding:24px">AutoCAN is niet bereikbaar. Controleer of het programma draait.</p>', { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } });
  }
}

async function asset(request, url) {
  const c = await caches.open(CACHE);
  try {
    const res = await net(request, { credentials: 'same-origin' });
    if (res.ok && res.type === 'basic') c.put(url.pathname, res.clone()).catch((e) => console.warn('cache', e));
    return res;
  } catch (e) {
    const hit = await c.match(url.pathname);
    if (hit) return hit;
    throw e;
  }
}

self.addEventListener('install', (ev) => {
  ev.waitUntil(caches.open(CACHE).then((c) => Promise.allSettled(CORE.map(async (p) => {
    const res = await net(scoped(p), { cache: 'no-store', credentials: 'same-origin' });
    if (!res.ok) return;
    if (p === 'index.html') await c.put(scoped('index.html'), await offlineCopy(res));
    else await c.put(new URL(p, self.registration.scope).pathname, res);
  }))).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (ev) => {
  ev.waitUntil(caches.keys().then((all) => Promise.all(all.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

// The page lists what it just loaded (module graph of the running app), so offline keeps working without a hand-kept file list.
self.addEventListener('message', (ev) => {
  const urls = ev.data && ev.data.type === 'cache-shell' && Array.isArray(ev.data.urls) ? ev.data.urls : [];
  ev.waitUntil(caches.open(CACHE).then((c) => Promise.allSettled(urls.map(async (u) => {
    const url = new URL(u, self.location.href);
    if (url.origin !== self.location.origin || NEVER(url.pathname) || url.pathname.endsWith('/') || url.pathname.endsWith('/index.html')) return;
    const res = await net(url.href, { cache: 'no-store', credentials: 'same-origin' });
    if (res.ok && res.type === 'basic') await c.put(url.pathname, res);
  }))));
});

self.addEventListener('fetch', (ev) => {
  const req = ev.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || NEVER(url.pathname)) return;
  const scope = new URL(self.registration.scope).pathname;
  if (req.mode === 'navigate' && (url.pathname === scope || url.pathname === `${scope}index.html`)) { ev.respondWith(navigation()); return; }
  ev.respondWith(asset(req, url));
});
