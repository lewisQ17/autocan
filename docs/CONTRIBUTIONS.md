# Contract: contributions ("Help mee"), schema 1

Client = AutoCAN on someone's computer. Receiver = one small Cloudflare Worker + D1. Only people who said yes ever send.

POST /v1/contributions   (application/json, body <= 256 KiB, <= 50 items)
{ "schema": 1, "contributor": "<64 lowercase hex, random, made by the client>",
  "items": [ { "id": "<32 lowercase hex>", "kind": "result|recipe|car|part|lock|idea|error", "day": "YYYY-MM-DD",
               "app": {"version": "0.7.2", "os": "Darwin"},
               "car": {"make": "Alfa Romeo", "model": "Giulia", "year": "2024", "engine": ""},   (strings, may be empty)
               "data": { ... } } ] }
data per kind (unknown keys = item rejected):
  result: {"what": "<recipe or function id, [a-z0-9_.-]{1,80}>", "outcome": "ok|refused|failed|undone", "nrc": "" or 2 hex, "module": "<text <= 60>"}
  recipe: {"pack": {autocan-recipes pack, <= 128 KiB as JSON}}
  car:    {"modules": [{"name": "<=60", "address": "<=12", "ident": [{"did": "0xF187", "value": "<=80"}]}], "settings_did": "" or "0x2F10"}  (<= 60 modules, <= 30 ident; 0xF190 and 0xF18C never)
  part:   {"what": "setting|script|carpack|dbc|checksum|method", "name": "<=80", "about": "<=1000", "text": "<= 128 KiB, the file itself", "own_work": true}
          (own_work must be true: the sender made it, or may share it under GPL-3.0-or-later)
  lock:   {"module": "<=60", "address": "<=12", "service": "" or "0x27", "id": "" or "0xXXXX", "level": "" or "0x01", "nrc": "" or 2 hex, "want": "<=1000"}
          (what somebody could not do yet, and why the module refused; never a seed, key, PIN or password)
  idea:   {"text": "<= 2000"}
  error:  {"where": "<= 120", "text": "<= 4000"}
200 {"accepted": [ids], "rejected": [{"id", "reason"}]}. Same id again = accepted, stored once.
400 bad envelope, 413 too big, 429 slow down (Retry-After), 410 {"message"} = receiver stopped for good.

DELETE /v1/contributions   header X-Contributor: <the 64 hex>   -> 200 {"deleted": n}   (right to be forgotten)
GET /v1/export?after=<seq>&limit=<1..500>  Authorization: Bearer <EXPORT_TOKEN>
   -> 200 {"items": [{"seq", "received", "contributor": "<first 12 hex of the hash>", ...item}], "next": <seq or null>}
GET /health -> 200 {"ok": true}

The receiver stores SHA-256(contributor), never the value itself; never an IP address, user agent or country, also not in logs.
A 17-character VIN anywhere in an item (plain or as hex of its ASCII) = item rejected: a second safety net behind the client's redaction.

A `part` is text for a person to read. Nothing in this system ever runs, imports or installs it: not the receiver, not the inbox tool.
Key files, seed/key algorithms, PINs, passwords, immobiliser data, manufacturer firmware and full dumps are not accepted in any kind.

## Details the receiver enforces

- Every key shown above is required, in the envelope, the item and `data`; any other key is refused. `car`, `module`, `nrc` and similar strings may be empty.
- Limits not shown above: `app.version` and `app.os` 40 characters, each `car` string 80. Limits count characters; the two 128 KiB limits count UTF-8 bytes. An item may be nested 20 levels deep.
- A recipe pack has exactly `format`, `schema`, `author` (<= 80), `created` (<= 30) and `recipes` (1..50 of `{sha256, status, recipe}`). The receiver does not judge the recipe itself; the inbox tool runs AutoCAN's import checks on it.
- A rejected item whose `id` is unusable is reported with `"id": ""`.
- An id that is already stored is reported as accepted whoever stored it, so nothing can be overwritten or probed.
- 429 also means: today's limit for all senders together is reached, or the receiver is full. `Retry-After` says how long to wait.
- 410 is only answered to `POST`. Deleting and exporting keep working after the receiver has stopped.
- Export: `after` defaults to 0 and `limit` to 100. A page may hold fewer items than `limit` even when more follow; go on until `next` is null. Wrong or missing token: 401, also when no token is configured.
- A `part` whose name or text defines a `security_key` function or holds a PEM private key is refused. That catches the obvious mistake, no more: a person still reads everything.

## The way back to everybody

1. `python scripts/inzendingen.py bijwerken` pulls everything and writes the summary per car to `community/kennis/index.json`.
2. `goedkeuren <id>` puts a recipe in `community/recipes/` or a building block (learned setting, script, car pack, DBC, checksum definition) in
   `community/onderdelen/`. Code (`method`) is never published this way: it is read and taken into AutoCAN itself.
3. The maintainer looks at the change, commits it and merges it to `main`.
4. AutoCAN fetches it for whoever switched on *Share what works* > *What others learned* (`autocan/service/knowledge.py`): https from this
   repository only, checked again on arrival. It is information. A recipe stays "unconfirmed" and nothing runs by itself.

## Privacy, in plain words

Nothing is sent unless you say yes.

**What is sent:** what you chose to share, with the make, model, year and engine of the car, the AutoCAN version, your operating system and the date. That can be: whether a function worked, a recipe of your own, which modules your car has with their software and part numbers, something you made (a setting, script, DBC file and so on), something that is still locked and what you wanted to do there, an idea, or an error in AutoCAN itself (the kind of error and the place in the code, not its message). With automatic help switched on, everything waits half an hour in a list where you can read and remove it. A random number made on your computer ties your contributions together; it says nothing about who you are.

**What other users see:** a summary per make and model: how many people a function worked for, which modules answer at which address,
where the settings block sits and what is still locked. Never who sent it, never your part numbers, and none of your own words. A recipe or
building block you sent is published as it is, once the maintainer has read and approved it.

**What is never accepted:** chassis numbers (VIN), serial numbers, number plates, locations, key files, seed/key algorithms, PINs, passwords, immobiliser data, manufacturer firmware and full memory dumps. Text you type yourself (an idea, a wish, a file you attach, the author name of a recipe) is sent as written, apart from what AutoCAN can recognise and remove: do not put personal details in it.

**What the receiver keeps about you:** only a fingerprint (SHA-256) of the random number. It does not store or log your IP address, browser or country. It runs on Cloudflare, which necessarily sees your IP address to deliver the request.

**How long:** 24 months, then it is deleted automatically. Cloudflare's own database recovery can hold deleted data for up to 30 days more (7 days on the free plan). The maintainer reads contributions from a copy on their own computer; that copy drops items older than 24 months and, at each full refresh, what you deleted. A recipe or part that was published in this repository stays there, under GPL-3.0-or-later.

**Deleting:** *Share what works* > *Erase everything I sent* deletes it at the receiver and on your computer. AutoCAN keeps the number it needs for that in `contribute.json` in its data folder; without that file your contributions cannot be found.

**Contact:** open an issue in this GitHub repository. Issues are public, so never post your number or other personal details there.

