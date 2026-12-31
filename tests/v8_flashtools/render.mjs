// Renders the whole write screen in node on a tiny stand-in for the DOM, with answers a test recorded from the real server. Not a
// browser: it proves that every part renders, that the buttons are there, and what is disabled. Reads {answers, steps} on stdin.
class Node {
  constructor(name) { this.nodeName = name; this.localName = name; this.childNodes = []; this.parentNode = null; this.attributes = {}; this.style = { setProperty() {}, cssText: '' }; this.listeners = {}; this.nodeType = name === '#text' ? 3 : 1; this.namespaceURI = 'http://www.w3.org/1999/xhtml'; this.ownerDocument = globalThis.document; }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get nextSibling() { const l = this.parentNode ? this.parentNode.childNodes : []; return l[l.indexOf(this) + 1] || null; }
  insertBefore(n, ref) { if (n.parentNode) n.parentNode.removeChild(n); const i = ref ? this.childNodes.indexOf(ref) : -1; if (i < 0) this.childNodes.push(n); else this.childNodes.splice(i, 0, n); n.parentNode = this; return n; }
  appendChild(n) { return this.insertBefore(n, null); }
  removeChild(n) { this.childNodes.splice(this.childNodes.indexOf(n), 1); n.parentNode = null; return n; }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  contains() { return false; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  removeAttribute(k) { delete this.attributes[k]; }
  getAttribute(k) { return this.attributes[k] ?? null; }
  addEventListener(t, f) { this.listeners[t.toLowerCase()] = [t, f]; }
  fire(name) { const [type, f] = this.listeners[name]; f.call(this, { type, currentTarget: this, target: this, preventDefault() {}, stopPropagation() {} }); }
  removeEventListener(t) { delete this.listeners[t.toLowerCase()]; }
  querySelector() { return null; } querySelectorAll() { return []; }
  focus() {} close() {} showModal() {}
}
globalThis.document = Object.assign(new Node('#document'), { visibilityState: 'visible', documentElement: { lang: 'nl', dataset: {} }, createElement: (n) => new Node(n), createElementNS: (_x, n) => new Node(n),
  createTextNode: (s) => Object.assign(new Node('#text'), { data: s }) });
const mem = new Map();
globalThis.localStorage = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, String(v)), removeItem: (k) => mem.delete(k) };
let input = '';
for await (const c of process.stdin) input += c;
const { answers, steps } = JSON.parse(input);
const calls = [];
globalThis.fetch = async (url, o = {}) => {
  const key = `${o.method || 'GET'} ${String(url).split('?')[0]}`;
  calls.push([key, o.body || null]);
  const a = answers[key];
  return new Response(JSON.stringify(a === undefined ? { error: 'niet opgenomen', code: 'x' } : a), { status: a === undefined ? 404 : 200, headers: { 'Content-Type': 'application/json' } });
};
const WEB = new URL('../../autocan/web/js/', import.meta.url);
const { html, render } = await import(new URL('lib.js', WEB));
const { TuneWrite } = await import(new URL('screens/tune/write.js', WEB));
const root = new Node('div');
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
const all = (n = root) => [n, ...n.childNodes.flatMap(all)];
const text = (n) => (n.nodeType === 3 ? n.data : n.childNodes.map(text).join(''));
const buttons = () => Object.fromEntries(all().filter((n) => n.nodeName === 'button').map((n) => [text(n).trim() || n.attributes.title || n.attributes['aria-label'], !!n.disabled || 'disabled' in n.attributes]));
const problems = [];
process.on('unhandledRejection', (e) => problems.push(String(e && e.stack)));
render(html`<${TuneWrite} />`, root);
await pause(500);
const out = [];
for (const s of [{}, ...steps]) {
  if (s.click) { const b = all().find((n) => n.nodeName === 'button' && text(n).trim() === s.click); if (!b) problems.push(`geen knop ${s.click}`); else b.fire('click'); }
  if (s.check) { const l = all().find((n) => n.nodeName === 'label' && text(n).includes(s.check)); const i = l && all(l).find((n) => n.nodeName === 'input'); if (!i) problems.push(`geen vakje ${s.check}`); else { i.checked = true; i.fire('change'); } }
  if (s.type) { const l = all().find((n) => n.nodeName === 'label' && text(n).includes(s.type)); const i = l && all(l).find((n) => n.nodeName === 'input'); if (!i) problems.push(`geen veld ${s.type}`); else { i.value = s.value; i.fire('input'); } }
  if (s.answers) Object.assign(answers, s.answers);
  await pause(s.wait || 400);
  out.push({ text: text(root), buttons: buttons() });
}
console.log(JSON.stringify({ out, problems, calls }));
process.exit(0);
