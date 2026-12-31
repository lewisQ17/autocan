// Node module hooks for obdx_render.mjs: everything around screens/obdx/ becomes a small stub.
const lib = new URL('../../autocan/web/vendor/htm.module.js', import.meta.url).href;
const STUBS = {
  'lib.js': `import htm from '${lib}'; export const h = (type, props, ...children) => ({ type, props, children }); export const html = htm.bind(h);
    export const useState = (v) => [typeof v === 'function' ? v() : v, () => {}]; export const useEffect = () => {}; export const useRef = (v) => ({ current: v });`,
  'store.js': `export const createStore = (v) => ({ get: () => v, set() {}, subscribe: () => () => {} }); export const useStore = (s, sel = (x) => x) => sel(s.get());`,
  'api.js': `const never = () => new Promise(() => {}); export const get = never, post = never, del = never, refreshDtcs = never;
    export const appState = { get: () => null }, liveSeries = new Map(), liveTick = { subscribe: () => () => {} };
    export const toast = () => {}, errText = String, attempt = async (f) => f();`,
  'ui.js': `const n = () => null; export const Card = n, Btn = n, AsyncBtn = n, Note = n, Disclosure = n, Field = n, Seg = n, Sheet = n; export const useConfirm = () => [async () => false, null];`,
  'format.js': `export const autoNum = String, DASH = '-';`,
  'widgets.js': `export function Tile() { return null; }`,
  'charts.js': `export function ArcGauge() { return null; }`,
};
export async function resolve(spec, ctx, next) {
  const r = (spec.startsWith('.') && ctx.parentURL) ? { url: new URL(spec, ctx.parentURL).href, shortCircuit: true } : await next(spec, ctx);
  const base = r.url.split('/').pop();
  if (r.url.includes('/autocan/web/js/') && !r.url.includes('/screens/obdx/') && base in STUBS) return { url: `stub:${base}`, shortCircuit: true };
  return r;
}
export async function load(url, ctx, next) {
  if (url.startsWith('stub:')) return { format: 'module', source: STUBS[url.slice(5)], shortCircuit: true };
  return next(url, ctx);
}
