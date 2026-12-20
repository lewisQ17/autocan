// Theme of the workbench: 'dark' (default), 'light' or 'auto' (follows the system). The viewer's own choice (pref 'theme') wins
// over the server setting; it sets <html data-theme> and the browser bar colour (meta theme-color).
import { createStore, useStore, loadPref, savePref } from '../store.js';

export const THEMES = ['dark', 'light', 'auto'];
export const THEME_LABEL = { dark: 'Donker', light: 'Licht', auto: 'Zoals het systeem' };   // Dutch source; menubar.js translates it when drawn
const META = { dark: '#1b1d22', light: '#f4f5f7' };
const norm = (t) => (THEMES.includes(t) ? t : 'dark');

export const themeStore = createStore(norm(loadPref('theme', 'dark')), 'theme');

function systemLight() {
  try { return typeof matchMedia === 'function' && matchMedia('(prefers-color-scheme: light)').matches; } catch { return false; }
}

/** Put a theme on the page (no saving). */
export function applyThemeToPage(t) {
  const v = norm(t);
  if (typeof document === 'undefined' || !document.documentElement) return v;
  document.documentElement.dataset.theme = v;
  const resolved = v === 'auto' ? (systemLight() ? 'light' : 'dark') : v;
  const meta = document.querySelector && document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', META[resolved]);
  return v;
}

export function getTheme() { return norm(loadPref('theme', themeStore.get())); }
export function hasOwnTheme() { return loadPref('theme', null) != null; }

export function setTheme(t) {
  const v = norm(t);
  savePref('theme', v);
  themeStore.set(v);
  applyThemeToPage(v);
  return v;
}

/** The server's setting applies only while the viewer has not chosen a theme on this device. */
export function applyServerTheme(t) {
  if (hasOwnTheme()) return applyThemeToPage(getTheme());
  themeStore.set(norm(t));
  return applyThemeToPage(t);
}

export function useTheme() { return [useStore(themeStore), setTheme]; }
