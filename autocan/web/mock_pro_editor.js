// Demo backend of the Tunen Pro-editor (autocan/tune/pro/editor_routes.py). Everything is SIMULATED: the tables of the simulated ECU
// (mock_tune.js SHARED: same names, values and limit check as Kaarten), no ECU. A compact JS mirror of the server operations (set,
// add, multiply, add_pct, fill, interpolate, smooth 1-2-1, paste), axis points, undo/redo and compare. install(ctx) returns async
// route(method, p, seg, body, query) (undefined = not mine).
import { SHARED } from './mock_tune.js';

export function install(ctx) {
  const { HttpErr } = ctx;
  const DEFS = () => SHARED.tables || [];
  const defOf = (n) => DEFS().find((t) => t.name === n) || null;
  const FORBIDDEN = (d) => String(d.category || '').startsWith('verboden');
  const asMatrix = (v) => (Array.isArray(v) ? (Array.isArray(v[0]) ? v : [v]) : [[v]]);
  const stockOf = (image, n) => { const d = defOf(n); if (!d) return null; const v = (SHARED.values && image && SHARED.values(image, n)) || d.stock(); return asMatrix(v); };
  // Like the real definition loader: an axis is editable when it has values and a linear scale; the demo keeps the load (Y) axes fixed.
  const axisInfo = (d, which) => {
    const vals = which === 'x' ? d.x : d.y;
    if (!vals) return { values: null, editable: false, reason: '' };
    if (FORBIDDEN(d)) return { values: vals.slice(), editable: false, reason: 'Verboden tabel: ook de as blijft dicht.' };
    if (which === 'y') return { values: vals.slice(), editable: false, reason: 'Deze as heeft vaste waarden in de definitie (demo).' };
    return { values: vals.slice(), editable: true, reason: '' };
  };
  const sessions = new Map();
  const clone = (m) => m.map((r) => r.slice());
  const same = (a, b) => Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a), Math.abs(b));
  const rectOf = (m, s) => {
    if (!s) return { r0: 0, c0: 0, r1: m.length - 1, c1: m[0].length - 1 };
    const v = ['r0', 'c0', 'r1', 'c1'].map((k) => s[k]);
    if (v.some((x) => !Number.isInteger(x))) throw new HttpErr(400, 'bad_request', 'De selectie moet uit gehele getallen bestaan.');
    const r = { r0: Math.min(v[0], v[2]), c0: Math.min(v[1], v[3]), r1: Math.max(v[0], v[2]), c1: Math.max(v[1], v[3]) };
    if (r.r0 < 0 || r.c0 < 0 || r.r1 >= m.length || r.c1 >= m[0].length) throw new HttpErr(400, 'bad_request', 'De selectie ligt buiten de tabel.');
    return r;
  };
  const num = (v) => { if (typeof v !== 'number' || !Number.isFinite(v)) throw new HttpErr(400, 'bad_request', 'De waarde moet een getal zijn.'); return v; };
  const each = (R, f) => { for (let r = R.r0; r <= R.r1; r++) for (let c = R.c0; c <= R.c1; c++) f(r, c); };
  function runOp(m, op, sel, p = {}) {
    const out = clone(m);
    if (op === 'paste') {
      const rows = String(p.text || '').trim().split(/\r?\n/).map((l) => l.split('\t').map((s) => Number(s.replace('%', '').replace(',', '.'))));
      if (!rows.length || rows.some((r) => r.length !== rows[0].length || r.some((v) => !Number.isFinite(v)))) throw new HttpErr(400, 'bad_request', 'De geplakte tekst bestaat niet uit een rechthoek van getallen.');
      const r0 = p.row || 0, c0 = p.col || 0;
      if (r0 + rows.length > m.length || c0 + rows[0].length > m[0].length) throw new HttpErr(400, 'bad_request', 'Het geplakte blok past niet in de tabel.');
      rows.forEach((row, i) => row.forEach((v, j) => { out[r0 + i][c0 + j] = v; }));
      return out;
    }
    const R = rectOf(m, sel);
    if (op === 'set') { const v = num(p.value); each(R, (r, c) => { out[r][c] = v; }); }
    else if (op === 'add') { const v = num(p.value); each(R, (r, c) => { out[r][c] = m[r][c] + v; }); }
    else if (op === 'multiply') { const v = num(p.value); each(R, (r, c) => { out[r][c] = m[r][c] * v; }); }
    else if (op === 'add_pct') { const v = num(p.value); if (v <= -100) throw new HttpErr(400, 'bad_request', 'Kies een percentage boven -100.'); each(R, (r, c) => { out[r][c] = m[r][c] * (1 + v / 100); }); }
    else if (op === 'fill') { const d = p.direction || 'down'; each(R, (r, c) => { out[r][c] = d === 'down' ? m[R.r0][c] : d === 'up' ? m[R.r1][c] : d === 'right' ? m[r][R.c0] : m[r][R.c1]; }); }
    else if (op === 'interp_rows') { if (R.c1 - R.c0 < 2) throw new HttpErr(400, 'bad_request', 'Kies minstens 3 kolommen.'); each(R, (r, c) => { out[r][c] = m[r][R.c0] + (m[r][R.c1] - m[r][R.c0]) * ((c - R.c0) / (R.c1 - R.c0)); }); }
    else if (op === 'interp_cols') { if (R.r1 - R.r0 < 2) throw new HttpErr(400, 'bad_request', 'Kies minstens 3 rijen.'); each(R, (r, c) => { out[r][c] = m[R.r0][c] + (m[R.r1][c] - m[R.r0][c]) * ((r - R.r0) / (R.r1 - R.r0)); }); }
    else if (op === 'interp_bilinear') {
      each(R, (r, c) => { const u = (c - R.c0) / Math.max(1, R.c1 - R.c0), v = (r - R.r0) / Math.max(1, R.r1 - R.r0);
        out[r][c] = m[R.r0][R.c0] * (1 - u) * (1 - v) + m[R.r0][R.c1] * u * (1 - v) + m[R.r1][R.c0] * (1 - u) * v + m[R.r1][R.c1] * u * v; });
    } else if (op === 'smooth') {
      const w = [1, 2, 1], pass = (src, horiz) => src.map((row, r) => row.map((_, c) => { let a = 0, s = 0; for (let d = -1; d <= 1; d++) { const rr = horiz ? r : r + d, cc = horiz ? c + d : c; if (rr >= 0 && rr < src.length && cc >= 0 && cc < row.length) { a += w[d + 1] * src[rr][cc]; s += w[d + 1]; } } return a / s; }));
      let cur = clone(m);
      for (let i = 0; i < (p.iterations || 1); i++) { const v = pass(pass(cur, true), false); const nx = clone(cur); each(R, (r, c) => { nx[r][c] = v[r][c]; }); cur = nx; }
      return cur;
    } else throw new HttpErr(400, 'bad_request', `Onbekende bewerking '${op}'.`);
    return out;
  }
  const changedAxis = (t) => Object.fromEntries(['x', 'y'].filter((w) => t[w] && t[`${w}_base`]).map((w) => [w, t[w].map((v, i) => i).filter((i) => !same(t[w][i], t[`${w}_base`][i]))]));
  const summary = (s) => ({ id: s.id, image: s.image, def: s.def, can_undo: s.undo.length > 0, can_redo: s.redo.length > 0, steps: s.undo.length,
    tables: Object.fromEntries(Object.entries(s.tables).map(([n, t]) => [n, { values: t.values, base: t.base, x: t.x, y: t.y, x_base: t.x_base, y_base: t.y_base,
      x_editable: t.x_editable, y_editable: t.y_editable, x_reason: t.x_reason, y_reason: t.y_reason, axis_changed: changedAxis(t),
      editable: t.editable, reason: t.reason, unit: t.unit, changed: t.values.flat().filter((v, i) => !same(v, t.base.flat()[i])).length }])) });
  const editsOf = (s) => Object.entries(s.tables).flatMap(([n, t]) => t.values.flatMap((row, r) => row.flatMap((v, c) => (same(v, t.base[r][c]) ? [] : [{ table: n, row: r, col: c, value: v, reason: 'Bewerking in de tabeleditor' }]))));
  const axisEditsOf = (s) => Object.entries(s.tables).flatMap(([n, t]) => Object.entries(changedAxis(t)).flatMap(([w, idx]) => idx.map((i) => ({ table: n, axis: w, index: i, value: t[w][i], reason: 'Aspunt in de tabeleditor' }))));
  const axisNeedsConfirm = (edits) => edits.some((a) => { const d = defOf(a.table); const st = d && (a.axis === 'x' ? d.x : d.y); return st && st[a.index] != null && Math.abs(a.value - st[a.index]) > 0.1 * Math.abs(st[a.index]) + 1e-9; });
  SHARED.axisNeedsConfirm = axisNeedsConfirm;
  const snapAll = (s, names) => Object.fromEntries((names || Object.keys(s.tables)).map((n) => [n, { values: clone(s.tables[n].values), x: s.tables[n].x && s.tables[n].x.slice(), y: s.tables[n].y && s.tables[n].y.slice() }]));
  const restore = (s, snap) => { for (const [n, v] of Object.entries(snap)) Object.assign(s.tables[n], { values: v.values, x: v.x, y: v.y }); };
  const get = (id) => { const s = sessions.get(id); if (!s) throw new HttpErr(404, 'not_found', 'Deze bewerksessie bestaat niet (meer).'); return s; };
  return async (method, p, seg, body, query) => {
    if (seg[0] !== 'tune' || seg[1] !== 'pro' || seg[2] !== 'editor') return undefined;
    const sub = seg[3];
    if (method === 'GET' && sub === 'packs') {          // same rule as editor.py: a category or role with more than one allowed table
      const cats = {}, roles = {};
      for (const d of DEFS()) { if (FORBIDDEN(d)) continue; (cats[d.category] = cats[d.category] || []).push(d.name); if (d.role) (roles[d.role] = roles[d.role] || []).push(d.name); }
      return { items: [...Object.entries(cats).filter(([, v]) => v.length > 1).sort().map(([k, v]) => ({ id: `cat:${k}`, kind: 'categorie', key: k, tables: v })),
        ...Object.entries(roles).filter(([, v]) => v.length > 1).sort().map(([k, v]) => ({ id: `role:${k}`, kind: 'rol', key: k, tables: v }))] };
    }
    if (method === 'POST' && sub === 'sessions' && !seg[4]) {
      let names = body.tables || [];
      if (body.pack) {
        const [kind, key] = String(body.pack).split(':');
        names = DEFS().filter((d) => !FORBIDDEN(d) && (kind === 'cat' ? d.category === key : d.role === key)).map((d) => d.name);
        if (names.length < 2) throw new HttpErr(404, 'not_found', 'Dit pakket bestaat niet in deze definitie.');
      }
      if (!names.length) throw new HttpErr(400, 'bad_request', 'Kies een pakket of minstens een tabel.');
      const s = { id: Math.random().toString(16).slice(2, 18), image: body.image, def: body.def, undo: [], redo: [], tables: {} };
      for (const n of names) {
        const d = defOf(n);
        if (!d) throw new HttpErr(404, 'not_found', `De tabel ${n} staat niet in de definitie.`);
        const v = stockOf(body.image, n), xi = axisInfo(d, 'x'), yi = axisInfo(d, 'y');
        s.tables[n] = { base: clone(v), values: clone(v), unit: d.unit, editable: !FORBIDDEN(d), reason: FORBIDDEN(d) ? 'Verboden tabel: alleen-lezen.' : '',
          x: xi.values, x_base: xi.values && xi.values.slice(), x_editable: xi.editable, x_reason: xi.reason,
          y: yi.values, y_base: yi.values && yi.values.slice(), y_editable: yi.editable, y_reason: yi.reason };
      }
      sessions.set(s.id, s);
      return summary(s);
    }
    if (sub === 'compare' && method === 'GET') {
      const ids = String(query?.images || '').split(',').filter(Boolean);
      const tname = query?.table || 'Ontsteking_basis';
      const d = defOf(tname);
      if (!d) throw new HttpErr(404, 'not_found', 'Deze tabel staat niet in de definitie.');
      const base = asMatrix(d.stock());
      const items = (ids.length ? ids : ['a']).map((id, k) => { const v = base.map((row) => row.map((x) => Math.round(x * (1 + 0.04 * k) * 10) / 10)); return { label: k === 0 ? 'Stock (demo)' : `Stage ${k} (demo)`, image: id, stock: k === 0, values: v, delta_abs: v.map((row, r) => row.map((x, c) => x - base[r][c])), delta_pct: v.map((row, r) => row.map((x, c) => (base[r][c] === 0 ? null : ((x - base[r][c]) / Math.abs(base[r][c])) * 100))), changed_cells: k ? 48 : 0, max_pct: k ? 4 * k : null, min_pct: k ? 4 * k : null, mean_pct: 4 * k }; });
      return { reference: 0, rows: base.length, cols: base[0].length, items, table: tname, unit: d.unit, x: d.x, y: d.y, forbidden: FORBIDDEN(d) };
    }
    const s = seg[4] ? sessions.get(seg[4]) : null;
    if (seg[4] && !s && sub === 'sessions') throw new HttpErr(404, 'not_found', 'Deze bewerksessie bestaat niet (meer).');
    if (sub === 'sessions' && method === 'GET' && !seg[5]) return summary(get(seg[4]));
    if (sub === 'sessions' && method === 'GET' && seg[5] === 'editset') { const ss = get(seg[4]); const e = editsOf(ss), ax = axisEditsOf(ss); return { edits: e, axis_edits: ax, count: e.length, axis_count: ax.length }; }
    if (sub === 'sessions' && method === 'POST') {
      const ss = get(seg[4]), act = seg[5];
      if (act === 'op') {
        const names = Array.isArray(body.tables) ? body.tables : [body.table];
        const news = {}; for (const n of names) { if (!ss.tables[n]) throw new HttpErr(404, 'not_found', 'Deze tabel zit niet in deze bewerksessie.'); news[n] = runOp(ss.tables[n].values, body.op, body.sel, body.params); }
        const before = snapAll(ss, names), changed = [];
        for (const n of names) news[n].forEach((row, r) => row.forEach((v, c) => { if (!same(v, ss.tables[n].values[r][c])) changed.push({ table: n, row: r, col: c }); }));
        if (changed.length) { ss.undo.push(before); ss.redo = []; for (const n of names) ss.tables[n].values = news[n]; }
        return { ...summary(ss), changed_cells: changed };
      }
      if (act === 'undo' || act === 'redo') {
        const from = act === 'undo' ? ss.undo : ss.redo, to = act === 'undo' ? ss.redo : ss.undo, e = from.pop();
        if (e) { to.push(snapAll(ss, Object.keys(e))); restore(ss, e); }
        return { ...summary(ss), done: !!e };
      }
      if (act === 'reset') { ss.undo.push(snapAll(ss)); for (const t of Object.values(ss.tables)) if (!body.table || ss.tables[body.table] === t) { t.values = clone(t.base); t.x = t.x_base && t.x_base.slice(); t.y = t.y_base && t.y_base.slice(); } return summary(ss); }
      if (act === 'axis') {
        const t = ss.tables[body.table];
        if (!t) throw new HttpErr(404, 'not_found', 'Deze tabel zit niet in deze bewerksessie.');
        const w = body.axis;
        if (w !== 'x' && w !== 'y') throw new HttpErr(400, 'bad_request', "Kies de as 'x' of 'y'.");
        if (!t[`${w}_editable`]) throw new HttpErr(400, 'bad_request', t[`${w}_reason`] || 'Deze as is niet aanpasbaar.');
        const i = body.index, v = num(body.value);
        if (!Number.isInteger(i) || i < 0 || i >= t[w].length) throw new HttpErr(400, 'bad_request', 'Dit aspunt bestaat niet.');
        const next = t[w].slice(); next[i] = v;
        if (next.some((x, k) => k > 0 && !(x > next[k - 1]))) throw new HttpErr(400, 'bad_request', 'De as moet strikt oplopen: elk punt groter dan het vorige.');
        ss.undo.push(snapAll(ss, [body.table])); ss.redo = []; t[w] = next;
        return { ...summary(ss), changed_points: [i] };
      }
      if (act === 'copy') { const t = ss.tables[body.table]; if (!t) throw new HttpErr(404, 'not_found', 'Deze tabel zit niet in deze bewerksessie.'); const R = rectOf(t.values, body.sel); const lines = []; for (let r = R.r0; r <= R.r1; r++) lines.push(t.values[r].slice(R.c0, R.c1 + 1).join('\t')); return { tsv: lines.join('\n'), rows: R.r1 - R.r0 + 1, cols: R.c1 - R.c0 + 1 }; }
      if (act === 'check') {                              // the same limit check as Kaarten (mock_tune SHARED.check), plus the axis rule
        const e = editsOf(ss), ax = axisEditsOf(ss);
        const issues = e.length && SHARED.check ? SHARED.check(ss.image, e) : [];
        if (ax.length && axisNeedsConfirm(ax)) issues.push({ severity: body.confirm_axis ? 'let_op' : 'blok', table: ax[0].table, message: 'Een aspunt verschuift meer dan 10 % van stock. Bevestig dat je dit wilt: het verandert waar elke waarde van de tabel geldt.', cells: [], rule: 'T3-as-bevestig' });
        return { issues, blocking: issues.some((i) => i.severity === 'blok'), count: e.length, axis_count: ax.length, axis_needs_confirm: ax.length > 0 && axisNeedsConfirm(ax) };
      }
      if (act === 'propose') throw new HttpErr(403, 'forbidden', 'Een voorstel maken is voor een AI-agent (demo).');
    }
    if (method === 'POST' && sub === 'axis') return { editable: false, reason: 'Kies een tabel in de editor: per as staat daar of hij aanpasbaar is (demo).', rules: [] };
    throw new HttpErr(404, 'bad_request', 'Onbekend API-pad.');
  };
}
export default install;
