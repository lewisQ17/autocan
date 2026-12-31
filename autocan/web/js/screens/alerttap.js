// Own alerts and lap times on every screen: listens to the one WebSocket the app already has (WS events "alert" and "lap") and plays
// a sound / vibrates / shows a message on THIS device, the phone included. Nothing here talks to the car.
// A browser only lets a page play sound after the person touched it once, and not at all while the screen is off or the page is closed:
// that is a limit of browsers, and the Meldingen screen says so.
import { createStore, loadPref, savePref } from '../store.js';
import { toast, appState, post } from '../api.js';
import { scriptKey } from './script/logic.js';
import { t, getLang } from '../i18n.js';

export const alertLog = createStore([], 'alertLog');          // newest first, max 30: {t, state, severity, title_nl, advice_nl, sound}
export const lapEvents = createStore([], 'lapEvents');         // newest first, max 30: {n, time_s, delta_best_s, text_nl}
export const deviceSound = createStore(loadPref('alertSound', true) !== false, 'alertSound');
export const setDeviceSound = (on) => { deviceSound.set(!!on); savePref('alertSound', !!on); };

let ctx = null;
let unlocked = false;

function audio() {
  if (ctx) return ctx;
  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (AC) ctx = new AC();
  } catch (e) { console.debug('geluid niet beschikbaar', e && e.message); }
  return ctx;
}

/** Call from a tap or key press: browsers keep the sound locked until then. */
export function unlockSound() {
  const c = audio();
  if (!c) return false;
  try {
    if (c.state === 'suspended') c.resume();
    // speech is locked behind a tap too (iPhone): an empty sentence opens it
    if (!unlocked && window.speechSynthesis) window.speechSynthesis.speak(new window.SpeechSynthesisUtterance(''));
    unlocked = true;
  } catch (e) { console.debug('geluid ontgrendelen mislukt', e && e.message); }
  return unlocked;
}
export const soundUnlocked = () => unlocked && !!ctx && ctx.state === 'running';

/** `n` short beeps; a more serious alert gets more and higher beeps. Returns false when the browser did not allow sound. */
export function beep(severity = t('let op')) {
  const c = audio();
  if (!c) return false;
  if (c.state !== 'running') {                 // Safari parks the sound after a while; after one tap it may be woken again
    if (!unlocked) return false;
    c.resume();
  }
  const n = severity === 'ernstig' ? 3 : severity === 'info' ? 1 : 2;
  const f = severity === 'ernstig' ? 988 : 784;
  const t0 = c.currentTime + 0.02;
  for (let i = 0; i < n; i++) {
    const o = c.createOscillator();
    const g = c.createGain();
    o.type = 'sine';
    o.frequency.value = f;
    const s = t0 + i * 0.28;
    g.gain.setValueAtTime(0.0001, s);
    g.gain.exponentialRampToValueAtTime(0.35, s + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, s + 0.2);
    o.connect(g); g.connect(c.destination);
    o.start(s); o.stop(s + 0.22);
  }
  return true;
}

export function handleAlert(ev) {
  if (!ev || typeof ev !== 'object' || ev.source !== 'gebruiker') return;      // the fixed safety alerts have their own place
  alertLog.set((l) => [{ t: ev.t || Date.now() / 1000, state: ev.state, severity: ev.severity, title_nl: ev.title_nl, advice_nl: ev.advice_nl, sound: !!ev.sound }, ...l].slice(0, 30));
  if (ev.state !== 'actief') return;
  toast(ev.severity === 'ernstig' ? 'error' : 'warn', `${ev.title_nl || t('Melding')}${ev.advice_nl ? `. ${ev.advice_nl}` : ''}`, 9000);
  if (deviceSound.get() && ev.sound) {
    beep(ev.severity);
    try { if (navigator.vibrate) navigator.vibrate(ev.severity === 'ernstig' ? [250, 120, 250, 120, 250] : [200, 100, 200]); } catch { /* not every phone can */ }
  }
}

let soundHint = false;
/** `melding alarm` of a script: three high beeps on every open screen. The text itself arrives as the ordinary message. */
export function handleScriptAlarm(ev) {
  if (!ev || !deviceSound.get()) return false;
  const played = beep('ernstig');
  try { if (navigator.vibrate) navigator.vibrate([250, 120, 250, 120, 250]); } catch { /* not every phone can */ }
  if (!played && !soundHint) {
    soundHint = true;
    toast('info', t('Tik één keer op het scherm, dan kan AutoCAN geluid maken.'), 8000);
  }
  return played;
}

/** `zeg "..."` of a script: read aloud on this device. */
export function speak(ev) {
  const text = ev && String(ev.text || '').slice(0, 300);
  if (!text || !deviceSound.get() || !window.speechSynthesis) return false;
  const u = new window.SpeechSynthesisUtterance(text);
  u.lang = getLang() === 'en' ? 'en-GB' : 'nl-BE';
  window.speechSynthesis.speak(u);
  return true;
}

export function handleLap(lap) {
  if (!lap || typeof lap !== 'object') return;
  lapEvents.set((l) => [lap, ...l].slice(0, 30));
  toast('ok', lap.text_nl || t('Ronde {n}', { n: lap.n }), 5000);
  if (deviceSound.get()) beep('info');
}

function onMessage(ev) {
  const d = ev && ev.data;
  if (typeof d !== 'string') return;
  // signals arrive four times a second: only parse what can be ours
  const kind = ['alert', 'lap', 'script_alarm', 'script_say'].find((k) => d.includes(`"type":"${k}"`));
  if (!kind) return;
  try {
    const msg = JSON.parse(d);
    ({ alert: handleAlert, lap: handleLap, script_alarm: handleScriptAlarm, script_say: speak })[kind](msg.data);
  } catch (e) { console.debug('melding verwerken mislukt', e && e.message); }
}

/** Wraps window.WebSocket once, before the app opens its socket, so the existing socket is tapped (no second connection). */
export function installAlertTap() {
  if (typeof window === 'undefined' || window.__autocanAlertTap) return;
  window.__autocanAlertTap = true;
  const Orig = window.WebSocket;
  if (typeof Orig === 'function') {
    const Wrapped = function (...args) {
      const sock = new Orig(...args);
      try { if (String(args[0]).includes('/api/ws')) sock.addEventListener('message', onMessage); } catch (e) { console.debug('melding-luisteraar mislukt', e && e.message); }
      return sock;
    };
    Wrapped.prototype = Orig.prototype;
    for (const k of ['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED']) Wrapped[k] = Orig[k];
    window.WebSocket = Wrapped;
  }
  const once = () => { unlockSound(); document.removeEventListener('pointerdown', once, true); document.removeEventListener('keydown', once, true); };
  // `bij toets "m"` of a running script
  document.addEventListener('keydown', (e) => {
    const s = appState.get();
    const key = scriptKey(e, s && s.scripts && s.scripts.keys);
    if (key) post('/api/v8/scripttools/key', { key }).catch((err) => console.debug('toets niet doorgegeven', err.message));
  });
  document.addEventListener('pointerdown', once, true);
  document.addEventListener('keydown', once, true);
}
