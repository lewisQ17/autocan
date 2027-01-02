# Every address of AutoCAN

Made from the program itself by `python -m autocan.v9.program.routedoc`; do not edit by hand. Shapes and rules of the main routes are in
[API.md](API.md). The same read routes are in the running program as OpenAPI 3.1: `GET /api/openapi.json`.

- **Query** and **Body** are the names the code reads. A name that is not used any more disappears by itself.
- **H** = only the human in the app: the request needs the token of the page and its Origin. Programs and agents get 403. They use
  `POST /api/agent/call` with a token from the Agents screen instead ([example](examples/README.md)).
- **h** = the handler looks who asks: something in it, or all of it, is only for the human.
- Everything listens on this computer only, unless you start with `--lan`; then every device pairs first.

## `/api/agent`

Access for programs and AI agents.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/agent/call` |  | `tool`, `args`, `rationale` |  |
| GET | `/api/agent/guide` |  |  |  |
| PUT | `/api/agent/level` |  | `level`, `share_vin` | H |
| GET | `/api/agent/log` | `n` |  |  |
| GET | `/api/agent/proposals` |  |  |  |
| POST | `/api/agent/proposals/{id}/approve` |  |  | H |
| POST | `/api/agent/proposals/{id}/reject` |  |  | H |
| GET | `/api/agent/status` |  |  |  |
| POST | `/api/agent/tokens` |  | `name` | H |
| DELETE | `/api/agent/tokens/{id}` |  |  | H |
| GET | `/api/agent/tools` |  |  |  |
| POST | `/api/agent/tools/{name}` |  |  |  |

## `/api/alerts`

Warnings while driving.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/alerts` |  |  |  |
| PUT | `/api/alerts` |  |  |  |

## `/api/attribution`

Sources and licences.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/attribution` | `full` |  |  |

## `/api/battery`

12 volt battery test.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/battery/test` |  |  |  |

## `/api/car`

What kind of car this is.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/car` |  |  |  |

## `/api/coding`

Read and change settings of modules, with backups.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/coding/apply` |  |  | H |
| GET | `/api/coding/backups` |  |  |  |
| GET | `/api/coding/backups/{id}/download` | `format` |  |  |
| POST | `/api/coding/backups/{id}/restore` |  |  | H |
| GET | `/api/coding/catalog` |  |  |  |
| POST | `/api/coding/critical/apply` |  |  | H |
| POST | `/api/coding/critical/plan` |  | `ecu`, `did` | H |
| POST | `/api/coding/critical/restore` |  |  | H |
| POST | `/api/coding/plan` |  |  |  |
| POST | `/api/coding/probe` |  |  | H |
| POST | `/api/coding/read` |  | `ecu`, `did` |  |

## `/api/connect`

Connect to an adapter.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/connect` |  | `options` | h |

## `/api/custom-pids`

Own values.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/custom-pids` |  |  |  |
| POST | `/api/custom-pids` |  |  |  |
| DELETE | `/api/custom-pids` | `id` | `id` |  |
| GET | `/api/custom-pids/export` | `format`, `dry` |  |  |
| POST | `/api/custom-pids/import` |  |  |  |
| PUT | `/api/custom-pids/{id}` |  |  |  |
| DELETE | `/api/custom-pids/{id}` | `id` | `id` |  |

## `/api/dbc`

Signal files.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/dbc` |  |  |  |
| POST | `/api/dbc/load` |  | `name` |  |
| DELETE | `/api/dbc/{name}` |  |  |  |

## `/api/decode`

Find out what unknown messages mean.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/decode/action` |  |  |  |
| GET | `/api/decode/bitflips` | `bus`, `id`, `x` |  |  |
| GET | `/api/decode/changed` | `since` |  |  |
| GET | `/api/decode/export.dbc` |  |  |  |
| GET | `/api/decode/export.json` |  |  |  |
| POST | `/api/decode/label` |  |  |  |
| GET | `/api/decode/messages` |  |  |  |
| POST | `/api/decode/start` |  | `reset` |  |
| GET | `/api/decode/status` |  |  |  |
| POST | `/api/decode/stop` |  |  |  |
| GET | `/api/decode/summary` |  |  |  |

## `/api/disconnect`

Let the adapter go.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/disconnect` |  |  |  |

## `/api/discover`

Adapters found on this computer and network.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/discover` | `ble` |  |  |

## `/api/doctor`

Check the adapter.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/doctor/run` |  |  |  |
| POST | `/api/doctor/run` |  |  |  |

## `/api/drive`

Values while driving.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/drive/watch` |  |  |  |
| DELETE | `/api/drive/watch` |  |  |  |

## `/api/dtc`

Fault codes: list, explanation, read again, clear.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/dtc` |  |  |  |
| POST | `/api/dtc/clear` |  |  | H |
| POST | `/api/dtc/read` |  |  |  |
| GET | `/api/dtc/triage` |  |  |  |
| GET | `/api/dtc/{code}/advice` | `mil_flashing`, `make` |  |  |

## `/api/dyno`

Power estimate.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/dyno` |  |  |  |
| POST | `/api/dyno/run` |  | `source`, `trip_id`, `max_wait_s` |  |
| DELETE | `/api/dyno/{id}` |  |  |  |

## `/api/ecus`

Control modules.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/ecus/scan` |  |  | h |
| GET | `/api/ecus/{key}/dids` |  |  |  |
| POST | `/api/ecus/{key}/didscan` |  |  | H |
| POST | `/api/ecus/{key}/dtcs` |  |  |  |

## `/api/export`

Take data along.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/export` |  |  |  |
| GET | `/api/export/catalog` |  |  |  |
| GET | `/api/export/file/{name}` |  |  |  |

## `/api/freeze`

The values stored with a fault code.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/freeze` |  |  |  |

## `/api/functions`

Functions of the car and recipes.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/functions` |  |  | h |
| GET | `/api/functions/align` |  |  |  |
| POST | `/api/functions/align/apply` |  |  | H |
| POST | `/api/functions/align/survey` |  |  |  |
| GET | `/api/functions/block` |  |  |  |
| DELETE | `/api/functions/block` |  |  | h |
| POST | `/api/functions/block/confirm` |  |  | h |
| GET | `/api/functions/learned` |  |  |  |
| POST | `/api/functions/learned` |  | `where` | h |
| POST | `/api/functions/learned/diff` |  | `before`, `after`, `index_base` |  |
| GET | `/api/functions/learned/export` | `ids` |  |  |
| POST | `/api/functions/learned/hunt` |  | `ecu`, `step`, `how` | H |
| POST | `/api/functions/learned/import` |  |  | h |
| GET | `/api/functions/learned/{id}` |  |  |  |
| DELETE | `/api/functions/learned/{id}` |  |  | h |
| POST | `/api/functions/learned/{id}/plan` |  | `want` | H |
| POST | `/api/functions/learned/{id}/state` |  |  |  |
| GET | `/api/functions/proxi` |  |  |  |
| DELETE | `/api/functions/proxi` |  |  |  |
| POST | `/api/functions/proxi/import` |  | `hex`, `text`, `index_base` |  |
| POST | `/api/functions/scan` |  |  |  |
| GET | `/api/functions/{id}` |  |  | h |
| POST | `/api/functions/{id}/plan` |  |  | h |
| GET | `/api/functions/{id}/preflight` | `want` |  | h |

## `/api/garage`

Cars.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/garage` |  |  |  |
| POST | `/api/garage` |  |  |  |
| PUT | `/api/garage` | `id` | `id` |  |
| DELETE | `/api/garage` | `id`, `confirm` |  |  |
| PUT | `/api/garage/{id}` | `id` | `id` |  |
| DELETE | `/api/garage/{id}` | `id`, `confirm` |  |  |
| GET | `/api/garage/{id}/facts` |  |  |  |

## `/api/gps`

Position.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/gps` |  |  |  |
| POST | `/api/gps` |  |  |  |

## `/api/history`

Earlier scans.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/history` |  |  |  |

## `/api/integrations`

MQTT, web address, InfluxDB.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/integrations` |  |  |  |
| PUT | `/api/integrations` |  |  | h |
| POST | `/api/integrations/test` |  | `target` | h |

## `/api/jobs`

Running and finished jobs.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/jobs/{id}` |  |  |  |
| POST | `/api/jobs/{id}/cancel` |  |  |  |

## `/api/kb`

Knowledge base.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/kb/dtc` | `q` |  |  |
| GET | `/api/kb/dtc-pack/{code}` | `make` |  |  |
| GET | `/api/kb/dtc/{code}` |  |  |  |
| GET | `/api/kb/pid/{pid}` |  |  |  |
| GET | `/api/kb/understanding` |  |  |  |
| GET | `/api/kb/vin/{vin}` |  |  |  |

## `/api/keuring`

Readiness for the periodic inspection.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/keuring` |  |  |  |

## `/api/lan`

Paired devices.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/lan` |  |  |  |
| DELETE | `/api/lan/devices` |  |  | h |

## `/api/lap-compare`

Compare laps.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/lap-compare` | `a`, `b` |  |  |

## `/api/laps`

Lap times.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/laps` |  |  |  |
| POST | `/api/laps` |  | `action`, `id` |  |
| GET | `/api/laps/{id}` |  |  |  |
| GET | `/api/laps/{id}/export.motec.csv` |  |  |  |
| GET | `/api/laps/{id}/route` |  |  |  |

## `/api/learn`

Learn a button from the traffic.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/learn/correlate` |  |  |  |
| POST | `/api/learn/start` |  |  |  |
| POST | `/api/learn/{id}/finish` |  |  |  |
| POST | `/api/learn/{id}/mark` |  | `phase` |  |
| POST | `/api/learn/{id}/save` |  | `index`, `name`, `as`, `max_speed_kmh` |  |

## `/api/learned`

Learned buttons.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/learned` |  |  |  |
| GET | `/api/learned.dbc` |  |  |  |
| DELETE | `/api/learned/{id}` |  |  |  |
| POST | `/api/learned/{id}/test` |  |  | H |

## `/api/live`

Which values are read continuously.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/live` |  |  |  |
| DELETE | `/api/live` |  |  |  |

## `/api/log`

The log on the screen and bookmarks.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/log` | `n` |  |  |
| POST | `/api/log/bookmark` |  | `note` |  |
| GET | `/api/log/bookmarks` |  |  |  |

## `/api/logs`

Convert log files.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/logs/convert` |  |  |  |
| GET | `/api/logs/formats` |  |  |  |

## `/api/maintenance`

Maintenance.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/maintenance` | `car` |  |  |
| POST | `/api/maintenance` |  |  |  |
| DELETE | `/api/maintenance` | `id` |  |  |
| DELETE | `/api/maintenance/{id}` | `id` |  |  |
| POST | `/api/maintenance/{id}/done` |  |  |  |

## `/api/mode06`

Self-tests of the engine.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/mode06` | `cached` |  |  |

## `/api/monitor`

The CAN monitor.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/monitor/clear` |  |  |  |
| POST | `/api/monitor/start` |  |  |  |
| POST | `/api/monitor/stop` |  |  |  |
| GET | `/api/monitor/table` |  |  |  |

## `/api/motec`

Export for track software.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/motec` |  |  |  |

## `/api/openapi.json`

This description as OpenAPI 3.1.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/openapi.json` |  |  |  |

## `/api/packs`

Car packs.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/packs` |  |  |  |
| GET | `/api/packs/example` |  |  |  |
| POST | `/api/packs/upload` |  |  |  |
| DELETE | `/api/packs/{id}` |  |  |  |

## `/api/perf`

Acceleration runs.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/perf` |  |  |  |
| POST | `/api/perf/arm` |  |  |  |
| DELETE | `/api/perf/arm` |  |  |  |

## `/api/pids`

Standard values this car supports.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/pids` |  |  |  |

## `/api/purchase-check`

Check before buying a car.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/purchase-check` |  |  |  |
| POST | `/api/purchase-check` |  |  |  |
| GET | `/api/purchase-check/report` |  |  |  |

## `/api/rates`

How often each value is read.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/rates` |  |  |  |
| GET | `/api/rates/hints` |  |  |  |

## `/api/record`

Start and stop a recording.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/record/mark` |  |  |  |
| POST | `/api/record/start` |  |  |  |
| POST | `/api/record/stop` |  |  |  |

## `/api/recordings`

Recordings on disk.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/recordings` |  |  |  |
| GET | `/api/recordings/{name}` |  |  |  |
| DELETE | `/api/recordings/{name}` |  |  |  |

## `/api/report`

Report of the last scan.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/report` |  |  |  |

## `/api/scan`

Read the car (a job).

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/scan` |  | `deep` | h |

## `/api/scripts`

Scripts: text, check, library, packs, log.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/scripts` |  |  |  |
| POST | `/api/scripts` |  |  |  |
| POST | `/api/scripts/check` |  | `text` |  |
| POST | `/api/scripts/estop` |  |  |  |
| POST | `/api/scripts/estop/release` |  |  | H |
| GET | `/api/scripts/examples` |  |  |  |
| GET | `/api/scripts/export.zip` |  |  |  |
| POST | `/api/scripts/format` |  | `text` |  |
| GET | `/api/scripts/library` | `compatible`, `category`, `q` |  |  |
| GET | `/api/scripts/library/{id}` |  |  |  |
| GET | `/api/scripts/library/{id}/download` |  |  |  |
| POST | `/api/scripts/library/{id}/install` |  |  |  |
| GET | `/api/scripts/log` |  |  |  |
| GET | `/api/scripts/names` |  |  |  |
| GET | `/api/scripts/packs` |  |  |  |
| GET | `/api/scripts/packs/{id}` |  |  |  |
| POST | `/api/scripts/packs/{id}/install` |  |  |  |
| POST | `/api/scripts/upload` |  |  |  |
| POST | `/api/scripts/validate` |  | `text` |  |
| GET | `/api/scripts/{id}` |  |  |  |
| PUT | `/api/scripts/{id}` |  |  |  |
| DELETE | `/api/scripts/{id}` |  |  |  |
| POST | `/api/scripts/{id}/disable` |  |  |  |
| GET | `/api/scripts/{id}/download` |  |  |  |
| POST | `/api/scripts/{id}/dry-run` |  |  |  |
| POST | `/api/scripts/{id}/enable` |  |  |  |

## `/api/send`

Send one CAN frame (only when sending is allowed).

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/send` |  |  | H |

## `/api/settings`

Settings.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/settings` |  |  |  |
| PUT | `/api/settings` |  |  | H |

## `/api/sgw`

Security gateway.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/sgw` |  |  |  |

## `/api/signals`

Every current value.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/signals` |  |  |  |

## `/api/sim`

Press a switch of the simulated car.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/sim/press` |  |  |  |

## `/api/state`

Everything the screens need at once: connection, settings, counters.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/state` |  |  |  |

## `/api/trip`

Start and stop a trip.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/trip/start` |  |  |  |
| POST | `/api/trip/stop` |  |  |  |

## `/api/trip-compare`

Compare two trips.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/trip-compare` | `a`, `b` |  |  |

## `/api/trips`

Trips.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/trips` |  |  |  |
| GET | `/api/trips/{id}` |  |  |  |
| DELETE | `/api/trips/{id}` |  |  |  |
| GET | `/api/trips/{id}/export.motec.csv` |  |  |  |
| GET | `/api/trips/{id}/export.{fmt}` |  |  |  |
| GET | `/api/trips/{id}/route` |  |  |  |

## `/api/tune`

Tables of the engine computer: files, limits, proposals, writing.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/tune/apply` |  |  | H |
| POST | `/api/tune/check` |  |  |  |
| POST | `/api/tune/checks/dry_run` |  |  |  |
| POST | `/api/tune/checks/preflight` |  |  |  |
| GET | `/api/tune/defs` |  |  |  |
| POST | `/api/tune/defs` |  |  |  |
| PUT | `/api/tune/defs/{id}/roles` |  |  | h |
| GET | `/api/tune/diff` | `a`, `b`, `def` |  |  |
| POST | `/api/tune/edits/propose` |  |  | h |
| GET | `/api/tune/export/{id}` | `def` |  | h |
| GET | `/api/tune/families` |  |  |  |
| POST | `/api/tune/ident` |  |  |  |
| GET | `/api/tune/images` |  |  |  |
| POST | `/api/tune/images` |  |  | h |
| DELETE | `/api/tune/images/{id}` |  |  | h |
| POST | `/api/tune/images/{id}/stock` |  |  | H |
| PUT | `/api/tune/limits` |  |  | h |
| GET | `/api/tune/plugins` |  |  |  |
| PUT | `/api/tune/plugins` |  |  | h |
| GET | `/api/tune/proposals` |  |  |  |
| POST | `/api/tune/propose` |  |  | h |
| GET | `/api/tune/status` |  |  |  |
| GET | `/api/tune/table` | `image`, `def`, `name` |  |  |
| GET | `/api/tune/tables` | `image`, `def` |  |  |

## `/api/tune/checksums`

Checksums of an image.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/tune/checksums` |  |  |  |
| GET | `/api/tune/checksums/algorithms` |  |  |  |
| POST | `/api/tune/checksums/calc` |  | `image`, `algorithm`, `start`, `end`, `init` |  |
| POST | `/api/tune/checksums/find` |  | `budget_s`, `ranges` | H |
| POST | `/api/tune/checksums/fix` |  |  | H |
| POST | `/api/tune/checksums/owner` |  | `confirm`, `hypotheses`, `hypothesis`, `name`, `family` | H |
| POST | `/api/tune/checksums/report` |  | `image`, `family`, `plugin` |  |

## `/api/tune/flash`

Writing an engine computer.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/tune/flash/abort` |  |  | H |
| POST | `/api/tune/flash/backup` |  |  | H |
| POST | `/api/tune/flash/dismiss` |  |  | H |
| POST | `/api/tune/flash/preflight` |  |  | H |
| POST | `/api/tune/flash/start` |  |  | H |
| GET | `/api/tune/flash/status` |  |  |  |

## `/api/tune/formats`

Calibration files of other formats.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/tune/formats` |  |  |  |
| POST | `/api/tune/formats/defs` |  |  | H |
| GET | `/api/tune/formats/export/{id}` | `fmt`, `base`, `reclen` |  | H |
| POST | `/api/tune/formats/import` |  |  | H |
| POST | `/api/tune/formats/merge` |  | `parts`, `size`, `fill`, `label` | H |
| POST | `/api/tune/formats/sniff` |  |  |  |
| POST | `/api/tune/formats/split` |  | `image`, `regions`, `store` | h |

## `/api/tune/logs`

Logs for tuning.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/tune/logs` |  |  |  |
| GET | `/api/tune/logs/compare` | `a`, `b` |  |  |
| GET | `/api/tune/logs/config` |  |  |  |
| POST | `/api/tune/logs/config` |  |  |  |
| POST | `/api/tune/logs/import` |  | `csv` | h |
| GET | `/api/tune/logs/live` | `since`, `max`, `wait` |  |  |
| GET | `/api/tune/logs/now` |  |  |  |
| POST | `/api/tune/logs/start` |  |  |  |
| POST | `/api/tune/logs/stop` |  |  |  |
| GET | `/api/tune/logs/{id}/health` | `baseline` |  |  |
| POST | `/api/tune/logs/{id}/notes` |  |  |  |
| GET | `/api/tune/logs/{id}/query` |  |  |  |

## `/api/tune/pro`

Editor, map search, dyno, first test, own read-out.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/tune/pro/discover/analyse` |  |  |  |
| GET | `/api/tune/pro/discover/confirmed` |  |  |  |
| POST | `/api/tune/pro/discover/probe` |  |  |  |
| GET | `/api/tune/pro/discover/probe/{id}` |  |  |  |
| GET | `/api/tune/pro/discover/proposals` | `status`, `trace` |  |  |
| POST | `/api/tune/pro/discover/proposals/{id}/confirm` |  |  | H |
| POST | `/api/tune/pro/discover/proposals/{id}/reject` |  |  | H |
| POST | `/api/tune/pro/discover/proposals/{id}/request` |  |  |  |
| POST | `/api/tune/pro/discover/record/start` |  |  |  |
| GET | `/api/tune/pro/discover/record/status` |  |  |  |
| POST | `/api/tune/pro/discover/record/stop` |  |  |  |
| GET | `/api/tune/pro/discover/requests` |  |  |  |
| GET | `/api/tune/pro/discover/requests/{id}` |  |  |  |
| POST | `/api/tune/pro/discover/requests/{id}/approve` |  |  | H |
| POST | `/api/tune/pro/discover/requests/{id}/reject` |  |  | H |
| GET | `/api/tune/pro/discover/status` |  |  |  |
| GET | `/api/tune/pro/discover/traces` |  |  |  |
| POST | `/api/tune/pro/dyno/analyze` |  | `log`, `std`, `save`, `name` | h |
| POST | `/api/tune/pro/dyno/average` |  | `a`, `b` |  |
| GET | `/api/tune/pro/dyno/correction` | `t_c`, `p_kpa`, `rh_pct`, `std` |  |  |
| POST | `/api/tune/pro/dyno/overlay` |  | `sheet`, `basis`, `corrected` |  |
| POST | `/api/tune/pro/dyno/roadload` |  | `log` |  |
| GET | `/api/tune/pro/dyno/runs` |  |  |  |
| GET | `/api/tune/pro/dyno/runs/{id}` |  |  |  |
| DELETE | `/api/tune/pro/dyno/runs/{id}` |  |  | H |
| GET | `/api/tune/pro/dyno/sheets` |  |  |  |
| POST | `/api/tune/pro/dyno/sheets` |  |  | H |
| GET | `/api/tune/pro/dyno/sheets/{id}` |  |  |  |
| DELETE | `/api/tune/pro/dyno/sheets/{id}` |  |  | H |
| POST | `/api/tune/pro/editor/axis` |  | `image`, `def`, `table`, `axis` |  |
| GET | `/api/tune/pro/editor/compare` | `images`, `table`, `def`, `ref` |  |  |
| GET | `/api/tune/pro/editor/packs` | `image`, `def` |  |  |
| POST | `/api/tune/pro/editor/sessions` |  | `image`, `def`, `tables`, `pack` |  |
| GET | `/api/tune/pro/editor/sessions/{id}` |  |  |  |
| POST | `/api/tune/pro/editor/sessions/{id}/axis` |  | `table`, `axis`, `index`, `value`, `values` |  |
| POST | `/api/tune/pro/editor/sessions/{id}/check` |  | `profile`, `confirm_axis` | h |
| POST | `/api/tune/pro/editor/sessions/{id}/copy` |  | `table`, `sel` |  |
| GET | `/api/tune/pro/editor/sessions/{id}/editset` |  |  |  |
| POST | `/api/tune/pro/editor/sessions/{id}/op` |  | `op`, `tables`, `sel`, `params`, `table` |  |
| POST | `/api/tune/pro/editor/sessions/{id}/propose` |  | `reason`, `note` | h |
| POST | `/api/tune/pro/editor/sessions/{id}/redo` |  |  |  |
| POST | `/api/tune/pro/editor/sessions/{id}/reset` |  | `table` |  |
| POST | `/api/tune/pro/editor/sessions/{id}/undo` |  |  |  |
| GET | `/api/tune/pro/extwrite/jobs` |  |  | h |
| POST | `/api/tune/pro/extwrite/jobs` |  |  | H |
| GET | `/api/tune/pro/extwrite/jobs/{id}` |  |  | h |
| POST | `/api/tune/pro/extwrite/jobs/{id}/checklist` |  |  | H |
| GET | `/api/tune/pro/extwrite/jobs/{id}/files/{which}` |  |  | h |
| POST | `/api/tune/pro/extwrite/jobs/{id}/finish` |  |  | H |
| POST | `/api/tune/pro/extwrite/jobs/{id}/snapshot/{phase}` |  |  |  |
| POST | `/api/tune/pro/extwrite/request` |  |  | h |
| GET | `/api/tune/pro/extwrite/status` |  |  | h |
| GET | `/api/tune/pro/firsttest/reports` |  |  |  |
| GET | `/api/tune/pro/firsttest/reports/{id}` |  |  |  |
| GET | `/api/tune/pro/firsttest/runs` |  |  |  |
| POST | `/api/tune/pro/firsttest/runs` |  | `include_gps` | h |
| GET | `/api/tune/pro/firsttest/runs/{id}` |  |  |  |
| POST | `/api/tune/pro/firsttest/runs/{id}/cancel` |  |  |  |
| GET | `/api/tune/pro/firsttest/runs/{id}/report` | `gps`, `format` |  | h |
| POST | `/api/tune/pro/firsttest/runs/{id}/save` |  | `gps` | H |
| POST | `/api/tune/pro/firsttest/runs/{id}/steps/{step}` |  |  | h |
| GET | `/api/tune/pro/firsttest/status` |  |  |  |
| GET | `/api/tune/pro/mapfind/candidates` |  |  |  |
| POST | `/api/tune/pro/mapfind/compare` |  |  |  |
| POST | `/api/tune/pro/mapfind/export` |  |  | h |
| GET | `/api/tune/pro/mapfind/preview` |  |  |  |
| POST | `/api/tune/pro/mapfind/save` |  |  | H |
| POST | `/api/tune/pro/mapfind/scan` |  |  |  |
| POST | `/api/tune/pro/ownread/configs` |  |  | H |
| DELETE | `/api/tune/pro/ownread/configs/{id}` |  |  | H |
| POST | `/api/tune/pro/ownread/configs/{id}/probe` |  |  | H |
| POST | `/api/tune/pro/ownread/configs/{id}/read` |  |  | H |
| GET | `/api/tune/pro/ownread/job` |  |  |  |
| POST | `/api/tune/pro/ownread/job/cancel` |  |  | H |
| GET | `/api/tune/pro/ownread/status` |  |  |  |
| GET | `/api/tune/pro/sensors` |  |  |  |
| PUT | `/api/tune/pro/sensors` |  | `channels` | H |
| GET | `/api/tune/pro/sensors/log_columns` |  |  |  |
| GET | `/api/tune/pro/sensors/protocols` |  |  |  |
| POST | `/api/tune/pro/sensors/start` |  |  | H |
| POST | `/api/tune/pro/sensors/stop` |  |  | H |

## `/api/tune/requests`

What an agent asks the human.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/tune/requests` |  |  |  |
| POST | `/api/tune/requests` |  | `agent` | h |
| GET | `/api/tune/requests/{id}` |  |  |  |
| POST | `/api/tune/requests/{id}/approve` |  |  | H |
| POST | `/api/tune/requests/{id}/reject` |  |  | H |

## `/api/tune/sessions`

Workbook of a tuning goal.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/tune/sessions` |  |  |  |
| POST | `/api/tune/sessions` |  |  | h |
| GET | `/api/tune/sessions/{id}` |  |  |  |
| GET | `/api/tune/sessions/{id}/markdown` |  |  |  |
| POST | `/api/tune/sessions/{id}/steps` |  |  | h |

## `/api/tune/workshop`

Workshop: customers, cars, jobs.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/tune/workshop/customers` |  |  | H |
| POST | `/api/tune/workshop/customers` |  |  | H |
| GET | `/api/tune/workshop/customers/{id}` |  |  | H |
| PUT | `/api/tune/workshop/customers/{id}` |  |  | H |
| DELETE | `/api/tune/workshop/customers/{id}` |  |  | H |
| GET | `/api/tune/workshop/customers/{id}/export` |  |  | H |
| POST | `/api/tune/workshop/exchange/export` |  |  | H |
| POST | `/api/tune/workshop/exchange/import` |  |  | H |
| POST | `/api/tune/workshop/exchange/verify` |  |  | H |
| GET | `/api/tune/workshop/jobs` |  |  | H |
| POST | `/api/tune/workshop/jobs` |  |  | H |
| GET | `/api/tune/workshop/jobs/{id}` |  |  | H |
| PUT | `/api/tune/workshop/jobs/{id}` |  |  | H |
| POST | `/api/tune/workshop/jobs/{id}/close` |  |  | H |
| GET | `/api/tune/workshop/jobs/{id}/report` |  |  | H |
| GET | `/api/tune/workshop/search` |  |  | H |
| GET | `/api/tune/workshop/vehicles` |  |  | H |
| POST | `/api/tune/workshop/vehicles` |  |  | H |
| GET | `/api/tune/workshop/vehicles/{id}` |  |  | H |
| PUT | `/api/tune/workshop/vehicles/{id}` |  |  | H |
| DELETE | `/api/tune/workshop/vehicles/{id}` |  |  | H |
| POST | `/api/tune/workshop/vehicles/{id}/files` |  |  | H |
| GET | `/api/tune/workshop/vehicles/{id}/history` |  |  |  |

## `/api/uds`

One read request to a module.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/uds` |  |  | h |

## `/api/v6/displays`

Own displays.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v6/displays` |  |  |  |
| GET | `/api/v6/displays/recordings` |  |  |  |
| GET | `/api/v6/displays/recordings/{rid}` |  |  |  |
| PUT | `/api/v6/displays/{id}` |  |  | H |
| DELETE | `/api/v6/displays/{id}` |  |  | H |
| POST | `/api/v6/displays/{id}/record/start` |  |  |  |
| POST | `/api/v6/displays/{id}/record/stop` |  |  |  |
| POST | `/api/v6/displays/{id}/start` |  |  |  |
| POST | `/api/v6/displays/{id}/stop` |  |  |  |

## `/api/v6/learn`

Compare two read-outs.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/v6/learn/drafts/{id}/confirm` |  |  | H |
| GET | `/api/v6/learn/recipes` |  |  |  |
| DELETE | `/api/v6/learn/recipes/{id}` |  |  | H |
| POST | `/api/v6/learn/tap/mark` |  | `label_nl` | H |
| POST | `/api/v6/learn/tap/start` |  | `bus`, `tool_nl`, `label_nl` | H |
| GET | `/api/v6/learn/tap/status` |  |  |  |
| POST | `/api/v6/learn/tap/stop` |  |  | H |
| GET | `/api/v6/learn/traces` |  |  |  |
| GET | `/api/v6/learn/traces/{id}` |  |  |  |
| POST | `/api/v6/learn/traces/{id}/draft` |  | `from_seq`, `to_seq`, `name_nl`, `kind` |  |

## `/api/v6/modules`

One module: identity, codes, values.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v6/modules/{key}` |  |  |  |
| POST | `/api/v6/modules/{key}/dids/read` |  |  |  |
| GET | `/api/v6/modules/{key}/dtcs` |  |  |  |
| POST | `/api/v6/modules/{key}/dtcs/clear` |  |  | H |
| POST | `/api/v6/modules/{key}/dtcs/read` |  | `mask` |  |
| GET | `/api/v6/modules/{key}/dtcs/{dtc}/detail` |  |  |  |
| POST | `/api/v6/modules/{key}/ident/read` |  |  |  |

## `/api/v6/recipes`

Service functions and tests.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v6/recipes` | `module`, `kind`, `category` |  |  |
| GET | `/api/v6/recipes/{id}` |  |  |  |

## `/api/v6/replace`

Replacing a module.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v6/replace/candidates` |  |  |  |
| POST | `/api/v6/replace/plans/{id}/apply` |  | `charger_connected` | H |
| POST | `/api/v6/replace/plans/{id}/undo` |  | `charger_connected` | H |
| POST | `/api/v6/replace/{key}/plan` |  | `snapshot_id`, `index_base` |  |
| POST | `/api/v6/replace/{key}/snapshot` |  | `dids` |  |

## `/api/v6/report`

Before and after reports.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/v6/report/start` |  | `label` | H |
| GET | `/api/v6/report/{id}` |  |  |  |
| GET | `/api/v6/report/{id}.html` |  |  |  |
| GET | `/api/v6/report/{id}.pdf` | `vin` |  | h |
| POST | `/api/v6/report/{id}/finish` |  |  | H |

## `/api/v6/reports`

Before and after reports.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v6/reports` |  |  |  |

## `/api/v6/requests`

Service functions an agent asks for.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v6/requests` |  |  |  |
| POST | `/api/v6/requests` |  |  | h |
| POST | `/api/v6/requests/{id}/approve` |  |  | H |
| POST | `/api/v6/requests/{id}/reject` |  |  | H |

## `/api/v6/runs`

Running a service function.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v6/runs` | `limit` |  |  |
| POST | `/api/v6/runs` |  | `recipe_id`, `ecu_key`, `params`, `run_token`, `confirm` | H |
| POST | `/api/v6/runs/preflight` |  | `recipe_id`, `ecu_key`, `params` | h |
| POST | `/api/v6/runs/stop-all` |  |  |  |
| GET | `/api/v6/runs/{id}` |  |  |  |
| POST | `/api/v6/runs/{id}/answer` |  | `step_id`, `answer` | H |
| POST | `/api/v6/runs/{id}/stop` |  | `reason_nl` |  |

## `/api/v6/share`

Share a recipe.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/v6/share/export` |  | `ids`, `author` | H |
| POST | `/api/v6/share/import` |  | `pack` | H |
| GET | `/api/v6/share/pending` |  |  |  |
| DELETE | `/api/v6/share/pending/{id}` |  |  | H |
| POST | `/api/v6/share/pending/{id}/confirm` |  |  | H |

## `/api/v6/status`

Workshop tablet: state.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v6/status` |  |  |  |

## `/api/v6/topology`

Which modules are on which bus.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v6/topology` |  |  |  |
| POST | `/api/v6/topology/scan` |  |  |  |

## `/api/v6/udslog`

Every diagnostic message.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v6/udslog` | `since` |  |  |

## `/api/v7/community`

What worked on other cars.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v7/community/contribute` |  |  | H |
| PUT | `/api/v7/community/contribute` |  |  | H |
| POST | `/api/v7/community/contribute/add` |  |  | H |
| GET | `/api/v7/community/contribute/parts` |  |  | H |
| POST | `/api/v7/community/contribute/post` |  |  | H |
| POST | `/api/v7/community/contribute/posted` |  |  | H |
| POST | `/api/v7/community/contribute/preview` |  |  | H |
| DELETE | `/api/v7/community/contribute/{id}` |  |  | H |
| GET | `/api/v7/community/info` |  |  |  |
| GET | `/api/v7/community/knowledge` |  |  | H |
| POST | `/api/v7/community/knowledge/fetch` |  |  | H |
| POST | `/api/v7/community/knowledge/part` |  | `path` | H |
| POST | `/api/v7/community/recipes/apply` |  | `expect` | H |
| POST | `/api/v7/community/recipes/check` |  |  | H |
| POST | `/api/v7/community/recipes/submit` |  | `ids`, `make`, `author` | H |
| POST | `/api/v7/community/report` |  |  | H |
| PUT | `/api/v7/community/settings` |  | `community_updates` | H |

## `/api/v7/odocheck`

Mileage check.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v7/odocheck/last` |  |  |  |
| POST | `/api/v7/odocheck/run` |  |  |  |
| GET | `/api/v7/odocheck/sources` |  |  |  |

## `/api/v7/owner`

Own methods and keys.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v7/owner` |  |  | H |
| POST | `/api/v7/owner/{kind}` |  |  | H |
| DELETE | `/api/v7/owner/{kind}/{id}` |  |  | H |
| POST | `/api/v7/owner/{kind}/{id}/approve` |  |  | H |

## `/api/v7/tpms`

Tyre pressure.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v7/tpms/last` |  |  |  |
| POST | `/api/v7/tpms/read` |  |  |  |
| GET | `/api/v7/tpms/relearn` |  |  |  |
| GET | `/api/v7/tpms/sources` |  |  |  |

## `/api/v8/analyse`

Charts, compare, ISO-TP and recordings.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/v8/analyse/compare` |  |  | H |
| GET | `/api/v8/analyse/dbc` | `name` |  |  |
| POST | `/api/v8/analyse/dbc/check` |  | `model` | H |
| POST | `/api/v8/analyse/dbc/save` |  | `model`, `file` | H |
| GET | `/api/v8/analyse/formats` |  |  |  |
| POST | `/api/v8/analyse/import` |  |  | H |
| GET | `/api/v8/analyse/open` | `name` |  |  |
| POST | `/api/v8/analyse/open` |  | `name` | H |
| GET | `/api/v8/analyse/rec/{name}/{what}` | `offset`, `q`, `t`, `id`, `x`, `mode`, `ids` |  |  |
| POST | `/api/v8/analyse/rec/{name}/{what}` |  | `specs`, `t0`, `t1`, `points`, `a`, `b`, `bus`, `id`, `x`, `value`, `only`, `widths`, `orders`, `criterion`, `mark`, `window` | H |
| GET | `/api/v8/analyse/replay` |  |  |  |
| POST | `/api/v8/analyse/replay` |  | `action`, `value`, `to` | H |
| GET | `/api/v8/analyse/talks` | `since` |  |  |
| POST | `/api/v8/analyse/talks` |  | `ids`, `mode` | H |
| DELETE | `/api/v8/analyse/talks` |  |  | H |

## `/api/v8/can`

CAN workbench: stream, filters, sending, playback, signals.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/v8/can/bisect/start` |  |  | H |
| POST | `/api/v8/can/bisect/{what}` |  | `happened` | H |
| GET | `/api/v8/can/dbc/message` | `db`, `name` |  |  |
| GET | `/api/v8/can/dbc/messages` | `q` |  |  |
| GET | `/api/v8/can/door` |  |  |  |
| PUT | `/api/v8/can/door` |  |  | H |
| GET | `/api/v8/can/filters` |  |  |  |
| POST | `/api/v8/can/filters` |  |  | H |
| DELETE | `/api/v8/can/filters/{name}` |  |  | H |
| GET | `/api/v8/can/fuzz/log` | `limit` |  |  |
| POST | `/api/v8/can/fuzz/save` |  | `note` | H |
| POST | `/api/v8/can/fuzz/start` |  |  | H |
| POST | `/api/v8/can/play/check` |  |  | H |
| POST | `/api/v8/can/play/start` |  |  | H |
| GET | `/api/v8/can/row` | `bus`, `id`, `x` |  |  |
| POST | `/api/v8/can/send/check` |  | `row` | H |
| GET | `/api/v8/can/send/lists` |  |  |  |
| POST | `/api/v8/can/send/lists` |  |  | H |
| DELETE | `/api/v8/can/send/lists/{name}` |  |  | H |
| POST | `/api/v8/can/send/start` |  | `rows` | H |
| POST | `/api/v8/can/send/stop` |  | `id` | H |
| GET | `/api/v8/can/state` |  |  |  |
| GET | `/api/v8/can/stats` |  |  |  |
| GET | `/api/v8/can/stream` | `frozen`, `before`, `after`, `limit`, `ids`, `bus`, `bytes` |  |  |
| POST | `/api/v8/can/stream/freeze` |  | `on` | H |
| POST | `/api/v8/can/stream/save` |  | `frozen`, `ids`, `bytes`, `note` | H |

## `/api/v8/flashtools`

Flash file, rehearsal, checks.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v8/flashtools/backups` |  |  | H |
| POST | `/api/v8/flashtools/backups` |  |  | H |
| GET | `/api/v8/flashtools/backups/{id}` |  |  | H |
| POST | `/api/v8/flashtools/backups/{id}/restore` |  |  | H |
| GET | `/api/v8/flashtools/configs` |  |  | H |
| POST | `/api/v8/flashtools/configs` |  |  | H |
| POST | `/api/v8/flashtools/configs/compare` |  |  | H |
| GET | `/api/v8/flashtools/configs/{id}` |  |  | H |
| POST | `/api/v8/flashtools/image` |  |  | H |
| GET | `/api/v8/flashtools/logs` |  |  | H |
| GET | `/api/v8/flashtools/logs/{id}` |  |  | H |
| POST | `/api/v8/flashtools/memory` |  |  | H |
| POST | `/api/v8/flashtools/recover` |  |  | H |
| GET | `/api/v8/flashtools/status` |  |  | H |

## `/api/v8/obdx`

OBD over other protocols: network, trucks, older cars.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/v8/obdx/clear/apply` |  |  | H |
| POST | `/api/v8/obdx/clear/plan` |  |  | H |
| POST | `/api/v8/obdx/doip/discover` |  |  | H |
| POST | `/api/v8/obdx/evap` |  |  | H |
| POST | `/api/v8/obdx/freeze` |  |  | H |
| GET | `/api/v8/obdx/fuel` |  |  |  |
| POST | `/api/v8/obdx/fuel` |  |  | H |
| DELETE | `/api/v8/obdx/fuel/{id}` |  |  | H |
| GET | `/api/v8/obdx/j1939` |  |  |  |
| POST | `/api/v8/obdx/j1939/clear` |  |  | H |
| POST | `/api/v8/obdx/j1939/dm2` |  |  | H |
| POST | `/api/v8/obdx/kwp` |  |  | H |
| POST | `/api/v8/obdx/mode05` |  |  | H |
| POST | `/api/v8/obdx/mode09` |  |  | H |
| GET | `/api/v8/obdx/record` |  |  |  |
| POST | `/api/v8/obdx/record/start` |  |  | H |
| POST | `/api/v8/obdx/record/stop` |  |  | H |
| GET | `/api/v8/obdx/record/{name}` |  |  |  |
| DELETE | `/api/v8/obdx/record/{name}` |  |  | H |
| GET | `/api/v8/obdx/record/{name}/csv` |  |  |  |

## `/api/v8/scripttools`

Script language: names, format, debug, tests.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/v8/scripttools/console` |  | `line` | H |
| GET | `/api/v8/scripttools/controls` |  |  |  |
| POST | `/api/v8/scripttools/controls` |  | `id`, `kind`, `name`, `value` | H |
| POST | `/api/v8/scripttools/debug` |  | `id`, `recording`, `breakpoints` | H |
| POST | `/api/v8/scripttools/debug/step` |  | `action`, `breakpoints` | H |
| POST | `/api/v8/scripttools/key` |  | `key` | H |
| POST | `/api/v8/scripttools/scripts/{id}/approve` |  | `hash` | H |
| DELETE | `/api/v8/scripttools/scripts/{id}/approve` |  |  | H |
| GET | `/api/v8/scripttools/scripts/{id}/files` |  |  |  |
| DELETE | `/api/v8/scripttools/scripts/{id}/files` |  |  | H |
| GET | `/api/v8/scripttools/scripts/{id}/files/{name}` |  |  |  |
| POST | `/api/v8/scripttools/scripts/{id}/pause` |  | `on` | H |
| GET | `/api/v8/scripttools/scripts/{id}/test` |  |  |  |
| POST | `/api/v8/scripttools/scripts/{id}/test` |  | `name` | H |
| GET | `/api/v8/scripttools/scripts/{id}/values` |  |  |  |
| POST | `/api/v8/scripttools/scripts/{id}/values/reset` |  |  | H |

## `/api/v8/tabletools`

Table editor tools: bytes, comparing, axes, files.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v8/tabletools/channels` |  |  | h |
| POST | `/api/v8/tabletools/channels` |  |  | H |
| POST | `/api/v8/tabletools/correction` |  |  | H |
| GET | `/api/v8/tabletools/defs` |  |  | h |
| POST | `/api/v8/tabletools/defs/preview` |  |  | H |
| POST | `/api/v8/tabletools/defs/table` |  |  | H |
| GET | `/api/v8/tabletools/defs/{id}` |  |  | h |
| PUT | `/api/v8/tabletools/defs/{id}` |  |  | H |
| DELETE | `/api/v8/tabletools/defs/{id}` |  |  | H |
| POST | `/api/v8/tabletools/defs/{id}/copy` |  |  | H |
| GET | `/api/v8/tabletools/defs/{id}/export` |  |  | h |
| DELETE | `/api/v8/tabletools/defs/{id}/table` |  |  | H |
| GET | `/api/v8/tabletools/hex` |  |  | h |
| GET | `/api/v8/tabletools/hex/next` |  |  | h |
| GET | `/api/v8/tabletools/hex/overview` |  |  | h |
| POST | `/api/v8/tabletools/histogram` |  |  | H |
| GET | `/api/v8/tabletools/library` |  |  | h |
| PUT | `/api/v8/tabletools/library/image/{id}` |  |  | H |
| PUT | `/api/v8/tabletools/library/table` |  |  | H |
| POST | `/api/v8/tabletools/logs/import` |  |  | H |
| DELETE | `/api/v8/tabletools/logs/{id}` |  |  | H |
| GET | `/api/v8/tabletools/logs/{id}/csv` |  |  | h |
| GET | `/api/v8/tabletools/logs/{id}/data` |  |  | h |
| GET | `/api/v8/tabletools/match` |  |  | h |
| GET | `/api/v8/tabletools/switches` |  |  | h |
| POST | `/api/v8/tabletools/switches` |  |  | H |
| POST | `/api/v8/tabletools/takeover/confirm` |  |  | H |
| POST | `/api/v8/tabletools/takeover/locate` |  |  | H |

## `/api/v9/buses`

Bus analysis, trucks, CANopen, measuring.

| | Path | Query | Body | |
|---|---|---|---|---|
| POST | `/api/v9/buses/canopen/read` |  |  | H |
| POST | `/api/v9/buses/file` |  |  | H |
| GET | `/api/v9/buses/j1708` |  |  |  |
| POST | `/api/v9/buses/j1708/file` |  |  | H |
| GET | `/api/v9/buses/j1708/ports` |  |  |  |
| POST | `/api/v9/buses/j1708/start` |  |  | H |
| POST | `/api/v9/buses/j1708/stop` |  |  | H |
| POST | `/api/v9/buses/j1939/ask` |  |  | H |
| GET | `/api/v9/buses/live` |  |  |  |
| GET | `/api/v9/buses/log` |  |  |  |
| POST | `/api/v9/buses/log` |  |  | H |
| GET | `/api/v9/buses/log/line` |  |  |  |
| GET | `/api/v9/buses/measure` |  |  |  |
| POST | `/api/v9/buses/measure/file` |  |  | H |
| GET | `/api/v9/buses/measure/names` |  |  |  |
| POST | `/api/v9/buses/measure/start` |  |  | H |
| POST | `/api/v9/buses/measure/stop` |  |  | H |
| GET | `/api/v9/buses/normal` |  |  |  |
| DELETE | `/api/v9/buses/normal` |  |  | H |
| POST | `/api/v9/buses/normal/compare` |  |  | H |
| POST | `/api/v9/buses/normal/learn` |  |  | H |
| POST | `/api/v9/buses/sent` |  |  | H |
| GET | `/api/v9/buses/sent.csv` |  |  |  |

## `/api/v9/files`

Recordings and signal files of other programs.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v9/files/dbc` | `name`, `fmt` |  |  |
| GET | `/api/v9/files/desc` |  |  |  |
| POST | `/api/v9/files/desc` |  |  | H |
| POST | `/api/v9/files/desc/decode` |  | `module`, `tx`, `rx`, `values` | H |
| POST | `/api/v9/files/desc/link` |  | `module`, `file`, `ecu` | H |
| GET | `/api/v9/files/desc/module` | `key`, `tx`, `rx` |  |  |
| DELETE | `/api/v9/files/desc/{id}` |  |  | H |
| POST | `/api/v9/files/laps/import` |  |  | H |
| GET | `/api/v9/files/laps/{id}.{fmt}` |  |  |  |
| POST | `/api/v9/files/logs/import` |  |  | H |
| POST | `/api/v9/files/logs/merge` |  | `a`, `b`, `shift`, `name` | H |
| GET | `/api/v9/files/logs/shift` | `a`, `b` |  |  |
| GET | `/api/v9/files/logs/{id}.ld` |  |  |  |
| POST | `/api/v9/files/rec/{name}/log` |  | `specs`, `t0`, `t1`, `step`, `name` | H |
| GET | `/api/v9/files/rec/{name}/signals.csv` | `layout`, `specs`, `t0`, `t1`, `step`, `sheet` |  |  |
| GET | `/api/v9/files/trips/{id}.{fmt}` |  |  |  |

## `/api/v9/garage`

Work orders, invoices, costs, tyres (all methods: the human).

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v9/garage/battery` |  |  | H |
| POST | `/api/v9/garage/battery/judge` |  |  | H |
| POST | `/api/v9/garage/battery/load` |  |  | H |
| POST | `/api/v9/garage/battery/ripple` |  |  | H |
| GET | `/api/v9/garage/calendar.ics` |  |  | H |
| POST | `/api/v9/garage/cars/import` |  |  | H |
| GET | `/api/v9/garage/costs` |  |  | H |
| POST | `/api/v9/garage/costs` |  |  | H |
| GET | `/api/v9/garage/costs.csv` |  |  | H |
| PUT | `/api/v9/garage/costs/factor` |  |  | H |
| DELETE | `/api/v9/garage/costs/{id}` |  |  | H |
| POST | `/api/v9/garage/drag/arm` |  |  | H |
| GET | `/api/v9/garage/drag/slip.pdf` |  |  | H |
| GET | `/api/v9/garage/due` |  |  | H |
| GET | `/api/v9/garage/fleet` |  |  | H |
| GET | `/api/v9/garage/trips` |  |  | H |
| GET | `/api/v9/garage/trips.csv` |  |  | H |
| PUT | `/api/v9/garage/trips/{id}` |  |  | H |
| GET | `/api/v9/garage/tyres` |  |  | H |
| POST | `/api/v9/garage/tyres` |  |  | H |
| POST | `/api/v9/garage/tyres/read` |  |  | H |
| PUT | `/api/v9/garage/tyres/{id}` |  |  | H |
| DELETE | `/api/v9/garage/tyres/{id}` |  |  | H |
| POST | `/api/v9/garage/tyres/{id}/event` |  |  | H |
| GET | `/api/v9/garage/work` |  |  | H |
| PUT | `/api/v9/garage/work` |  |  | H |
| GET | `/api/v9/garage/work/calendar.ics` |  |  | H |
| POST | `/api/v9/garage/work/cars` |  |  | H |
| PUT | `/api/v9/garage/work/cars/{id}` |  |  | H |
| DELETE | `/api/v9/garage/work/cars/{id}` |  |  | H |
| PUT | `/api/v9/garage/work/company` |  |  | H |
| GET | `/api/v9/garage/work/connected` |  |  | H |
| GET | `/api/v9/garage/work/customers` |  |  | H |
| POST | `/api/v9/garage/work/customers` |  |  | H |
| POST | `/api/v9/garage/work/customers/take-over` |  |  | H |
| GET | `/api/v9/garage/work/customers/{id}` |  |  | H |
| PUT | `/api/v9/garage/work/customers/{id}` |  |  | H |
| DELETE | `/api/v9/garage/work/customers/{id}` |  |  | H |
| GET | `/api/v9/garage/work/customers/{id}/export` |  |  | H |
| GET | `/api/v9/garage/work/documents` |  |  | H |
| GET | `/api/v9/garage/work/documents/{no}` |  |  | H |
| POST | `/api/v9/garage/work/documents/{no}/pay` |  |  | H |
| DELETE | `/api/v9/garage/work/documents/{no}/pay/{pid}` |  |  | H |
| GET | `/api/v9/garage/work/documents/{no}/{ext}` |  |  | H |
| POST | `/api/v9/garage/work/issue` |  |  | H |
| POST | `/api/v9/garage/work/jobs` |  |  | H |
| GET | `/api/v9/garage/work/jobs/{id}` |  |  | H |
| PUT | `/api/v9/garage/work/jobs/{id}` |  |  | H |
| DELETE | `/api/v9/garage/work/jobs/{id}` |  |  | H |
| GET | `/api/v9/garage/work/jobs/{id}/pdf` |  |  | H |
| GET | `/api/v9/garage/work/ledger.csv` |  |  | H |

## `/api/v9/giulia`

One round through an Alfa Romeo Giulia.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v9/giulia/bulletins` | `year`, `model`, `engine`, `q` |  |  |
| GET | `/api/v9/giulia/car` | `engine`, `car` |  |  |
| POST | `/api/v9/giulia/reading` |  | `car`, `engine`, `what` | H |
| GET | `/api/v9/giulia/visit` |  |  |  |
| POST | `/api/v9/giulia/visit` |  |  | H |
| POST | `/api/v9/giulia/visit/answer` |  |  | H |
| GET | `/api/v9/giulia/visit/export` |  |  |  |

## `/api/v9/health`

Engine, battery and filter checks.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v9/health` |  |  |  |
| POST | `/api/v9/health/crank` |  |  | H |
| POST | `/api/v9/health/crank/recording` |  | `cylinders` | H |
| POST | `/api/v9/health/cyl` |  |  | H |
| POST | `/api/v9/health/cyl/idle` |  |  | H |
| POST | `/api/v9/health/dpf` |  |  | H |
| POST | `/api/v9/health/dpf/watch` |  | `on` | H |
| POST | `/api/v9/health/ev` |  | `phase` | H |
| DELETE | `/api/v9/health/{part}/{t}` |  |  | H |

## `/api/v9/knowledge`

Knowledge of the make, lamps, symptoms, repair.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v9/knowledge/adas` |  |  |  |
| PUT | `/api/v9/knowledge/adas` |  |  | H |
| GET | `/api/v9/knowledge/car/{id}` |  |  |  |
| POST | `/api/v9/knowledge/car/{id}/facts` |  |  | H |
| DELETE | `/api/v9/knowledge/car/{id}/facts/{fact}` |  |  | H |
| PUT | `/api/v9/knowledge/car/{id}/notes` |  |  | H |
| POST | `/api/v9/knowledge/flow` |  |  | H |
| POST | `/api/v9/knowledge/flow/{run}` |  |  | H |
| GET | `/api/v9/knowledge/flows` |  |  |  |
| GET | `/api/v9/knowledge/inspection` |  |  |  |
| PUT | `/api/v9/knowledge/inspection` |  |  | H |
| GET | `/api/v9/knowledge/inspection/counters` |  |  |  |
| GET | `/api/v9/knowledge/inspection/monitors` |  |  |  |
| POST | `/api/v9/knowledge/models` |  |  | H |
| DELETE | `/api/v9/knowledge/models/{name}` |  |  | H |
| GET | `/api/v9/knowledge/procedures` |  |  |  |
| GET | `/api/v9/knowledge/recalls` |  |  |  |
| POST | `/api/v9/knowledge/recalls` |  |  | H |
| POST | `/api/v9/knowledge/recalls/file` |  |  | H |
| GET | `/api/v9/knowledge/results` |  |  |  |
| GET | `/api/v9/knowledge/symptom` |  |  |  |

## `/api/v9/networks`

How many networks the car and adapter offer.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v9/networks/bus-hint` |  |  |  |
| GET | `/api/v9/networks/modules/{key}/dtc-extra` |  |  |  |
| POST | `/api/v9/networks/tp20/find` |  |  | H |

## `/api/v9/program`

Backup, log, connecting at start, plug-ins, messages, languages.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/v9/program/backup` |  |  | H |
| POST | `/api/v9/program/backup/check` |  |  | H |
| GET | `/api/v9/program/backup/code/{id}` |  |  | H |
| GET | `/api/v9/program/backup/file/{name}` |  |  | H |
| DELETE | `/api/v9/program/backup/file/{name}` |  |  | H |
| POST | `/api/v9/program/backup/make` |  | `recordings` | H |
| POST | `/api/v9/program/backup/pending` |  | `id`, `code` | H |
| DELETE | `/api/v9/program/backup/pending` |  |  | H |
| GET | `/api/v9/program/connect` |  |  |  |
| PUT | `/api/v9/program/connect` |  | `auto` | H |
| GET | `/api/v9/program/languages` |  |  |  |
| GET | `/api/v9/program/log` |  |  |  |
| GET | `/api/v9/program/log/file` |  |  | H |
| GET | `/api/v9/program/notify` |  |  |  |
| PUT | `/api/v9/program/notify` |  |  | H |
| POST | `/api/v9/program/notify/test` |  | `name` | H |
| DELETE | `/api/v9/program/notify/{name}` |  |  | H |
| GET | `/api/v9/program/plugins` |  |  |  |
| POST | `/api/v9/program/plugins` | `name` |  | H |
| POST | `/api/v9/program/plugins/approve` |  | `file`, `sha256` | H |
| POST | `/api/v9/program/plugins/off` |  | `file` | H |
| DELETE | `/api/v9/program/plugins/{file}` |  |  | H |
| GET | `/api/v9/program/update` |  |  |  |
| PUT | `/api/v9/program/update` |  | `auto` | H |
| POST | `/api/v9/program/update/check` |  |  | H |

## `/api/vehicle`

The last scan, and the signals of the make.

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/vehicle` |  |  |  |
| GET | `/api/vehicle/dbc` |  |  |  |
| GET | `/api/vehicle/dbc/{name}` |  |  |  |
| GET | `/api/vehicle/models` |  |  |  |
| GET | `/api/vehicle/poll` |  |  |  |
| POST | `/api/vehicle/poll` |  |  |  |
| DELETE | `/api/vehicle/poll` |  |  |  |
| GET | `/api/vehicle/probe` |  |  |  |
| POST | `/api/vehicle/probe` |  |  |  |
| GET | `/api/vehicle/profile` |  |  |  |
| POST | `/api/vehicle/profile` |  |  |  |
| GET | `/api/vehicle/values` | `available`, `group`, `q` |  |  |

## `/api/ws`

Live events (WebSocket).

| | Path | Query | Body | |
|---|---|---|---|---|
| GET | `/api/ws` |  |  |  |
