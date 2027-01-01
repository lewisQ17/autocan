"""VirtualCar: a believable Alfa Romeo Giulia (Type 952, 2.0 turbo petrol, MY2024) on raw CAN. Simulation only.

    car = VirtualCar(seed=1, extended=False, buses=3)
    car.attach(send)          # where the car puts the frames it transmits (CanFrame)
    await car.start()         # drive cycle + broadcast traffic + ECU workers
    car.receive(frame)        # frames sent TO the car (diagnostic requests, flow control)
    await car.stop()

Bus 0 (OBD port, 500 kbit/s) carries the diagnostics and the Giorgio powertrain/chassis traffic, bus 1 a small
comfort bus, bus 2 a heartbeat. OBD addressing: 11-bit (0x7DF / 0x7E0-0x7E1) when extended=False, 29-bit
(0x18DB33F1 / 0x18DA10F1, 0x18DA18F1) when extended=True. The UDS-only ECUs (ABS, EPS, BCM, IPC, radar, camera)
always use 29-bit normal fixed addressing 0x18DAxxF1 and also listen to the 29-bit functional id 0x18DB33F1.

Options (all keyword-only and off unless noted; none changes the default behaviour):
    reverse      reverse manoeuvre in every lap (selector R, ENGINE_1.REVERSE, reverse light, PID A4 = reverse ratio)
    style        "standaard" (default) | "hard" | "eco" | "mix" (normal, eco and hard laps in turn)
    knock        timing retard episodes under load (OBD PID 0E dips; for the indirect knock indicator)
    gear_pid     the TCM answers OBD PID 0xA4 (transmission actual gear, as a ratio)
    torque_pids  the ECM also answers PID 0x64 (torque data) and 0x8E (friction torque); 61/62/63 are always there
    sgw          "absent" (default) | "present" | "bypass": simulated FCA Security Gateway. present = the OBD side sees
                 no broadcast frames and no frames sent to the comfort bus have any effect; reads (0x22, 0x19, OBD
                 01/02/03/06/07/09/0A) work; 0x14/0x2E/0x2F/0x31/0x27/0x11... and OBD mode 04/08 are refused with NRC
                 0x33 (or ignored when sgw_block="stil"). absent and bypass show and accept everything.
    sgw_block    "nrc" (default) | "stil": how the gateway refuses
    proxi        the BCM has a 200+ byte Proxi block (DID chosen by the simulation: see car.proxi_did / proxi_len)
                 that can be read, and written with 0x2E in the extended session when sgw is not "present"
    bcm_lock     writing the Proxi block needs SecurityAccess, which never succeeds (NRC 0x33 / 0x35)
    obdb         (v3) answers a subset of OBDb's Alfa-Romeo commands: 22 04FE (ATF), TPMS, doors, wheel speeds, gear...
                 (see obdb_alfa.py); any other DID still gets NRC 0x31
    variety      (v3) extra SYN_* broadcast messages with an exact truth table (variety.py: car.truth_table())
    diesel       the ECM reports fuel type diesel (OBD PID 51 = 04) and answers PID 7C (DPF temperatures, J1979 layout:
                 A = which sensors, then four 2-byte values (256 B + C) / 10 - 40 degC). The values are INVENTED by the
                 simulation: a smooth function of load and rpm, never a regeneration. Without it the car is a petrol car
                 and has no DPF values at all.
    service      (v6) 0x2F IO control, 0x31 routines, service 0x2E, 0x19 06 and two extra modules (EPB, RF hub): see
                 sim/service_sim.py. Without it those services are refused like all write services. Tests drive it
                 with car.service (io_active, routine_state, set_env, time_scale).
    j1979_2      the engine computer(s) ignore OBD modes 01-0A and answer OBD on UDS instead (sim/j1979_2.py)
    kwp          an extra, older module that only speaks KWP2000 on CAN ids 0x740/0x760 (sim/kwp_module.py)
    j1939        a simulated truck (engine, address 0x00) that sends J1939 frames on bus 0 (sim/j1939_truck.py)
    tune_ecu     (v4) an extra, clearly fake engine computer (family "sim", 29-bit address 0x5A, sim/tune_ecu.py) with
                 flash memory and the reprogramming services, for the Tunen module's end-to-end flash. Giulia only.
    "v3": true in from_options / --v3 on the command line switches on obdb and variety together
    car          which simulated car: "giulia" (default, everything above), "golf", "corolla", "focus", "ev", "oude" or
                 "x29" (cars.py, registry.py). Another car than the Giulia has its own VIN, modules, addressing, PIDs,
                 codes and drive behaviour; it ignores extended/buses (up to what the car has), proxi, bcm_lock, obdb
                 and variety (those describe the Alfa) and takes diesel from the car itself.
Use VirtualCar.from_options({...}) to build a car from a settings dict (unknown keys ignored, "alles": true = all
features except sgw).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Callable

from ..core.model import OBD_FUNCTIONAL_11, OBD_FUNCTIONAL_29, CanFrame
from .body import BodyState, choose_proxi_layout, make_proxi
from .drive import STYLES, DriveCycle, DriveState
from .ecus import SimEcu, build_ecus
from .service_sim import ServiceSim
from .health_sim import ailments
from .registry import DEFAULT_CAR, profile as get_profile

log = logging.getLogger("autocan.sim.car")

BUS_BITRATE = 500_000
DRIVE_TICK = 0.05

SGW_MODES = ("absent", "present", "bypass")
SGW_BLOCK_MODES = ("nrc", "stil")
_SGW_ALIASES = {"afwezig": "absent", "aanwezig": "present", "omzeild": "bypass", "auto": "absent"}
_BLOCK_ALIASES = {"nrc33": "nrc", "silence": "stil", "stilte": "stil"}
# switched on together by "alles" (sgw is deliberately not part of it: it takes things away)
ALL_FEATURES = {"reverse": True, "style": "mix", "knock": True, "gear_pid": True, "torque_pids": True,
                "proxi": True}
# the v3 test features (not part of "alles", so the v2 scenarios stay exactly as they were)
V3_FEATURES = {"obdb": True, "variety": True}


def normalize_sgw(value: str) -> str:
    v = str(value).strip().lower()
    v = _SGW_ALIASES.get(v, v)
    if v not in SGW_MODES:
        raise ValueError(f"sgw moet 'absent', 'present' of 'bypass' zijn (kreeg {value!r})")
    return v


class VirtualCar:
    name = "Alfa Romeo Giulia 2.0 (simulatie)"

    def __init__(self, seed: int = 1, extended: bool = False, buses: int = 3, broadcast: bool = True, *,
                 reverse: bool = False, style: str = "standaard", knock: bool = False, gear_pid: bool = False,
                 torque_pids: bool = False, sgw: str = "absent", sgw_block: str = "nrc", proxi: bool = False,
                 bcm_lock: bool = False, proxi_did: int | None = None, proxi_len: int | None = None,
                 obdb: bool = False, variety: bool = False, parked: bool = False, charger: bool = False, diesel: bool = False,
                 car: str = DEFAULT_CAR, tune_ecu: bool = False, service: bool = False, j1979_2: bool = False,
                 kwp: bool = False, j1939: bool = False, kwaal: object = ()):
        self.j1979_2 = bool(j1979_2)
        self.kwaal = ailments(kwaal)         # what is worn on this car (health_sim.py)
        self.profile = get_profile(car)
        if self.profile.name != DEFAULT_CAR:
            # another car: the profile decides what the Alfa options would otherwise (see the module docstring)
            extended = self.profile.addressing == "29"
            buses = min(int(buses), self.profile.buses)
            broadcast = bool(broadcast) and self.profile.broadcast
            proxi = bcm_lock = obdb = variety = tune_ecu = service = False
            diesel = self.profile.diesel
        if buses < 1:
            raise ValueError("buses moet minstens 1 zijn")
        if style not in STYLES:
            raise ValueError(f"onbekende rijstijl {style!r}; kies uit {', '.join(STYLES)}")
        self.seed = int(seed)
        self.extended = bool(extended)
        self.buses = int(buses)
        self.broadcast_enabled = bool(broadcast)
        self.vin = self.profile.vin
        self.reverse_enabled = bool(reverse)
        self.style = style
        self.knock_enabled = bool(knock)
        self.gear_pid_enabled = bool(gear_pid)
        self.torque_pids_enabled = bool(torque_pids)
        self.sgw = normalize_sgw(sgw)
        block = _BLOCK_ALIASES.get(str(sgw_block).lower(), str(sgw_block).lower())
        if block not in SGW_BLOCK_MODES:
            raise ValueError("sgw_block moet 'nrc' of 'stil' zijn")
        self.sgw_block = block
        self.proxi_enabled = bool(proxi)
        self.obdb_enabled = bool(obdb)
        self.diesel = bool(diesel)
        self.fuel_code = 0x04 if self.diesel else self.profile.fuel_code
        if self.profile.name != DEFAULT_CAR:
            self.name = f"{self.profile.label} (simulatie)"
        elif self.diesel:
            self.name = "Alfa Romeo Giulia 2.2 diesel (simulatie)"
        self.variety_enabled = bool(variety)
        self.service_enabled = bool(service)
        self.service = ServiceSim(self)      # v6 service/actuator simulation; only active with service=True
        self.tune_ecu_enabled = bool(tune_ecu)
        self.bcm_lock = bool(bcm_lock)
        did, length = choose_proxi_layout(self.seed)
        self.proxi_did = int(proxi_did) if proxi_did is not None else did
        self.proxi_len = int(proxi_len) if proxi_len is not None else length
        if not 0x0100 <= self.proxi_did <= 0xEFFF:
            raise ValueError("proxi_did moet tussen 0x0100 en 0xEFFF liggen")
        self.proxi = make_proxi(self.seed, self.proxi_len)
        self.proxi_original = bytes(self.proxi)
        # the modules that keep their own copy; the instrument panel and the rest must follow the BCM ("proxi alignment")
        self.proxi_copies = {k: bytearray(self.proxi) for k in ("ECM", "TCM", "ABS", "EPS", "IPC", "RADAR", "CAMERA")}
        self.proxi_writes: list[tuple[float, bytes]] = []      # (sim time, data) of every accepted 0x2E
        self.drive = DriveCycle(seed=self.seed, reverse=self.reverse_enabled, style=self.style,
                                knock=self.knock_enabled, parked=parked, charger=charger, tune=self.profile.tune)
        self.body = BodyState(self)
        self.ecus: list[SimEcu] = build_ecus(self, self.extended)
        self.truck = None
        if j1939:
            from .j1939_truck import Truck
            self.truck = Truck(self)
        if kwp:
            from .kwp_module import build_kwp_module
            self.ecus.append(build_kwp_module(self))
        self._physical: dict[tuple[int, bool], SimEcu] = {(e.rx_id, e.extended): e for e in self.ecus}
        self._send: Callable[[CanFrame], None] | None = None
        self._tasks: list[asyncio.Task] = []
        self._broadcast = None
        self._started = False
        self._send_errors = 0
        self.frames_in = 0
        self.frames_out = 0

    @classmethod
    def from_options(cls, options: dict | None) -> "VirtualCar":
        """Build a car from a plain dict (adapter options, settings, CLI). Unknown keys are ignored; "alles": true
        switches on every feature in ALL_FEATURES (explicit keys still win)."""
        o = dict(options or {})
        kw: dict = {}
        if o.get("alles"):
            kw.update(ALL_FEATURES)
        if o.get("v3"):
            kw.update(V3_FEATURES)
        if "seed" in o:
            kw["seed"] = int(o["seed"])
        for key in ("extended", "broadcast", "reverse", "knock", "gear_pid", "torque_pids", "proxi", "bcm_lock",
                    "obdb", "variety", "parked", "charger", "diesel", "tune_ecu", "service",
                    "j1979_2", "kwp", "j1939"):
            if key in o:
                kw[key] = bool(o[key])
        if "buses" in o:
            kw["buses"] = max(1, min(3, int(o["buses"])))
        for key in ("style", "sgw", "sgw_block"):
            if key in o:
                kw[key] = str(o[key])
        for key in ("car", "auto"):            # "auto" is what the command lines call it
            if o.get(key):
                kw["car"] = str(o[key])
        if o.get("kwaal"):
            kw["kwaal"] = o["kwaal"]
        for key in ("proxi_did", "proxi_len"):
            if o.get(key) is not None:
                kw[key] = int(str(o[key]), 0)
        return cls(**kw)

    @property
    def broadcast_visible(self) -> bool:
        """False behind a simulated Security Gateway: the OBD side then only sees diagnostic answers."""
        return self.sgw != "present"

    def set_sgw(self, mode: str) -> None:
        """Change the simulated gateway while running (e.g. the user fits a bypass cable)."""
        self.sgw = normalize_sgw(mode)
        log.info("simulatie: Security Gateway nu %s", self.sgw)

    @property
    def changes(self):
        """Ground truth of what a person did with the buttons: see feed.ChangeFeed (same shape as the decode feed)."""
        return self.body.changes

    def truth_table(self, include_dbc: bool = True) -> list[dict]:
        """Ground truth of the broadcast messages and their fields (see variety.truth_table)."""
        from .variety import truth_table
        return truth_table(self, include_dbc)

    def set_drive_mode(self, mode: int | None) -> None:
        self.drive.set_drive_mode(mode)

    # ---- wiring ---------------------------------------------------------------------------------
    def attach(self, send: Callable[[CanFrame], None] | None) -> None:
        """Where transmitted frames go. Called on the event loop; must not block."""
        self._send = send

    def transmit(self, frame: CanFrame) -> None:
        """Put a frame on the bus (ECUs and broadcast traffic use this)."""
        if frame.bus >= self.buses:
            return
        self.frames_out += 1
        send = self._send
        if send is None:
            return
        try:
            send(frame)
        except Exception:  # noqa: BLE001 - a broken consumer must not stop the car
            self._send_errors += 1
            if self._send_errors in (1, 10) or self._send_errors % 1000 == 0:
                log.exception("simulatie: ontvanger van de auto-frames gaf een fout (%d keer)", self._send_errors)

    def receive(self, frame: CanFrame) -> None:
        """A frame sent TO the car. Only bus 0 has diagnostic ECUs; bus 1 (comfort) reacts to the mirror switch and
        seat heating messages; other frames are just 'on the bus'."""
        self.frames_in += 1
        if not self._started or frame.error or not frame.data:
            return
        if frame.bus == 1:
            if self.sgw != "present":          # the gateway does not forward tester frames to the networks
                self.body.on_frame(frame)
            return
        if frame.bus != 0:
            return
        if self.truck is not None and frame.extended:
            self.truck.receive(frame)
        if frame.extended:
            if frame.arb_id == OBD_FUNCTIONAL_29:
                for ecu in self.ecus:
                    if ecu.extended:
                        ecu.feed(frame, True)
                return
        elif frame.arb_id == OBD_FUNCTIONAL_11:
            for ecu in self.ecus:
                if not ecu.extended:
                    ecu.feed(frame, True)
            return
        ecu = self._physical.get((frame.arb_id, frame.extended))
        if ecu is not None:
            ecu.feed(frame, False)

    # ---- lifecycle ------------------------------------------------------------------------------
    async def start(self) -> None:
        """Start ECU workers, the drive cycle and (if enabled) the broadcast traffic. Idempotent."""
        if self._started:
            return
        loop = asyncio.get_running_loop()
        for ecu in self.ecus:
            ecu.start()
        self._tasks = [loop.create_task(self._drive_loop(), name="sim-drive")]
        if self.broadcast_enabled:
            if self._broadcast is None:
                from .broadcast import Broadcast   # cantools import only when needed
                self._broadcast = Broadcast(self, seed=self.seed)
            self._tasks.append(loop.create_task(self._broadcast_loop(), name="sim-broadcast"))
        if self.truck is not None:
            self._tasks.append(loop.create_task(self.truck.run(), name="sim-truck"))
        self._started = True
        log.info("simulatie gestart: %s, %s-bit OBD, %d bussen", self.name, "29" if self.extended else "11",
                 self.buses)

    async def stop(self) -> None:
        """Stop everything; safe to call twice; start() works again afterwards."""
        if not self._started:
            return
        self._started = False
        tasks, self._tasks = self._tasks, []
        for t in tasks:
            t.cancel()
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=2.0)
            for t in pending:
                log.error("simulatie: taak %s stopt niet", t.get_name())
            for t in done:
                if not t.cancelled() and t.exception() is not None:
                    log.error("simulatie: taak %s eindigde met fout: %r", t.get_name(), t.exception())
        await asyncio.gather(*(e.stop() for e in self.ecus))
        log.info("simulatie gestopt")

    @property
    def running(self) -> bool:
        return self._started

    # ---- background tasks -----------------------------------------------------------------------
    async def _drive_loop(self) -> None:
        loop = asyncio.get_running_loop()
        last = loop.time()
        next_tick = 0.0
        while True:
            await asyncio.sleep(DRIVE_TICK)
            now = loop.time()
            try:
                self.drive.step(now - last)
                self.body.step(min(max(now - last, 0.0), 1.0))
                if self.drive.state.t >= next_tick:
                    next_tick = self.drive.state.t + 1.0
                    for ecu in self.ecus:
                        ecu.tick()
            except Exception:  # noqa: BLE001 - keep the car alive, but say so
                log.exception("simulatie: fout in rijcyclus")
            last = now

    async def _broadcast_loop(self) -> None:
        assert self._broadcast is not None
        await self._broadcast.run()

    # ---- facts for emulators / UI ---------------------------------------------------------------
    @property
    def state(self) -> DriveState:
        return self.drive.state

    @property
    def battery_voltage(self) -> float:
        return round(self.drive.state.battery_v, 1)

    def bitrate(self, bus: int) -> int | None:
        return BUS_BITRATE if 0 <= bus < self.buses else None

    def ecu(self, key: str) -> SimEcu | None:
        for e in self.ecus:
            if e.key == key:
                return e
        return None

    def describe(self) -> list[dict]:
        """ECU list (for docs/tests): key, name, request id, response id, 29-bit, OBD."""
        return [{"key": e.key, "name": e.name, "tx_id": e.rx_id, "rx_id": e.tx_id, "extended": e.extended,
                 "obd": e.spec.obd} for e in self.ecus]
