# AutoCAN HTTP/WebSocket API (contract between `autocan/server` and `autocan/web`)

Base: `http://127.0.0.1:8742`. JSON everywhere. Errors: HTTP 4xx/5xx with `{"error": "<Dutch sentence>", "code": "<slug>"}`
(codes: `not_connected`, `unsupported`, `no_data`, `timeout`, `bus_error`, `busy`, `blocked`, `bad_request`, `internal`).
Static UI is served from `/` (autocan/web/index.html). Hex strings are lowercase without spaces.
Requests must carry the loopback `Host` with our port; a present `Origin` must be our own origin and `Sec-Fetch-Site`
same-origin/none (else 403 `blocked`). Bodies are JSON with `Content-Type: application/json` (else 415), except the
multipart upload on `/api/dbc/load`.


**Every address**, also those of v8 and v9, with the names each one reads and who may use it: [API-ROUTES.md](API-ROUTES.md), made from the
program itself. The running program gives the read routes as OpenAPI 3.1 on `GET /api/openapi.json`. Building your own program on top of
AutoCAN: [examples](examples/README.md). This file explains the shapes and rules of the main routes.

## Connection
| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/discover?ble=1` | ble=0 skips the 5 s BLE scan | `{serial:[...], ble:[...], python_can:[...], presets:[...], notes:{source: str}}` (see ARCHITECTURE.md discovery) |
| POST | `/api/connect` | `{kind, transport, address, options?}` kind ∈ `auto`,`elm327`,`gvret`,`pythoncan`,`simulator`,`replay`; `auto` probes ELM then GVRET on serial/tcp | `State` |
| POST | `/api/disconnect` | – | `State` |
| GET | `/api/state` | – | `State` |

`State` = `{conn: {state: "disconnected"|"connecting"|"connected"|"reconnecting"|"error", detail: str|null,
adapter: AdapterInfo|null, since: ts}, vehicle: Vehicle|null, jobs: [Job], live: {running: bool, pids: [int],
interval_ms: int}, monitor: {running: bool, bus: int|null, fps: float, dropped: int}, recording: {running: bool,
name: str|null, frames: int, bytes: int, started: ts|null}, settings: Settings, version: str,
sgw: {state, effective, setting}, trip: TripStatus, scripts: {running, enabled: [id], estop: bool, warnings: [...], active_runs},
agent: {level, pending} (see Agents), lan: {enabled, url?, devices?, code?} (`code` only for the UI on this computer; see LAN),
polling: {running, pids, interval_ms} (what is really read from the car; `live` is only the Live tab's own
selection), drive_watch: bool, demo: bool (true while the simulator is connected: values are invented)}`

`AdapterInfo` = `AdapterInfo.to_json()` from core/model.py.

## Vehicle scan
| POST | `/api/scan` | `{deep?: bool}` deep also runs ECU discovery + UDS DTCs | `Job` |
| GET | `/api/vehicle` | – | `Vehicle` or `null` |
| GET | `/api/jobs/{id}` | – | `Job` |
| POST | `/api/jobs/{id}/cancel` | – | `Job` |

`Job` = `{id, kind: "scan"|"ecu_scan"|"did_scan", state: "running"|"done"|"error"|"cancelled", progress: 0..1,
step: str (Dutch), log: [str], error: str|null, started: ts, finished: ts|null}`

`Vehicle` = `{vin: str|null, vin_info: {...}|null, protocol: str|null, battery_v: float|null, mil: bool|null,
dtc_count: int|null, readiness: [{name, available, complete}], readiness_text: str|null, values: [Value] (decoded mode-01 values of the last scan), ecus: [Ecu], scanned_at: ts,
summary: {level: "ok"|"let op"|"ernstig", title: str, lines: [str]}}`

`Ecu` = `{key: str, rx_id: int|null, tx_id: int|null, extended: bool, bus: int, name: str, source: "obd"|"uds",
supported_pids: [int], identification: [{did, name, value}], dtcs: {stored: [Dtc], pending: [Dtc], permanent: [Dtc], uds: [Dtc]}}`

`Dtc` = `{code, ftb: int|null, status: [[text, bool]]|null, title_nl, title_en, explain_nl, causes_nl: [str],
severity: "info"|"let op"|"ernstig", system, generic: bool, ecu: str, kind: "stored"|"pending"|"permanent"|"uds"}`

## Fault codes
| GET | `/api/dtc` | – | `{dtcs: [Dtc], read_at: ts|null}` |
| POST | `/api/dtc/read` | – | `{dtcs: [Dtc], read_at}` (re-reads modes 03/07/0A on all OBD ECUs) |
| POST | `/api/dtc/clear` | `{confirm: true}` (missing → 400 `blocked`) | `{ok: bool, per_ecu: {...}, dtcs_after: [Dtc]}` |
| GET | `/api/freeze` | – | `{frames: [{ecu, dtc, values: [Value]}]}` |

## Live data
| GET | `/api/pids` | – | `{pids: [PidMeta]}` supported by this car (or all known when not scanned), `PidMeta` = PidDef fields + `supported: bool` |
| POST | `/api/live` | `{pids: [int], interval_ms?: int}` | `{running: true, pids, interval_ms}` |
| DELETE | `/api/live` | – | `{running: false}` |

`Value` = `{pid, key, label_nl, value, unit, text, ok}`

## ECUs / UDS
| POST | `/api/ecus/scan` | `{include_29bit?: bool, buses?: [int]}` | `Job` (results land in `Vehicle.ecus`) |
| POST | `/api/uds` | `{tx_id, rx_id?, extended?, bus?, data: "22f190", timeout?}` | `{ok, rx_id, data, nrc, nrc_text, service, decoded: str|null}`; any service that is not on the read-only allowlist → 403 `blocked` unless `settings.allow_write` and the request comes from the app itself (UI token); even then only UDS 14 / OBD 04 (see ARCHITECTURE.md safety policy); a `tx_id` that is not a standard diagnostic address (0x700-0x7FF, 0x18DAxxxx/0x18DBxxxx) → 403 unless `settings.allow_send` |
| POST | `/api/ecus/{key}/dtcs` | – | `{dtcs: [Dtc]}` (UDS 0x19 02 FF) |

## CAN monitor
| POST | `/api/monitor/start` | `{bus?: int, filters?: [[id, mask]]}` | `{running: true}` |
| POST | `/api/monitor/stop` | – | `{running: false}` |
| GET | `/api/monitor/table` | – | `{rows: [Row]}` |
| POST | `/api/monitor/clear` | – | `{ok: true}` |
| POST | `/api/send` | `{bus, id, extended, data}` | `{ok}`; UI only; 403 `blocked` unless `settings.allow_send`, and for a non-diagnostic id only on a comfort bus ≤125 kbit/s with a known speed ≤30 km/h, max 2/s (and `allow_write` too when the frame is a diagnostic request for a non-read-only service) |

`Row` = `{bus, id, x: bool, count, hz: float, d: hex, changed: hex (bitmask of bits that changed in the last 2 s, same
length as d), first: ts, last: ts, dlc, msg: str|null (DBC message name), signals: [{name, value, unit, text}]|null}`

## DBC
| GET | `/api/dbc` | – | `{loaded: [{name, messages, source}], available: [{name, description}]}` |
| POST | `/api/dbc/load` | `{name}` bundled, or multipart file upload field `file` | `{loaded: [...]}` |
| DELETE | `/api/dbc/{name}` | – | `{loaded: [...]}` |

## Recordings
| POST | `/api/record/start` | `{format?: "jsonl"|"asc"|"csv", note?: str}` | `{running: true, name}` |
| POST | `/api/record/stop` | – | `{running: false, name, frames}` |
| POST | `/api/record/mark` | `{note?}` | `{ok}` (marker line in the file) |
| GET | `/api/recordings` | – | `{items: [{name, size, frames, started, duration_s, format}]}` |
| GET | `/api/recordings/{name}` | – | file download |
| DELETE | `/api/recordings/{name}` | – | `{ok}` |
Replay = `POST /api/connect {kind: "replay", transport: "virtual", address: "<recording name>", options: {speed: 1.0, loop: false}}`.

## Knowledge base
| GET | `/api/kb/dtc/{code}` | – | `Dtc` (no ecu/kind) |
| GET | `/api/kb/dtc?q=` | – | `{items: [Dtc]}` |
| GET | `/api/kb/pid/{pid}` | – | `PidMeta` |
| GET | `/api/kb/vin/{vin}` | – | vin.decode() |

## Settings & log
| GET/PUT | `/api/settings` | partial `Settings` | `Settings` |
| GET | `/api/log?n=200` | – | `{lines: [{t, level, msg}]}` |

`Settings` = `{auto_reconnect: true, live_interval_ms: 250, allow_send: false, allow_write: false, units: "metric",
default_bus_bitrate: 500000, theme: "dark", sgw: "auto"|"aanwezig"|"afwezig"|"bypass", auto_trip: true,
ai_provider: "uit"|"claude"|"lokaal", ai_model: str|null, ai_base_url: str|null, ai_share_vin: false,
brandstofprijs_eur_l: number|null}`; persisted in `~/.autocan/settings.json`.

## Rijden, ritten, keuring (docs/V2.md)
| GET | `/api/signals` | – | `{values: {key: {key, v, u, src, label, t}}}` (SignalBus snapshot; stale values stay in, judge `t`) |
| POST/DELETE | `/api/drive/watch` | `{}` | `{watching, pids}`: polls DerivedSignals.REQUIRED_PIDS next to the user's live PIDs |
| GET | `/api/trips`, `/api/trips/{id}` | – | `{items:[meta]}` / full trip `{..., samples, events, summary}` |
| DELETE | `/api/trips/{id}` | – | `{ok}` |
| POST | `/api/trip/start`, `/api/trip/stop` | – | trip status; stop adds `meta` |
| GET | `/api/perf` | – | `{armed, last, last_abort, speed, hint, warning_nl, results}` |
| POST/DELETE | `/api/perf/arm` | `{kind: "0-100"|"80-120"|"100-0"|"kwartmijl"|"alle"}` | same as GET; arming polls 0D+0C fast |
| POST | `/api/battery/test` | – | Job kind `battery` (`job.result` = analysis, also kept in the last battery test) |
| GET | `/api/keuring` | – | `{verdict: "klaar"|"niet klaar"|"onbekend", lines, checks}` |
| GET | `/api/history` | – | `{vins:[...]}` with per-scan diffs |
| GET | `/api/report` | – | printable HTML (text/html) |

## Security Gateway
| GET | `/api/sgw` | – | `{setting, detected: {state: "onbekend"|"waarschijnlijk"|"aanwezig"|"afwezig"|"omzeild"|"ongefilterd"|"waarschijnlijk_afwezig", evidence: [str]}, effective, effects: [str]}`. Traffic alone only yields "ongefilterd" (open port: no gateway or a bypass cable, not distinguishable) or "waarschijnlijk_afwezig"; "afwezig" and "omzeild" are what the user states in the `sgw` setting. |

## Leren en geleerde items
| POST | `/api/learn/start` | `{name, kind: "knop"|"waarde", bus?}` | session `{id, phase, instructions, presses, ...}` (starts the monitor) |
| POST | `/api/learn/{id}/mark` | `{phase: "rust"|"actie"}` | session |
| POST | `/api/learn/{id}/finish` | – | `{candidates:[{bus,id,x,start_bit,length,rest,action,score,flags,actie_mogelijk,explain,...}]}` |
| POST | `/api/learn/{id}/save` | `{index, name, as: "signaal"|"actie", max_speed_kmh?}` | learned item |
| POST | `/api/learn/correlate` | `{signal, seconds}` | Job kind `correlate`; `job.result` = `{session, candidates, ...}` |
| GET/DELETE | `/api/learned`, `/api/learned/{id}` | – | `{items}` / `{ok}` |
| POST | `/api/learned/{id}/test` | `{confirm: true}` | item with `tested: true` (**UI-only**, see below) |
| GET | `/api/learned.dbc` | – | DBC export of learned signals |

## Scripts
| GET/POST | `/api/scripts` | `{name?, text}` | `{items}` / item; validation errors 400 with `{error, code, errors:[{line,col,msg,level,suggestions}]}` |
| GET/PUT/DELETE | `/api/scripts/{id}` | `{text}` | item / `{ok}` |
| POST | `/api/scripts/{id}/enable`, `/disable`, `/dry-run` | dry-run `{recording?}` (trip id or recording name; absent = recent live signals) | item / report |
| POST | `/api/scripts/estop`, `/api/scripts/estop/release` | release `{confirm:true}` (**UI-only**) | `{estop}` |
| GET | `/api/scripts/log`, `/names`, `/examples` | – | `{items}` / name lists / `{items}` |
| POST | `/api/scripts/validate`, `/format` | `{text}` | `{ok, errors, warnings}` / `{text}` |

## Coderen en DID-scan
| POST | `/api/ecus/{key}/didscan` | `{from, to}` | Job kind `did_scan`; result `GET /api/ecus/{key}/dids` |
| GET | `/api/coding/catalog` | – | `{functions, after_steps, forbidden, block}` |
| POST | `/api/coding/read` | `{ecu, did}` | `{hex, length, candidate, functions, backup, ...}` (makes a backup) |
| POST | `/api/coding/plan` | `{ecu, did, changes:[{byte, or?, and?, value?}], index_base?}` | `{plan_id, diff, warnings, after_steps}`; catalog bytes only; ECM, TCM, ABS… 403 |
| POST | `/api/coding/apply` | `{plan_id, confirm:true, charger_connected?}` (**UI-only**) | `{ok, stage, verified, written, nrc, explain, backup, after_steps}` |
| POST | `/api/coding/probe` | `{ecu, did, confirm:true, charger_connected?}` (**UI-only**) | schrijfrecht-proef: schrijft de huidige bytes terug (er verandert niets) → `{verdict: mag\|beveiliging\|geen_antwoord\|sessie\|geweigerd, ok, nrc, explain, backup, probe:true}` |
| GET | `/api/coding/backups` | – | `{items}` |
| GET | `/api/coding/backups/{id}/download` | `?format=json\|hex` | the whole block as a file (hex + module + DID + sha256, a UDS 2E restore hint; never the MAC key) |
| POST | `/api/coding/backups/{id}/restore` | `{confirm:true, charger_connected?}` (**UI-only**) | as apply. Refused while the engine runs or with a Security Gateway; an agent may only restore the block a human confirmed |

## Agents (docs/V3.md)
Every tool call goes through `AgentService.call`: token, rate limit, level, schema, Guard. `Authorization: Bearer <token>` on the call routes only.
| GET | `/api/agent/status` | – | `{level, level_name, levels, share_vin, tokens, pending_proposals, tools_total, not_available, mcp, examples}` |
| PUT | `/api/agent/level` | `{level, share_vin?}` (**UI-only**) | status |
| POST | `/api/agent/tokens` | `{name}` (**UI-only**) | `{id, name, created, last_used, token, uitleg}` (`token` shown once) |
| DELETE | `/api/agent/tokens/{id}` | – (**UI-only**) | `{ok}` |
| GET | `/api/agent/log?n=` | – | `{items:[{n, t, kind, by, tool, args, level, outcome, detail, ms, proposal_id, token_id, token_name}]}` newest first |
| GET | `/api/agent/tools` | – | `{level, level_name, tools:[{name, description, input_schema, min_level, kind, touches_bus, allowed_now, above_level}], not_available}` |
| GET | `/api/agent/guide` | – | markdown manual |
| GET | `/api/openapi.json` | – | OpenAPI 3.1, from the registered routes + tool schemas |
| POST | `/api/agent/call` | `{tool, args, rationale?}` (Bearer) | `{tool, ok, status, level, data, untrusted, content, proposal, is_error, ms}`; 200 ok, 202 proposal, 400 invalid, 401 bad token, 403 refused, 422 tool failed, 429 too fast |
| POST | `/api/agent/tools/{name}` | `{args, rationale?}` (Bearer) | same as `/api/agent/call` |
| GET | `/api/agent/proposals` | – | `{items:[{id, tool, title, rationale, args, level_needed, level_at_request, token, state, created, decided, result, error}]}` |
| POST | `/api/agent/proposals/{id}/approve`, `/reject` | approve `{confirm:true}` (**UI-only**) | proposal |

`python -m autocan mcp --port N [--token T]` (or env `AUTOCAN_AGENT_TOKEN`) is the MCP bridge; it uses `POST /api/agent/call`.
WS event `agent` → `{kind, level, pending, entry?}`.
| POST | `/api/sim/press` | `{item:"spiegel"|"inklappen", side?, direction?, hold_s?}` | `{ok}` — presses a switch of the simulated car; 4xx on a real adapter |

## v3 modules
Routes owned by their packages, wired in `server/app.py`; shapes in docs/V3.md and each `routes.py` docstring: `vehicles/routes.py`
(`/api/vehicle/profile|probe|values|poll|models|dbc`, `/api/custom-pids`, `/api/packs`, `/api/attribution`, `/api/kb/dtc-pack/{code}`),
`decode/routes.py` (`/api/decode/status|start|stop|messages|summary|changed|bitflips|label|action|export.dbc|export.json`; `bitflips?bus=&id=&x=` = cumulative flip count per bit, the heatmap),
`functions/routes.py` (`/api/functions`, `/api/functions/proxi`, `/api/functions/{id}/plan`), `script/routes.py`
(`/api/scripts/library`, `/api/scripts/upload`, `/api/scripts/export.zip`, `/api/scripts/check`), `extras/routes.py` (`/api/doctor/run`,
`/api/garage`, `/api/maintenance`, `/api/export`, `/api/logs/convert`, `/api/integrations`, `/api/gps`, `/api/dyno`, `/api/laps`, `/api/alerts`,
`/api/mode06`, `/api/dtc/{code}/advice`, `/api/log/bookmark`, `/api/rates`), `kb/routes.py` (`/api/kb/understanding`: ranges, "wat dit niet betekent" and the situation constants; wired in `server/app.py` before the catch-all). `/api/export` also takes `coding_backups` (the automatic coding backups as JSON or hex). `POST /api/live` also takes `fast: [pid]` (at most 12), read every round.
`GET /api/functions` also returns `reads_in_car` (only the recipes written for one Alfa Romeo body computer let AutoCAN read or write in the car; for every other make false: the list is an explanation with a source) and `explains_dump` (some recipe has byte fields the pasted-readout view can explain). `GET /api/vehicle/values` marks each item `standard` (a mode-01 value that the normal OBD list already shows) and returns `extra_total` / `extra_answered`: the one count the screens quote for "extra values". The Giulia coding catalogue is refused (`POST /api/coding/plan`) unless the scan or the person's own choice says the car is an Alfa Romeo Giulia; an unknown car, another make and another Alfa model (Stelvio, Giulietta, MiTo...) are all refused.
`GET /api/car` (session/carinfo.py): what kind of car this is (`traits`: make, `powertrain` ice|hybrid|ev|null, `fuel`, `likely_ev`, `has{rpm,coolant,oil,...}` = true/false/null for what the last scan got answered) and what AutoCAN knows for that make, as `rows[{key,title_nl,state ja|beperkt|nee|onbekend,text_nl}]` for standard values, extra values (OBDb), CAN files (opendbc), code explanations and functions, plus `notes_nl` per kind of car and `summary_nl`. The same `traits` (plus `gear_estimate`) are in `State.car`; `State.dev_tools` is true only with `--sim`/`--sim-auto` or `AUTOCAN_DEV=1`. `GET /api/coding/catalog` also returns `applies` (true for an Alfa Romeo, false for another known make, null unknown) and `POST /api/coding/plan` refuses the built-in Giulia catalogue for another make.
`Settings` gained `mode` ("eenvoudig"|"expert"); `agent_level` and `integrations` appear there read-only and belong to `agent/store.py` and `extras/integrations.py`.

## Tunen (docs/V4.md, `tune/routes.py`)
Read docs/V4.md first (rules T1-T8). Nothing here has been tested on a real car or ECU. H = human only: the UI token header and,
for anything but GET, our own Origin; an agent's `Authorization` or the MCP marker never counts (403 `blocked`). Errors as above
(400 `bad_request` with a Dutch text, 403 `blocked`, 404, 409 `not_connected`/`busy`, 422 `unsupported`). A refusal by the limits
also carries `issues: LimitIssue[]`; a flash refusal carries `problems: string[]`.
- `GET /api/tune/status` -> `{sim, ident, family, family_confidence, notes[], legal[], oil_advice, plugins[], user_plugins_enabled,
  limits{drivetrain_limit_nm, profile, text}, profiles[{id,title_nl,explain_nl,not_promised_nl,max_delta,detail}], journal_pending,
  images, defs, logs, agent_proposals[], can_flash}`. `POST /api/tune/ident {address?}` (read-only 0x22; default engine 7E0, on the
  simulator with `tune_ecu` its fake engine computer) -> `{ident, family, confidence, can_flash, notes}`. `GET /api/tune/families`.
- Images: `GET /api/tune/images` `{items: CalImage[]}` (+`family`); `POST /api/tune/images` multipart `file` (+`label`) -> CalImage
  (+`checksum`); `POST /api/tune/images/{id}/stock` H `{confirm:true, attach_ident?}` (attaches the identified ECU when the image has
  none; edited images never become stock); `DELETE /api/tune/images/{id}` H (never the stock image).
- Definitions: `GET /api/tune/defs` `{items:[{id,name,fmt,tables,family,warnings,base_address,roles}]}`; `POST /api/tune/defs`
  multipart `file` (+`base_address`, needed for A2L); `PUT /api/tune/defs/{id}/roles` H `{table, role|null}` (roles are never
  guessed; a human tags them).
- `GET /api/tune/tables?image=&def=` `{items:[{name,category,role,forbidden,forbidden_reason,unit,rows,cols,description,editable,
  changed}], warnings, stock}`; `GET /api/tune/table?image=&def=&name=` values, raw, x, y, axes, `stock` (values of the stock image).
- `POST /api/tune/check {image,def,edits[{table,row,col,value}],axis_edits?[{table,axis:x|y,index,value,reason?}],profile?,
  confirm_axis? (H only)}` -> `{issues, blocking, profile, axis_needs_confirm}`.
  `POST /api/tune/apply` H (same body) -> `{image, issues, checksum, checksum_fixed}`; refused (403 + `issues`) on any `blok`.
  Axis points: only an axis with `editable` (a reversible scale from the definition), never of a forbidden table, the axis stays
  strictly increasing, and a point more than 10 % from stock is `blok` (rule `T3-as-bevestig`) unless the human sends
  `confirm_axis:true`. `GET /api/tune/diff` adds `{kind:"as", table, axis, points[{index,a,b,delta}]}` items.
  The checksum is re-fixed only by a verifying checksum plug-in and only when the base image verified (today: the simulator).
- `GET /api/tune/diff?a=&b=&def=` `{items}` (per table cells a/b/delta, or byte ranges). `POST /api/tune/propose {profile,image,def}`
  -> `{editset{edits[{table,row,col,value,old,at,reason}],profile,author,note}, issues, explanation_nl, not_promised_nl, applied:false}`.
  From an agent it is stored as a proposal (`proposal{id,text}`, listed in status) and never applied.
- `PUT /api/tune/limits` H `{drivetrain_limit_nm|null, profile?, confirm:true}`; `GET|PUT /api/tune/plugins` (PUT H
  `{enabled, confirm}`: loads method plug-ins from `<home>/tune/plugins/`, default off).
- `GET /api/tune/export/{id}?def=` H: zip with the image and `manifest.json` (stock/edited sha256, edits, profile, author, diff,
  issues, limits, checksum status, `test_status: "niet getest op een echte auto"`, legal notes). Refused for an edited image that
  changes a forbidden table, breaks a limit, or has no stock image / definition to check against.
- Logs: `POST /api/tune/logs/start {name,hz}` · `POST /api/tune/logs/stop` · `GET /api/tune/logs` `{items, running}` ·
  `GET /api/tune/logs/{id}/health?baseline=` -> `{health: Health, wot[], series{t, keys{col:[]}, wot[[t0,t1]]}}`.
- Flash (T4): `POST /api/tune/flash/backup` H `{charger_connected}` reads a full backup via the method plug-in (stored with sha256 +
  HMAC, imported as stock); `POST /api/tune/flash/preflight` H `{image, def?, charger_connected, serial?}` -> `{ok, problems[],
  checks[{id,label,ok:true|false|null,detail,human}], issues, backup_id}`; `POST /api/tune/flash/start` H `{image, def?, serial,
  charger_connected, dry_run}` (`dry_run:true` first, same image; then the real write runs in the background under the coding write
  lock); `GET /api/tune/flash/status` `{state idle|running|done|failed|aborted, phase, progress, events, recovery[], verify, dry_run,
  dry_run_done_for, journal_pending}`; `POST /api/tune/flash/abort` H; `POST /api/tune/flash/dismiss` H (forget the journal of an
  interrupted flash after following its recovery steps).
- Agent tools (docs/V4.md T6): level 1 `tune_status`, `tune_families`, `tune_ident`, `tune_list_images`, `tune_list_defs`,
  `tune_tables`, `tune_table`, `tune_diff`, `tune_check`, `tune_list_logs`, `tune_log_health`; level 2 `tune_log_start`,
  `tune_log_stop`, `tune_propose`. Never directly: apply, export, flash, stock, limits, plug-ins, roles (`agent/policy.py`
  `TUNE_NEVER`); since v4.2 an agent may request all of these except plug-ins (section v4.2 below).

### Tunen v4.1: de AI-lus (docs/V4.md "v4.1 AI-lus")
- Logger config: `GET /api/tune/logs/config` · `POST /api/tune/logs/config {columns?: [col], hz: 1-20, extra?: {col: bus key},
  dids?: [{name, address, did, expression, unit?, source?, note?}]}` (max 8 DIDs; service 0x22 only, physical address 700-7FF
  except 7DF or 18DAxxxx; formula required, never invented; read through the manufacturer poller at most once a second, the
  poller's previous selection is restored at stop). `POST /api/tune/logs/start {name, hz?, note?}` uses this config and returns
  `{id, status, warnings[]}`.
- Live: `GET /api/tune/logs/live?since=<cursor>&max=1-600&wait=0-10` -> `{active, id, cursor, more, lost, columns, units,
  row_format: ["t", ...], rows: [[t, ...]], events: [{seq, t, kind: wot_start|wot_end|klop_indicatie, text, value}], hz}`;
  `null` = unknown. Pass the returned `cursor` as the next `since`. `GET /api/tune/logs/now` -> newest row `{values{col:{value,
  unit,label}}, in_wot, events, unknown[]}`.
- Import: `POST /api/tune/logs/import` multipart `file` (+ `name`, `mapping` JSON `{header: column|""}`, `units` JSON
  `{header: unit}`, `time_column`, `hz`, `role` H, `session`) or JSON `{csv, name?, mapping?, units?, time_column?, hz?, session?}`
  (8 MB cap; agents: about 0.9 MB per call) -> `{id, rows, duration_s, columns, mapping[], warnings[]}`. Only exact unit
  conversions; unknown or missing units on pressure/temperature/speed are kept as extra columns, AFR never becomes lambda.
- `GET /api/tune/logs/{id}/query?columns=a,b&t_from=&t_to=&max_points=1-2000&where=pedal>90 and rpm>=3000` -> `{columns, units,
  rows, matched, returned, step, stats{col:{n,min,max,mean}}, annotations}` (stats over all matching rows).
  `GET /api/tune/logs/compare?a=&b=` -> `{a:{wot[]}, b:{wot[]}, bins[{column, rpm, a_mean, b_mean, delta}], only_in_a, only_in_b,
  notes_nl}`. `POST /api/tune/logs/{id}/notes {t, text}` -> note (shown in query `annotations`).
- Free-form proposal: `POST /api/tune/edits/propose {image, def, edits[{table,row,col,value,reason}], note?, profile?, session?}`
  -> `{proposal{id,text}, editset{edits[{...,old,at}]}, issues, blocking, applied:false, session_step}`. A forbidden table is
  refused (403) at once; a missing reason is 400. Stored (signed `<home>/tune/proposals.json`, max 50) and shown in
  `status.agent_proposals` / `GET /api/tune/proposals`. Only `POST /api/tune/apply` H applies; `apply` accepts `session` and
  `proposal` to log an `applied` step.
- Werkboek: `GET|POST /api/tune/sessions {goal, title?, ecu_key?}` · `GET /api/tune/sessions/{id}` · `POST
  /api/tune/sessions/{id}/steps {kind: note|log|health|proposal|verdict (+applied H), text, ref?, verdict?: goed|let_op|stop|onbekend}`
  · `GET /api/tune/sessions/{id}/markdown` (text/markdown). Files `<home>/tune/sessions/ts_*.json` with HMAC; an altered file is
  `trusted:false` and read-only. Steps are append-only.
- Agent tools: level 1 `tune_live_read`, `tune_live_now`, `tune_log_query`, `tune_log_compare`, `tune_proposals`,
  `tune_session_list`, `tune_session_get`, `tune_session_markdown`; level 2 `tune_log_config`, `tune_log_import`, `tune_log_note`,
  `tune_propose_edits`, `tune_session_create`, `tune_session_step`. The never-list is unchanged.

### v4.2 "AI vraagt, jij keurt goed" (docs/V4.md, section v4.2)
- `POST /api/tune/requests {kind, params, reason (>= 10 chars), session?}` -> `{request, text}`. `kind` and its `params` (unknown
  keys are 400; `charger_connected`, `serial`, `confirm` never come from an agent):
  `apply {proposal} | {image, def, edits[{table,row,col,value,reason}], profile?, note?}` · `export {image, def?}` ·
  `mark_stock {image, ecu?{family, serial, hardware?, software?}}` · `set_limits {drivetrain_limit_nm?, profile?}` ·
  `set_roles {def, roles{table: role|null}}` · `flash {image, def?}` · `mapfind_save` and `checksum_fix` (v5, see below). Refused at request time: a forbidden table (T2, 403), a
  blocking limit issue (403), plug-ins / delete / backup / abort / dismiss (403, never requestable). Stored with the exact
  normalised params, `agent` (`agent:<token name>`), `reason`, `check {stock, limits, issues, diff, summary}`, `expires` (+24 h);
  signed `<home>/tune/requests.json` (file HMAC + one per request); at most 20 open.
- `GET /api/tune/requests` -> `{items, open, trusted, warning}` · `GET /api/tune/requests/{id}` -> one request `{id, kind, kind_nl,
  params, agent, reason, session, created, expires, state: wacht|bezig|uitgevoerd|mislukt|geweigerd|verlopen, check, recheck,
  result, error, needs[], trusted}`.
- `POST /api/tune/requests/{id}/approve` **UI-only** `{confirm:true}` (+ `drivetrain_limit_nm` retyped for `set_limits`,
  + `confirm_axis:true` when the request's `needs` holds `confirm_axis` (an `apply` with `axis_edits` that shift a point > 10 %),
  + `charger_connected:true` and `serial` for `flash`). Re-checks policy, stock (a changed stock image ends the request), limits;
  runs the same human method as the app's buttons with exactly the stored params; one-shot (a replay is 403); an expired or
  altered request is 403. For `flash`: a dry-run (no bus traffic) and the full T4 preflight with the human's confirmation first;
  T4 problems are 403 and keep the request waiting; then the write starts (follow `GET /api/tune/flash/status`). `export` writes the
  zip to `<home>/tune/exports/` (`result.file`). `POST /api/tune/requests/{id}/reject` **UI-only** `{reason?}`.
- Read-only checks for an agent: `POST /api/tune/checks/preflight {image, def?}` -> `{checks, problems, issues, backup_id,
  ok_except_human}` (reads speed/rpm/voltage like the human preflight; changes nothing) and `POST /api/tune/checks/dry_run
  {image, def?}` -> the dry-run result with `counts_for_flash: false` (no bus traffic; never counts as the human's dry-run).
- Audit: a request with `session` adds a werkboek step (`proposal` by the agent; `applied` for apply/flash or `note` by the human
  on approval/refusal); every request, approval and refusal is also in the agent log (Agents screen).
- Agent tools: level 1 `tune_requests_list`, `tune_request_status`; level 2 `tune_request_action` (the agent name comes from its
  token), `tune_preflight`, `tune_flash_dry_run`. `TUNE_NEVER` stays: no tool applies, exports, flashes, marks stock or sets
  limits/roles itself, and none approves.

## Tunen pro (docs/V5.md, `tune/pro/*_routes.py`, wired by `tune/pro/wiring.py`)
**H** = human only (UI token + Origin; the route checks it and `server/app.py` fences it a second time). Nothing here was tested
on a real car. Agents reach the non-H routes through the tools listed in docs/V5.md.
- Eerste test `/api/tune/pro/firsttest`: `GET status` · `GET|POST runs {label?, include_gps? (H only)}` · `GET runs/{id}` ·
  `POST runs/{id}/steps/{step}` (step: adapter, buses `{window_s, autobaud (H only)}`, sgw, ecus, obd_pids, mfr_dids `{dids[], ecu}`,
  idle_log/drive_log `{seconds}`, health) · `POST runs/{id}/cancel` · `GET runs/{id}/report?format=json|markdown|both&gps=1 (H)` ·
  `POST runs/{id}/save` **H** · `GET reports`, `GET reports/{id}`. Read-only adapter: OBD 01/02/03/07/09/0A and UDS 0x22 only.
- Kaartzoeker `/api/tune/pro/mapfind`: `POST scan {image, min_len?, max_len?}` · `GET candidates?image&confidence&kind&offset&limit`
  · `GET preview?image&id` · `POST compare {a, b}` · `POST export {image, name?, maps[{id, name, scale?, unit?, role?}]}` (role
  dropped unless H) · `POST save` **H** (stores the definition). Forbidden names (T2) are refused.
- Editor `/api/tune/pro/editor`: `GET packs?image&def` · `POST sessions {image, def, tables[]|pack}` · `GET sessions/{id}` ·
  `POST sessions/{id}/op {table|tables[], op, sel, params}` · `POST sessions/{id}/undo|redo|reset|copy|check` ·
  `GET sessions/{id}/editset` (-> `{edits, axis_edits, count, axis_count}`) · `POST sessions/{id}/axis {table, axis, index,
  value}|{table, axis, values[]}` (strictly increasing; one undo step) · `POST sessions/{id}/check {profile?, confirm_axis? (H)}`
  · `POST sessions/{id}/propose {reason, note?, profile?, session?}` (stores a checked proposal, never applies) · `POST axis
  {def, table, axis}` -> `{editable, reason, rules[]}` · `GET compare?def&table&images=a,b&ref`. Session tables carry
  `x_editable/y_editable/x_reason/y_reason/x_base/y_base/axis_changed`. In-memory sessions; applying stays `POST /api/tune/apply` (H).
- Formaten `/api/tune/formats`: `GET` · `POST sniff` (multipart preview) · `POST import` **H** (HEX/S-record/bin) ·
  `GET export/{id}?fmt=bin|ori|ihex|s19|s28|s37&base&reclen` **H** · `POST split {image, regions[{name,start,size}], store?}`
  (`store:true` H) · `POST merge` **H** · `POST defs` **H** (merge RomRaider/ECUFlash files).
- Checksums `/api/tune/checksums`: `GET` (plug-ins, sources, licences, coverage) · `GET algorithms` · `POST report {image,
  family?, plugin?}` · `POST calc {image, algorithm, start, end, init?}` · `POST fix` **H** (new child image) ·
  v7: `POST find` **H** `{image, images?[ids ≤16, same size], budget_s 1-300, ranges?}` → `{hypotheses[{algorithm (label),
  algorithm_id, start, end, store_at, order, order_id, transform, transform_id, matches, independent, sterk, text}], signatures[{start,
  length, text_nl}], complete, note_nl}` (read-only, one search at a time, 409 while busy) · `POST owner` **H** `{image, images?,
  hypothesis|hypotheses[], name, family?, confirm:true}` → owner row (checked on every image, saved as JSON, sha256-pinned, loaded
  into the checksum registry; see v7 below).
- Sensoren `/api/tune/pro/sensors`: `GET` · `GET protocols` · `GET log_columns?lambda&egt` · `PUT` **H** `{channels[]}` ·
  `POST start|stop` **H**.
- Dyno `/api/tune/pro/dyno`: `GET correction?std&t_c&p_kpa&rh_pct` · `POST analyze {log, weight_kg, grade_pct?, std?, env?, save?
  (H), name?}` · `POST roadload {log, weight_kg}` · `POST average {a, b}` · `POST overlay {sheet, run|log, basis?, corrected?}` ·
  `GET runs`, `GET runs/{id}`, `DELETE runs/{id}` **H** · `GET sheets`, `GET sheets/{id}`, `POST sheets` **H** (multipart CSV),
  `DELETE sheets/{id}` **H**.
- Signalen `/api/tune/pro/discover`: `GET status` (+ `modules[{key, name, critical}]` of the last scan, for the picker) · `POST probe {ecu, dids[]|from,to}` · `GET probe/{id}` · `POST record/start
  {ecu, dids[], per_did_hz?, refs?, name?, max_seconds?}` · `POST record/stop` · `GET record/status` · `GET traces` ·
  `POST analyse {trace, refs?, min_samples?}` · `GET proposals?status&trace` · `POST proposals/{id}/confirm` **H**
  `{confirm:true, name, accept_low?}` · `POST proposals/{id}/reject` **H** · `POST proposals/{id}/request {name, reason}` (agent) ·
  `GET requests`, `GET requests/{id}` · `POST requests/{id}/approve|reject` **H** · `GET confirmed` (`log_dids` for
  `/api/tune/logs/config`). Module keys match case-insensitively (`7E0` = `7e0`); an unknown key lists the known ones. A recording
  polls its reference signals itself (poll group `discover`). An agent cannot stop a recording a human started.
- Werkplaats `/api/tune/workshop` (**H** for every method, also GET): `customers` GET/POST, `customers/{id}` GET/PUT/DELETE
  `{confirm:true}`, `customers/{id}/export`; `vehicles` GET(?customer)/POST, `vehicles/{id}` GET/PUT/DELETE, `POST
  vehicles/{id}/files`; `jobs` GET(?vehicle)/POST, `jobs/{id}` GET/PUT, `POST jobs/{id}/close`, `GET jobs/{id}/report` (HTML);
  `GET search?q`; `POST exchange/export|verify|import`. Not H: `GET vehicles/{id}/history` (anonymised).
- v4.2 request kinds added: `mapfind_save {image, name?, maps[{id, name, scale?, unit?}]}` (a role is always dropped) and
  `checksum_fix {image, plugin?}`; same flow as the other kinds (approve **H**, re-check, one-shot).

## v6 werkplaatstablet (docs/V6.md, `service/routes.py` + `service/tools_routes.py`, wired by `service/wiring.py`)

All under `/api/v6/`. **H** = human only: `server/app.py` `_UI_ONLY_V6` refuses POST/PUT/DELETE without the UI token +
Origin, and every H handler checks `is_human` itself as well. Shapes: see the shared contracts in docs/V6.md §6.

| Method | Path | Who | Returns |
|---|---|---|---|
| GET | `status` | all | `{session, bus[], sgw{state,label_nl}, battery_v, adapter{name,wired}, estop, mode, run}` |
| GET | `topology` | all | `{scanned_at, buses[], gateway{present,state,label_nl}, modules[ModuleBrief]}` |
| POST | `topology/scan` | all (agent level 2) | `{job_id}` (existing jobs API) |
| GET | `modules/{key}` | all | ModuleBrief + `identification[]` (never the VIN) |
| POST | `modules/{key}/ident/read` | all | `{key, ident:[{did, name, value}]}` |
| GET / POST | `modules/{key}/dtcs` / `.../dtcs/read` `{mask?}` | all | DtcList (status byte + 8 bits) |
| GET | `modules/{key}/dtcs/{dtc_hex}/detail` | all | DtcDetail: 0x19 04 snapshot (only standard-length DIDs decoded, rest raw hex), 0x19 06 raw |
| POST | `modules/{key}/dtcs/clear` | **H** | `{ok, cleared, before, after, nrc, text_nl}`; stationary, noodstop off, SGW not blocking |
| POST | `modules/{key}/dids/read` `{dids:['0xF187'] (max 32)}` | all | `{values:{'F187':{hex,text,error_nl}}}` |
| GET | `recipes?module=&kind=&category=` · `recipes/{id}` | all | `{items:[RecipePublic], disclaimer_nl}` · RecipePublic |
| POST | `runs/preflight` `{recipe_id, ecu_key, params}` | all | Preflight; `run_token` (single use, 120 s, bound to recipe+module+params) only for the human |
| POST | `runs` `{recipe_id, ecu_key, params, run_token, confirm:{approve:true, onbevestigd_ok}}` | **H** | RunJob |
| GET | `runs?limit=` · `runs/{id}` | all | `{items, active}` · RunJob |
| POST | `runs/{id}/answer` `{step_id, answer:'ok'|'nee'}` | **H** | RunJob |
| POST | `runs/{id}/stop` `{reason_nl?}` · `runs/stop-all` | all | RunJob · `{ok}` (stopping is always allowed) |
| GET | `udslog?since=` | all | `{entries:[UdsLogEntry], seq}`; 0x27 data as `xx`; WS event `uds` |
| POST | `requests` `{recipe_id, ecu_key, params, reason_nl}` | agent level 2 | request `{id, state:'open', by}`; never runs anything |
| GET | `requests` | all | `{items}` |
| POST | `requests/{id}/approve` · `requests/{id}/reject` | **H** | Preflight (the human then starts through the wizard) · request |
| * | `learn/*`, `replace/*`, `report/*`, `displays/*` | see docs/V6.md §6 | tools package (`service/tools_routes.py`) |

WS events: `uds` (UdsLogEntry), `service_run` (RunJob on every change), `v6_live` (display values; hub keeps the last 4).
Agent tools: level 1 `v6_status, v6_topology, v6_module, v6_module_dtcs, v6_dtc_detail, v6_recipes, v6_recipe, v6_runs,
v6_run, v6_udslog, v6_reports, v6_report`; level 2 `v6_scan, v6_preflight` (never a token), `v6_request_run, v6_run_stop`.

## v7 eigen methode, sleutel en checksum (docs/V7.md §4, `tune/pro/owner_routes.py` + `tune/owner.py`)

Every method is **H** (UI token; changes also need Origin): fenced in `server/app.py` (`_UI_ONLY_V7`), in the handler, and in
`agent/policy.V7_HUMAN_ONLY_PATH`. Agents, MCP and scripts get 403.

| Method | Path `/api/v7/owner…` | Result |
|---|---|---|
| GET | `` | `{methods[], key_files[], checksum_defs[]}` rows `{id, kind, name, file, sha256, pinned_sha256, approved, state (aan / uit / gewijzigd / niet_goedgekeurd), added, family?}` + `enabled, dir, warning_nl, checksum_errors`. Lists files and pins; never imports. |
| POST | `/methods` · `/key_files` `{name, path \| content_b64, sha256, confirm:true}` | row. `path` = absolute path of a regular file on this computer (or a base64 upload), ≤256 KB (methods) / 64 KB (key files), must be valid Python and match `sha256`. Copied to `<home>/tune/plugins/<slug>.py` or `…/keys/<slug>.py` (0600, name made by AutoCAN, never overwrites); pin in the signed `tune/manager.json`. Not imported. |
| POST | `/{kind}/{id}/approve` `{sha256, confirm:true}` | row: re-pins a file in `<home>` after it changed (sha256 must match the file now). |
| DELETE | `/{kind}/{id}` (`kind` = methods, key_files, checksum_defs) | `{ok, id}`: file and pin removed (checksum definitions unregistered). |

Loading: `tune/plugins.py` executes a method plug-in only when it is pinned and its bytes match the pin, on every load; the
flasher (`TuneManager._plugin_for`) then picks it only for a family listed in its `families`. Key files go through
`plugins.load_key_file` with the same pin. Owner checksum definitions are loaded by `owner_checksum.load_all` at start and after
each change (pins in `checksum_digests`).

## v8 and v9 areas (`/api/v8/<area>/`, `/api/v9/<area>/`, docs/V8.md, docs/V9.md)

Each area registers its own routes (`<area>/routes.py`, `v9/<area>/routes.py`); the docstring there says what each one gives. Two rules hold
for all of them: every request that changes something is **H** (`guard_mw` refuses it first, `need_human()` in the handler a second time), and
a part that cannot start only logs that, its addresses then answer 404. Reads are open on this computer, except `v9/garage` (customers) and
`v9/program/backup`, where reading is **H** too.

### `/api/v9/program/`
| | Path | |
|---|---|---|
| GET | `backup` | `{items[{name, bytes, created, auto}], left_out, bytes, recordings_bytes, pending, restored}` |
| POST | `backup/make` `{recordings}` | a job `program_backup`; its result has `name`, `signed`, `left_out`. `GET backup/code/{job}` gives the restore code once |
| POST | `backup/check` (the file as body) | `{id, files, skipped, bytes, created, autocan, signed, left_out}`; nothing is changed yet |
| POST | `backup/pending` `{id, code?}` | prepared; put back at the next start, after a backup of what is there. DELETE undoes it |
| GET | `log`, `log/file` | the last unexpected stop; the log as text without VINs |
| GET, PUT | `connect` `{auto}` | connect to the last adapter at start |
| GET, PUT, POST | `update` `{auto}`, `update/check` | newer version; the daily check is off until you switch it on |
| GET, POST, DELETE | `plugins`, `plugins/approve` `{file, sha256}`, `plugins/off`, `plugins/{file}` | see [PLUGINS.md](PLUGINS.md) |
| GET, PUT, POST, DELETE | `notify` `{name, kind, url, token?, enabled}`, `notify/test`, `notify/{name}` | where scripts may send a message; a token is stored, never shown |
| GET | `languages` | `{languages[{code, name, locale, machine, coverage}]}` |

## LAN (`--lan`, server/lan.py)
| GET | `/pair` | – | pairing page (the only thing an unpaired device can load) |
| POST | `/pair` | form `code` | 303 + `Set-Cookie: autocan_pair` (HttpOnly, SameSite=Strict); 403 wrong code; 429 too many tries |
| GET | `/api/lan` | – | `{enabled, url, devices, code?}`; `code` only for the UI on this computer |
| DELETE | `/api/lan/devices` | – (**UI-only**) | `{ok}`; every device must pair again |

Devices other than this computer need the cookie for everything else: `/api/*` answers 401 code `pair_required`, pages redirect to `/pair`.
Host must be this machine (name or a non-public IP) with the right port; Origin must be our own.

**UI-only routes** (and `PUT /api/settings`) answer 403 unless the request carries `X-AutoCAN-UI: <token>`, where the token is a random per-process secret that the server writes into the `index.html` it serves (`<meta name="autocan-ui-token">`); the UI-only POST/PUT/DELETE routes also need the app's own `Origin`, which the browser UI always sends. A constant like `1` no longer works. This keeps a script, an agent/MCP client or another website from acting as the human; it does not stop a process on the same computer that deliberately fetches the page.
Requests with the `X-AutoCAN-Client` marker (sent by `python -m autocan mcp`) are refused on everything except `/api/agent/call` and `/api/agent/tools`.

**Refusal rules** apply to every path, not only these routes: free frames and raw UDS writes go through `session/guard.py`
(rijkritische ids, alleen-lezen modules, noodstop, 2E only via coding). See docs/V2.md.

## WebSocket `/api/ws`
Server → client messages `{type, data}`:
- `state` → `State` (on every change; at most 4/s)
- `job` → `Job` (progress updates)
- `vehicle` → `Vehicle`
- `live` → `{t, values: [Value]}` (each poll round)
- `monitor` → `{t, fps, dropped, rows: [Row] (only rows changed since last message), raw: [CanFrame.to_json()] (max 200, newest last)}` every 150 ms while running
- `log` → `{t, level, msg}`
- `toast` → `{level: "info"|"ok"|"warn"|"error", msg}`
- `signals` → `{t, values: {key: Signal}}` (only changed values, every 250 ms)
- `trip` → trip status; `trip_event` → `{trip_id, t, kind, severity, title_nl, advice_nl, values}`
- `perf` → perf status; `alert` → `{state: "actief"|"voorbij", kind, severity, title_nl, advice_nl, values, t}`
- `script` → script log entry

Client → server: `{type: "ping"}` → `{type: "pong"}`. The client reconnects with backoff and re-fetches `/api/state`.
