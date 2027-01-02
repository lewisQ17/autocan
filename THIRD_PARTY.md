# Third-party code and data

AutoCAN itself is licensed under **GPL-3.0-or-later** (see `LICENSE`). It bundles the following third-party material. Every item
below is compatible with GPL-3.0 for the way it is used here. Full licence texts sit next to the files, as listed.

## Code

| Component | Where | Licence | GPL-3.0 compatible | Licence text |
|---|---|---|---|---|
| Preact 10.29.8 (+ hooks) | `autocan/web/vendor/` | MIT | yes | `autocan/web/vendor/LICENSE-preact` |
| htm 3.1.1 | `autocan/web/vendor/` | Apache-2.0 | yes (Apache-2.0 is compatible with GPL-3.0, not with GPL-2.0-only) | `autocan/web/vendor/LICENSE-htm` |
| uPlot 1.6.32 | `autocan/web/vendor/` | MIT | yes | `autocan/web/vendor/LICENSE-uplot` |
| three.js 0.160.0 (+ OrbitControls, RoundedBoxGeometry, BufferGeometryUtils) | `autocan/web/vendor/three/` | MIT | yes | `autocan/web/vendor/three/LICENSE` |
| VW_Flash checksum algorithms, re-implemented in Python (Brian Ledbetter and contributors) | `autocan/tune/pro/checksum_vwflash*.py` | BSD-2-Clause | yes | notice in `docs/research/tune-pro-bronnen.md` |
| motronic-checksum, re-implemented (Matiss Kiris) | `autocan/tune/pro/checksum_motronic.py` | MIT | yes | notice in `docs/research/tune-pro-bronnen.md` |
| medc17-checksum-tool, re-implemented, read-only (Connor Howell) | `autocan/tune/pro/checksum_medc17.py` | MIT | yes | notice in `docs/research/tune-pro-bronnen.md` |
| Sample files used only by tests (mdf4-converters, cantools, odxtools) | `tests/v9_files/data/` | MIT | yes | `LICENSE.txt` per folder, list in `tests/v9_files/data/SOURCES.md` |

Python dependencies (`aiohttp`, `pyserial`, `bleak`, `python-can`, `cantools`, `pywebview`, `PyInstaller`) are installed from PyPI, not
copied into this repository. Note for the desktop build: the PyInstaller bundle contains them; `python-can` is LGPL-3.0, `cantools` MIT,
`PyInstaller` is GPL-2.0-or-later with a bootloader exception, `pywebview` is BSD-3-Clause, `bleak` MIT, `aiohttp` Apache-2.0 and
`pyserial` BSD-3-Clause. All are usable in a GPL-3.0 program. The Rust module in `native/` uses `pyo3` (Apache-2.0 OR MIT).

The reader for shared JSON map lists (`autocan/tune/defs/mappack.py`) is our own code; the names of the fields were learned from the
GPL-3.0 projects [romHEX14](https://github.com/ctabuyo/romHEX14-community) and ZedSuite.
The layout of `.kp` and `.ols` project files (`autocan/tune/defs/project.py`, own code) was learned from the descriptions in
[xdfkit](https://github.com/nyetlabs/xdfkit) (LGPL-3.0-or-later) and [ols-parser](https://github.com/jinglinsen/ols-parser) (0BSD);
how it was checked is in `docs/research/projectbestanden.md`. No file of those projects is included.

`tests/decode/data/recan_giulia.csv` is 40 seconds cut from [ReCAN](https://github.com/Cyberdefence-Lab-Murcia/ReCAN) (MIT, Copyright (c) 2019
Cyberdefence Lab @ University of Murcia; licence text next to the file). Only used by a test.

Only for the tests, never shipped in the app: `can-isotp`, `udsoncan`, `doipclient` and `can-j1939` (all MIT). AutoCAN's own protocol
code is compared with them in `tests/crosscheck/`. `tests/v8_can/data/cantools-system-4.2.arxml.gz` is a test file of cantools (MIT).

The Linux AppImage starts with the runtime of https://github.com/AppImage/type2-runtime (MIT), release 20251108, pinned by sha256 in
`packaging/build_linux.sh`, downloaded when the package is built and not copied into this repository.

## Data

| Data | Where | Licence | Notes |
|---|---|---|---|
| [ObdMetrics](https://github.com/tzebrowski/ObdMetrics) (Copyright 2019-2026 Tomasz Żebrowski) | `autocan/vehicles/data/packs/ingebouwd/alfa-benzine-20.json` | Apache-2.0 | Formulas of values for the Alfa Romeo 2.0 petrol, from commit d5a2cfe. Changed: rewritten in AutoCAN's formula language, Dutch names, own limits; values that other sources contradict are left out or marked uncertain. The licence text is next to the file. |
| [GiuliaAndStelvioDPFMonitor](https://github.com/dixtone/GiuliaAndStelvioDPFMonitor) | `autocan/vehicles/data/packs/ingebouwd/alfa-diesel-22.json`, `0x545` in `autocan/dbc/fca_giorgio.dbc` | MIT (`packs/ingebouwd/LICENSE-GiuliaAndStelvioDPFMonitor-MIT`) | Numbers and formulas of values of the 2.2 diesel, from commit 2214237; no code. The same file also uses formulas of the OBDb list of the Giulia (next row). |
| OBDb signal sets (https://github.com/OBDb) | `autocan/vehicles/data/obdb/` | CC-BY-SA-4.0 | Bundled as separate data files, not mixed into the code. CC-BY-SA-4.0 may be combined with GPL-3.0 (one-way compatible, per the FSF and Creative Commons). Attribution in `obdb/NOTICE.md` and `GET /api/attribution`. Anyone who reuses or modifies these data files must keep them under CC-BY-SA-4.0 (or GPL-3.0). |
| opendbc DBC files (https://github.com/commaai/opendbc) | `autocan/vehicles/data/opendbc/`, `autocan/dbc/` | MIT | `autocan/dbc/LICENSE-opendbc` |
| OBDex generic fault codes (https://github.com/foerbsnavi/OBDex) | `autocan/vehicles/data/dtc/obdex_generic.json.gz` | CC0-1.0 | `dtc/LICENSE-OBDex-CC0` |
| [CANboat](https://github.com/canboat/canboat) PGN descriptions (Kees Verruijt and contributors) | `autocan/v9/buses/data/nmea2000.json.gz` | Apache-2.0 | Commit 9b9a9ae135649e9e. Changed: reduced to names, bit positions, scales and word lists by `make_n2k.py` in the same folder. Licence text: `autocan/v9/buses/data/LICENSE-canboat-Apache-2.0` |
| Wal33D dtc-database, Chrysler/Dodge/Jeep codes | `autocan/vehicles/data/dtc/wal33d_fca.json.gz` | MIT | `dtc/LICENSE-Wal33D-MIT` |
| Complaint index built from OBDex (https://github.com/foerbsnavi/OBDex) | `autocan/kb/data/symptom_index.json.gz` | CC0-1.0 | Built by `autocan/kb/data/build_symptoms.py` |
| Facts from public handbooks and workshop cards | `autocan/kb/data/model_*.json` | Facts only, own wording | Every item names its source and address in the file |
| Recall registers of RDW and NHTSA | not bundled, asked on request | Public domain | `autocan/v9/knowledge/recalls.py` |

Details and revisions: `autocan/vehicles/data/SOURCES.md`.

## Not bundled on purpose

danardi78 PIDs, forum PID lists, BACCAble, WiCAN profiles and content from Multiecuscan or AlfaOBD. Users may import their own files.

## Findings

No incompatible licence was found. Open points for the maintainer:

- Files in `autocan/kb/`, `autocan/recipes/` and similar are original AutoCAN content; no per-file licence headers exist (the repo
  licence applies).
- Trademarks (car makes, "ELM327", "Torque", etc.) are used only to name compatible products and belong to their owners.
