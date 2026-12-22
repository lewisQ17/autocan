// Tests for deploy/contributions/worker.mjs: no Cloudflare account, no network. Run: node --test tests/v7_contributions/worker.test.mjs
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import worker from "../../deploy/contributions/worker.mjs";

const SCHEMA = readFileSync(new URL("../../deploy/contributions/schema.sql", import.meta.url), "utf8");
const WHO = "a".repeat(64), OTHER = "b".repeat(64), TOKEN = "t".repeat(43);
const sha = (s) => createHash("sha256").update(s).digest("hex");
const id = (n) => n.toString(16).padStart(32, "0");

/** The parts of the D1 API the Worker uses, on an in-memory SQLite. */
function d1() {
  const db = new DatabaseSync(":memory:");
  db.exec(SCHEMA);
  const stmt = (sql, args = []) => ({
    bind: (...a) => stmt(sql, a),
    exec: () => ({ results: db.prepare(sql).all(...args), success: true }),
    first: async () => db.prepare(sql).get(...args) ?? null,
    all: async () => ({ results: db.prepare(sql).all(...args), success: true }),
    run: async () => ({ meta: { changes: Number(db.prepare(sql).run(...args).changes) }, success: true }),
  });
  return {
    raw: db,
    prepare: (sql) => stmt(sql),
    batch: async (list) => {
      db.exec("BEGIN");
      try { const out = list.map((s) => s.exec()); db.exec("COMMIT"); return out; } catch (e) { db.exec("ROLLBACK"); throw e; }
    },
  };
}
const env = (more = {}) => ({ DB: d1(), LIMITER: { limit: async () => ({ success: true }) }, EXPORT_TOKEN: TOKEN, ...more });
const rows = (e) => e.DB.raw.prepare("SELECT * FROM items ORDER BY seq").all();

const car = { make: "Alfa Romeo", model: "Giulia", year: "2024", engine: "" };
const DATA = {
  result: { what: "giorgio_bcm_lampen", outcome: "ok", nrc: "", module: "BCM" },
  recipe: { pack: { format: "autocan-recipes", schema: 1, author: "", created: "2026-01-01T00:00:00Z",
    recipes: [{ sha256: "0".repeat(64), status: "klaar", recipe: { id: "x_y_z", steps: [] } }] } },
  car: { modules: [{ name: "BCM", address: "0x40", ident: [{ did: "0xF187", value: "50546789" }] }], settings_did: "0x2F10" },
  part: { what: "dbc", name: "body bus", about: "signals", text: "BO_ 1 X: 8 Vector__XXX\n", own_work: true },
  lock: { module: "BCM", address: "0x40", service: "0x27", id: "", level: "0x01", nrc: "33", want: "switch the lamps" },
  idea: { text: "please add this" },
  error: { where: "session", text: "Traceback\nValueError: boom" },
};
const item = (kind = "result", n = 1, data, more = {}) =>
  ({ id: id(n), kind, day: "2026-12-22", app: { version: "0.7.2", os: "Darwin" }, car: { ...car }, data: data ?? structuredClone(DATA[kind]), ...more });
const body = (items, contributor = WHO) => ({ schema: 1, contributor, items });

async function post(e, payload, { raw, type = "application/json", headers = {} } = {}) {
  const res = await worker.fetch(new Request("https://r.example/v1/contributions", {
    method: "POST", headers: { "content-type": type, ...headers }, body: raw ?? JSON.stringify(payload), duplex: "half",
  }), e);
  return { status: res.status, headers: res.headers, json: await res.json() };
}
async function call(e, path, init) {
  const res = await worker.fetch(new Request(`https://r.example${path}`, init), e);
  return { status: res.status, headers: res.headers, json: await res.json() };
}
const del = (e, who) => call(e, "/v1/contributions", { method: "DELETE", headers: { "X-Contributor": who } });
const exp = (e, q = "", token = TOKEN) => call(e, `/v1/export${q}`, { headers: { authorization: `Bearer ${token}` } });

test("health, unknown routes, no CORS", async () => {
  const e = env();
  const h = await call(e, "/health");
  assert.deepEqual(h.json, { ok: true });
  assert.equal(h.headers.get("access-control-allow-origin"), null);
  assert.equal((await call(e, "/admin")).status, 404);
  assert.equal((await call(e, "/v1/contributions", { method: "OPTIONS" })).status, 404);
});

test("every kind is accepted and only the hash of the contributor is stored", async () => {
  const e = env();
  const items = Object.keys(DATA).map((k, i) => item(k, i + 1));
  const r = await post(e, body(items), { headers: { "user-agent": "secret-agent", "cf-connecting-ip": "203.0.113.9", "cf-ipcountry": "BE" } });
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { accepted: items.map((i) => i.id), rejected: [] });
  const stored = rows(e);
  assert.equal(stored.length, 7);
  assert.ok(stored.every((s) => s.contributor === sha(WHO)));
  const dump = JSON.stringify([stored, e.DB.raw.prepare("SELECT * FROM quota").all()]);
  for (const secret of [WHO, "secret-agent", "203.0.113.9"]) assert.ok(!dump.includes(secret), secret);
});

test("duplicate id: stored once; another contributor can neither overwrite nor detect it", async () => {
  const e = env();
  await post(e, body([item("idea", 1)]));
  assert.deepEqual((await post(e, body([item("idea", 1), item("idea", 1)]))).json, { accepted: [id(1)], rejected: [] });
  const r = await post(e, body([item("idea", 1, { text: "overwrite" })], OTHER));
  assert.deepEqual(r.json, { accepted: [id(1)], rejected: [] });
  assert.equal(rows(e).length, 1);
  assert.equal(rows(e)[0].contributor, sha(WHO));
  assert.ok(rows(e)[0].body.includes("please add this"));
});

test("bad envelope is 400 and stores nothing", async () => {
  const e = env();
  const bad = [null, [], "x", 5, {}, { ...body([]), extra: 1 }, { ...body([]), schema: 2 }, { ...body([]), schema: "1" },
    body([], "A".repeat(64)), body([], "a".repeat(63)), body({}), body(Array.from({ length: 51 }, (_, i) => item("idea", i)))];
  for (const b of bad) assert.equal((await post(e, b)).status, 400, JSON.stringify(b)?.slice(0, 80));
  assert.equal((await post(e, null, { raw: "{not json" })).status, 400);
  assert.equal((await post(e, null, { raw: new Uint8Array([0xff, 0xfe, 0x7b]) })).status, 400);
  assert.equal((await post(e, body([]), { type: "text/plain" })).status, 400);
  assert.equal((await post(e, null, { raw: '{"__proto__":{},"schema":1,"contributor":"' + WHO + '","items":[]}' })).status, 400);
  assert.equal(rows(e).length, 0);
});

test("size is enforced while reading, whatever Content-Length says", async () => {
  const e = env();
  let pulled = 0;
  const endless = new ReadableStream({ pull(c) { pulled += 1; c.enqueue(new Uint8Array(64 * 1024).fill(32)); } });
  const r = await post(e, null, { raw: endless, headers: { "content-length": "10" } });
  assert.equal(r.status, 413);
  assert.ok(pulled < 10, `read ${pulled} chunks`);
  assert.equal((await post(e, null, { raw: " ".repeat(256 * 1024 + 1) })).status, 413);
});

test("wrong types, unknown keys and oversize values reject the item, not the request", async () => {
  const e = env();
  const withData = (kind, patch) => item(kind, 1, { ...structuredClone(DATA[kind]), ...patch });
  const bad = [
    null, 7, "item", [], {},
    item("idea", 1, undefined, { extra: 1 }), item("idea", 1, undefined, { id: "x" }), item("idea", 1, undefined, { id: id(1).toUpperCase() + "A" }),
    item("idea", 1, undefined, { kind: "constructor" }), item("idea", 1, undefined, { kind: "__proto__" }),
    item("idea", 1, undefined, { day: "2026-02-30" }), item("idea", 1, undefined, { day: 20261222 }),
    item("idea", 1, undefined, { app: { version: "1" } }), item("idea", 1, undefined, { car: { ...car, vin: "" } }),
    item("idea", 1, undefined, { car: { ...car, make: "m".repeat(81) } }),
    item("idea", 1, []), item("idea", 1, "x"), item("idea", 1, {}),
    withData("idea", { extra: 1 }), withData("idea", { text: "a".repeat(2001) }), withData("idea", { text: 1 }),
    withData("idea", { text: "\ud800" }),
    withData("result", { what: "Bad Id" }), withData("result", { what: "" }), withData("result", { outcome: "great" }),
    withData("result", { nrc: "3" }), withData("result", { module: "m".repeat(61) }),
    withData("recipe", { pack: [] }), withData("recipe", { pack: { ...DATA.recipe.pack, extra: 1 } }),
    withData("recipe", { pack: { ...DATA.recipe.pack, format: "other" } }), withData("recipe", { pack: { ...DATA.recipe.pack, recipes: [] } }),
    withData("recipe", { pack: { ...DATA.recipe.pack, recipes: [{ recipe: {}, code: "x" }] } }),
    withData("recipe", { pack: { ...DATA.recipe.pack, author: "a".repeat(129 * 1024) } }),
    withData("car", { modules: Array(61).fill(DATA.car.modules[0]) }), withData("car", { settings_did: "2F10" }),
    withData("car", { modules: [{ ...DATA.car.modules[0], ident: Array(31).fill(DATA.car.modules[0].ident[0]) }] }),
    withData("car", { modules: [{ name: "x", address: "1".repeat(13), ident: [] }] }),
    withData("car", { modules: [{ name: "x", address: "", ident: [{ did: "0xf190", value: "x" }] }] }),
    withData("car", { modules: [{ name: "x", address: "", ident: [{ did: "0xF18C", value: "x" }] }] }),
    withData("part", { what: "keyfile" }), withData("part", { own_work: false }), withData("part", { own_work: "true" }),
    withData("part", { own_work: 1 }), withData("part", { text: "é".repeat(65537) }), withData("part", { about: "a".repeat(1001) }),
    withData("lock", { service: "27" }), withData("lock", { id: "0x1" }), withData("lock", { level: "0x001" }),
    withData("lock", { want: "w".repeat(1001) }), withData("lock", { seed: "1234" }),
    withData("error", { where: "w".repeat(121) }), withData("error", { text: "t".repeat(4001) }),
  ];
  for (const [i, x] of bad.entries()) {
    const r = await post(e, body([x, item("lock", 99)]));
    assert.equal(r.status, 200, `case ${i}`);
    assert.equal(r.json.rejected.length, 1, `case ${i}: ${JSON.stringify(x)?.slice(0, 160)}`);
    assert.ok(typeof r.json.rejected[0].reason === "string" && typeof r.json.rejected[0].id === "string");
    assert.deepEqual(r.json.accepted, [id(99)]);
  }
  assert.equal(rows(e).length, 1);
});

test("prototype keys and deep nesting are rejected", async () => {
  const e = env();
  const proto = JSON.stringify(body([item("idea", 1)])).replace('"text":', '"__proto__":{"a":1},"text":');
  assert.equal((await post(e, null, { raw: proto })).json.rejected.length, 1);
  const deep = JSON.stringify(body([item("recipe", 2)])).replace('"steps":[]', '"steps":' + "[".repeat(100000) + "]".repeat(100000));
  const r = await post(e, null, { raw: deep });
  assert.equal(r.status, 200);
  assert.equal(r.json.rejected.length, 1);
  assert.equal(rows(e).length, 0);
});

test("VIN rejected anywhere, plain or as hex, also inside a recipe pack", async () => {
  const e = env();
  const vin = "ZARFAEBN7J7123456";
  const hex = Buffer.from(vin).toString("hex");
  const inPack = (recipe) => item("recipe", 1, { pack: { ...DATA.recipe.pack, recipes: [{ sha256: "0".repeat(64), status: "klaar", recipe }] } });
  const bad = [
    item("idea", 1, { text: `my car ${vin}.` }), item("idea", 1, { text: vin.toLowerCase() }), item("idea", 1, { text: `vin_${vin}` }),
    item("idea", 1, { text: `62F190${hex}` }), item("idea", 1, { text: "62 F1 90 " + hex.match(/../g).join(" ").toUpperCase() }),
    item("idea", 1, undefined, { car: { ...car, engine: vin } }),
    inPack({ id: "x_y_z", steps: [{ type: "write", data: hex }] }), inPack({ id: "x_y_z", params: [{ [vin]: 1 }] }),
    item("part", 1, { ...DATA.part, text: `VAL_ ${vin}` }),
  ];
  for (const x of bad) assert.equal((await post(e, body([x]))).json.rejected.length, 1, JSON.stringify(x).slice(0, 200));
  assert.equal(rows(e).length, 0);
  const fine = item("idea", 2, { text: "Kraftstoffpumpen12 and 12345678901234567 and sha " + sha("x") });
  assert.deepEqual((await post(e, body([fine]))).json.accepted, [id(2)]);
});

test("a part that is obviously a key file is rejected", async () => {
  const e = env();
  const bad = [
    { text: "def security_key(seed, level):\n    return seed" }, { text: "security_key = lambda seed, level: seed" },
    { text: "from mine import f as security_key" }, { text: "from mine import security_key" }, { name: "security_key(seed, level)" },
    // put together here, so secret scanners do not take this file for a key
    ...["", "RSA ", "OPENSSH "].map((kind) => ({ text: ["-----BEGIN ", kind, "PRIVATE", " KEY-----"].join("") })),
  ];
  for (const patch of bad) {
    const r = await post(e, body([item("part", 1, { ...DATA.part, ...patch })]));
    assert.equal(r.json.rejected.length, 1, JSON.stringify(patch));
  }
  const fine = item("part", 2, { ...DATA.part, what: "method", text: "# this never asks for a security_key\nif a == b: pass" });
  assert.deepEqual((await post(e, body([fine]))).json.accepted, [id(2)]);
});

test("SQL text is data, not SQL", async () => {
  const e = env();
  const text = "'); DROP TABLE items; --";
  await post(e, body([item("idea", 1, { text }), item("idea", 2)]));
  assert.equal(rows(e).length, 2);
  assert.equal(JSON.parse(rows(e)[0].body).data.text, text);
  assert.equal((await del(e, "' OR '1'='1")).status, 400);
  assert.equal((await exp(e, "?after=1%20OR%201=1")).status, 400);
});

test("delete removes only your own items", async () => {
  const e = env();
  await post(e, body([item("idea", 1), item("idea", 2)]));
  await post(e, body([item("idea", 3)], OTHER));
  assert.deepEqual((await del(e, WHO)).json, { deleted: 2 });
  assert.deepEqual((await del(e, WHO)).json, { deleted: 0 });
  assert.equal((await del(e, "")).status, 400);
  assert.equal(rows(e).length, 1);
  const total = e.DB.raw.prepare("SELECT bytes FROM quota WHERE k='total'").get().bytes;
  assert.equal(total, rows(e)[0].size);
});

test("export: token required, closed without secret, paged, hash prefix only", async () => {
  const e = env();
  await post(e, body([item("idea", 1), item("result", 2), item("idea", 3)]));
  for (const t of ["", "wrong", TOKEN + "x", TOKEN.slice(1)]) assert.equal((await exp(e, "", t)).status, 401);
  assert.equal((await call(e, "/v1/export")).status, 401);
  for (const unset of [undefined, ""]) {
    const closed = { ...e, EXPORT_TOKEN: unset };
    for (const t of ["", "undefined", TOKEN]) assert.equal((await exp(closed, "", t)).status, 401);
  }
  const first = (await exp(e, "?limit=2")).json;
  assert.deepEqual(first.items.map((i) => i.seq), [1, 2]);
  assert.equal(first.next, 2);
  assert.equal(first.items[0].contributor, sha(WHO).slice(0, 12));
  assert.deepEqual(Object.keys(first.items[0]), ["seq", "received", "contributor", "id", "kind", "day", "app", "car", "data"]);
  const rest = (await exp(e, "?after=2&limit=500")).json;
  assert.deepEqual(rest.items.map((i) => i.id), [id(3)]);
  assert.equal(rest.next, null);
  for (const q of ["?limit=0", "?limit=501", "?limit=x", "?after=-1"]) assert.equal((await exp(e, q)).status, 400, q);
});

test("export pages stay small in memory and lose nothing", async () => {
  const e = env();
  const text = "x".repeat(120 * 1024);
  for (let n = 1; n <= 40; n++) await post(e, body([item("part", n, { ...DATA.part, text })]));
  let after = 0, seen = 0, pages = 0;
  do {
    const page = (await exp(e, `?after=${after}&limit=500`)).json;
    assert.ok(JSON.stringify(page).length < 5 * 1024 * 1024);
    seen += page.items.length;
    after = page.next;
    pages += 1;
  } while (after !== null && pages < 10);
  assert.equal(seen, 40);
});

test("rate limit on the contributor hash, 429 with Retry-After", async () => {
  const keys = [];
  const e = env({ LIMITER: { limit: async ({ key }) => (keys.push(key), { success: false }) } });
  for (const r of [await post(e, body([item("idea")])), await del(e, WHO)]) {
    assert.equal(r.status, 429);
    assert.ok(Number(r.headers.get("retry-after")) > 0);
  }
  assert.deepEqual(keys, [sha(WHO), sha(WHO)]);
  assert.equal(rows(e).length, 0);
  assert.equal((await post(env({ LIMITER: undefined }), body([item("idea")]))).status, 500);
});

test("global daily and total caps; resends cost nothing", async () => {
  const e = env({ DAILY_ITEMS: "3" });
  assert.equal((await post(e, body([item("idea", 1), item("idea", 2)]))).status, 200);
  assert.equal((await post(e, body([item("idea", 1), item("idea", 2)]))).status, 200);
  const over = await post(e, body([item("idea", 3), item("idea", 4)], OTHER));
  assert.equal(over.status, 429);
  assert.ok(Number(over.headers.get("retry-after")) > 0);
  assert.equal(rows(e).length, 2);
  assert.equal((await post(e, body([item("idea", 3)]))).status, 200);
  for (const cap of [{ DAILY_BYTES: "100" }, { MAX_TOTAL_BYTES: "100" }]) {
    const small = env(cap);
    assert.equal((await post(small, body([item("idea", 1)]))).status, 429, JSON.stringify(cap));
    assert.equal(rows(small).length, 0);
  }
});

test("STOPPED turns receiving off for good, deleting and export stay", async () => {
  const e = env();
  await post(e, body([item("idea", 1)]));
  e.STOPPED = "1";
  const r = await post(e, body([item("idea", 2)]));
  assert.equal(r.status, 410);
  assert.ok(r.json.message);
  assert.equal(rows(e).length, 1);
  assert.equal((await exp(e)).status, 200);
  assert.equal((await del(e, WHO)).status, 200);
  for (const off of ["", "0", "false"]) assert.equal((await post(env({ STOPPED: off }), body([]))).status, 200);
});

test("cron deletes after 24 months and recounts", async () => {
  const e = env();
  await post(e, body([item("idea", 1), item("idea", 2), item("idea", 3)]));
  const set = e.DB.raw.prepare("UPDATE items SET received = ? WHERE id = ?");
  set.run("2024-12-20T00:00:00.000Z", id(1));
  set.run("2024-12-24T00:00:00.000Z", id(2));
  await worker.scheduled({ scheduledTime: Date.parse("2026-12-22T03:00:00Z") }, e);
  assert.deepEqual(rows(e).map((r) => r.id), [id(2), id(3)]);
  assert.equal(e.DB.raw.prepare("SELECT bytes FROM quota WHERE k='total'").get().bytes, rows(e)[0].size + rows(e)[1].size);
});

test("an internal error says nothing and logs nothing", async (t) => {
  const spies = ["log", "error", "warn", "info", "debug"].map((m) => t.mock.method(console, m, () => {}));
  const e = env({ DB: { prepare: () => { throw new Error("secret detail"); } } });
  const r = await post(e, body([item("idea", 1)]));
  assert.equal(r.status, 500);
  assert.ok(!JSON.stringify(r.json).includes("secret detail"));
  assert.ok(spies.every((s) => s.mock.callCount() === 0));
});
