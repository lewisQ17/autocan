// A script alarm really beeps and `zeg` really speaks: node tests/web/units_scriptsound.mjs (fake audio, no browser).
import assert from 'node:assert/strict';
import { cpSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const dir = mkdtempSync(join(tmpdir(), 'units-sound-'));
cpSync(fileURLToPath(new URL('../../autocan/web', import.meta.url)), dir, { recursive: true });
writeFileSync(join(dir, 'package.json'), '{"type":"module"}');

let beeps = 0;
const spoken = [];
const param = { setValueAtTime() {}, exponentialRampToValueAtTime() {} };
class Audio {
  constructor() { this.state = 'suspended'; this.currentTime = 0; this.destination = {}; }
  resume() { this.state = 'running'; }
  createOscillator() { beeps += 1; return { frequency: {}, connect() {}, start() {}, stop() {} }; }
  createGain() { return { gain: param, connect() {} }; }
}
const listeners = {};
const set = (k, v) => Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true });
set('localStorage', { getItem: () => null, setItem() {}, removeItem() {} });
set('navigator', { language: 'nl', vibrate() {} });
set('location', { protocol: 'http:', host: 'x', hash: '', search: '' });
set('document', { addEventListener: (type, fn) => { (listeners[type] ||= []).push(fn); }, removeEventListener() {}, querySelector: () => null,
  documentElement: { lang: 'nl', dataset: {}, classList: { add() {}, remove() {}, toggle() {} }, style: { setProperty() {} }, setAttribute() {} } });
set('window', { AudioContext: Audio, addEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }),
  SpeechSynthesisUtterance: class { constructor(text) { this.text = text; } }, speechSynthesis: { speak: (u) => spoken.push(u.text) } });

const tap = await import(pathToFileURL(join(dir, 'js', 'screens', 'alerttap.js')));
assert.equal(tap.handleScriptAlarm({ text: 'x' }), false, 'before the first tap the browser keeps it silent');
assert.equal(beeps, 0);
tap.unlockSound();                                   // the first tap on the page
assert.equal(tap.handleScriptAlarm({ text: 'x' }), true);
assert.equal(beeps, 3);
assert.equal(tap.speak({ text: 'Schakel' }), true);
assert.equal(spoken.at(-1), 'Schakel');
tap.setDeviceSound(false);                           // the person's own switch silences both
assert.equal(tap.handleScriptAlarm({ text: 'x' }), false);
assert.equal(tap.speak({ text: 'y' }), false);
assert.equal(beeps, 3);
console.log('units_scriptsound ok');
process.exit(0);
