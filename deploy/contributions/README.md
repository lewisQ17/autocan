# Contribution receiver

One Cloudflare Worker with a D1 database that takes the opt-in contributions of AutoCAN users.
The protocol and the privacy promises are in [docs/CONTRIBUTIONS.md](../../docs/CONTRIBUTIONS.md). No dependencies, no admin page.

## Deploy (once)

You need a Cloudflare account (the free plan is enough) and Node 22 or newer. Run these in this folder.

```sh
cp wrangler.toml.example wrangler.toml        # ignored by git
npx wrangler login
npx wrangler d1 create autocan-contributions --jurisdiction eu   # leave --jurisdiction out if you do not need EU storage
```

Fill in `wrangler.toml`:

| Value | Where to find it |
|---|---|
| `database_id` | printed by `wrangler d1 create` (later: `npx wrangler d1 list`) |
| `namespace_id` | you choose it: any positive integer no other rate limiter in your account uses |

```sh
npx wrangler d1 execute autocan-contributions --remote --file schema.sql
npx wrangler deploy                           # prints the address of the receiver (https://...workers.dev)
TOKEN=$(openssl rand -hex 32)                 # the export token
printf %s "$TOKEN" | npx wrangler secret put EXPORT_TOKEN
echo "$TOKEN"                                 # store it in your password manager, then: unset TOKEN
curl https://<the address>/health             # {"ok":true}
```

## Read what came in

On your own computer, from the repository root:

```sh
export AUTOCAN_CONTRIB_URL=https://<the address>              # not needed for the address AutoCAN itself uses
export AUTOCAN_EXPORT_TOKEN_CMD='<command that prints the token>'   # e.g. your keychain; or AUTOCAN_EXPORT_TOKEN
python scripts/inzendingen.py bijwerken       # pull, knowledge per car, overview page
python scripts/inzendingen.py goedkeuren <id> # a recipe or building block for everybody
```

## Stop for good

Set `STOPPED = "1"` in `wrangler.toml` and `npx wrangler deploy`. New contributions get 410; deleting and export keep working.

## Limits and costs

On the free plan nothing is billed: when a limit is reached, requests fail until it resets. Per account: 100,000 Worker
requests a day, 10 ms CPU per request, D1 500 MB per database, 100,000 rows written and 5 million rows read a day
([Workers limits](https://developers.cloudflare.com/workers/platform/limits/),
[D1 limits](https://developers.cloudflare.com/d1/platform/limits/), [D1 pricing](https://developers.cloudflare.com/d1/platform/pricing/)).
The variables in `wrangler.toml` keep this receiver well below that: 1,000 new items or 10 MiB a day, 400 MiB stored.
The rate limiter (20 requests a minute per sender) is
[approximate and per Cloudflare location](https://developers.cloudflare.com/workers/runtime-apis/bindings/rate-limit/),
so the daily limit in the database is the one that counts.

## Privacy settings to keep

- Leave observability off, and add no Logpush job or Tail Worker: they would keep request headers and the sender's country.
- `wrangler tail` and the dashboard's live logs show those headers while you watch. Do not use them on this Worker.
- Behind a domain of your own, the zone's analytics and security features see visitor addresses; the `workers.dev` address avoids adding that.

Tests (no account, no network): `node --test tests/v7_contributions/worker.test.mjs` from the repository root.
