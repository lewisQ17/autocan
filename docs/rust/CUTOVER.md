# Omschakelen naar de Rust-extensie (autocan-native)

AutoCAN is pc-software zonder server of container: "live" betekent dat een computer (de Mac van de eigenaar, eventueel de Raspberry Pi) de nieuwe code gebruikt. Er is geen poort, mount, uid of env die moet blijven; alleen de `AUTOCAN_HOME`-map (`~/.autocan/`, instellingen, opnames, DBC's) blijft ongemoeid en is niet veranderd.

Vooraf: Rust staat op de machine (`cargo --version`, anders https://rustup.rs). Installeer anders eerst Rust.

## Mac / Windows / Linux met start.command, start.bat of start.sh
1. `git fetch origin && git checkout test && git pull --ff-only` in de AutoCAN-map.
2. Dubbelklik het startbestand. `install/bootstrap.py` ziet dat de lijst onderdelen veranderd is, bouwt `native/` met maturin in `.venv` (eerste keer 1 tot 3 minuten) en start AutoCAN. Zonder Rust: melding "Rust ontbreekt".
3. Controle:
   - `.venv/bin/python -c "import autocan_native as n; print(n.crc8_j1850(b'\x01'))"` geeft `29`.
   - `.venv/bin/python -m pytest -q tests/native` geeft 3 passed (3406 opgenomen gevallen).
   - `.venv/bin/python -m pytest -q` (hele suite) groen.
   - Start `./start.sh --sim` (of het startbestand met `--sim`): http://127.0.0.1:8742 laadt en de simulator is "connected". Er wordt geen CAN, BLE of seriele poort geopend.

## Raspberry Pi (deploy/raspberrypi.sh)
Alleen als AutoCAN daar al staat. Het script gebruikt een `autocan_native`-wheel uit `install/wheels` als die er is, anders bouwt het `native/` met Rust (`curl https://sh.rustup.rs | sh`); zonder allebei stopt het met een melding. Wheel bouwen op een arm64-machine: `podman build --format docker -f deploy/Dockerfile.native --target wheels -o install/wheels .`, kopieer hem naar de bronmap op de Pi en draai `sudo deploy/raspberrypi.sh` zoals voorheen.
Controle: `systemctl status autocan` (alleen kijken) en `/api/state` op de poort van de dienst.

## Terugdraaien
`git checkout 139c653` (de laatste commit zonder `native/`, alle Python-functies staan daar nog). Dubbelklik opnieuw; `autocan-native` in `.venv` blijft ongebruikt staan en is onschadelijk (of `.venv/bin/pip uninstall autocan-native`). De data in `~/.autocan/` is niet aangeraakt.

## Niet gedaan / niet gecontroleerd
- `deploy/Dockerfile.native` is geschreven maar niet gebouwd (geen toestemming om podman te draaien in deze run); eerste bouw is aan de manager.
- Alleen macOS x86_64 (Python 3.13 venv) getest; Windows, Linux en Pi niet. CI (`ci.yml`) bouwt `native/` op ubuntu-latest.
