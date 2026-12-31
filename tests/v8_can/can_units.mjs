// Pure browser logic of the CAN screen, run in node by test_can_web.py. Reads nothing, prints one JSON object.
const store = new Map();
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
const WEB = new URL('../../autocan/web/js/', import.meta.url);
const F = await import(new URL('screens/can/filter.js', WEB));
const T = await import(new URL('screens/can/tablelogic.js', WEB));
const S = await import(new URL('screens/can/sendmodel.js', WEB));
const R = await import(new URL('screens/can/stream.js', WEB));
const P = await import(new URL('screens/can/play.js', WEB));
const cases = JSON.parse(process.argv[2]);
const row = (o) => ({ bus: 0, id: 1, x: false, d: '0000', changed: '0000', count: 10, first: 0, last: 100, ...o });
const out = {};
out.filter = cases.map(([text, bus, id, x]) => F.idPasses(F.parseIds(text), bus, id, x));
out.bad = ['zz', '100-', '7E8, !3C0'].map((x) => F.parseIds(x).bad);
out.terms = [F.idTerm(row({ id: 0x3c0, bus: 1 }), [row({ id: 0x3c0, bus: 1 })]), F.idTerm(row({ id: 0x3c0, bus: 1 }), [row({ id: 0x3c0 }), row({ id: 0x3c0, bus: 1 })]),
  F.idTerm(row({ id: 0x100, x: true }), [row({ id: 0x100, x: true }), row({ id: 0x100 })])];
out.hide = [F.withHidden('', '3C0'), F.withHidden('100-1FF', '180'), F.withHidden('3C0', '3C0'), F.withHidden('3C0, 3C1', '3C0'), F.withHidden('!3C0', '3C0')];

// the notch: byte 0 counts by itself, byte 1 is what the user does
const tr = new T.Tracker();
const at = (d, changed, now) => { tr.update([row({ d, changed })], now); return { chg: [...tr.changes(row({}))], quiet: tr.isQuiet(row({}), now), changed: tr.changed(row({ changed })) }; };
out.notch = [at('0000', '0000', 100), at('0100', '0100', 101)];
tr.startNotch(101);
at('0200', '0300', 102); at('0300', '0300', 103); at('0400', '0700', 104);
out.notch.push(at('0500', '0700', 106.5));                       // the notch ended at 106
out.ignored = tr.ignored;
out.notch.push(at('0601', '0701', 107));                         // the counter keeps going, now the user pressed something
out.notch.push(at('0701', '0700', 130));                         // ten seconds later only the counter moves
tr.undoNotch();
out.undone = [tr.ignored, at('0601', '0100', 131)];
tr.startNotch(131); tr.undoNotch();
out.cancelled = [tr.learning, tr.history.length];
out.silent = [T.isSilent(row({ count: 1001, first: 0, last: 100 }), 104), T.isSilent(row({ count: 1001, first: 0, last: 100 }), 106), T.isSilent(row({ count: 11, first: 0, last: 100 }), 120)];

out.join = [R.joinRows([4, 5, 6], [1, 2, 3], true, 4), R.joinRows([1, 2, 3], [4, 5], false, 4), R.BYTES_OK.test('02 ?? 0d'), R.BYTES_OK.test('0'), R.BYTES_OK.test('')];

const base = { ...S.newRow(1), id: 'b1', idText: '3C0', data: '01 02' };
out.api = [S.toApi(base), S.toApi({ ...base, idText: '800' }), S.toApi({ ...base, data: '0' }), S.toApi({ ...base, mode: 'every', every_ms: '20' }), S.toApi({ ...base, mode: 'every', every_ms: '' }),
  S.toApi({ ...base, mode: 'on', on: { bus: 0, idText: '18DAF110' }, delay_ms: '5' }), S.toApi({ ...base, mode: 'on' }),
  S.toApi({ ...base, mods: [{ kind: 'counter', byte: '1', low: 0, bits: '4', step: 1 }] }), S.toApi({ ...base, mods: [{ kind: 'counter', byte: '', low: 0, bits: 4, step: 1 }] })];
out.back = S.toApi(S.fromApi({ ...S.toApi({ ...base, mode: 'on', on: { bus: 0, idText: '3C1' } }).row, id: 'b9' }, 'b9')).row;
const sigs = [{ name: 'M', initial: 0 }, { name: 'A', mux_ids: [0], mux_signal: 'M' }, { name: 'B', mux_ids: [1], mux_signal: 'M' }, { name: 'C' }];
out.mux = [S.visibleSignals(sigs, {}).map((s) => s.name), S.visibleSignals(sigs, { M: 1 }).map((s) => s.name)];
const pf = { name: 'x.jsonl', ids: '3C0', from: '1,5', to: '', bus: '1', speed: '2' };
out.play = [P.playBody(pf), P.playBody({ ...pf, to: '1' }), P.playBody({ ...pf, name: '' }), P.playBody({ ...pf, ids: 'zz' })].map((x) => x.body || !!x.error);
console.log(JSON.stringify(out));
