# Community recipes / Gemeenschapsrecepten

Service recipes shared by AutoCAN owners. AutoCAN can fetch them if you switch on **Community recipes** (default OFF).
A fetched recipe is always imported as **"unconfirmed"**: it never runs by itself, you confirm it, and every run still needs your approval.
Nothing here is tested on your car unless the pack says so.

Recepten van AutoCAN-eigenaars. AutoCAN haalt ze alleen op als jij **Recepten van de gemeenschap** aanzet (standaard UIT). Een opgehaald
recept is altijd **"onbevestigd"**: het draait nooit vanzelf, jij bevestigt het, en elke run vraagt nog jouw akkoord.

## Submit a recipe / Een recept insturen

1. In AutoCAN: Help and settings > **Share what works** > Submit a recipe as a pull request. Pick your own recipes and save the pack (`*.autocan-recipes.json`).
2. Fork the repository on GitHub, put the file in `community/recipes/<make>/` (lowercase, e.g. `community/recipes/alfa-romeo/`).
3. Add it to `community/recipes/index.json`: `{"path": "alfa-romeo/<file>.autocan-recipes.json"}`. Add `"sha256"` (of the file) if you can.
4. Open a pull request and fill in the checklist. The maintainer reviews every recipe and merges it. Nobody gets write access by sending one.

NL:
1. In AutoCAN: Hulp en instellingen > **Deel wat werkt** > Een recept insturen als pull request. Kies je eigen recepten en bewaar het pakket.
2. Fork de repository op GitHub en zet het bestand in `community/recipes/<merk>/` (kleine letters).
3. Voeg het toe aan `community/recipes/index.json` (zie boven).
4. Open een pull request en vul de checklist in. De beheerder bekijkt elk recept en voegt het samen.

## Rules / Regels

- No VIN, serial numbers, key files, other people's work or anything you may not share. GPL-3.0 applies.
- Recipes that touch immobiliser, keys, odometer or similar are refused by AutoCAN's own checks.
- Only your own work. One bad recipe makes AutoCAN reject the whole pack.

## index.json

```json
{"schema": 1, "packs": [{"path": "alfa-romeo/giulia-lampen.autocan-recipes.json", "sha256": "<optional hex sha256 of the file>"}]}
```

Limits: index 256 kB, 1000 packs, a pack 256 kB, 16 MB in total. HTTPS only, from `raw.githubusercontent.com/lewisQ17/autocan/main/community/recipes/`.
