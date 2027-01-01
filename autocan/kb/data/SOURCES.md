# Bronnen en licenties van de kennisbank (autocan/kb)

## Generieke storingscodes (SAE J2012)

| Bestand | Bron | Licentie |
|---|---|---|
| `dtc_generic.json` | Engelse titels uit het `generic_codes`-deel van [Wal33D/dtc-database](https://github.com/Wal33D/dtc-database) (`data/dtc_codes.db`, `is_generic = 1`, locale `en`) | MIT, © 2024 Wal33D (Waleed Judah) |

- Er zijn 9415 generieke codes in de bron; 73 daarvan liggen in fabrikant-reservaten (P1xxx, P30xx-P33xx, B1/B2, C1/C2, U1/U2) en worden **niet** meegeleverd. Er blijven 9342 standaardcodes over.
- De Nederlandse titel (`title_nl`) is automatisch gegenereerd door `build_dtc_nl.py` (woordenlijst in `nl_glossary.py`) en in de app als zodanig gemarkeerd. Zo opnieuw bouwen: `python autocan/kb/data/build_dtc_nl.py <json-met-[code, titel]-paren> --report`.
- Voor ~190 veelvoorkomende codes staat er handgeschreven Nederlands in `autocan/kb/dtc_curated.py` (titel, uitleg, oorzaken, ernst). Dat is algemene reparatiekennis, niet gekopieerd uit een databank.
- Bekeken en niet gebruikt: `mytrile/obd-trouble-codes` (MIT, maar ~3000 codes waarvan het merendeel Ford-specifiek en slechts 483 generieke P0-codes) en `python-OBD` `codes.py` (GPL; vermeden omdat er een MIT-bron bestaat).
- Fabrikant-specifieke codes krijgen bewust geen verzonnen betekenis (zie `dtc.describe`).

## PID's (mode 01)

- Byte-lengtes en formules: Wikipedia "OBD-II PIDs" (<https://en.wikipedia.org/wiki/OBD-II_PIDs>, CC BY-SA; alleen feiten overgenomen) die SAE J1979 / J1979-DA volgt.
- PID's 0x64-0xC8 (diesel, turbo, multi-sensor, WWH-OBD) zijn slechts gedeeltelijk publiek gedocumenteerd. Waar de indeling niet openbaar is, geeft `pids.decode` de ruwe bytes terug in plaats van een verzonnen formule, en staat `PidDef.length_certain = False`.

## UDS / VIN / OBD-referentie

- Dienst-ID's, NRC's, DID's F180-F19F en de DTC-statusbits: ISO 14229-1 (Annex A en C) zoals samengevat in Wikipedia "Unified Diagnostic Services" en <https://uds.readthedocs.io>. De lijst van fouttype-bytes (FTB) volgt ISO 14229-1 Annex D / SAE J2012-DA; die norm is betaald, de lijst is een samenvatting van de gangbare waarden.
- VIN: ISO 3779/3780 en 49 CFR 565 (controlecijfer, modeljaar-teken, regel voor positie 7). De WMI-lijst bevat enkel gangbare toewijzingen; een onbekende WMI geeft land en regio maar geen merk.
- Protocollen (ELM327 AT SP-nummers 0-C): ELM327-datasheet (Elm Electronics). Mode 6 OBDMID's: gegroepeerd volgens SAE J1979-DA (betaald); de O2-sensormonitors 0x01-0x08 volgen Wikipedia, de rest is een beste samenvatting.

## Richtwaarden en "wat dit niet betekent" (rol C, 2026-11)
- `kb/ranges.py`: alle getallen komen uit teksten die al in de kb staan (`_pid_texts.py`: SAE J1979-uitleg na Wikipedia "OBD-II PIDs"; `advice.py`: drempels met bronvermelding; woordenlijst "Accu"). Het zijn richtwaarden voor een gezonde benzineauto, geen fabrieksgrenzen. Een uitspraak bestaat alleen met een gedocumenteerd bereik en een bekende situatie (motor draait/warm/stationair), anders "onbekend". Niets hiervan is op een echte auto getest.
- `kb/not_meaning.py`: algemene werkplaatskennis, door AutoCAN geschreven, zonder fabrieksbron. Bevat nooit een diagnose, geen onderdeel om te vervangen en geen veiligheidsbelofte.
- DPF/regeneratie: algemene uitleg; welke PID's een Giulia 2.2 daarvoor echt antwoordt is niet geverifieerd (docs/research/wishes.md sectie 10) en er worden dus geen waarden verzonnen.

## Klacht zoeken, stap voor stap uitzoeken, modelkennis (V9, 2027-01)
- `symptom_index.json.gz`: omgekeerde index van klacht naar code, gebouwd door `build_symptoms.py` uit het OBDex-pakket (zie `autocan/vehicles/data/SOURCES.md`). De Nederlandse klachten en zoekwoorden staan in `kb/symptoms.py` en zijn zelf geschreven.
- `kb/flows/*.json`: zelf geschreven zoektochten met algemene werkplaatskennis. De getallen zijn vuistregels, geen fabrieksgrenzen.
- `model_<merk>.json` (behalve `model_giorgio.json`): alleen feiten (hoeveelheid, norm, interval, handeling) uit openbare handleidingen en werkplaatskaarten, in eigen woorden. Elk gegeven noemt zijn bron met adres. Opgezocht op 2026-12-31 en 2027-01-01. Geen tekst of tekening overgenomen. BMW, Mercedes, Ford en Volvo ontbreken: er was geen leesbare openbare bron.
- `adas.json`: zelf geschreven lijst, algemene werkplaatskennis.
- Keuring per land (`autocan/v9/knowledge/inspection.py`): Richtlijn 2014/45/EU, APK-handboek van de RDW, StVZO bijlage VIIIa, MOT inspection manual (Open Government Licence v3.0), EPA420-R-01-015 (publiek domein). Voor België vonden we geen officiële bladzijde over het uitlezen.
- Terugroepacties worden niet meegeleverd maar op verzoek opgehaald: open data van de RDW (publiek domein) en NHTSA (publiek domein). Het weekrapport van de EU Safety Gate kan als bestand geladen worden.
