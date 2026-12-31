// Just enough of a page for Preact to draw into, so the real screens can be used in node without a browser.
class Node_ {
  constructor(type, name) { this.nodeType = type; this.nodeName = this.localName = name; this.childNodes = []; this.parentNode = null; this.on = {}; this.attributes = []; this.attrs = {}; this.style = { setProperty() {}, cssText: '' }; this.namespaceURI = 'http://www.w3.org/1999/xhtml'; this.scrollTop = 0; this.scrollHeight = 1000; this.clientHeight = 300; this._value = undefined; }
  get firstChild() { return this.childNodes[0] || null; }
  get nextSibling() { const p = this.parentNode; return p ? p.childNodes[p.childNodes.indexOf(this) + 1] || null : null; }
  get parentElement() { return this.parentNode; }
  insertBefore(n, ref) { if (n.parentNode) n.parentNode.removeChild(n); const i = ref ? this.childNodes.indexOf(ref) : -1; if (i < 0) this.childNodes.push(n); else this.childNodes.splice(i, 0, n); n.parentNode = this; return n; }
  appendChild(n) { return this.insertBefore(n, null); }
  removeChild(n) { const i = this.childNodes.indexOf(n); if (i >= 0) this.childNodes.splice(i, 1); n.parentNode = null; return n; }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  contains(n) { return n === this || this.childNodes.some((c) => c.contains(n)); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  getAttribute(k) { return this.attrs[k] ?? null; }
  get dataset() { return Object.fromEntries(Object.entries(this.attrs).filter(([k]) => k.startsWith('data-')).map(([k, v]) => [k.slice(5), v])); }
  get value() { if (this._value !== undefined) return this._value; if (this.localName === 'select') { const o = this.all((x) => x.localName === 'option')[0]; return o ? o.value : ''; } return this.attrs.value ?? ''; }
  set value(v) { this._value = String(v ?? ''); }
  get class() { return this.attrs.class || this.className || ''; }
  addEventListener(k, fn) { this.on[k] = fn; }
  removeEventListener(k) { delete this.on[k]; }
  get text() { return this.nodeType === 3 ? this.data : this.childNodes.map((c) => c.text).join(''); }
  get textContent() { return this.text; }
  all(fn, out = []) { for (const c of this.childNodes) { if (c.nodeType === 1 && fn(c)) out.push(c); c.all(fn, out); } return out; }
  closest(sel) { const k = sel.slice(1, -1); for (let n = this; n; n = n.parentNode) if (n.attrs && k in n.attrs) return n; return null; }
  querySelector(sel) { const m = /^\[data-n="(.+)"\]$/.exec(sel); return m ? this.all((n) => n.attrs['data-n'] === m[1])[0] || null : this.all((n) => n.localName === 'button')[0] || null; }
  scrollIntoView() {}
  focus() {}
  fire(type, extra = {}) {
    const e = { type, target: this, preventDefault() {}, stopPropagation() { this.stop = true; }, ...extra };
    for (let n = this; n && !e.stop; n = n.parentNode) { const h = n.on[type]; if (h) { e.currentTarget = n; h.call(n, e); } }
  }
}
// Preact looks whether the page knows an event before it lowers its name
for (const k of ['click', 'input', 'change', 'submit', 'keydown', 'scroll', 'focus']) Node_.prototype[`on${k}`] = null;
export const document = {
  createElement: (n) => new Node_(1, n), createElementNS: (_ns, n) => new Node_(1, n), createTextNode: (d) => { const n = new Node_(3, '#text'); n.data = String(d); return n; },
  addEventListener() {}, removeEventListener() {}, visibilityState: 'visible', activeElement: null, documentElement: new Node_(1, 'html'), body: new Node_(1, 'body'), cookie: '',
};
export const makeRoot = () => new Node_(1, 'div');
