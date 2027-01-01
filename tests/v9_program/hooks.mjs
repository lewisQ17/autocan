// Node module hooks: the shared components are stubs, the modules under test are real.
const n = 'const n = () => null;';
const STUBS = {
  'lib.js': `${n} export const html = n, useState = n, useEffect = n, useRef = n;`, 'icons.js': `${n} export const Icon = n;`,
  'ui.js': `${n} export { n as Sheet, n as SearchInput, n as Disclosure, n as Btn };`, 'i18n.js': 'export const t = (s) => s;',
};
export async function resolve(spec, ctx, next) {
  const base = spec.split('/').pop();
  return spec.startsWith('.') && base in STUBS && ctx.parentURL ? { url: `stub:${base}`, shortCircuit: true } : next(spec, ctx);
}
export async function load(url, ctx, next) {
  return url.startsWith('stub:') ? { format: 'module', source: STUBS[url.slice(5)], shortCircuit: true } : next(url, ctx);
}
