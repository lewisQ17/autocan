// The screens of this area with everything around them as a small stub; useState takes its values from globalThis.states first.
const lib = new URL('../../autocan/web/vendor/htm.module.js', import.meta.url).href;
const STUBS = {
  'lib.js': `import htm from '${lib}'; export const h = (type, props, ...children) => ({ type, props: { ...props, children } }); export const html = htm.bind(h);
    export const useState = (v) => [globalThis.states.length ? globalThis.states.shift() : typeof v === 'function' ? v() : v, () => {}];
    export const useEffect = () => {}; export const useRef = (v) => ({ current: v });`,
  'store.js': `export const useStore = (s, sel = (x) => x) => sel(s.get()); const box = {}; export const loadPref = (k, d) => box[k] ?? d, savePref = (k, v) => { box[k] = v; };`,
  'api.js': `const never = () => new Promise(() => {}); export const api = never, get = never, post = never, put = never, del = never; export const jobs = { set() {} }, vehicle = { get: () => null }; export const appState = { get: () => ({ conn: { state: 'connected' } }) };
    export const toast = () => {}, errText = String, attempt = async (f) => f();`,
  'ui.js': `const pass = (p) => [p.title, p.summary, p.label, p.sub, p.children, p.options && p.options.map((o) => o.label)];
    export const Card = pass, Btn = pass, AsyncBtn = pass, Toggle = pass, JobCard = pass, useLatestJob = () => null, Disclosure = pass, Field = pass, Seg = pass, Status = pass, Empty = pass, SearchInput = pass, ErrorNote = pass;`,
  'format.js': `export const num = (v, d = 0) => Number(v).toFixed(d).replace('.', ','), autoNum = String, dateTime = String;`,
  'nav.js': `export const setHashParam = () => {};`,
  'i18n.js': `const fill = (x, v) => x.replace(/\\{(\\w+)\\}/g, (_, k) => (v ? v[k] : '')); export const t = fill, getLang = () => 'nl', tn = (a, b, n) => fill(n === 1 ? a : b, { n });`,
};
export async function resolve(spec, ctx, next) {
  const base = spec.split('/').pop();
  return spec.startsWith('.') && base in STUBS ? { url: `stub:${base}`, shortCircuit: true } : next(spec, ctx);
}
export async function load(url, ctx, next) {
  return url.startsWith('stub:') ? { format: 'module', source: STUBS[url.slice(5)], shortCircuit: true } : next(url, ctx);
}
