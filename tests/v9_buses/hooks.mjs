// Stubs around the v9 buses screens: answers of the server come from `globalThis.answers`, the widgets show their children.
const htm = new URL('../../autocan/web/vendor/htm.module.js', import.meta.url).href;
const names = 'Card Btn AsyncBtn Seg Note ErrorNote Field SearchInput Empty Disclosure'.split(' ');
const STUBS = {
  'lib.js': `import htm from '${htm}'; export const h = (type, props, ...children) => typeof type === 'function' ? type({ ...props, children }) : ({ type, props, children }); export const html = htm.bind(h);
    export const useState = (v) => [typeof v === 'function' ? v() : v, () => {}]; export const useEffect = () => {}; export const useRef = (v) => ({ current: v });`,
  'api.js': `export const get = async () => ({}), post = get, del = get, api = get; export const attempt = async (f) => f(); export const errText = String, toast = () => {};`,
  'export.js': `export const usePoll = () => {};`,
  'ui.js': `const w = (kind) => (p) => ({ type: kind, props: p, children: [p.title, p.summary, p.children] }); ${names.map((n) => `export const ${n} = w('${n}');`).join(' ')} export const useConfirm = () => [async () => true, null];`,
  'chart.js': `export const Charts = () => null;`,
};
export async function resolve(spec, ctx, next) {
  const base = spec.split('/').pop();
  if (spec.startsWith('.') && base in STUBS && ctx.parentURL && ctx.parentURL.includes('/autocan/web/js/screens/')) return { url: `stub:${base}`, shortCircuit: true };
  return next(spec, ctx);
}
export async function load(url, ctx, next) {
  return url.startsWith('stub:') ? { format: 'module', source: STUBS[url.slice(5)], shortCircuit: true } : next(url, ctx);
}
