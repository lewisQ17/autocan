// Node module hooks for import_screens.mjs: every import outside screens/v6/ (lib.js, api.js, shell/*, ...) becomes a small stub.
const STUBS = {
  'lib.js': `import htm from '${new URL('../../autocan/web/vendor/htm.module.js', import.meta.url).href}';
    export const h = (type, props, ...children) => ({ type, props, children }); export const html = htm.bind(h); export const render = () => {}; export const Fragment = 'F';
    export const useState = (v) => [typeof v === 'function' ? v() : v, () => {}]; export const useEffect = () => {}; export const useLayoutEffect = () => {};
    export const useRef = (v) => ({ current: v }); export const useMemo = (f) => f(); export const useCallback = (f) => f;`,
  'store.js': `export const createStore = (v) => ({ get: () => v, set() {}, subscribe: () => () => {} }); export const useStore = (s, sel = (x) => x) => sel(s.get());`,
  'api.js': `export const api = async () => ({});
const st = (v) => ({ get: () => v, set() {}, subscribe: () => () => {} });
    export const appState = st(null), vehicle = st(null), jobs = st({}), serviceRun = st(null), udsLog = st([]), v6Live = st(null);
    const never = () => new Promise(() => {}); export const get = never, post = never, put = never, del = never;
    export const errText = (e) => String(e && e.message); export const toast = () => {}; export const attempt = async (f) => f();`,
  'nav.js': `export const TABS = { module: [{ id: 'ident', label: 'Identificatie' }, { id: 'dtc', label: 'Foutcodes' }, { id: 'live', label: 'Live' }, { id: 'actuatoren', label: 'Actuatoren' }, { id: 'service', label: 'Service' }, { id: 'coderen', label: 'Coderen (expert)', expert: true }] };
    export const useHashParam = () => null; export const hashParam = () => null; export const setHashParam = () => {}; export const parseHash = () => ({ id: '', params: new URLSearchParams() });`,
  'props.js': `export const propsStore = { get: () => null, set() {}, subscribe: () => () => {} }; export const setProps = () => {}; export const clearProps = () => {}; export const useProps = () => {};`,
  'marks.js': `export function StatusMark() { return null; }`,
  'charts.js': `export function LiveChart() { return null; }`,
  'format.js': `export const CHART_COLORS = ['a', 'b']; export const dateTime = String; export const makeOf = () => null;`,
  'files-desc.js': `export function ModuleDescription() { return null; }`,
  'knowledge_help.js': `export function CalibrationList() { return null; } export function Procedures() { return null; }`,
  'widgets.js': `export const useExpert = () => false; export const saveBlob = () => {};`,
  'ui.js': `export function Sheet() { return null; }`,
};
export async function resolve(spec, ctx, next) {
  const r = (spec.startsWith('.') && ctx.parentURL) ? { url: new URL(spec, ctx.parentURL).href, shortCircuit: true } : await next(spec, ctx);
  if (r.url.startsWith('file:') && r.url.includes('/autocan/web/js/') && !r.url.includes('/screens/v6/') && !r.url.includes('/screens/v7/') && !r.url.includes('/screens/v6tools/common.js') && !/\/autocan\/web\/js\/i18n(-data)?\.js$/.test(r.url)) {   // i18n.js and i18n-data.js are pure: used for real
    const base = r.url.split('/').pop();
    if (!(base in STUBS)) throw new Error(`geen stub voor ${r.url}`);
    return { url: `stub:${base}`, shortCircuit: true };
  }
  return r;
}
export async function load(url, ctx, next) {
  if (url.startsWith('stub:')) return { format: 'module', source: STUBS[url.slice(5)], shortCircuit: true };
  return next(url, ctx);
}
