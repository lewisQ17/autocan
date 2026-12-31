// Pure logic of the write screen's extra parts, in node. Prints one JSON object. Importing write.js also proves that every import exists.
const store = new Map();
globalThis.localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
const WEB = new URL('../../autocan/web/js/', import.meta.url);
const P = await import(new URL('screens/flash/pure.js', WEB));
const W = await import(new URL('screens/tune/write.js', WEB));
const blocks = [{ id: 'a' }, { id: 'b' }];
console.log(JSON.stringify({
  screen: typeof W.TuneWrite,
  choice: [P.blockChoice(blocks, []), P.blockChoice(blocks, ['b']), P.blockChoice(blocks, ['b', 'a']), P.blockChoice(blocks, ['weg']), P.blockChoice([], ['a'])],
  dry: [P.dryRunCounts({ dry_run_done_for: 'x', blocks: null }, 'x', null), P.dryRunCounts({ dry_run_done_for: 'x', blocks: ['a'] }, 'x', null),
    P.dryRunCounts({ dry_run_done_for: 'x', blocks: ['a'] }, 'x', ['a']), P.dryRunCounts({ dry_run_done_for: 'x' }, 'y', null), P.dryRunCounts(null, 'x', null), P.dryRunCounts({}, null, null)],
  serial: [P.serialMatches(' S1 ', 'S1'), P.serialMatches('s1', 'S1'), P.serialMatches('', ''), P.serialMatches(undefined, 'S1')],
  rows: P.hexRows('41420a' + '00'.repeat(14), 0x80000000),
  bytes: [...P.hexToBytes('00ff10')],
  count: ['0x10', '16', ' 0X1f ', '', '1.5', '-1', 'abc', '0x', '1e3'].map(P.parseCount),
  volt: [P.voltage(null), P.voltage({ v: 12.1, low: true }), P.voltage({ v: 13.4, low: false }), P.voltage({ v: null })],
}));
