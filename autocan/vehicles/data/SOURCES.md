# Bundled data in autocan/vehicles/data

| Folder | Source | Licence | What |
|---|---|---|---|
| `obdb/` | https://github.com/OBDb (fetched 2026-12-31, about 940 files) | CC-BY-SA-4.0 (`obdb/LICENSE`, `obdb/NOTICE.md`) | signalsets per make/model/year: what a car can answer and how to decode it |
| `opendbc/` | https://github.com/commaai/opendbc @ 27fa1c5d (58 `.dbc`) | MIT (`opendbc/LICENSE`) | CAN message databases (id fingerprint, names) |
| `dtc/obdex_generic.json.gz` | https://github.com/foerbsnavi/OBDex @ 9ba1ffa0 | data CC0-1.0 (`dtc/LICENSE-OBDex-CC0`) | 9,533 generic codes: causes, symptoms, repair estimate (English; long descriptions dropped) |
| `dtc/wal33d_fca.json.gz` | https://github.com/Wal33D/dtc-database @ 04c43d72, `data/source-data/{chrysler,dodge,jeep}_codes.txt` | MIT (`dtc/LICENSE-Wal33D-MIT`) | 336 manufacturer-specific Chrysler/Dodge/Jeep codes (English) |
| `packs/ingebouwd/alfa-benzine-20.json` | formulas from https://github.com/tzebrowski/ObdMetrics `giulia_2.0_gme.json` and `rfhub_module.json` @ d5a2cfe, compared with other public lists; names and limits by AutoCAN | Apache-2.0 (`packs/ingebouwd/LICENSE-ObdMetrics-Apache-2.0`) | values of the Giulia and Stelvio 2.0 petrol; own source per value |
| `packs/ingebouwd/alfa-diesel-22.json` | https://github.com/dixtone/GiuliaAndStelvioDPFMonitor @ 2214237 (`src/myApplication.cpp`, the numbers only) and https://github.com/OBDb/Alfa-Romeo-Giulia @ ada3c68; only values that both lists, or the OBDb list, give; names, limits and groups by AutoCAN | MIT (the first, `packs/ingebouwd/LICENSE-GiuliaAndStelvioDPFMonitor-MIT`), CC-BY-SA-4.0 (the second, see `obdb/LICENSE`) | values of the Giulia and Stelvio 2.2 diesel (particulate filter, oil, injection, battery); own source per value |
| `packs/voorbeeld-pack.json` | written for AutoCAN | - | an example car pack (format demonstration, untested) |

Not bundled on purpose (docs/V3.md): danardi78 PIDs, forum PID lists, BACCAble, WiCAN profile data, Multiecuscan/AlfaOBD content. Users
can import their own files (Torque CSV, Car Scanner CSV/.csp, OBDb JSON, AutoCAN packs).

Rebuild (since 2027 with `--fetched <date>`; `--opendbc` and `--dtc` may be left out): `python -I autocan/vehicles/tools/fetch_obdb.py <dir>` then `python -I autocan/vehicles/tools/build_data.py --obdb <dir> --opendbc <dir> --dtc <dir> --out autocan/vehicles/data`.
Dutch DTC titles that kb/data/dtc_generic.json and kb/dtc_curated.py already have are never replaced (see autocan/kb/dtc_packs.py).
