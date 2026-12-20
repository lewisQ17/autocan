# Tunen: integratiepunten in de AutoCAN-codebase

Bron: eigen code (paden relatief aan de repo-root). Alles hieronder is gelezen in de code; wat er niet staat is "onbekend". Geen enkele regel hier is een feit over een echte ECU.

## Backend: routes en wiring
- Patroon: elk pakket heeft `routes.py` met `add_routes(app, session, manager=None)`: `functions/routes.py:128`, `extras/routes.py:137`, `kb/routes.py:37`. Het haalt `body_json`, `ok`, `ui_token_ok` lazy uit `server/app.py` (`functions/routes.py:129`).
- Wiring: lazy imports en aanroepen in `server/app.py:863-872`, VOOR de catch-all `h_api_404` (`app.py:875`). Een `autocan/tune/routes.py` krijgt dus drie regels daar. Manager opslaan op de app via `web.AppKey` (`functions/routes.py:34`).
- Mens vs agent: `ui_token_ok` (`app.py:56`) geeft alleen true zonder `Authorization`/`X-AutoCAN-Client`. `is_human` in `functions/routes.py:132` is het voorbeeld. Alles wat de auto wijzigt moet dit eisen.
- Bestanden: `session/paths.py` (`home()` = `~/.autocan` of `AUTOCAN_HOME`); `extras/common.py:92` `JsonStore` (atomair, quarantaine); `session/durable.py` `write_text_durable`. Taken: `session/jobs.py:83` `JobRunner.start(kind, fn, exclusive)`; sessie-bedrading `session/core.py:227-309`.

## Guard en schrijfpad
- `session/guard.py`: `check_coding(ecu, battery_v, charger)` `:341` (noodstop, `allow_write`, module-allowlist, snelheid==0, rpm<=50, accu>=12,2 V); constanten `:31-35`. `_known_speed` `:256`, `_fresh_rpm` `:266` (onbekend = weigeren). `is_critical_module` `:322`. `check_module_allowed` `:374` met `_DENY_NAME` `:63`: ECM, TCM, ABS, EPS enz. zijn hard alleen-lezen. Een ECM-flash kan hier NIET doorheen zonder nieuwe, expliciete regel.
- Kabel-only zit NIET in Guard maar in `session/core.py:1702` `_require_wired` (`WIRELESS_TRANSPORTS` `:64`).
- `write_lock`: `session/coding.py:92` (een asyncio.Lock voor alle wijzigende verzoeken); gebruikt in `core.py:1207`-blok en `:1439`.
- Inflight-journal: `coding.py:238-278` (`_journal_open/_close/interrupted_write`, fsync, `<backups>.inflight.json`). Vorm is per DID (`ecu, did, previous, target`); een flash heeft een eigen journal nodig (blokbereik, fase). Melding bij start: `core.py:1671`.
- Back-ups: `coding.py:292` `_backup` schrijft `backups/<vin>/<ms>_<tx>_<did>_<uuid>.json` met sha256 en HMAC (`:280`, sleutel `:208`), durable; faalt de back-up dan wordt er niet geschreven. Back-ups zijn DID-blokken, geen firmware-images: voor ECU-images is een apart blobformat nodig (hergebruik MAC-idee).
- Settings: `session/settings.py:19` `allow_write` default False; `EPHEMERAL` `:36`; `_lock_send_write` `core.py:527` zet beide uit bij disconnect/nieuwe verbinding. Een tune-schrijfactie mag dit nooit omzeilen.

## UDS-verzendpad
- `Session.uds()` `core.py:1159` (`human` alleen van server): diag-id-check, `needs_write` `:95`, `write_lock`, `_guard_manual_write` `:1264`. Raw console laat enkel `CONSOLE_WRITE_SIDS` `:89` (0x14/0x04) door.
- Client: `protocols/uds.py:43` `Uds(adapter, tx, rx, extended, bus)`, `request()` `:52` -> `adapter.request(DiagRequest)` (`core/model.py:93`); NRC -> `UdsNegative`. Alleen sessie/TesterPresent/read_did/read_dtcs helpers; geen 0x2E/0x31/0x34-0x37 helpers.
- 29-bit: `physical_response_id` `core/model.py:85` (0x18DA10F1 -> 0x18DAF110). ISO-TP: `protocols/isotp.py` (`Reassembler` `:104`, `send_payload` `:209` met FC/STmin); segmentatie in Rust. Multi-frame verzenden van grote blokken (0x36) loopt via het adapterpad; of de adapters dat snel genoeg doen is onbekend.
- Agent: `agent/tools.py:34` `UDS_READ_SIDS={0x22,0x19}`, `:285` `_t_read_uds` (alleen fysieke adressen).

## Simulator
- `sim/car.py:79` `VirtualCar` (opties `:82`, `from_options` `:147`), ECU's via `sim/ecus.py:1095` `build_ecus` uit `build_specs` `:971` (`EcuSpec` `:158`, `SimEcu` `:183`; ECM-adres 0x10, 11-bit 0x7E0). Frames gaan via `car._physical` `car.py:137` -> `SimEcu.feed` -> `handle_uds` `ecus.py:637`.
- Schrijfdiensten zijn nu overal geweigerd: `WRITE_SERVICES` `:56`, afwijzing in `handle_uds`. Voorbeeld van een schrijfbare toestand: `_uds_write_proxi` (BCM, `car.proxi`, `proxi_writes`) en `_uds_security` (seed, nooit key). Een gesimuleerde motor-ECU met flash = nieuwe `EcuSpec`/subklasse met bytearray-geheugen, 0x10 02, 0x31, 0x34-0x37; `_uds_session` `:707` weigert 0x02 nu bewust. SGW-simulatie `SGW_BLOCKED_UDS` `:64`.

## Agent-tools
- `agent/tooldefs.py`: `ToolDef` `:66`, `_t()` `:99`, `TOOLS` `:112`, levels `OFF..CODE_LEVEL=4` `:22`; `NOT_AVAILABLE` `:37` (geen vrije UDS-write). Nieuwe tool: regel in `TOOLS` met `level` + `route=_get/_post(...)` of handler `_t_<naam>` in `agent/tools.py`; extra argumentregels in `precheck` `tools.py:102`; `agent/policy.py` voor "nooit door agent". Tests pinnen de lijst: `tests/agent/test_tooldefs.py:33-44` (LEVEL4 etc.) moet mee. Advies: tune-tools max. level 1-2 (lezen/analyseren), schrijven nooit voor agents.

## Datalog-bronnen
- Signalen via `SignalBus` (`session/signals.py`): PID-keys uit `kb/pids.py`: `stft_b1`/`ltft_b1` `:247`, `map` `:252`, `intake_temp` `:256`, `lambda_s1`(0x24) `:317`, `oil_temp` `:374`; afgeleid (`session/derived.py:107`): `boost_kpa`, `lambda`, `klop_indicatie` en `ontsteking_terugname` (INDIRECT, uit ontstekingsvoorsprong PID 0x0E; standaard OBD heeft geen klopsensordata, `derived.py:14`), `vermogen_kw`, `verbruik_*`.
- Ritlog: `session/drive.py:593-606` samples 2 Hz met velden `t,v,n,ct,ld,p,b,g,l,fh,u,k,a`; geen IAT/lambda/trims per sample (die zitten wel in `_Ctx` `:60-80` voor events). Voor tuning-analyse is een eigen sampler op de `SignalBus` nodig. `extras/dyno.py` (schatting, geen meting); `extras/logfmt.py` (CAN-converters, geen datalog-kolommen). Echte klopdata/ECU-eigen parameters: onbekend, vereist manufacturer-DIDs (`vehicles/commands.py`).

## Web
- Route toevoegen: `web/js/app.js:41-54` `ROUTES` (id, label, icon, `C`, keywords), `NAV_GROUPS` `:59`; tabs in `web/js/nav.js:8` `TABS`; hub-patroon `screens/hubs/functions.js` (`Tabbed` + `lazyScreen`). `web/js/names.js` = enige bron voor zichtbare namen (`tests/web/ui_names.mjs:23` loopt alle routes af). Mocks: `web/mock.js:522-531` laadt `mock_v3_features.js`, `mock_v31_*`; nieuw bestand `mock_tune.js` met `install(ctx)`-patroon (`mock_v32_v.js`). Alles in het Nederlands; modus eenvoudig/expert via `expert: true` op tab.

## Tests, CI, native
- `pyproject.toml`: pytest, `asyncio_mode=auto`, `testpaths=["tests"]`; mappen per module (`tests/functions`, `tests/agent`, `tests/sim`, `tests/server` met `client`-fixture en geisoleerde `AUTOCAN_HOME`). CI `.github/workflows/ci.yml`: `pip install -e '.[dev]'` + `pip install ./native`, dan `python -m pytest -q` (~3700 tests, ~1 uur). `scripts/` bevat geen verify-script. Node-tests zijn `skipif not NODE`.
- Native: `native/src/lib.rs`, stubs `native/autocan_native.pyi`: alleen `is_diag_id`, ISO-TP `segment/encode_single`, `crc8_j1850`. Harde imports in `session/core.py:19`, `protocols/isotp.py:27`, `session/learn.py:22` (geen Python-fallback). Nieuwe Rust-functies (bv. checksum) = lib.rs + .pyi + CI-build; tune-checksums per ECU: onbekend, niet verzinnen.

## Bestaande regels die 0x27 / 0x34-0x38 verbieden (moeten expliciet worden uitgebreid, niet omzeild)
| Plek | Regel |
|---|---|
| `session/core.py:75-91` | allowlist; `BACKUP_REQUIRED_SIDS` (0x34-0x38) "alleen via Functies"; console: alleen 0x14/0x04; sessie 02 en 27 geweigerd |
| `session/core.py:1264` `_guard_manual_write` | BACKUP_REQUIRED_SIDS -> Blocked |
| `docs/V2.md:20` regel 9 | SecurityAccess-sleutelalgoritmes niet geimplementeerd; NRC 33 -> uitleg |
| `docs/V2.md:10` regel 2, `guard.py:63` | ECM/TCM altijd alleen-lezen |
| `docs/ARCHITECTURE.md:161,176` | 0x27/0x34-0x38 alleen binnen Functies (back-up, preflight, read-back) |
| `session/coding.py:1-7,45-52` | "SecurityAccess (0x27) is not implemented" |
| `agent/tooldefs.py:37`, `tools.py:34` | agents: geen vrije UDS-writes, alleen 0x22/0x19 |
| `web/js/format.js:218-224` | UI-spiegel `needsWrite` |
| `sim/ecus.py:56,64` | simulator weigert alle schrijfdiensten |

Gevolg voor het ontwerp: tune-schrijven hoort een eigen, mens-only pad te krijgen met eigen Guard-methode (`check_tune_write`: noodstop, allow_write, kabel, stilstand, rpm, accu, lader, back-up van volledige image, journal, verify), eigen tests, en uitgebreide docs/V2.md-regels, zonder agent-toegang. Emissie-, kilometer-, immobilizer- en VIN-limieten horen als hard geweigerde kaartcategorieen in code + tests. Seed-key: niet in de repo (blijft extern/onbekend).
