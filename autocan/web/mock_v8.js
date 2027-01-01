// Demo answers for the screens of v8 and v9: what the real program said on the simulated car (mock_v8_data.json, made by
// tests/v9_program/make_mock.py). Everywhere the page already says "Demo: voorbeeldgegevens". Reading works; a change is refused, because there
// is no program behind the page that could do it. An address asked for another recording, file or message gets the one example.
export function match(answers, method, path) {
  const full = `${method} /api${path}`;
  if (answers[full] !== undefined) return answers[full];
  const seg = full.split('/');
  const key = Object.keys(answers).find((k) => { const s = k.split('/'); return k.includes('*') && s.length === seg.length && s.every((x, i) => x === '*' || x === seg[i]); });
  return key ? answers[key] : undefined;
}

export function install(ctx) {
  const { HttpErr } = ctx;
  let data = null;
  return async (method, p, seg) => {
    if (seg[0] !== 'v8' && seg[0] !== 'v9') return undefined;
    data = data || fetch(new URL('./mock_v8_data.json', import.meta.url)).then((r) => r.json());
    const hit = match((await data).answers, method, p);
    if (hit !== undefined) return structuredClone(hit);
    if (method === 'GET') throw new HttpErr(404, 'not_found', 'Dit staat niet in de demo.');
    throw new HttpErr(409, 'blocked', 'Dit kan niet in de demo: er draait geen programma achter.');
  };
}
