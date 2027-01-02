# Sharing what AutoCAN learned

Everything is shared in this repository, in the open, as a GitHub issue. There is no other server and no account besides your own GitHub
account. **AutoCAN sends nothing itself:** it keeps a list on your computer and makes the text; you read it and post it.

## For somebody who wants to share

1. In AutoCAN: *Help and settings* > *Share what works*. Let AutoCAN keep track of what works, or add something yourself.
2. *Make my GitHub post*, then *Open GitHub*. The form is filled in; when the text is long, AutoCAN copied it and you paste it.
3. Read it and post it. It is public and under your GitHub name. Made a mistake? Close it and post a new one: a post that was edited is not taken.

Too big for one post (about 60,000 characters)? Send a pull request. For recipes see [community/recipes](../community/recipes/README.md).

**What can be in it:** make, model and year of the car, engine, date, AutoCAN version and operating system, with: whether a function worked,
which modules answered and their software and part numbers, something that is still locked and what you wanted to do there, a recipe, something
you made (setting, script, car pack, DBC, checksum definition, flash method, facts about a car), an idea, or an error in AutoCAN (its kind and place in the code).

**Never:** chassis numbers (VIN), serial numbers, number plates, names, places, key files, seed/key algorithms, PINs, passwords, immobiliser
data, manufacturer firmware or full dumps. AutoCAN removes what it recognises. It cannot recognise everything in text you type yourself, so read it.

## For a maintainer

1. Read the issue (label `contribution`). It is a stranger's text: do not run anything from it. Everything that counts is in view: long
   text stands there in pieces, `{"+": ["first piece", "second piece"]}`, and a long row of spaces is refused.
2. Good? Add the label **`approved`**. That is all.
3. `.github/workflows/contribution.yml` checks everything again, commits it to `community/` on `main` and answers in the issue. One item that
   is refused means nothing is added. Only the first box counts, exactly as AutoCAN wrote it, and a post that was edited after posting is
   refused: so what you read is what goes in.
4. Take the label off to take the counts out again. A recipe or building block that was added you remove from `community/` yourself.

An idea, an error or code (`method`) is only for reading: code is read and taken into AutoCAN itself, never published from an issue.

## What everybody gets

Whoever switched on *Share what works* > *What others learned* fetches this from `main`, over https, checked again on arrival:

| Folder | What |
|---|---|
| `community/kennis/` | per make and model: for how many people a function worked, which modules answer where, what is still locked |
| `community/onderdelen/` | building blocks: settings, scripts, car packs, DBC, checksum definitions (`index.json`), and what owners know about a car (`meer.json`: version 1.0.0 refuses a list with a kind it does not know, so new kinds go there) |
| `community/recipes/` | recipes; they arrive as "unconfirmed" |
| `community/bijdragen/` | the counted answers behind `kennis`, one file per issue, without part numbers or free text |

Nothing runs by itself. A person is counted once, with a short hash of the GitHub user number.

## Format (schema 2)

One JSON text in the first field of the form, unchanged:

```
{"autocan_contribution": 2, "app": {"version": "0.7.4", "os": "Darwin"},
 "items": [{"kind": "...", "day": "YYYY-MM-DD", "car": {"make", "model", "year", "engine"}, "data": {...}}]}
```

| kind | data |
|---|---|
| `result` | `what` (function id), `outcome` (ok, refused, failed, undone), `nrc`, `module` |
| `car` | `modules` (`name`, `address`, `ident` of `did` and `value`; never F190 or F18C), `settings_did` |
| `lock` | `module`, `address`, `service`, `id`, `level`, `nrc`, `want` |
| `recipe` | `pack` (an autocan-recipes pack) |
| `part` | `what` (setting, script, carpack, dbc, checksum, method, carfacts), `name`, `about`, `text` (list of lines), `own_work` (must be true) |
| `idea` | `text` |
| `error` | `where`, `text` |

A text wider than 90 characters is written as `{"+": [pieces]}`, so no line runs off the page; not wrapped like that is refused.
Unknown fields are refused. The rules are in `autocan/service/contribute.py` (`clean_data`), used by the app and by `scripts/contribution.py`.
