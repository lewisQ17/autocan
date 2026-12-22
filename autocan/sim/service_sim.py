"""ServiceSim: the service, actuator and extra-DTC behaviour of the VirtualCar (docs/V6.md). Simulation only.

Switched on with VirtualCar(service=True) (or from_options({"service": True})). Without it the car behaves exactly as
before (0x2F / 0x31 / 0x2E stay refused like the rest of the write services).

**Simulatie, geen echte FCA-nummers.** Every DID and routine id below is chosen by this simulation. They say nothing about
a real Giulia; the real catalogue (recipes/fca_giorgio_service.json) therefore keeps its own ids at null / "onbevestigd".

Services this class answers (ISO 14229-1 message shapes, simulated content):
    0x2F did ctrl [state]   IO control. ctrl 00 returnControl, 01 resetToDefault, 02 freeze, 03 shortTermAdjust
    0x31 sub rid [data]     routine control. sub 01 start, 02 stop, 03 result. Result byte: 00 gelukt, 01 bezig,
                            02 mislukt, 03 gestopt
    0x2E did data           only the service DIDs below (the Proxi block stays in ecus.py)
    0x27 01/02              level 1 only, only on the IPC routine that needs it; the car never ships a key algorithm:
                            a test (or the owner's key file) hands one over with set_security_key(fn(seed, level) -> key)
    0x19 06                 extended data records of a DTC (record 01 occurrence counter, 02 aging counter, FF all)

Common rules (every IO and routine): session 03 else NRC 0x7F; unknown DID / routine / bad data NRC 0x31; no SecurityAccess
NRC 0x33; vehicle moving (> 0.5 km/h) or wrong engine state NRC 0x22; result/stop before start NRC 0x24; wrong length
NRC 0x13. IO control is given back to the ECU the moment the session falls back to 01 (10 01, or 5 s without a request:
S3), exactly like the SAS/EPB tests of a real computer would be.

Simulated DIDs (read with 0x22):          Simulated IO DIDs (0x2F, session 03):
    IPC  B103 afstand tot service (u16)       BCM  B001 lampen (state 01..03)
    BCM  B002 accugegevens (3 bytes, R/W)     IPC  B101 meternaald (state 00..64)
    BCM  B003 proxi uitgelijnd (00/01)        ECM  B201 koelventilator (state 00..64)
    ECM  B203 gasklep geleerd (00/01)         ECM  B202 injector-uitschakeltest (state cilinder 01..04, motor draait)
    ECM  B204 roet (diesel, percentage)       ABS  B301 pomp (state 01)
    ECM  B211..B214 injectorcodes diesel      EPB  B401 motor (state 01)
         (7 bytes, R/W)
    ABS  B302 ontlucht (bitmasker 4 wielen)   Routines (0x31):
    ABS  B303 versnelling geleerd (00/01)         ABS 0F52 versnellingssensoren (auto vlak) | 0F53 druksensor (pedaal los)
    ABS  B304 remdruk geleerd (00/01)
    EPB  B402 servicemodus (00 dicht/01 open)     IPC 0F01 service resetten   | IPC 0FA1 testroutine met toegang (level 1)
    EPS  B501 stuurhoek geleerd (00/01)           EPB 0F11 open / 0F12 dicht  | EPS 0F21 stuurhoeksensor (motor draait)
    RFHUB B601 aantal banden geleerd (0..4)       ECM 0F31 gasklep (motor uit) | ECM 0F41 roetfilterregeneratie (diesel)
    RADAR B701 uitgelijnd (00/01)                 ABS 0F51 ontluchten (data = wiel 01..04) | RFHUB 0F61 banden aanleren
    CAMERA A602 gekalibreerd (00/01)              CAMERA 0F71 statisch | RADAR 0F72 uitlijnen | TCM 0F81 adaptaties reset
    TCM  B801 aantal adaptaties (u16)             BCM 0F91 proxi-uitlijning

Inspection for tests: car.service.io_active(key), car.service.routine_state(key, rid), car.service.last_requests(key),
car.service.value(key, did), car.service.set_env(speed_kmh=, engine=, steering_deg=, slope_deg=, brake_pct=), car.service.time_scale (routine
durations multiply with it), car.service.clock.
"""
from __future__ import annotations

import logging
import time
import zlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable

from . import ecus as _ecus
from .ecus import (NRC_CONDITIONS_NOT_CORRECT, NRC_EXCEEDED_ATTEMPTS, NRC_INCORRECT_LENGTH, NRC_INVALID_KEY,
                   NRC_REQUEST_OUT_OF_RANGE, NRC_SECURITY_ACCESS_DENIED, NRC_SERVICE_NOT_IN_SESSION,
                   NRC_SUBFUNCTION_NOT_SUPPORTED, ST_CONFIRMED, ST_TFSLC, Dtc, EcuSpec, neg, u16)

if TYPE_CHECKING:  # pragma: no cover
    from .car import VirtualCar
    from .ecus import SimEcu

log = logging.getLogger("autocan.sim.service")

NRC_SEQUENCE_ERROR = 0x24
RES_OK, RES_BUSY, RES_FAILED, RES_STOPPED = 0x00, 0x01, 0x02, 0x03
EPB_KEY = "EPB"
EPB_ADDRESS = 0x2A            # 29-bit 0x18DA2AF1, no other simulated ECU uses it
RFHUB_ADDRESS = 0xC7          # same as the obdb RF hub (never both: build skips a second one)
MAX_KEY_FAILS = 3


@dataclass(frozen=True)
class IoSpec:
    key: str
    did: int
    name: str
    engine: str = "any"                 # any | off | running
    state_len: int = 1
    valid: Callable[[bytes], bool] | None = None
    diesel_only: bool = False


@dataclass(frozen=True)
class RoutineSpec:
    key: str
    rid: int
    name: str
    duration: float = 2.0               # seconds (times ServiceSim.time_scale)
    engine: str = "off"                 # any | off | running
    security: int | None = None
    data_len: int = 0
    diesel_only: bool = False
    valid: Callable[[bytes], bool] | None = None
    done: str | None = None             # name of the effect applied on success (see ServiceSim._effect)


@dataclass(frozen=True)
class DidSpec:
    key: str
    did: int
    name: str
    initial: bytes
    writable: bool = False
    length: int = 1
    diesel_only: bool = False
    valid: Callable[[bytes], bool] | None = None


def _battery_ok(d: bytes) -> bool:
    return 20 <= int.from_bytes(d[:2], "big") <= 200 and d[2] in (0, 1, 2)


IO_SPECS = (
    IoSpec("BCM", 0xB001, "lampen", valid=lambda s: s[0] in (1, 2, 3)),
    IoSpec("IPC", 0xB101, "meternaald", valid=lambda s: s[0] <= 100),
    IoSpec("ECM", 0xB201, "koelventilator", valid=lambda s: s[0] <= 100),
    IoSpec("ECM", 0xB202, "injector-uitschakeltest", engine="running", valid=lambda s: 1 <= s[0] <= 4),
    IoSpec("ABS", 0xB301, "pomp", engine="off", valid=lambda s: s[0] == 1),
    IoSpec(EPB_KEY, 0xB401, "motor", engine="off", valid=lambda s: s[0] == 1),
)
ROUTINE_SPECS = (
    RoutineSpec("IPC", 0x0F01, "service resetten", 2.0, "any", done="service_reset"),
    RoutineSpec("IPC", 0x0FA1, "testroutine met toegang", 2.0, "any", security=1),
    RoutineSpec(EPB_KEY, 0x0F11, "servicemodus open", 3.0, "off", done="epb_open"),
    RoutineSpec(EPB_KEY, 0x0F12, "servicemodus dicht", 3.0, "off", done="epb_close"),
    RoutineSpec("EPS", 0x0F21, "stuurhoeksensor", 4.0, "running", done="sas"),
    RoutineSpec("ABS", 0x0F52, "versnellingssensoren", 4.0, "off", done="accel"),
    RoutineSpec("ABS", 0x0F53, "druksensor rem", 3.0, "off", done="brake_pressure"),
    RoutineSpec("ECM", 0x0F31, "gasklep-adaptatie", 3.0, "off", done="throttle"),
    RoutineSpec("ECM", 0x0F41, "roetfilterregeneratie", 30.0, "running", diesel_only=True, done="dpf"),
    RoutineSpec("ABS", 0x0F51, "ontluchten", 2.0, "off", data_len=1, valid=lambda d: 1 <= d[0] <= 4, done="bleed"),
    RoutineSpec("RFHUB", 0x0F61, "banden aanleren", 3.0, "off", done="tpms"),
    RoutineSpec("CAMERA", 0x0F71, "statische kalibratie", 6.0, "off", done="camera"),
    RoutineSpec("RADAR", 0x0F72, "radar uitlijnen", 6.0, "off", done="radar"),
    RoutineSpec("TCM", 0x0F81, "adaptaties resetten", 2.0, "off", done="gearbox"),
    RoutineSpec("BCM", 0x0F91, "proxi-uitlijning", 3.0, "off", done="proxi_align"),
)
DID_SPECS = (
    DidSpec("IPC", 0xB103, "afstand tot service", u16(800), length=2),
    DidSpec("BCM", 0xB002, "accugegevens", b"\x00\x00\x00", writable=True, length=3, valid=_battery_ok),
    DidSpec("BCM", 0xB003, "proxi uitgelijnd", b"\x00"),
    DidSpec("ECM", 0xB203, "gasklep geleerd", b"\x00"),
    DidSpec("ECM", 0xB204, "roet", b"\x50", diesel_only=True),
    *(DidSpec("ECM", 0xB210 + n, f"injectorcode {n}", bytes(7), writable=True, length=7, diesel_only=True)
      for n in (1, 2, 3, 4)),
    DidSpec("ABS", 0xB302, "ontlucht", b"\x00"),
    DidSpec("ABS", 0xB303, "versnellingssensoren geleerd", b"\x00"),
    DidSpec("ABS", 0xB304, "druksensor geleerd", b"\x00"),
    DidSpec(EPB_KEY, 0xB402, "servicemodus", b"\x00"),
    DidSpec("EPS", 0xB501, "stuurhoek geleerd", b"\x00"),
    DidSpec("RFHUB", 0xB601, "banden geleerd", b"\x00"),
    DidSpec("RADAR", 0xB701, "uitgelijnd", b"\x00"),
    DidSpec("CAMERA", 0xA602, "gekalibreerd", b"\x00"),
    DidSpec("TCM", 0xB801, "aantal adaptaties", u16(17), length=2),
)
SERVICE_KEYS = frozenset({s.key for s in IO_SPECS} | {s.key for s in ROUTINE_SPECS} | {s.key for s in DID_SPECS})


@dataclass
class _Routine:
    state: str = "idle"                 # idle | running | done | failed | stopped
    t0: float = 0.0
    data: bytes = b""


@dataclass
class _EcuState:
    io: dict[int, bytes] = field(default_factory=dict)
    routines: dict[int, _Routine] = field(default_factory=dict)
    unlocked: bool = False
    seed: bytes = b""
    key_fails: int = 0
    requests: list[bytes] = field(default_factory=list)


class ServiceSim:
    def __init__(self, car: "VirtualCar"):
        self.car = car
        self.clock: Callable[[], float] = time.monotonic
        self.time_scale = 1.0
        self._env: dict[str, float | bool | None] = {"speed_kmh": None, "engine": None, "steering_deg": None,
                                                    "slope_deg": None, "brake_pct": None}
        self._state: dict[str, _EcuState] = {}
        self._values: dict[tuple[str, int], bytes] = {(s.key, s.did): bytes(s.initial) for s in DID_SPECS}
        self._key_fn: Callable[[bytes, int], bytes] | None = None
        self._bleed = 0

    # ---- public inspection (tests) ----------------------------------------------------------------
    def io_active(self, key: str) -> dict[int, bytes]:
        self._expire(key)
        return dict(self._st(key).io)

    def routine_state(self, key: str, rid: int) -> str:
        self._expire(key)
        r = self._st(key).routines.get(rid)
        if r is None:
            return "idle"
        self._advance(key, rid, r)
        return r.state

    def last_requests(self, key: str) -> list[bytes]:
        return list(self._st(key).requests)

    def value(self, key: str, did: int) -> bytes | None:
        self._settle(key)
        return self._values.get((key, did))

    def unlocked(self, key: str) -> bool:
        return self._st(key).unlocked

    def set_env(self, *, speed_kmh: float | None = None, engine: bool | None = None,
                steering_deg: float | None = None, reset: bool = False,
                slope_deg: float | None = None, brake_pct: float | None = None) -> None:
        """Force speed / engine / steering angle (None keeps the drive cycle's own value; reset=True clears all)."""
        if reset:
            self._env = dict.fromkeys(self._env)
        for k, v in (("speed_kmh", speed_kmh), ("engine", engine), ("steering_deg", steering_deg),
                     ("slope_deg", slope_deg), ("brake_pct", brake_pct)):
            if v is not None:
                self._env[k] = v

    def set_security_key(self, fn: Callable[[bytes, int], bytes] | None) -> None:
        """The owner's key function (tests: the test-only key file). The simulation has no algorithm of its own."""
        self._key_fn = fn

    # ---- environment -------------------------------------------------------------------------------
    @property
    def speed_kmh(self) -> float:
        v = self._env["speed_kmh"]
        return float(v) if v is not None else self.car.state.speed_kmh

    @property
    def engine_running(self) -> bool:
        v = self._env["engine"]
        return bool(v) if v is not None else bool(self.car.state.engine_running)

    @property
    def steering_deg(self) -> float:
        v = self._env["steering_deg"]
        return float(v) if v is not None else self.car.state.steering_deg

    @property
    def slope_deg(self) -> float:
        return float(self._env["slope_deg"] or 0.0)         # the virtual car stands level unless a test says otherwise

    @property
    def brake_pct(self) -> float:
        return float(self._env["brake_pct"] or 0.0)         # pedal released unless a test says otherwise

    # ---- spec extension (called from ecus.build_specs) --------------------------------------------
    def extend_specs(self, specs: list[EcuSpec]) -> None:
        by_key = {s.key: s for s in specs}
        if EPB_KEY not in by_key:
            epb = EcuSpec(key=EPB_KEY, name="Elektrische parkeerrem (simulatie)", address=EPB_ADDRESS, latency=0.008,
                          dids={**_ecus._ident(EPB_KEY, "50558800AA", "SIMHW-EPB-2", "SIM EPB 1.6", "PARKEERREM SIMULATIE")})
            specs.append(epb)
            by_key[EPB_KEY] = epb
        if "RFHUB" not in by_key:
            rf = EcuSpec(key="RFHUB", name="RF-hub: banden en deuren (simulatie)", address=RFHUB_ADDRESS, latency=0.010,
                         dids={**_ecus._ident("RFHUB", "50557700AA", "SIMHW-RFH-5", "SIM RFH 1.9", "RF-HUB BANDEN DEUREN SIMULATIE")})
            specs.append(rf)
            by_key["RFHUB"] = rf
        for d in DID_SPECS:
            spec = by_key.get(d.key)
            if spec is None or (d.diesel_only and not self.car.diesel):
                continue
            spec.dids[d.did] = (lambda e, k=d.key, n=d.did: self.value(k, n))
        if "EPS" in by_key and not by_key["EPS"].dtcs:
            by_key["EPS"].dtcs = [Dtc("C0545", 0x71, ST_CONFIRMED | ST_TFSLC, emission=False,
                                      snapshot=_ecus._snapshot(0, 0, 40))]
        if "BCM" in by_key and not by_key["BCM"].dtcs:
            by_key["BCM"].dtcs = [Dtc("B1A00", 0x12, ST_CONFIRMED | ST_TFSLC, emission=False,
                                      snapshot=_ecus._snapshot(0, 0, 22))]

    # ---- helpers -------------------------------------------------------------------------------------
    def _st(self, key: str) -> _EcuState:
        return self._state.setdefault(key, _EcuState())

    def _ecu(self, key: str) -> "SimEcu | None":
        return self.car.ecu(key)

    def _expire(self, key: str) -> None:
        """S3: a non-default session falls back after S3_SERVER seconds without a request; IO goes back to the ECU."""
        ecu = self._ecu(key)
        if ecu is not None and ecu.session != 1 and self.clock() - ecu._last_request > _ecus.S3_SERVER:
            ecu.session = 1
            self.on_session(key, 1)

    def on_session(self, key: str, session: int) -> None:
        """Called by the ECU when its session changes (10 xx, S3 timeout)."""
        if session == 1:
            st = self._st(key)
            if st.io:
                log.info("simulatie: %s geeft %d IO-sturing terug aan de computer", key, len(st.io))
            st.io.clear()
            st.unlocked = False
            st.seed = b""
            for rid, r in st.routines.items():
                self._advance(key, rid, r)

    def tick(self, key: str) -> None:
        self._expire(key)

    def _settle(self, key: str) -> None:
        """Finish the routines of this module whose time is up (their effect shows in the DIDs)."""
        self._expire(key)
        for rid, r in self._st(key).routines.items():
            self._advance(key, rid, r)

    def _advance(self, key: str, rid: int, r: _Routine) -> None:
        spec = _routine_spec(key, rid)
        if r.state == "running" and spec is not None and self.clock() - r.t0 >= spec.duration * self.time_scale:
            ok = self._effect(spec, r.data)
            r.state = "done" if ok else "failed"

    def _effect(self, spec: RoutineSpec, data: bytes) -> bool:
        v, k = self._values, spec.key
        name = spec.done
        if name == "service_reset":
            v[(k, 0xB103)] = u16(15000)
        elif name == "epb_open":
            v[(k, 0xB402)] = b"\x01"
        elif name == "epb_close":
            v[(k, 0xB402)] = b"\x00"
        elif name == "sas":
            if abs(self.steering_deg) > 2.0:
                return False                    # wheels not straight: the calibration refuses
            v[(k, 0xB501)] = b"\x01"
        elif name == "accel":
            if abs(self.slope_deg) > 1.0:
                return False                    # car not level
            v[(k, 0xB303)] = b"\x01"
        elif name == "brake_pressure":
            if self.brake_pct > 1.0:
                return False                    # brake pedal pressed
            v[(k, 0xB304)] = b"\x01"
        elif name == "throttle":
            v[(k, 0xB203)] = b"\x01"
        elif name == "dpf":
            v[(k, 0xB204)] = b"\x05"
        elif name == "bleed":
            self._bleed |= 1 << (data[0] - 1)
            v[(k, 0xB302)] = bytes([self._bleed])
        elif name == "tpms":
            v[(k, 0xB601)] = b"\x04"
        elif name == "camera":
            v[(k, 0xA602)] = b"\x01"
        elif name == "radar":
            v[(k, 0xB701)] = b"\x01"
        elif name == "gearbox":
            v[(k, 0xB801)] = u16(0)
        elif name == "proxi_align":
            v[(k, 0xB003)] = b"\x01"
        return True

    def _conditions(self, engine: str) -> bool:
        if self.speed_kmh > 0.5:
            return False
        if engine == "off" and self.engine_running:
            return False
        if engine == "running" and not self.engine_running:
            return False
        return True

    def _note(self, key: str, p: bytes) -> None:
        st = self._st(key)
        st.requests.append(bytes(p[:2]) if p[0] == 0x27 and len(p) > 2 and p[1] == 0x02 else bytes(p))   # never keep a key
        del st.requests[:-200]

    # ---- request routing (called from SimEcu.handle_uds) -------------------------------------------
    def handles(self, ecu: "SimEcu", p: bytes) -> bool:
        key, sid = ecu.key, p[0]
        if key not in SERVICE_KEYS:
            return sid == 0x19 and len(p) > 1 and p[1] == 0x06
        if sid == 0x2F:
            return any(s.key == key for s in IO_SPECS)
        if sid == 0x31:
            return any(s.key == key for s in ROUTINE_SPECS)
        if sid == 0x2E:
            return len(p) >= 3 and any(s.key == key and s.did == int.from_bytes(p[1:3], "big") and s.writable
                                       for s in DID_SPECS)
        if sid == 0x27:
            return any(s.key == key and s.security for s in ROUTINE_SPECS)
        return sid == 0x19 and len(p) > 1 and p[1] == 0x06

    async def handle(self, ecu: "SimEcu", p: bytes) -> bytes:
        self._expire(ecu.key)
        self._note(ecu.key, p)
        sid = p[0]
        if sid == 0x2F:
            return await self._io(ecu, p)
        if sid == 0x31:
            return await self._routine(ecu, p)
        if sid == 0x2E:
            return await self._write(ecu, p)
        if sid == 0x27:
            return self._security(ecu, p)
        return self._ext_data(ecu, p)

    # ---- 0x2F ----------------------------------------------------------------------------------------
    async def _io(self, ecu: "SimEcu", p: bytes) -> bytes:
        if len(p) < 4:
            return neg(0x2F, NRC_INCORRECT_LENGTH)
        if ecu.session != 3:
            return neg(0x2F, NRC_SERVICE_NOT_IN_SESSION)
        did, ctrl = int.from_bytes(p[1:3], "big"), p[3]
        spec = next((s for s in IO_SPECS if s.key == ecu.key and s.did == did and not (s.diesel_only and not self.car.diesel)),
                    None)
        if spec is None or ctrl > 3:
            return neg(0x2F, NRC_REQUEST_OUT_OF_RANGE)
        state = bytes(p[4:])
        if ctrl in (2, 3):
            if len(state) != spec.state_len:
                return neg(0x2F, NRC_INCORRECT_LENGTH)
            if spec.valid is not None and not spec.valid(state):
                return neg(0x2F, NRC_REQUEST_OUT_OF_RANGE)
        elif state:
            return neg(0x2F, NRC_INCORRECT_LENGTH)
        if ctrl != 0 and not self._conditions(spec.engine):
            return neg(0x2F, NRC_CONDITIONS_NOT_CORRECT)
        st = self._st(ecu.key)
        if ctrl in (2, 3):
            st.io[did] = state
        else:
            st.io.pop(did, None)
        return b"\x6f" + p[1:4] + state

    # ---- 0x31 ----------------------------------------------------------------------------------------
    async def _routine(self, ecu: "SimEcu", p: bytes) -> bytes:
        if len(p) < 4:
            return neg(0x31, NRC_INCORRECT_LENGTH)
        if ecu.session != 3:
            return neg(0x31, NRC_SERVICE_NOT_IN_SESSION)
        sub, rid = p[1], int.from_bytes(p[2:4], "big")
        if sub not in (1, 2, 3):
            return neg(0x31, NRC_SUBFUNCTION_NOT_SUPPORTED)
        spec = _routine_spec(ecu.key, rid)
        if spec is None or (spec.diesel_only and not self.car.diesel):
            return neg(0x31, NRC_REQUEST_OUT_OF_RANGE)
        st = self._st(ecu.key)
        if spec.security is not None and not st.unlocked:
            return neg(0x31, NRC_SECURITY_ACCESS_DENIED)
        r = st.routines.setdefault(rid, _Routine())
        self._advance(ecu.key, rid, r)
        data = bytes(p[4:])
        if sub == 1:
            if len(data) != spec.data_len:
                return neg(0x31, NRC_INCORRECT_LENGTH)
            if spec.valid is not None and not spec.valid(data):
                return neg(0x31, NRC_REQUEST_OUT_OF_RANGE)
            if not self._conditions(spec.engine):
                return neg(0x31, NRC_CONDITIONS_NOT_CORRECT)
            if r.state == "running":
                return neg(0x31, NRC_SEQUENCE_ERROR)
            r.state, r.t0, r.data = "running", self.clock(), data
            return b"\x71\x01" + p[2:4]
        if sub == 2:
            if r.state != "running":
                return neg(0x31, NRC_SEQUENCE_ERROR)
            r.state = "stopped"
            return b"\x71\x02" + p[2:4]
        if r.state == "idle":
            return neg(0x31, NRC_SEQUENCE_ERROR)
        code = {"running": RES_BUSY, "done": RES_OK, "failed": RES_FAILED, "stopped": RES_STOPPED}[r.state]
        return b"\x71\x03" + p[2:4] + bytes([code])

    # ---- 0x2E ----------------------------------------------------------------------------------------
    async def _write(self, ecu: "SimEcu", p: bytes) -> bytes:
        if len(p) < 4:
            return neg(0x2E, NRC_INCORRECT_LENGTH)
        if ecu.session != 3:
            return neg(0x2E, NRC_SERVICE_NOT_IN_SESSION)
        did = int.from_bytes(p[1:3], "big")
        spec = next((s for s in DID_SPECS if s.key == ecu.key and s.did == did and s.writable
                     and not (s.diesel_only and not self.car.diesel)), None)
        if spec is None:
            return neg(0x2E, NRC_REQUEST_OUT_OF_RANGE)
        if self.speed_kmh > 0.5 or (spec.diesel_only and self.engine_running):
            return neg(0x2E, NRC_CONDITIONS_NOT_CORRECT)
        data = bytes(p[3:])
        if len(data) != spec.length:
            return neg(0x2E, NRC_INCORRECT_LENGTH)
        if spec.valid is not None and not spec.valid(data):
            return neg(0x2E, NRC_REQUEST_OUT_OF_RANGE)
        self._values[(ecu.key, did)] = data
        return b"\x6e" + p[1:3]

    # ---- 0x27 ----------------------------------------------------------------------------------------
    def _security(self, ecu: "SimEcu", p: bytes) -> bytes:
        if len(p) < 2:
            return neg(0x27, NRC_INCORRECT_LENGTH)
        if ecu.session != 3:
            return neg(0x27, NRC_SERVICE_NOT_IN_SESSION)
        st = self._st(ecu.key)
        sub = p[1]
        if sub == 0x01:
            if st.unlocked:
                return b"\x67\x01" + bytes(4)
            st.seed = bytes(ecu._rng.randrange(1, 256) for _ in range(4))
            return b"\x67\x01" + st.seed
        if sub == 0x02:
            if not st.seed:
                return neg(0x27, NRC_SEQUENCE_ERROR)
            seed, st.seed = st.seed, b""
            if self._key_fn is not None and bytes(p[2:]) == bytes(self._key_fn(seed, 1)):
                st.unlocked, st.key_fails = True, 0
                return b"\x67\x02"
            st.key_fails += 1
            return neg(0x27, NRC_INVALID_KEY if st.key_fails < MAX_KEY_FAILS else NRC_EXCEEDED_ATTEMPTS)
        return neg(0x27, NRC_SUBFUNCTION_NOT_SUPPORTED)

    # ---- 0x19 06 -------------------------------------------------------------------------------------
    @staticmethod
    def ext_records(dtc: Dtc) -> dict[int, bytes]:
        occ = zlib.crc32(dtc.code.encode()) % 9 + 1
        return {0x01: bytes([occ]), 0x02: bytes([0 if dtc.status & 0x08 else 40])}

    def _ext_data(self, ecu: "SimEcu", p: bytes) -> bytes:
        if len(p) != 6:
            return neg(0x19, NRC_INCORRECT_LENGTH)
        want, rec = bytes(p[2:5]), p[5]
        for d in ecu.dtcs:
            if d.uds_bytes() == want:
                recs = self.ext_records(d)
                if rec != 0xFF and rec not in recs:
                    return neg(0x19, NRC_REQUEST_OUT_OF_RANGE)
                out = bytearray(b"\x59\x06" + want + bytes([d.status]))
                for n in sorted(recs) if rec == 0xFF else [rec]:
                    out += bytes([n]) + recs[n]
                return bytes(out)
        return neg(0x19, NRC_REQUEST_OUT_OF_RANGE)


def _routine_spec(key: str, rid: int) -> RoutineSpec | None:
    return next((s for s in ROUTINE_SPECS if s.key == key and s.rid == rid), None)
