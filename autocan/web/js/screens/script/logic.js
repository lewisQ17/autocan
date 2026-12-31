// Pure helpers of the scripts screens (no imports, so node can test them: tests/web/units_scripts.mjs).

/** The key to report to the scripts, or null: only keys a running script listens to, never while typing or with Ctrl/Cmd/Alt. */
export function scriptKey(ev, keys) {
  if (!ev || ev.repeat || ev.ctrlKey || ev.metaKey || ev.altKey || !ev.key || ev.key.length !== 1) return null;
  const el = ev.target;
  if (el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName || ''))) return null;
  const k = ev.key.toLowerCase();
  return (keys || []).includes(k) ? k : null;
}

const TOKEN = /(#.*$)|("(?:[^"\\]|\\.)*"?)|(\b0[xX][0-9a-fA-F]+\b|\b\d+(?:\.\d+)?(?:ms|sec|min|uur|s|m|u)?\b)|([A-Za-z_][A-Za-z0-9_.]*)|([^#"A-Za-z0-9_]+|.)/g;

/** One editor line as [kind, text] pieces; the texts joined give the line back exactly. kind: com str num kw ''. */
export function highlight(line, words) {
  const out = [];
  for (const m of String(line).matchAll(TOKEN)) {
    const kind = m[1] ? 'com' : m[2] ? 'str' : m[3] ? 'num' : m[4] && words.has(m[4].toLowerCase()) ? 'kw' : '';
    const last = out[out.length - 1];
    if (last && last[0] === kind) last[1] += m[0]; else out.push([kind, m[0]]);
  }
  return out;
}

/** Line numbers typed as "3, 7" -> [3, 7]. */
export function parseLines(text) {
  return [...new Set(String(text).split(/[^0-9]+/).filter(Boolean).map(Number).filter((n) => n > 0))].sort((a, b) => a - b).slice(0, 200);
}

export const toggleLine = (lines, n) => (lines.includes(n) ? lines.filter((x) => x !== n) : [...lines, n].sort((a, b) => a - b));

/** A test report as a plain text file. `words` carries the translated fixed texts. */
export function reportText(report, words, when) {
  const rows = (report.results || []).map((r) => `${r.ok ? words.pass : words.fail}\t${r.what}\t${r.after_s} s / ${r.within_s} s\t${words.line} ${r.line}`);
  const head = [`${report.script} - ${report.test}`, when, report.passed ? words.passed : words.failed];
  return [...head, '', ...rows, ...(report.problems || []).map((p) => `${words.note}: ${p}`)].join('\n') + '\n';
}
