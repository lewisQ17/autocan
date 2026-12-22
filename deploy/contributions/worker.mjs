// Receiver for AutoCAN contributions ("Help mee"): one Worker + D1. Contract: docs/CONTRIBUTIONS.md.
// Deliberately no logging anywhere and no CORS headers: the sender is AutoCAN's backend, not a web page.
import { problem } from "./validate.mjs";

const MAX_BODY = 256 * 1024;
const MAX_ITEMS = 50;
const PAGE_BYTES = 3 * 1024 * 1024; // one export page stays far below the Worker's memory limit
const ROW_OVERHEAD = 300; // hash, id, dates and index entries, counted against the byte caps
const KEEP_MONTHS = 24;

const reply = (status, body, headers = {}) =>
  new Response(typeof body === "string" ? body : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store", ...headers },
  });
const fail = (status, message, headers) => reply(status, { message }, headers);
const slowDown = (seconds, message) => fail(429, message, { "retry-after": String(seconds) });

const digest = async (s) => new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)));
const sha256 = async (s) => [...(await digest(s))].map((b) => b.toString(16).padStart(2, "0")).join("");

/** Constant time: both sides are hashed, so neither length nor the first wrong byte shows in the timing. */
async function authorised(request, secret) {
  if (!secret) return false;
  const [a, b] = await Promise.all([digest(request.headers.get("authorization") ?? ""), digest(`Bearer ${secret}`)]);
  return a.reduce((diff, byte, i) => diff | (byte ^ b[i]), 0) === 0;
}

/** The body, or null as soon as it passes the limit. Content-Length is the sender's claim and is never read. */
async function readBody(request) {
  const reader = request.body?.getReader();
  if (!reader) return new Uint8Array();
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_BODY) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const out = new Uint8Array(size);
  let at = 0;
  for (const chunk of chunks) {
    out.set(chunk, at);
    at += chunk.byteLength;
  }
  return out;
}

const WHO = /^[0-9a-f]{64}$/;
const limited = async (env, hash) => !(await env.LIMITER.limit({ key: hash })).success;

function envelope(raw) {
  try {
    const e = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(raw));
    const ok = e !== null && typeof e === "object" && Object.keys(e).sort().join() === "contributor,items,schema" &&
      e.schema === 1 && typeof e.contributor === "string" && WHO.test(e.contributor) &&
      Array.isArray(e.items) && e.items.length <= MAX_ITEMS;
    return ok ? e : null;
  } catch {
    return null;
  }
}

async function receive(request, env) {
  if (!["", "0", "false"].includes(String(env.STOPPED ?? ""))) {
    return fail(410, env.STOPPED_MESSAGE || "This receiver has stopped for good. Nothing was stored.");
  }
  if (!/^application\/json\b/i.test(request.headers.get("content-type") ?? "")) return fail(400, "send application/json");
  const raw = await readBody(request);
  if (raw === null) return fail(413, "too big");
  const sent = envelope(raw);
  if (!sent) return fail(400, "bad envelope");
  const who = await sha256(sent.contributor);
  if (await limited(env, who)) return slowDown(60, "slow down");

  const now = new Date().toISOString();
  const accepted = new Set();
  const rejected = [];
  const good = new Map();
  for (const item of sent.items) {
    const reason = problem(item);
    if (reason) {
      const id = typeof item?.id === "string" && /^[0-9a-f]{32}$/.test(item.id) ? item.id : "";
      rejected.push({ id, reason });
    } else {
      accepted.add(item.id);
      if (!good.has(item.id)) good.set(item.id, JSON.stringify(item));
    }
  }
  if (good.size) {
    // ids already stored (by anyone) are answered like new ones and cost no writes: nothing to overwrite or to learn
    const known = await env.DB.prepare(`SELECT id FROM items WHERE id IN (${Array(good.size).fill("?").join()})`)
      .bind(...good.keys()).all();
    for (const row of known.results) good.delete(row.id);
  }
  if (good.size) {
    const fresh = [...good].map(([id, body]) => [id, body, new TextEncoder().encode(body).length + ROW_OVERHEAD]);
    const size = fresh.reduce((sum, row) => sum + row[2], 0);
    const total = await env.DB.prepare("SELECT bytes FROM quota WHERE k = 'total'").first();
    if (total.bytes + size > Number(env.MAX_TOTAL_BYTES || 400 * 1024 * 1024)) return slowDown(86400, "the receiver is full");
    // reserve today's share in one statement, so parallel requests cannot pass the cap together
    const maxN = Number(env.DAILY_ITEMS || 1000);
    const maxBytes = Number(env.DAILY_BYTES || 10 * 1024 * 1024);
    const reserved = await env.DB.prepare(
      "INSERT INTO quota (k, n, bytes) SELECT ?, ?, ? WHERE ? <= ? AND ? <= ? " +
        "ON CONFLICT (k) DO UPDATE SET n = n + ?, bytes = bytes + ? WHERE n + ? <= ? AND bytes + ? <= ? RETURNING n",
    ).bind(now.slice(0, 10), fresh.length, size, fresh.length, maxN, size, maxBytes,
      fresh.length, size, fresh.length, maxN, size, maxBytes).first();
    if (!reserved) {
      return slowDown(86400 - (Math.floor(Date.now() / 1000) % 86400), "daily limit reached, try again tomorrow");
    }
    const insert = env.DB.prepare(
      "INSERT INTO items (id, contributor, received, size, body) VALUES (?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
    );
    await env.DB.batch([
      ...fresh.map(([id, body, bytes]) => insert.bind(id, who, now, bytes, body)),
      env.DB.prepare("UPDATE quota SET bytes = bytes + ? WHERE k = 'total'").bind(size),
    ]);
  }
  return reply(200, { accepted: [...accepted], rejected });
}

async function forget(request, env) {
  const contributor = request.headers.get("x-contributor") ?? "";
  if (!WHO.test(contributor)) return fail(400, "X-Contributor must be 64 lowercase hex characters");
  const who = await sha256(contributor);
  if (await limited(env, who)) return slowDown(60, "slow down");
  const { n } = await env.DB.prepare("SELECT COUNT(*) AS n FROM items WHERE contributor = ?").bind(who).first();
  if (n) {
    await env.DB.batch([
      env.DB.prepare(
        "UPDATE quota SET bytes = bytes - (SELECT COALESCE(SUM(size), 0) FROM items WHERE contributor = ?) WHERE k = 'total'",
      ).bind(who),
      env.DB.prepare("DELETE FROM items WHERE contributor = ?").bind(who),
    ]);
  }
  return reply(200, { deleted: n });
}

async function exportItems(request, env, query) {
  if (!(await authorised(request, env.EXPORT_TOKEN))) return fail(401, "unauthorised");
  const after = query.get("after") ?? "0";
  const limit = query.get("limit") ?? "100";
  if (!/^\d{1,15}$/.test(after) || !/^\d{1,3}$/.test(limit) || Number(limit) < 1 || Number(limit) > 500) {
    return fail(400, "after is a number, limit is 1..500");
  }
  const sizes = (await env.DB.prepare("SELECT seq, size FROM items WHERE seq > ? ORDER BY seq LIMIT ?")
    .bind(Number(after), Number(limit) + 1).all()).results;
  let take = 0;
  for (let used = 0; take < Math.min(sizes.length, Number(limit)); take++) {
    used += sizes[take].size;
    if (take && used > PAGE_BYTES) break;
  }
  if (!take) return reply(200, { items: [], next: null });
  const last = sizes[take - 1].seq;
  const rows = (await env.DB.prepare(
    "SELECT seq, received, contributor, body FROM items WHERE seq > ? AND seq <= ? ORDER BY seq",
  ).bind(Number(after), last).all()).results;
  // the stored JSON is spliced in as it is (it has exactly the item keys), which saves CPU time
  const items = rows.map((r) =>
    `{"seq":${r.seq},"received":${JSON.stringify(r.received)},"contributor":"${r.contributor.slice(0, 12)}",${r.body.slice(1)}`);
  return reply(200, `{"items":[${items.join(",")}],"next":${take < sizes.length ? last : null}}`);
}

export default {
  async fetch(request, env) {
    try {
      const url = new URL(request.url);
      const route = `${request.method} ${url.pathname}`;
      if (route === "GET /health") return reply(200, { ok: true });
      if (route === "POST /v1/contributions") return await receive(request, env);
      if (route === "DELETE /v1/contributions") return await forget(request, env);
      if (route === "GET /v1/export") return await exportItems(request, env, url.searchParams);
      return fail(404, "not found");
    } catch {
      return fail(500, "internal error"); // no details, no log: an error message could quote the body
    }
  },

  async scheduled(controller, env) {
    const cutoff = new Date(controller.scheduledTime);
    const today = cutoff.toISOString().slice(0, 10);
    cutoff.setUTCMonth(cutoff.getUTCMonth() - KEEP_MONTHS);
    await env.DB.batch([
      env.DB.prepare("DELETE FROM items WHERE received < ?").bind(cutoff.toISOString()),
      env.DB.prepare("DELETE FROM quota WHERE k < ?").bind(today), // old day rows; 'total' sorts after every date
      env.DB.prepare("UPDATE quota SET bytes = (SELECT COALESCE(SUM(size), 0) FROM items) WHERE k = 'total'"),
    ]);
  },
};
