// Node module hooks: everything around the garage parts is a small stub, the garage modules themselves are real.
const STUBS = {
  'lib.js': 'const n = () => null; export const html = n, useState = n, useEffect = n, useRef = n;',
  'api.js': "const n = () => null; export const toast = n, errText = String, UI_HEADER = 'X', get = n, post = n, put = n, del = n, attempt = n, appState = {}, jobs = {};",
  'widgets.js': 'export const saveBlob = () => null;', 'store.js': 'const n = () => null; export const useStore = n, loadPref = n, savePref = n;', 'icons.js': 'export const Icon = () => null;',
  'ui.js': 'const n = () => null; export { n as Card, n as Btn, n as AsyncBtn, n as Status, n as Empty, n as ErrorNote, n as Field, n as Dialog, n as Seg, n as Note, n as Toggle, n as Disclosure, n as SearchInput, n as useConfirm, n as JobCard, n as useJob };',
  'format.js': "export const num = String, autoNum = String, DASH = '-';", 'i18n.js': "export const t = (s) => s, tn = (s) => s, getLang = () => 'nl';", 'i18n-data.js': "export const localeTag = () => 'nl-BE', decSep = () => ',';",
};
export async function resolve(spec, ctx, next) {
  const base = spec.split('/').pop();
  return spec.startsWith('.') && base in STUBS && ctx.parentURL ? { url: `stub:${base}`, shortCircuit: true } : next(spec, ctx);
}
export async function load(url, ctx, next) {
  return url.startsWith('stub:') ? { format: 'module', source: STUBS[url.slice(5)], shortCircuit: true } : next(url, ctx);
}
