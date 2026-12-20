# Rust in AutoCAN: beslissingen

Doel (owner, 2026-11-27): Rust waar Rust beter is, de rest origineel, en één versie per stuk. AutoCAN is pc-software (Python, geen server), dus geen axum-app: enkel een PyO3-extensie voor de functies die in de bench sneller zijn (speedup >= 1,0).

## ADR-001: Eén extensie `autocan-native` in `native/`
Status: accepted (2026-11-27)
Beslissing: de acht snellere functies zitten in één crate (`native/`, Python-module `autocan_native`), gebouwd met maturin. De Python-originelen zijn verwijderd; `autocan/protocols/isotp.py`, `autocan/session/core.py` en `autocan/session/learn.py` importeren ze uit `autocan_native`. Geen napi-brug, geen generated bridge (de gegenereerde `pyconv/js/pynum`-lagen zijn weg).

| Functie | Was | Bench (origineel -> Rust) | Speedup |
|---|---|---|---|
| `isotp.segment` | Python | 62,2 us -> 10,4 us | 5,96x |
| `learn.crc8_j1850` | Python | 1936 ns -> 518 ns | 3,74x |
| `isotp.seconds_to_stmin` | Python | 326 -> 190 ns | 1,72x |
| `session.is_diag_id` | Python | 371 -> 219 ns | 1,69x |
| `isotp.fd_frame_len` | Python | 505 -> 307 ns | 1,65x |
| `isotp.encode_single` | Python | 1025 -> 782 ns | 1,31x |
| `isotp.stmin_to_seconds` | Python | 178 -> 154 ns | 1,15x |

Bewijs: 3406 opgenomen gevallen (`tests/native/cases/*.jsonl.gz`, synthetisch, geseed) geven exact hetzelfde resultaat of dezelfde fout (type + tekst) op de Rust-code; plus de volledige bestaande pytest-suite.

ADR-003 uit de eerste ronde (weggelaten `padding` niet te onderscheiden van `None`) is opgelost: de PyO3-signatuur heeft `padding=0xAA` als default en `None` blijft "geen padding".

## ADR-002: Wat origineel blijft (trager of geen echte winst)
Status: accepted (2026-11-27)
- `decodebits-rs` (0 van 6 sneller: 0,12x tot 0,95x): crate verwijderd, `autocan/decode/bits.py` blijft Python.
- `canframe-rs`: `extract_field` (0,35x), `is_functional_id` (0,80x), `is_diagnostic_id` (0,48x), `isotp_service(_strict)` (0,52x / 0,72x) blijven Python; alleen `is_diag_id` en `crc8_j1850` gaan over.
- `isotp-rs`: `encode_fc` (0,92x), `frame_type` (0,86x), `max_single` (0,97x) blijven Python.
- `core-rs` `physical_response_id`: 1,05x, binnen meetruis (361 vs 345 ns) en een eenregelaar in `core/model.py`; niet overgezet.
- `flows-rs` (Reassembler + UDS-flows): de gate faalde enkel op `size` (de harness telt 71 regels, niet het origineel dat hij aanstuurt) en de bench vergeleek met een Python-harness, niet met de productie-klassen. `isotp_reassemble` is trager (0,57x), `isotp_parse_fc` 0,75x. De snelle `uds_exchange` (26x) meet enkel de nep-adapter van de harness: de echte `Uds` is async en wacht op een adapter. Dus origineel, crate en harness verwijderd.
- Wat verder Python blijft: adapters, session, server, sim, kb, web (zie de eerste kaart in de git-historie).

## ADR-003: Installatie
Status: accepted (2026-11-27)
Het Rust-onderdeel is een eigen pakket (`native/pyproject.toml`, naam `autocan-native`). `install/bootstrap.py` installeert het na de gewone onderdelen vanuit de map `native/` (pip bouwt het met maturin; Rust is nodig, melding in gewoon Nederlands als het ontbreekt). `deploy/raspberrypi.sh` en CI doen hetzelfde; `deploy/Dockerfile.native` bouwt een Linux-wheel voor machines zonder Rust.
Gevolg: een kale installatie zonder Rust en zonder kant-en-klare wheel kan niet meer starten. Dat is de prijs van "één versie".
