// Everything around screens/v9/networks_connect.js becomes a small stub.
const STUBS = {
  'lib.js': 'const n = () => null; export const html = n, useState = n, useEffect = n;',
  'api.js': 'export const get = async () => ({});',
  'ui.js': 'const n = () => null; export const Btn = n, Note = n;',
  'i18n.js': 'export const t = (x) => x;',
  'format.js': 'export const num = (v, d = 0) => v.toFixed(d);',
  'connect.js': 'export const connectTo = () => {};',
};
export async function resolve(spec, ctx, next) {
  const base = spec.split('/').pop();
  return spec.startsWith('.') && base in STUBS ? { url: `stub:${base}`, shortCircuit: true } : next(spec, ctx);
}
export async function load(url, ctx, next) {
  return url.startsWith('stub:') ? { format: 'module', source: STUBS[url.slice(5)], shortCircuit: true } : next(url, ctx);
}
