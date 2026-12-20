// stdin: {payload, cases:[{key,pid,value,vals,fuel}]} -> stdout: JSON list of verdict objects computed by the browser code (widgets.js).
import { readFileSync } from 'fs';
const WEB = new URL('../../autocan/web/js/', import.meta.url);
const { makeAssessor, contextStates } = await import(new URL('widgets.js', WEB));
const { payload, cases, contexts } = JSON.parse(readFileSync(0, 'utf8'));
const out = cases.map((c) => {
  const a = makeAssessor(payload, null, c.fuel).assess(c.key, c.pid, c.value, c.vals);
  return { verdict: a.verdict, label_nl: a.label_nl, why_nl: a.why_nl, range_nl: a.range_nl, context_nl: a.context_nl, direction: a.direction };
});
const ctx = (contexts || []).map((v) => [...contextStates(v)].sort());
console.log(JSON.stringify({ out, ctx }));
