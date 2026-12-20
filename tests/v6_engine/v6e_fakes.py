"""Fakes for the v6 engine tests: an ECU that answers the UDS services a recipe uses, an adapter around it and a session
with the real Guard + SignalBus + Settings. No dependency on the catalogue (package b) or the simulator."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

from autocan.core.model import AdapterError, AdapterInfo, BusInfo, Capability, DiagResponse, NotConnected
from autocan.session.errors import NotFound
from autocan.session.guard import Guard
from autocan.session.settings import Settings
from autocan.session.signals import SignalBus


class FakeEcu:
    def __init__(self, tx: int, name: str, *, extended: bool = True, f197: str | None = None):
        self.tx = tx
        self.extended = extended
        self.rx = ((tx & 0xFFFF0000) | ((tx & 0xFF) << 8) | ((tx >> 8) & 0xFF)) if extended else tx + 8
        self.name = name
        self.f197 = f197 or name
        self.dids: dict[int, bytes] = {0xF197: self.f197.encode(), 0xF187: b"50557123", 0xF195: b"SW01"}
        self.routine_results: dict[int, bytes] = {}
        self.dtcs: list[tuple[bytes, int]] = []
        self.snapshot: bytes | None = None          # raw body after 59 04 DTC status
        self.extended_data: bytes | None = None
        self.requests: list[bytes] = []
        self.nrc_for: dict[int, int] = {}           # sid -> NRC
        self.dead = False
        self.seed = b"\x12\x34"
        self.session = 1

    def handle(self, p: bytes) -> bytes | None:
        self.requests.append(bytes(p))
        sid = p[0]
        if sid in self.nrc_for:
            return bytes([0x7F, sid, self.nrc_for[sid]])
        if sid == 0x10:
            self.session = p[1]
            return bytes([0x50, p[1], 0x00, 0x32, 0x01, 0xF4])
        if sid == 0x3E:
            return None if p[1] & 0x80 else b"\x7e\x00"
        if sid == 0x22:
            did = (p[1] << 8) | p[2]
            if did not in self.dids:
                return bytes([0x7F, 0x22, 0x31])
            return bytes([0x62, p[1], p[2]]) + self.dids[did]
        if sid == 0x2E:
            did = (p[1] << 8) | p[2]
            self.dids[did] = bytes(p[3:])
            return bytes([0x6E, p[1], p[2]])
        if sid == 0x2F:
            return bytes([0x6F]) + bytes(p[1:])
        if sid == 0x31:
            rid = (p[2] << 8) | p[3]
            return bytes([0x71, p[1], p[2], p[3]]) + (self.routine_results.get(rid, b"") if p[1] == 3 else b"")
        if sid == 0x14:
            self.dtcs = []
            return b"\x54"
        if sid == 0x19 and p[1] == 0x02:
            return b"\x59\x02\xff" + b"".join(d + bytes([s]) for d, s in self.dtcs if s & p[2])
        if sid == 0x19 and p[1] == 0x04:
            if self.snapshot is None:
                return b"\x7f\x19\x31"
            st = next((s for d, s in self.dtcs if d == p[2:5]), 0x09)
            return b"\x59\x04" + bytes(p[2:5]) + bytes([st]) + self.snapshot
        if sid == 0x19 and p[1] == 0x06:
            if self.extended_data is None:
                return b"\x7f\x19\x31"
            return b"\x59\x06" + bytes(p[2:5]) + b"\x09" + self.extended_data
        if sid == 0x27:
            if p[1] % 2 == 1:
                return bytes([0x67, p[1]]) + self.seed
            return bytes([0x67, p[1]]) if bytes(p[2:]) == bytes(b ^ 0xFF for b in self.seed) else b"\x7f\x27\x35"
        if sid == 0x11:
            return bytes([0x51, p[1]])
        return bytes([0x7F, sid, 0x11])

    def ecu_dict(self, bus: int = 0) -> dict:
        key = f"{self.tx:X}"
        return {"key": key, "tx_id": self.tx, "rx_id": self.rx, "extended": self.extended, "bus": bus, "name": self.name,
                "source": "uds", "supported_pids": [],
                "identification": [{"did": 0xF197, "name": "Systeemnaam", "value": self.f197}],
                "dtcs": {"stored": [], "pending": [], "permanent": [], "uds": []}}


class FakeAdapter:
    kind = "fake"

    def __init__(self, ecus: list[FakeEcu], transport: str = "serial"):
        self.ecus = {e.tx: e for e in ecus}
        self.info = AdapterInfo(kind="fake", name="Testadapter", transport=transport, address="x",
                                capabilities={Capability.DIAG}, buses=[BusInfo(index=0, name="CAN 0", bitrate=500_000)])
        self.connected = True
        self.sent: list[tuple[int, bytes]] = []

    def has(self, cap) -> bool:
        return cap in self.info.capabilities

    async def request(self, req):
        await asyncio.sleep(0)
        if not self.connected:
            raise NotConnected("Geen verbinding.")
        self.sent.append((req.tx_id, bytes(req.payload)))
        e = self.ecus.get(req.tx_id)
        if e is None:
            return []
        if e.dead:
            raise AdapterError("Verbinding weg.")
        out = e.handle(bytes(req.payload))
        return [] if out is None else [DiagResponse(rx_id=e.rx, payload=out)]

    async def battery_voltage(self):
        return 12.6


class FakeSgw:
    def __init__(self, effective="afwezig", setting="afwezig"):
        self.effective, self.setting = effective, setting

    def status(self):
        return {"setting": self.setting, "detected": {"state": self.effective, "evidence": []}, "effective": self.effective}


class FakeConn:
    def __init__(self, ad):
        self.adapter = ad

    def connected_adapter(self):
        return self.adapter if self.adapter is not None and self.adapter.connected else None

    def require(self):
        if self.connected_adapter() is None:
            raise NotConnected("Geen verbinding.")
        return self.adapter


class FakeSession:
    def __init__(self, home: Path, ecus: list[FakeEcu], *, transport="serial", sim=False):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self.settings = Settings(self.home / "settings.json")
        self.settings.update({"allow_write": True})
        self.bus = SignalBus()
        self.guard = Guard(self.settings, self.bus, [], self.home / "noodstop.json")
        self.sgw = FakeSgw()
        self.coding = SimpleNamespace(write_lock=asyncio.Lock())
        self.adapter = FakeAdapter(ecus, transport)
        self.conn = FakeConn(self.adapter)
        self.vehicle = {"vin": "ZARFANBN0P7000001", "vin_info": {"manufacturer": "Alfa Romeo"},
                        "ecus": [e.ecu_dict() for e in ecus]}
        self.events: list[tuple[str, object]] = []
        self.toasts: list[tuple[str, str]] = []
        self.sim = sim
        self.monitor_running = False
        self.agg = SimpleNamespace(fps=0.0)
        self.facts(speed=0, rpm=0, volt=12.6)

    def facts(self, speed=0, rpm=0, volt=12.6):
        now = time.time()
        if speed is not None:
            self.bus.publish("speed", speed, "km/h", "obd", "Snelheid", now)
        if rpm is not None:
            self.bus.publish("rpm", rpm, "rpm", "obd", "Toerental", now)
        if volt is not None:
            self.bus.publish("systeem.accu", volt, "V", "systeem", "Accu", now)

    def emit(self, typ, data):
        self.events.append((typ, data))

    def toast(self, level, msg):
        self.toasts.append((level, msg))

    def mark_state(self):
        pass

    def _diag(self):
        return self.conn.require()

    def _battery_v(self):
        v = self.bus.fresh("systeem.accu", 5.0)
        return float(v) if isinstance(v, (int, float)) else None

    async def _refresh_safety_signals(self):
        return None

    def _car_kind(self):
        return "benzine"

    def _is_simulation(self):
        return self.sim

    def _ecu(self, key):
        for e in (self.vehicle or {}).get("ecus") or []:
            if str(e["key"]).lower() == str(key).lower():
                return e
        raise NotFound("Deze module is niet gevonden.")

    def start_ecu_scan(self, body):
        return {"id": "job1", "kind": "ecu_scan", "state": "running"}


ABS_TX = 0x18DA28F1
BCM_TX = 0x18DA40F1


def recipe(**over) -> dict:
    """A normalized actuator recipe for the ABS module (critical), as validate_recipe would return it."""
    r = {
        "id": "test_abs_pump", "kind": "actuator", "category": "remmen", "name_nl": "ABS-pomp kort laten draaien",
        "what_nl": "Laat de pomp 2 seconden draaien.", "explain_nl": "Je hoort de pomp kort draaien.",
        "makes": ["alfa_romeo"], "models": ["giulia"], "platform": "giorgio", "sim_only": False,
        "module": {"role": "abs", "names": ["ABS"], "tx_id": None, "rx_id": None, "extended": True, "bus": 0},
        "critical": True, "confidence": "bevestigd", "sources": ["repo:docs/V6.md"],
        "security": {"level": None, "needs_key_file": False}, "session": 3,
        "preconditions": {"speed_zero": True, "engine": "uit", "battery_min_v": 12.0, "wired": True, "estop_off": True,
                          "extra_nl": []},
        "max_seconds": 30, "params": [],
        "steps": [{"id": "s1", "type": "session", "session": 3},
                  {"id": "s2", "type": "io", "did": "0x4A10", "_did": 0x4A10, "control": "short_term_adjust",
                   "state": "01", "hold_s": 0.05},
                  {"id": "s3", "type": "io", "did": "0x4A11", "_did": 0x4A11, "control": "short_term_adjust",
                   "state": "01", "hold_s": 0}],
        "verify": [{"type": "read_did", "did": "0xF187", "_did": 0xF187, "expect": "3530353537313233"}],
        "on_stop": [], "target_board_nl": [], "learn_hint_nl": None, "status": "klaar", "risk": "hoog",
        "warnings_nl": [], "source": "bundled",
    }
    r.update(over)
    return r


def make(home, *ecus_extra, **kw):
    abs_ecu = FakeEcu(ABS_TX, "ABS", f197="ABS ESC MODULE")
    bcm = FakeEcu(BCM_TX, "BCM", f197="BODY COMPUTER")
    s = FakeSession(home, [abs_ecu, bcm, *ecus_extra], **kw)
    return s, abs_ecu, bcm
