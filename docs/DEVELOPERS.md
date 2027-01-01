# Voor ontwikkelaars

Dit document is voor wie aan AutoCAN werkt of het test. Gewone gebruikers hebben het niet nodig: zij beginnen bij [START.md](START.md).

## Nagebootste auto's zijn een testinstrument

AutoCAN **nabootst niets voor zijn gebruikers**. Er is geen demo-auto en geen simulator in het gewone gebruik. De nagebootste auto's in
`autocan/sim/` bestaan alleen omdat er bij het testen geen echte auto in de buurt is. Daarom:

- Een gewone gebruiker ziet nergens een simulator: niet op het verbindscherm, niet in de eerste-keer-stappen, de rondleiding, de
  hulp, de statusbalk of de README-delen voor gebruikers.
- Eén veld bepaalt dat: `state.dev_tools` (in `GET /api/state`, `Session.dev_tools`). Het is **aan** als de app start met `--sim` of
  `--sim-auto NAAM`, als de omgevingsvariabele `AUTOCAN_DEV=1` staat, of in de demo-server van de UI (`?mock=1`; `?mock=1&dev=0`
  toont de app zoals een gewone gebruiker hem ziet). Het verbindscherm en `GET /api/discover` respecteren het veld: zonder
  `dev_tools` ontbreken de simulator en de lokale emulators in de lijst.
- `POST /api/connect` met `kind: "simulator"` blijft werken, zodat tests de nagebootste auto's rechtstreeks kunnen gebruiken.
- Een verbonden nagebootste auto wordt overal als simulatie gemarkeerd (`state.demo`, *Simulatie* in de statusbalk, de demo-melding op schermen).

## De nagebootste auto's gebruiken

Start met `--sim` (of zet `AUTOCAN_DEV=1` en kies de auto op het verbindscherm). Dat is een virtuele Alfa
Romeo Giulia met een rijcyclus, foutcodes (P0420, P0300, …), 8 modules en echt CAN-verkeer op 3 bussen. Met `--sim` staan
alle scenario's aan (achteruit, spiegels, een proxi-blok om te coderen); `--sim-sgw present` simuleert een Security Gateway. Met `--sim-parked` blijft de virtuele auto stilstaan met contact aan en motor uit: zo kun je **Functies > Aanzetten** van begin tot eind proberen (zet bij Instellingen schrijven aan en leg de Security Gateway vast, of start met `--sim-sgw bypass` en kies Bypass-kabel).
Op de simulator is er geen echte knop: `POST /api/sim/press` drukt de linkerspiegelknop in. De proxi staat in de simulator niet in F100–F1FF maar rond 5000–5EFF (hangt af van de seed); bij *DID zoeken* staat daar een voorinstelling voor. De app toont overal *Demo* zolang je met de simulator verbonden bent.

De simulator kan ook als echte adapter in het netwerk spelen, handig om andere OBD-apps of SavvyCAN te testen:

```bash
.venv/bin/python -m autocan.sim --elm-tcp 35000 --gvret-tcp 2323
```

Verbind daarna in AutoCAN met *ELM327 via WiFi* op `127.0.0.1:35000` of *GVRET* op `127.0.0.1:2323`.



Andere nagebootste auto's: `--sim-auto golf|corolla|focus|ev|oude|x29` (zet `--sim` aan; Giulia is de standaard), of
`python -m autocan.sim --auto NAAM`. Het register staat in `autocan.sim.CAR_REGISTRY`. Alles aan deze auto's (modules, adressen,
waarden, foutcodes) is verzonnen of volgt de bestanden van verwante auto's; er is geen enkele echte auto mee gemeten.

## Installeren, startbestanden en pakket

| Onderdeel | Wat |
|---|---|
| `start.command`, `start.bat`, `start.sh` | Dubbelklik-bestanden. Zoeken alleen een Python (3.8 of nieuwer) om `install/bootstrap.py` mee te starten. Op Linux openen ze zelf een terminalvenster als je in de bestandsbeheerder dubbelklikt. |
| `start-telefoon.*` | Hetzelfde met `--lan` (telefoon via je eigen wifi). |
| `install/bootstrap.py` | Standaardbibliotheek, werkt vanaf Python 3.8. Zoekt een geschikte Python (3.11+, voorkeur 3.12, 3.13, 3.11), maakt `.venv` (of `~/.autocan/venv` als de map alleen-lezen is), installeert de onderdelen uit `pyproject.toml` (uit `install/wheels` als die er is, anders via internet), onthoudt dat in `.venv/.autocan-install.json`, start `python -m autocan`. Alle foutmeldingen zijn gewoon Nederlands en staan hier op één plek. |
| `native/` | Klein Rust-onderdeel `autocan-native` (PyO3, maturin): ISO-TP-frames (`segment`, `encode_single`, `fd_frame_len`, STmin), `is_diag_id`, `crc8_j1850`. Alleen wat in de bench sneller was; de Python-originelen zijn weg. Bouwen: `pip install ./native` (Rust nodig). Opnames als regressietest: `tests/native/replay.sh`. Waarom en omschakelen: `docs/rust/`. |
| `scripts/download-onderdelen.py` | Vult `install/wheels` voor installeren zonder internet. |
| `scripts/controleer-pakket.py` | Bouwt een wheel uit een kopie, controleert dat elk gegevensbestand (web, recepten, scripts, DBC, DTC, sim) erin zit, installeert alleen die wheel in een schone omgeving en start `--sim` vanuit een andere map met een HTTP-controle. Drukt `PAKKET OK` of zegt wat ontbreekt. |

Omgevingsvariabelen van `bootstrap.py` (alleen om te testen): `AUTOCAN_MIN_PYTHON=3.99` (doe alsof de minimumversie hoger is, om de
melding *Python te oud* echt te zien), `AUTOCAN_VENV` (andere map voor de omgeving), `AUTOCAN_INSTALL_LOG`, `AUTOCAN_ONLY_PATH=1`
(`start.sh` zoekt dan alleen op de PATH). `python install/bootstrap.py --check` zet alles klaar zonder te starten.

Tests: `tests/install/` (logica van `bootstrap.py`, de echte omgeving in een tijdelijke map, het pakket). Niet uitgeprobeerd: de
startbestanden op Windows en Linux; alleen de macOS-versie is echt gedraaid.

## Meer


- Architectuur en contracten: `docs/ARCHITECTURE.md`, API tussen server en UI: `docs/API.md`.
- Contract v2 (rijden, scripts, coderen): `docs/V2.md`. Contract v3 (agents, ontcijferen, functies, voertuigen): `docs/V3.md`.
- Tests (geen hardware nodig): `.venv/bin/python -m pytest tests -q`.
- `tests/e2e/` bewijst de hele keten: HTTP/WebSocket → sessie → adapter → transport → ELM327- en
  GVRET-emulator → virtuele auto, plus afspelen en automatisch herverbinden.

## Continue integratie en geteste versies

- `.github/workflows/ci.yml` draait bij elke push en pull request op `main` en `test`: `pytest` (Python 3.12, ubuntu) en gitleaks. Acties zijn op commit-SHA gepind.
- Dezelfde workflow draait de delen die per systeem verschillen (adapters, bestanden, starten, scripts) ook op Windows en macOS. `packages.yml` bouwt de
  Linux-pakketten en de container en start ze. `release.yml` weigert een tag die niet gelijk is aan de versie in `pyproject.toml`; die versie gaat vanzelf naar
  de Windows-installatie, het Linux-pakket en het programma.
- `constraints.txt` bevat de geteste versies van alle afhankelijkheden. Installeren zoals CI: `pip install -c constraints.txt -e '.[dev]'`. `deploy/raspberrypi.sh` gebruikt hetzelfde bestand.
- De versie komt uit `pyproject.toml` (`project.version`) en verschijnt in `/api/state`.
- Browser-tests (Chrome) slaan zichzelf over als er geen browser is; de lokale volledige run duurt lang (ruim 10 minuten).

## De 3D-auto

De auto is in code gemodelleerd in `scripts/car3d/` (`body.js` de carrosserie, `car.js` de techniek, `interior.js` het interieur, `masks.js` ruiten,
lampen en naden) en wordt vooraf gebakken tot `autocan/web/assets/car3d-model.bin` en `car3d-masks.bin`. De app laadt enkel die twee bestanden.

- Na een wijziging in `scripts/car3d/`: `node scripts/car3d/bake.mjs` (vraagt `playwright-core` en Chrome). Met `--quick` is het licht grof, handig
  bij het uitproberen. `tests/web/test_web_car3d.py` faalt als de bestanden niet bij de bron horen of uit een snelle bak komen.
- Laadtijd: `node scripts/meet-3d.mjs [oudere kopie van de repo] .` meet elke stap op je eigen videokaart, om de beurt, met een lege
  three.js-pagina als ondergrens.
