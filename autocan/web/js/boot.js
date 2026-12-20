// Entry point. ?mock=1 loads the fake backend first; the real path never imports mock.js.
function fail(e) {
  console.error('AutoCAN kon niet starten', e);
  const el = document.getElementById('app');
  if (el) el.innerHTML = '<div class="empty" style="min-height:70vh;justify-content:center"><h3>AutoCAN kon niet starten</h3><p>Herlaad de pagina. Blijft dit gebeuren, start AutoCAN dan opnieuw.</p></div>';
}
try {
  if (new URLSearchParams(location.search).get('mock') === '1') await import('../mock.js');
  const { start } = await import('./main.js');
  start(document.getElementById('app'));
} catch (e) {
  fail(e);
}
