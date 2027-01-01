# Contributing to AutoCAN

Thanks for helping. AutoCAN is a local car diagnosis / CAN tool (Python + aiohttp, a small Rust module, a Preact/htm web UI). It is
licensed GPL-3.0-or-later; by contributing you agree your contribution is licensed the same way.

**Most wanted: testing on a real car.** Everything so far was built against a simulated car. If you try it, please open an issue with
car make/model/year, adapter, what worked and what did not. Read-only use first; see the safety section of the README.

## Setup

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -c constraints.txt -e '.[dev]'
pip install ./native            # Rust module (needs rustup/cargo)
python -m pytest -q tests/<area>   # run the area you touched; the full suite takes a long time
python tests/i18n/check_catalogs.py
```

Developer docs: `docs/DEVELOPERS.md`, architecture: `docs/ARCHITECTURE.md`.

## Rules

- **Strings**: every new UI string uses `t('Dutch text')` and gets an English entry in `autocan/web/i18n/en/<area>.json` (see
  `docs/I18N.md`). `check_catalogs.py` must report OK.
- **Safety**: nothing may send a write service or free CAN frame without the existing policy gates. Do not add features that run while driving.
- **Honesty**: do not show a made-up value when the car did not answer; show "unknown". Mark untested things as untested.
- **Data and code from elsewhere**: only add it when its licence is compatible with GPL-3.0, and list it in `THIRD_PARTY.md`. Do not copy
  from AlfaOBD, Multiecuscan or other closed tools.
- Add or update tests with your change. Keep pull requests small and focused.
- Be kind: see `CODE_OF_CONDUCT.md`. Security issues: see `SECURITY.md`.

## Where to start

These need little knowledge of the rest and have a clear end:

- **Translate**: make `autocan/web/i18n/<code>/` (docs/I18N.md) and run `autocan talen <code>`; it lists what is missing or wrong.
- **Try it on your computer**: Windows and Linux are tested least. Say what the start file or the package did.
- **A text that reads badly**: a fault code, or a word in the glossary that a driver does not know.
- **A decoder for your vehicle**: a DBC file, or a plug-in (docs/PLUGINS.md).
- **An example in the script help** (`web/js/screens/script/help.js`): a test feeds every example to the real language.

Labels: `good first issue` (small and explained), `help wanted` (nobody is on it), `real car` (needs somebody with that car), `safety` (touches what
can reach the car: two people read it), `approved` (shared result, checked by a person). Bigger things are in [ROADMAP.md](ROADMAP.md), who decides
is in [GOVERNANCE.md](GOVERNANCE.md).

## Sign your work

Every commit message ends with `Signed-off-by: Name <address>` (git adds it with the option `--signoff`). With it you state the
[Developer Certificate of Origin](https://developercertificate.org): you wrote it, or you may pass it on under this licence. An address made by GitHub
(`...@users.noreply.github.com`) is fine. Text or code made with an AI program is allowed when you read it, understand it and stand behind it.

## Pull requests

Fork, branch from `main`, open a PR. Add a line to *Unreleased* in [CHANGELOG.md](CHANGELOG.md) when a user notices the change. A new address under
`/api/`: run `python -m autocan.v9.program.routedoc > docs/API-ROUTES.md`. CI (GitHub-hosted) runs the tests and a secret scan. Releases are built from `v*` tags by
`.github/workflows/release.yml` (unsigned builds).

---

## Nederlands

AutoCAN is open source onder GPL-3.0-or-later; met je bijdrage ga je akkoord dat die onder dezelfde licentie valt.

- **Het meest gezocht: testen op een echte auto.** Tot nu toe is alles op een nagebootste auto getest. Open een issue met merk, model,
  bouwjaar, stekker en wat wel en niet werkte. Begin alleen-lezen.
- **Opzetten**: zie het blok hierboven (`pip install -c constraints.txt -e '.[dev]'`, `pip install ./native`, `pytest` op het deel dat je aanpakt).
- **Teksten**: elke nieuwe tekst in de UI via `t('Nederlandse tekst')` plus een Engelse regel in `autocan/web/i18n/en/<onderdeel>.json`
  (zie `docs/I18N.md`); `python tests/i18n/check_catalogs.py` moet OK geven.
- **Veiligheid**: schrijven naar de auto blijft achter de bestaande schakelaars. Niets dat tijdens het rijden werkt.
- **Eerlijkheid**: geen verzonnen waarde als de auto niet antwoordt; toon "onbekend".
- **Gegevens van elders**: alleen met een GPL-3.0-compatibele licentie, en noteer ze in `THIRD_PARTY.md`.
- **Beginnen**: vertalen, proberen op Windows of Linux, een tekst die slecht leest, een DBC-bestand of plug-in voor jouw voertuig. Zie *Where to
  start* hierboven.
- **Ondertekenen**: de regel `Signed-off-by` onder je commit zegt dat je de bijdrage mag geven (Developer Certificate of Origin).
- Kleine, gerichte pull requests met tests. Gedrag: zie `CODE_OF_CONDUCT.md`. Beveiligingsproblemen: zie `SECURITY.md`.

## Help without writing code

In AutoCAN, open *Share what works*. It makes a GitHub post of what works on your car, what is still locked, and anything you made: learned
settings, recipes, scripts, car packs, DBC files, checksums and flash methods. You read it and post it; a person approves it before other
users get it. What is in it and what never is: [docs/CONTRIBUTIONS.md](docs/CONTRIBUTIONS.md).
