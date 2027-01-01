import { register } from 'node:module';

register(new URL('./hooks.mjs', import.meta.url));
const W = '../../autocan/web/js/screens/';
const H = await import(new URL(`${W}v9/program-help.js`, import.meta.url));
const S = await import(new URL(`${W}script/help.js`, import.meta.url));
const all = H.topics();
const rows = S.REFERENCE().flatMap(([, r]) => r);
const base = 'script "Proef"\nelke 5s\n  log "x"\n';
console.log(JSON.stringify({
  topics: all,
  here: { dtc: H.topicsFor(all, 'dtc', 'codes').map((x) => x.id), zelf: H.topicsFor(all, 'dtc', 'zelftests').map((x) => x.id), home: H.topicsFor(all, 'home', 'thuis').map((x) => x.id) },
  found: [H.findTopics(all, 'herstelcode computer').map((x) => x.id), H.findTopics(all, 'zzz').length, H.findTopics(all, ' ').length],
  examples: rows.map(([what, ex, kind]) => ({ what, ex, kind, placed: S.insertExample(base, base.length - 1, ex, kind), alone: S.insertExample('', 0, ex, kind) })),
  indent: S.insertExample(base, base.length - 1, 'zeg "a"\nzeg "b"', 'stap'),
}));
