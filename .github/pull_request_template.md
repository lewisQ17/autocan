## What changes / Wat verandert er

<!-- Short description. / Korte omschrijving. -->

## Checklist

- [ ] No VIN (masked or not), serial numbers, MAC/IP addresses, home paths or names anywhere in the change. / Geen chassisnummer, serienummers, MAC/IP-adressen, persoonlijke paden of namen.
- [ ] Tests run for what I touched (`.venv/bin/python -m pytest -q <paths>`) and they pass. / Tests gedraaid en groen.
- [ ] New UI text goes through `t('Nederlands')` with an English entry (`python tests/i18n/check_catalogs.py` is OK). / Nieuwe tekst via `t()` met Engelse vertaling.
- [ ] Recipe pack only: made with AutoCAN (Deel recepten), placed in `community/recipes/<make>/`, listed in `community/recipes/index.json`, my own work. / Alleen bij een receptenpakket.
- [ ] I did not include own tunes, recordings, key files or plug-ins. / Geen eigen tunes, opnames, sleutelbestanden of plug-ins.
- [ ] I agree that my contribution is licensed GPL-3.0. / Mijn bijdrage valt onder GPL-3.0.
