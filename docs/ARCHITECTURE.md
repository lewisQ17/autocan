# AutoCAN — architecture and module contracts

AutoCAN is a local app: a Python asyncio backend (aiohttp) that talks to the car through any adapter, plus a
browser UI served by that backend on http://127.0.0.1:8742. Everything runs offline (in a car there is often no
internet): all UI libraries are vendored, no CDN at runtime.

Goal: **read everything, decode it, explain it in Dutch**, with **any** adapter (wired and BLE), **stable**
(no hangs, auto-reconnect, clear errors), **read-only by default**.

```
 UI (autocan/web, Preact+htm, uPlot)  ──HTTP/WS (docs/API.md)──  server (autocan/server)
                                                                     │
                                                         session (autocan/session): connection manager,
                                                         scan jobs, live polling, monitor aggregation,
                                                         recorder/replay, DBC decoding, safety policy
                                                                     │ uses
                     ┌──────────────────────────┬────────────────────┼────────────────────┐
           protocols/obd.py, uds.py        kb/ (PIDs, DTCs,      adapters/*            dbc/ (bundled DBC)
           (adapter-agnostic services)     UDS, VIN, Dutch text)    │
                                                     ┌──────────────┼─────────────────┬──────────────┐
                                               elm327.py      raw_base.py ── isotp ── gvret.py  pythoncan.py  simulator.py
                                               (ELM/STN)        (ISO-TP over raw frames) j2534.py, doip.py    │
                                                     │                                                  sim/ (VirtualCar,
                                         core/transport.py: serial, BLE, TCP                             ELM + GVRET emulators)
```

## Shared types — `autocan/core/model.py`, `autocan/core/adapter.py` (owned by the lead; do not change)

`CanFrame`, `AdapterInfo`, `BusInfo`, `Capability`, `DiagRequest`, `DiagResponse`, `ConnState`, the error
classes and the `Adapter` ABC with its six rules (read the docstring). If you need a change, write it in your
final report instead of editing these files.

## What came after the first design

The contracts below still hold. Newer parts sit next to them, each in its own package with its own routes, and use the session and the guard; they never
open an adapter themselves.

| Package | What | Contract |
|---|---|---|
| `decode/`, `functions/`, `vehicles/`, `script/`, `agent/`, `extras/` | finding signals, functions and recipes, makes and models, scripts, agents, garage and integrations | V3.md, SCRIPTS.md |
| `tune/`, `tune/pro/` | tables of the engine computer, limits, writing | V4.md, V5.md |
| `service/` | workshop: modules, service functions, reports, sharing | V6.md, V7.md |
| `can/`, `analyse/`, `tabletools/`, `flashtools/`, `obdx/`, `scripttools/` | CAN workbench, recordings, table tools, flash files, OBD over network, trucks and older cars, script tools and the command line | V8.md, CLI.md |
| `v9/<area>/` | eight areas: giulia, networks, buses, files, knowledge, garage, health, program | V9.md |
| `desktop/` | the program in its own window | START.md |

`v9/program/` is about the program itself. `startup.py` is the only door to a data folder: it takes the lock (one program per folder), opens the log
on disk (`crashlog.py`) and puts a prepared backup back (`backup.py`) before anything reads a file. `autoconnect.py` connects without a screen, `plugins.py`
runs decoders of others in their own thread with copies only, `notify.py` sends what a script reports to receivers a human set up, `updates.py` asks for
the newest version, `routedoc.py` makes the list of addresses. Something from outside AutoCAN (`script/engine.py`, `outside`) marks every value that is
calculated from it, and a marked value can never be part of anything that is sent to the car.

## Module ownership (one owner per file; never edit another owner's files)

| Owner | Files |
|---|---|
| ELM | `autocan/core/transport.py`, `autocan/core/discovery.py`, `autocan/adapters/elm327.py`, `tests/elm/` |
| RAW | `autocan/protocols/isotp.py`, `autocan/protocols/obd.py`, `autocan/protocols/uds.py`, `autocan/adapters/raw_base.py`, `autocan/adapters/gvret.py`, `autocan/adapters/pythoncan.py`, `autocan/adapters/simulator.py`, `autocan/adapters/__init__.py`, `tests/raw/` |
| KB | `autocan/kb/**` (incl. `kb/data/`), `tests/kb/` |
| SIM | `autocan/sim/**`, `autocan/dbc/**`, `tests/sim/` |
| UI | `autocan/web/**` |
| SERVER | `autocan/server/**`, `autocan/session/**`, `autocan/__main__.py`, `start.command`, `start.bat`, `start.sh`, `README.md`, `tests/server/`, `tests/e2e/` |

## Interfaces between owners

### Transport — `autocan/core/transport.py` (ELM)
```python
# ABC lives in core/transport_base.py (lead-owned); transport.py holds the concrete classes
class Transport(ABC):            # byte stream, used by elm327.py and gvret.py
    async def open(self) -> None
    async def close(self) -> None
    async def write(self, data: bytes) -> None
    async def read(self, max_bytes: int = 4096, timeout: float | None = None) -> bytes   # b"" on timeout
    @property is_open -> bool
    on_lost: Callable[[str], None] | None   # called once when the link dies
    description: str                       # e.g. "USB-serieel /dev/cu.usbserial-1410 @ 38400"
def make_transport(transport: str, address: str, options: dict) -> Transport
    # transport: "serial" (incl. Bluetooth-classic SPP ports), "ble", "tcp"
    # options: baud (serial; "auto" tries 38400, 115200, 500000, 9600, 230400, 2000000),
    #          ble_service / ble_write_char / ble_notify_char (optional overrides), tcp timeout
```
### Discovery — `autocan/core/discovery.py` (ELM)
```python
async def discover(ble: bool = True, ble_timeout: float = 5.0) -> dict
    # {"serial": [{"path","description","vid","pid","manufacturer","hint","kind_guess"}],
    #  "ble": [{"address","name","rssi","hint","kind_guess"}],
    #  "python_can": [{"interface","channel","available","note"}],   # via can.detect_available_configs, guarded by timeout
    #  "presets": [{"id","label","kind","transport","address","options"}],  # WiFi ELM 192.168.0.10:35000, simulator, GVRET TCP
    #  "notes": {"serial"|"ble"|"python_can": "<Dutch reason a source was empty or skipped>"}}   # never raises
```
`kind_guess` ∈ "elm327" | "gvret" | "pythoncan" | None (e.g. STM32 VCP 0483:5740 → "gvret", FTDI/CH340/CP210x → "elm327").

### RawCanAdapter — `autocan/adapters/raw_base.py` (RAW)
Subclasses implement `async _open() -> AdapterInfo`, `async _close()`, `async _send(frame)`, and call
`self._dispatch(frame)` on the event loop for every received frame. The base provides `connect/close/request/
start_monitor/stop_monitor/send_frame`, ISO-TP (11- and 29-bit, normal addressing, padding 0xAA... configurable,
flow control, multi-ECU functional collection) and 0x78 handling. Bus default: index 0 at 500 kbit/s.
`adapters/__init__.py` imports every adapter module so `core.adapter.ADAPTERS` is complete:
kinds `"elm327"`, `"gvret"`, `"pythoncan"`, `"simulator"`.

### Protocol services — `autocan/protocols/obd.py`, `uds.py` (RAW)
Adapter-agnostic; they only call `adapter.request(DiagRequest)`.
```python
class Obd:
    def __init__(self, adapter: Adapter, extended: bool | None = None)
    async def supported_pids(self, mode: int = 1) -> dict[int | None, set[int]]   # per responder rx_id
    async def read_pid(self, pid: int, mode: int = 1, frame: int = 0) -> dict[int | None, bytes]  # data after PID byte
    async def read_pids(self, pids: list[int]) -> dict[int | None, dict[int, bytes]]  # batches up to 6 PIDs per request on CAN
    async def read_dtcs(self, mode: int) -> dict[int | None, list[str]]   # mode 3 stored, 7 pending, 0x0A permanent; codes "P0301"
    async def clear_dtcs(self) -> dict[int | None, bool]                  # mode 4
    async def freeze_frame(self, frame: int = 0) -> dict[int | None, dict[int, bytes]]
    async def vehicle_info(self, infotype: int) -> dict[int | None, bytes]  # mode 9 (2 = VIN, 4 = CALID, 6 = CVN, 0x0A = ECU name)
    async def vin(self) -> str | None
    async def mode6(self) -> dict[int | None, list[dict]]   # on-board monitor test results (MID, TID, value, min, max)
class Uds:
    def __init__(self, adapter: Adapter, tx_id: int, rx_id: int | None = None, extended: bool = False, bus: int = 0)
    async def request(self, payload: bytes, timeout: float = 1.0) -> bytes     # raises UdsNegative(nrc) on 0x7F
    async def session(self, kind: int) -> bytes                               # 0x10
    async def tester_present(self) -> None                                     # 0x3E 00
    async def read_did(self, did: int) -> bytes                                # 0x22 -> data after DID
    async def read_dids(self, dids: list[int]) -> dict[int, bytes | Exception]
    async def read_dtcs(self, status_mask: int = 0xFF) -> list[tuple[bytes, int]]   # 0x19 02 -> [(3-byte dtc, status)]
    async def read_dtc_snapshot(self, dtc: bytes) -> bytes                      # 0x19 04
class UdsNegative(AdapterError): sid, nrc
async def discover_ecus(adapter, buses=(0,), include_29bit=True, progress=None) -> list[dict]
    # 11-bit 0x7E0-0x7E7 and 0x700-0x7F7 (rx = tx + 8), 29-bit 0x18DA00F1..0x18DAFFF1; probe = 0x3E 00 with
    # short timeout (0.08 s), then 0x22 F190/F187/F18C/F191/F197 on hits. Returns [{"tx_id","rx_id","extended","bus","dids":{...}}]
```

### Knowledge base — `autocan/kb` (KB) — pure functions, no I/O, Dutch texts
```python
from autocan.kb import pids, dtc, uds_info, vin, obd_info
pids.get(pid: int) -> PidDef | None          # mode 01/02 PIDs 0x00-0xC8
pids.all() -> list[PidDef]
pids.decode(pid: int, data: bytes) -> list[Value]   # data = bytes after the PID byte; never raises: bad length -> Value with error text
pids.bitmap_to_pids(base: int, data: bytes) -> set[int]
@dataclass PidDef: pid, key, name_nl, name_en, unit, min, max, category, explain_nl, normal_nl, bytes, multi: bool
@dataclass Value: key, label_nl, value (float|int|str|bool|None), unit, text (human "812 tpm"), pid, ok: bool
dtc.from_obd_bytes(b: bytes) -> str          # 2 bytes -> "P0301"
dtc.from_uds_bytes(b: bytes) -> tuple[str, int]   # 3 bytes -> ("P0301", failure_type_byte)
dtc.describe(code: str, ftb: int | None = None, make: str | None = None) -> DtcInfo
@dataclass DtcInfo: code, system ("Aandrijving"/"Chassis"/"Carrosserie"/"Netwerk"), generic: bool, title_en, title_nl,
                    explain_nl, causes_nl: list[str], severity ("info"|"let op"|"ernstig"), ftb_text, source
dtc.status_text(status: int) -> list[tuple[str, bool]]   # UDS DTC status bits in Dutch
dtc.search(q: str, limit=50) -> list[DtcInfo]
uds_info.nrc_text(nrc: int) -> str ; uds_info.service_name(sid: int) -> str
uds_info.did(did: int) -> DidDef | None ; uds_info.decode_did(did, data) -> str  (F190 VIN ascii, F18C serial, ...)
vin.decode(vin: str) -> dict   # wmi, manufacturer, country, model_year, plant, serial, check_digit_ok, notes_nl
obd_info.protocol_text(...), obd_info.readiness(pid01_data: bytes) -> list[dict]  # monitors: name_nl, available, complete
obd_info.mode9_name(infotype), obd_info.mode6_text(mid, tid)
```

### Simulator — `autocan/sim` (SIM) + bundled DBCs `autocan/dbc` (SIM)
```python
class VirtualCar:                      # a believable Alfa Romeo Giulia (Type 952) on raw CAN
    def __init__(self, seed: int = 1, extended: bool = False, buses: int = 3)
    def attach(self, send: Callable[[CanFrame], None]) -> None   # where the car puts frames it transmits
    def receive(self, frame: CanFrame) -> None                   # frames sent TO the car (requests)
    async def start(self) -> None ; async def stop(self) -> None # drive-cycle task + periodic broadcast traffic
    # ECUs answer OBD (modes 1,2,3,4,6,7,9,0x0A) and UDS (0x10,0x19,0x22,0x3E, NRCs) over ISO-TP incl. flow control,
    # functional 0x7DF/0x18DB33F1 and physical ids; several ECUs; broadcast frames encoded from autocan/dbc/*.dbc
python -m autocan.sim --elm-tcp 35000 --gvret-tcp 2323   # ELM327 v2.1 emulator and GVRET emulator over TCP (2323: port 23 needs root)
```
`autocan/adapters/simulator.py` (RAW) wraps VirtualCar in a RawCanAdapter (kind "simulator", transport "virtual").

### Session + server (SERVER)
Implements docs/API.md exactly. Extra fields that exist beyond the first draft: `discover().notes`,
`Vehicle.values` (the engine's decoded mode-01 values from the last scan), `Vehicle.readiness_text`, and
`State.recording.started` (epoch seconds while recording, else `null`; the UI shows the elapsed time).

**Local-only guard** (`server/app.py`, `guard_mw`): the `Host` header must be `127.0.0.1`, `localhost`, `[::1]` or
`autocan.localhost` *with the port we listen on* (DNS rebinding); on `/api/` a present `Origin` must be exactly our own
origin (scheme + host + port), which also covers WebSocket upgrades, and `Sec-Fetch-Site` must be `same-origin` or
`none`. A request without `Origin` (curl, tests, same-origin GET) is allowed. JSON endpoints require
`Content-Type: application/json` (else 415); only `POST /api/dbc/load` also accepts `multipart/form-data`.
With `--host` other than loopback the Host check is off (LAN use is then the user's decision).

**Safety policy** (`session/core.py`, mirrored in `web/js/format.js` `needsWrite`): an ALLOWLIST.
- Without `allow_write` only read-only services pass: OBD modes 01/02/03/05/06/07/09/0A, UDS/KWP reads
  0x18, 0x19, 0x1A, 0x21, 0x22, 0x23, TesterPresent 0x3E, and session control 10 01 / 10 03 (default/extended).
  Everything else needs `allow_write`: the known write services (0x2E, 0x31, 0x14, 0x27, 0x11, 0x28, 0x2F, 0x34-0x38,
  0x3B, 0x3D, 0x85, 0x87, OBD 0x04/0x08), 10 02 (programming) and any other or OEM-specific service id.
- The functional broadcast addresses (0x7DF, 0x18DBxxxx) only carry OBD modes (never 0x04/0x08) without `allow_write`.
- `POST /api/uds` only transmits to standard diagnostic request ids (11-bit 0x700-0x7FF, 29-bit 0x18DAxxxx /
  0x18DBxxxx) unless `allow_send` is on; the id-range rule does not depend on the service.
- `POST /api/send` needs `allow_send`; a frame to a diagnostic id whose ISO-TP service is not on the allowlist also
  needs `allow_write` (so `allow_send` alone cannot write to an ECU). OBD mode 04 via `/api/dtc/clear` needs
  `confirm: true`.
- Hard limits on top of the settings (v3.9, "niks kan bricken"):
  - `allow_send` / `allow_write` are never stored: every start begins with both off, and both switch off again on
    disconnect (`settings.EPHEMERAL`, `Session._lock_send_write`).
  - Anything that changes a module, and every raw frame, needs the human in the app (UI token): `Session.uds/send`
    get `human` from the server only; `/api/send`, `/api/dtc/clear` and `/api/ecus/{key}/didscan` are UI-only routes.
    Agents and scripts keep read-only UDS (0x22/0x19).
  - The raw console may only carry `CONSOLE_WRITE_SIDS` (UDS 14 / OBD 04 to one identified body module). Sessions
    other than 01/03, 0x27, 0x28, 0x85, 0x2F, 0x11, 0x31, 0x34-0x38, 0x2E/0x3B/0x3D, 0x87 are refused even with
    `allow_write`: they exist only inside Functies (backup, preflight, read-back).
  - A raw frame on a non-diagnostic id gets the learned-action limits (`Guard.check_raw_send`): never a critical
    or diagnostic id, comfort bus ≤125 kbit/s only, known speed ≤30 km/h, max 2 frames/s.
  - Manufacturer values / custom PIDs (`vehicles/commands.py`) are only sent to diagnostic request ids; another
    header is kept as `unsupported` and never transmitted.
  - Coding/restore/console writes: speed known and 0, engine speed known and ≤50 rpm (unknown = refused), battery
    ≥12.2 V measured — the charger box only replaces an *unknown* voltage, never a measured low one —, a cable
    (USB) adapter only (no Bluetooth/BLE/WiFi), one write at a time (`CodingManager.write_lock`), and an on-disk
    in-flight journal (`backups.inflight.json`) that the next start reports if power or AutoCAN died mid-write.
  - OBD mode 04 (`/api/dtc/clear`): noodstop off, known speed 0; the codes and freeze frames are read and kept
    first (`vehicle.dtcs_before_clear`, response `dtcs_before`).
  - DID scan: never on drive/safety-critical modules (`Guard.is_critical_module`); stops when moving, speed
    unknown, battery <11.8 V or noodstop (checked every 200 requests).
  - Trip detection (`auto_trip`) slows to one read per 30 s after 10 min parked and stops below 12.0 V until the
    next connect, so a dongle left in the car does not keep it awake or flatten the battery.
- Adapters: GVRET and python-can connect passive (listen-only, nothing ACKed or sent) and switch a bus to active
  on the first request/send on it (`RawCanAdapter._ensure_tx`); a listen-only bus the user asked for stays so. GVRET
  never enables a bus the device reported as disabled unless the user gives that bus its own bitrate (a single default bitrate does not). ELM327 never retransmits a request
  whose service is not on its repeatable list after a lost reply.

## Cross-cutting rules
- Python ≥ 3.11, asyncio, type hints, `logging.getLogger("autocan.<module>")`. No prints.
- User-facing text is Dutch (nl-BE), short and concrete. Code/comments English.
- Every wait has a timeout. Every background task is cancelled on close. No bare `except:`; never swallow
  an exception silently — log it and turn it into an AdapterError with a Dutch message.
- Tests: pytest + pytest-asyncio (`asyncio_mode = auto`), run with `.venv/bin/python -m pytest`. No hardware needed.
- Do not `git commit`; the lead commits.
