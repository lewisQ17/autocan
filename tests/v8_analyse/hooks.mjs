// Node module hooks: lib.js, the api layer, the shared widgets and uPlot become stubs; the analyse modules are real.
const htm = new URL('../../autocan/web/vendor/htm.module.js', import.meta.url).href;
const STUBS = {
  'lib.js': `import htm from '${htm}'; export const h = (type, props, ...children) => ({ type, props, children }); export const html = htm.bind(h);
    export const useState = (v) => [typeof v === 'function' ? v() : v, () => {}]; export const useEffect = () => {}; export const useRef = (v) => ({ current: v });`,
  'api.js': `const never = () => new Promise(() => {}); export const get = never, post = never, del = never; export const attempt = async (f) => f(); export const toast = () => {};
    export const errText = String; export const monitorRows = new Map(); export const monitorTick = {};`,
  'store.js': `export const useStore = () => null;`,
  'ui.js': `const n = () => null; export const Card = n, Btn = n, AsyncBtn = n, Seg = n, Note = n, ErrorNote = n, Field = n, SearchInput = n, Empty = n, Disclosure = n; export const useConfirm = () => [n, null];`,
  'widgets.js': `export const saveBlob = () => {};`, 'export.js': `export const usePoll = () => {};`,
  'format.js': `export const num = String, autoNum = String, hexBytes = String, dateTime = String, durText = String, clockMs = String;`,
  'uPlot.esm.js': `export default class {}`,
};
export async function resolve(spec, ctx, next) {
  const base = spec.split('/').pop();
  if (spec.startsWith('.') && base in STUBS && ctx.parentURL && ctx.parentURL.includes('/autocan/web/js/')) return { url: `stub:${base}`, shortCircuit: true };
  return next(spec, ctx);
}
export async function load(url, ctx, next) {
  if (url.startsWith('stub:')) return { format: 'module', source: STUBS[url.slice(5)], shortCircuit: true };
  return next(url, ctx);
}
