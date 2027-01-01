// Mounts the app and starts the HTTP/WS client.
import { html, render } from './lib.js';
import { App } from './app.js';
import { startClient, toast } from './api.js';
import { initI18n, t } from './i18n.js';
import { applyTextSize } from './screens/v9/health-text.js';
import { hasOwnTheme, getTheme, applyThemeToPage } from './shell/theme.js';

let lastUiError = 0;
function reportUiError(what, err) {
  console.error(what, err);
  const now = Date.now();
  if (now - lastUiError > 5000) { // one toast per burst
    lastUiError = now;
    toast('error', t('Er ging iets mis in het scherm. Herlaad de pagina als iets niet meer werkt.'));
  }
}

export async function start(el) {
  window.addEventListener('error', (e) => reportUiError('UI-fout', e.error || e.message));
  window.addEventListener('unhandledrejection', (e) => reportUiError('Onafgehandelde fout', e.reason));
  if (hasOwnTheme()) applyThemeToPage(getTheme());   // the viewer's own theme before the first paint of the app
  applyTextSize();
  await initI18n();   // English: the catalogs are loaded before the first paint (a failure leaves Dutch)
  el.textContent = '';
  render(html`<${App} />`, el);
  startClient();
}
