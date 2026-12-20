"""Extra broadcast variety with an EXACT truth table, so automatic decoding can be tested against the right answer.

Why: the periodic messages of the virtual Giulia come from opendbc's fca_giorgio.dbc (partly unnamed, field boundaries
only as good as that DBC) and a small made-up comfort-bus DBC. For a decoder test the sim also needs messages whose
field boundaries are known for certain. `variety=True` (or `"v3": true`) adds the SYN_* messages below, hand-built with
their own bit packer (independent of cantools) and documented in `truth_table()`.

Field numbering = DBC numbering, the same as autocan/decode/bits.py:
    order "little" (Intel, DBC @1): `start` = bit number of the LEAST significant bit, byte*8 + bit (bit 0 = LSB of byte)
    order "big" (Motorola, DBC @0): `start` = bit number of the MOST significant bit (byte 0 bit 7 = 7); the field
                                    continues down through the byte, then into the next byte
Kinds (the words of `GET /api/decode/messages`): "waarde" (a measured/changing value), "teller" (rolling counter),
"checksum", "vlag" (one on/off bit or a small state), "constant" (never changes in the simulation).
`value = raw * scale + offset`; `signed` = two's complement over `length` bits.

Truth levels: "exact" = the SYN_* messages (boundaries and meaning are by construction), "dbc" = messages taken from the
bundled DBCs: the boundaries are the DBC's, kinds follow the simulation (driven by the drive cycle -> "waarde"/"vlag",
fixed made-up value -> "constant"); the unnamed Giorgio signals are guesses of opendbc, not ground truth.

Everything here is invented for the simulator (ids, scales, meanings); none of it describes a real car. The OBD
correlation hints (`obd`) only say which standard mode-01 PID the value follows, so correlation can be tested.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from ..core.model import CanFrame

if TYPE_CHECKING:  # pragma: no cover
    from .car import VirtualCar

KINDS = ("waarde", "teller", "checksum", "vlag", "constant")

# ---- checksums ----------------------------------------------------------------------------------------
_CRC8 = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = ((_c << 1) ^ 0x1D) & 0xFF if _c & 0x80 else (_c << 1) & 0xFF
    _CRC8.append(_c)


def crc8_j1850(data: bytes) -> int:
    """SAE J1850 CRC-8: polynomial 0x1D, init 0xFF, final XOR 0xFF."""
    crc = 0xFF
    for b in data:
        crc = _CRC8[crc ^ b]
    return crc ^ 0xFF


def xor8(data: bytes) -> int:
    v = 0
    for b in data:
        v ^= b
    return v


CHECKSUMS: dict[str, Callable[[bytes], int]] = {"xor8": xor8, "crc8_j1850": crc8_j1850}


# ---- bit packing (DBC numbering) ----------------------------------------------------------------------
def positions(start: int, length: int, order: str) -> list[tuple[int, int]]:
    """(byte, bit) of every bit of a field, most significant first. bit 0 = least significant bit of the byte."""
    if order == "little":
        return [((start + length - 1 - i) // 8, (start + length - 1 - i) % 8) for i in range(length)]
    byte, bit = start // 8, start % 8
    out = []
    for _ in range(length):
        out.append((byte, bit))
        bit -= 1
        if bit < 0:
            byte, bit = byte + 1, 7
    return out


def put_raw(buf: bytearray, start: int, length: int, order: str, raw: int) -> None:
    for i, (byte, bit) in enumerate(positions(start, length, order)):
        if byte >= len(buf):
            raise ValueError("veld past niet in het bericht")
        if (raw >> (length - 1 - i)) & 1:
            buf[byte] |= 1 << bit
        else:
            buf[byte] &= ~(1 << bit) & 0xFF


def get_raw(data: bytes, start: int, length: int, order: str) -> int:
    v = 0
    for byte, bit in positions(start, length, order):
        v = (v << 1) | ((data[byte] >> bit) & 1)
    return v


def to_raw(value: float, scale: float, offset: float, length: int, signed: bool) -> int:
    raw = round((value - offset) / scale)
    lo, hi = (-(1 << (length - 1)), (1 << (length - 1)) - 1) if signed else (0, (1 << length) - 1)
    raw = max(lo, min(hi, raw))
    return raw & ((1 << length) - 1)


def from_raw(raw: int, scale: float, offset: float, length: int, signed: bool) -> float:
    if signed and raw >> (length - 1):
        raw -= 1 << length
    return raw * scale + offset


# ---- message model ------------------------------------------------------------------------------------
@dataclass
class Ctx:
    car: "VirtualCar"
    t: float                    # drive-cycle seconds
    n: int                      # how many times this message was sent before
    rng: random.Random

    @property
    def st(self):
        return self.car.state


@dataclass
class Fld:
    name: str
    start: int
    length: int
    kind: str
    order: str = "little"
    signed: bool = False
    scale: float = 1.0
    offset: float = 0.0
    unit: str = ""
    fn: Callable[[Ctx], float] | None = None        # physical value now (waarde / vlag)
    const: int | None = None                         # raw value of a constant field
    meaning: str = ""
    obd: int | None = None                           # mode 01 PID this value follows (for correlation tests)
    mux: tuple[str, int] | None = None               # (selector field name, selector value)
    noise_lsb: float = 0.0                           # Gaussian noise (sigma, in raw steps) added on the bus
    modulo: int | None = None                        # counters
    algorithm: str | None = None                     # checksums: key of CHECKSUMS; covers every other byte of the frame


@dataclass
class Msg:
    name: str
    id: int
    bus: int
    dlc: int
    period_ms: int
    fields: list[Fld]
    extended: bool = False
    meaning: str = ""

    def selector(self) -> Fld | None:
        for f in self.fields:
            if f.name == "MUX":
                return f
        return None

    def encode(self, ctx: Ctx) -> bytes:
        buf = bytearray(self.dlc)
        mux_value = None
        sel = self.selector()
        if sel is not None:
            mux_value = ctx.n % 4
        for f in self.fields:
            if f.mux is not None and f.mux[1] != mux_value:
                continue
            if f.kind == "checksum":
                continue
            if f.kind == "constant":
                raw = f.const or 0
            elif f.kind == "teller":
                raw = ctx.n % (f.modulo or (1 << f.length))
            elif f is sel:
                raw = mux_value or 0
            else:
                value = f.fn(ctx) if f.fn else 0.0
                raw = to_raw(value, f.scale, f.offset, f.length, f.signed)
                if f.noise_lsb:
                    raw = to_raw(from_raw(raw, f.scale, f.offset, f.length, f.signed) +
                                 ctx.rng.gauss(0.0, f.noise_lsb) * f.scale, f.scale, f.offset, f.length, f.signed)
            put_raw(buf, f.start, f.length, f.order, raw)
        for f in self.fields:
            if f.kind == "checksum":
                algo = CHECKSUMS[f.algorithm or "xor8"]
                other = bytes(b for i, b in enumerate(buf) if not f.start // 8 <= i < (f.start + f.length + 7) // 8)
                put_raw(buf, f.start, f.length, f.order, algo(other))
        return bytes(buf)

    def frame(self, ctx: Ctx) -> CanFrame:
        return CanFrame(arb_id=self.id, data=self.encode(ctx), bus=self.bus, extended=self.extended)


# ---- the messages -------------------------------------------------------------------------------------
def _phase_index(ctx: Ctx) -> int:
    order = ("off", "idle", "accelerate", "cruise", "brake", "stand", "reverse")
    p = ctx.st.phase
    return order.index(p) if p in order else 15


def _gear(ctx: Ctx) -> int:
    return 15 if ctx.st.gear < 0 else ctx.st.gear


def _doors(ctx: Ctx):
    return ctx.car.body.doors


def _locked(ctx: Ctx) -> int:
    return int(not any(_doors(ctx).values()) and (ctx.st.speed_kmh > 15 or ctx.t > 20))


def _tyre(w: str, which: int) -> Callable[[Ctx], float]:
    return lambda c: c.car.body.tire(w)[which]


def _msgs() -> list[Msg]:
    F = Fld
    res = lambda start, length, name="RESERVED": F(name, start, length, "constant", const=0,  # noqa: E731
                                                    meaning="niet gebruikt, altijd 0")
    wheels = ("FL", "FR", "RL", "RR")
    return [
        Msg("SYN_SPEED_RPM", 0x300, 0, 8, 50, [
            F("SPEED", 0, 16, "waarde", scale=0.01, unit="km/h", fn=lambda c: c.st.speed_kmh, obd=0x0D,
              meaning="snelheid"),
            F("RPM", 23, 16, "waarde", order="big", scale=0.25, unit="rpm", fn=lambda c: c.st.rpm, obd=0x0C,
              meaning="motortoerental (Motorola-volgorde)"),
            F("THROTTLE", 32, 8, "waarde", scale=0.4, unit="%", fn=lambda c: c.st.throttle_pct, obd=0x11,
              meaning="gasklepstand"),
            F("GEAR", 40, 4, "waarde", fn=_gear, meaning="versnelling (15 = achteruit)"),
            F("BRAKE_ON", 44, 1, "vlag", fn=lambda c: int(c.st.brake_pct > 5), meaning="rempedaal ingedrukt"),
            F("CRUISE_ON", 45, 1, "vlag", fn=lambda c: int(c.st.cruise_active), meaning="cruisecontrol aan"),
            res(46, 2),
            F("COUNTER", 48, 4, "teller", modulo=16, meaning="rolling counter 0-15"),
            res(52, 4),
            F("CHECKSUM", 56, 8, "checksum", algorithm="crc8_j1850", meaning="CRC-8 J1850 over bytes 0-6"),
        ], meaning="snelheid, toeren, pedaal en versnelling"),
        Msg("SYN_TEMPS", 0x301, 0, 6, 500, [
            F("COOLANT", 0, 8, "waarde", offset=-40, unit="°C", fn=lambda c: c.st.coolant_c, obd=0x05,
              meaning="koelvloeistof"),
            F("OIL", 8, 8, "waarde", offset=-40, unit="°C", fn=lambda c: c.st.oil_c, meaning="motorolie"),
            F("AMBIENT", 16, 8, "waarde", offset=-40, unit="°C", fn=lambda c: c.st.ambient_c, obd=0x46,
              meaning="buitentemperatuur"),
            F("FUEL_LEVEL", 24, 8, "waarde", scale=0.4, unit="%", fn=lambda c: c.st.fuel_level_pct, obd=0x2F,
              meaning="brandstofpeil"),
            F("BATTERY", 32, 12, "waarde", scale=0.01, unit="V", fn=lambda c: c.st.battery_v, obd=0x42,
              meaning="boordspanning (12 bit, niet op een byte-grens)"),
            F("ENGINE_STATE", 44, 4, "waarde", fn=lambda c: 0 if not c.st.engine_running else (2 if c.st.cruise_active else 1),
              meaning="0 uit, 1 draait, 2 draait met cruisecontrol"),
        ], meaning="temperaturen, brandstof en accu"),
        Msg("SYN_STEER", 0x302, 0, 8, 20, [
            F("STEER_ANGLE", 0, 16, "waarde", signed=True, scale=0.1, unit="°", fn=lambda c: c.st.steering_deg,
              meaning="stuurhoek (met teken)"),
            F("STEER_RATE", 16, 12, "waarde", signed=True, unit="°/s", fn=lambda c: c.st.steering_rate,
              meaning="stuursnelheid (12 bit met teken)"),
            F("ASSIST_ON", 28, 1, "vlag", fn=lambda c: int(c.st.engine_running), meaning="stuurbekrachtiging actief"),
            res(29, 3),
            F("LAT_ACCEL", 39, 12, "waarde", order="big", signed=True, scale=0.01, unit="m/s²",
              fn=lambda c: c.st.lat_accel, meaning="zijwaartse versnelling (Motorola, 12 bit met teken)"),
            F("COUNTER", 40, 4, "teller", modulo=16, meaning="rolling counter 0-15"),
            res(48, 8),
            F("CHECKSUM", 56, 8, "checksum", algorithm="xor8", meaning="XOR van bytes 0-6"),
        ], meaning="stuurhoek en zijwaartse versnelling"),
        Msg("SYN_DOORS", 0x303, 0, 4, 100, [
            F("DOOR_FL", 0, 1, "vlag", fn=lambda c: int(_doors(c)["FL"]), meaning="bestuurdersportier open"),
            F("DOOR_FR", 1, 1, "vlag", fn=lambda c: int(_doors(c)["FR"]), meaning="passagiersportier open"),
            F("DOOR_RL", 2, 1, "vlag", fn=lambda c: int(_doors(c)["RL"]), meaning="achterportier links open"),
            F("DOOR_RR", 3, 1, "vlag", fn=lambda c: int(_doors(c)["RR"]), meaning="achterportier rechts open"),
            F("TRUNK", 4, 1, "vlag", fn=lambda c: int(_doors(c)["TRUNK"]), meaning="kofferklep open"),
            F("HOOD", 5, 1, "vlag", fn=lambda c: int(_doors(c)["HOOD"]), meaning="motorkap open"),
            F("LOCKED", 6, 1, "vlag", fn=_locked, meaning="centrale vergrendeling dicht"),
            res(7, 1),
            F("LOW_BEAM", 8, 1, "vlag", fn=lambda c: 1, meaning="dimlicht aan"),
            F("HIGH_BEAM", 9, 1, "vlag", fn=lambda c: 0, meaning="grootlicht aan (blijft uit in de simulatie)"),
            F("FOG_FRONT", 10, 1, "vlag", fn=lambda c: 0, meaning="mistlicht voor (blijft uit)"),
            F("HAZARD", 11, 1, "vlag", fn=lambda c: int(c.st.turn_left and c.st.turn_right), meaning="alarmlichten"),
            F("TURN_L", 12, 1, "vlag", fn=lambda c: int(c.st.turn_left), meaning="richtingaanwijzer links"),
            F("TURN_R", 13, 1, "vlag", fn=lambda c: int(c.st.turn_right), meaning="richtingaanwijzer rechts"),
            F("REVERSE_LIGHT", 14, 1, "vlag", fn=lambda c: int(c.st.reverse), meaning="achteruitrijlicht"),
            res(15, 1),
            F("VARIANT", 16, 8, "constant", const=0xA5, meaning="vaste code, verandert nooit"),
            F("COUNTER", 24, 8, "teller", modulo=256, meaning="rolling counter 0-255"),
        ], meaning="deuren, sloten en verlichting (vlaggen)"),
        Msg("SYN_ODO", 0x304, 0, 8, 1000, [
            F("ODOMETER", 0, 24, "waarde", scale=0.1, unit="km", fn=lambda c: c.st.odometer_km, meaning="kilometerstand"),
            F("TRIP", 24, 16, "waarde", scale=0.1, unit="km", fn=lambda c: c.st.trip_km, meaning="dagteller"),
            F("FUEL_USED", 40, 16, "waarde", unit="ml", fn=lambda c: c.st.trip_km * 74.0,
              meaning="verbruikte brandstof deze rit (7,4 l/100 km)"),
            F("ALIVE", 56, 8, "constant", const=0x5A, meaning="vaste levensteken-byte"),
        ], meaning="kilometerstand, dagteller, verbruik"),
        Msg("SYN_ID_TEXT", 0x305, 0, 8, 1000, [
            F("ID_TEXT", 0, 64, "constant", const=int.from_bytes(b"GIULIA24", "little"),
              meaning="ASCII-tekst GIULIA24, verandert nooit"),
        ], meaning="een vaste tekst"),
        Msg("SYN_MUX", 0x306, 0, 8, 100, [
            F("MUX", 0, 4, "waarde", meaning="selector: 0 = links voor, 1 = rechts voor, 2 = links achter, 3 = rechts achter"),
            res(4, 4),
            *[F(f"PRESSURE_{w}", 8, 16, "waarde", scale=0.001, unit="bar", fn=_tyre(w, 0), mux=("MUX", i),
                meaning=f"bandenspanning {w}") for i, w in enumerate(wheels)],
            *[F(f"TEMP_{w}", 24, 8, "waarde", offset=-50, unit="°C", fn=_tyre(w, 1), mux=("MUX", i),
                meaning=f"bandentemperatuur {w}") for i, w in enumerate(wheels)],
            res(32, 32),
        ], meaning="banden, een wiel per bericht (multiplex)"),
        Msg("SYN_IMU", 0x307, 0, 8, 20, [
            F("ACC_X", 0, 16, "waarde", signed=True, scale=0.001, unit="g", fn=lambda c: c.st.accel_ms2 / 9.81,
              noise_lsb=3, meaning="langsversnelling (ruis erbij)"),
            F("ACC_Y", 16, 16, "waarde", signed=True, scale=0.001, unit="g", fn=lambda c: c.st.lat_accel / 9.81,
              noise_lsb=3, meaning="zijwaartse versnelling (ruis erbij)"),
            F("GYRO_Z", 32, 16, "waarde", signed=True, scale=0.01, unit="°/s",
              fn=lambda c: math.degrees(c.st.yaw_rate), noise_lsb=5, meaning="draaisnelheid (ruis erbij)"),
            F("COUNTER", 48, 8, "teller", modulo=256, meaning="rolling counter 0-255"),
            F("CHECKSUM", 56, 8, "checksum", algorithm="xor8", meaning="XOR van bytes 0-6"),
        ], meaning="bewegingssensor met ruis"),
        Msg("SYN_EVENT", 0x308, 0, 2, 500, [
            F("WIPER", 0, 2, "waarde", fn=lambda c: int(c.t // 20) % 3, meaning="ruitenwisser: 0 uit, 1 interval, 2 snel"),
            F("WASHER", 2, 1, "vlag", fn=lambda c: int(c.t // 30) % 2, meaning="ruitensproeier"),
            res(3, 5),
            F("WIPER_CHANGES", 8, 8, "waarde", fn=lambda c: int(c.t // 20) & 0xFF, meaning="aantal keer dat de wisserstand wisselde"),
        ], meaning="zeldzame gebeurtenissen (verandert elke 20-30 s)"),
        Msg("SYN_UPTIME", 0x309, 0, 4, 1000, [
            F("UPTIME", 7, 32, "waarde", order="big", unit="s", fn=lambda c: int(c.t),
              meaning="seconden sinds de simulatie begon (32 bit Motorola)"),
        ], meaning="een 32-bit seconden-teller"),
        Msg("SYN_CLIMATE_SET", 0x3F0, 1, 3, 500, [
            F("SET_TEMP", 0, 8, "waarde", scale=0.5, offset=10, unit="°C", fn=lambda c: 21.0 + 0.5 * (int(c.t // 60) % 4),
              meaning="ingestelde temperatuur (stapt elke minuut)"),
            F("FAN", 8, 4, "waarde", fn=lambda c: 2 + int(c.t // 45) % 3, meaning="ventilatorstand"),
            F("AC_ON", 12, 1, "vlag", fn=lambda c: 1, meaning="airco aan"),
            F("RECIRC", 13, 1, "vlag", fn=lambda c: int(c.t // 40) % 2, meaning="recirculatie"),
            F("DEFROST", 14, 1, "vlag", fn=lambda c: 0, meaning="ontwasemen (blijft uit)"),
            res(15, 1),
            F("CHECKSUM", 16, 8, "checksum", algorithm="xor8", meaning="XOR van bytes 0-1"),
        ], meaning="klimaatinstelling op de comfortbus"),
        Msg("SYN_LOCKS", 0x3F1, 1, 4, 1000, [
            F("LOCKED", 0, 1, "vlag", fn=_locked, meaning="centrale vergrendeling dicht"),
            F("CHILD_LOCK", 1, 1, "constant", const=0, meaning="kinderslot (blijft uit)"),
            res(2, 6),
            F("WINDOW_FL", 8, 8, "constant", const=0, meaning="raam linksvoor, 0 = dicht (beweegt niet in de simulatie)"),
            res(16, 16),
        ], meaning="sloten en ramen op de comfortbus (bijna alles constant)"),
        Msg("SYN_J1939_PROP", 0x18FF5A21, 0, 8, 100, [
            F("TORQUE", 0, 8, "waarde", offset=-125, unit="%", fn=lambda c: c.st.actual_torque_pct, meaning="motorkoppel"),
            F("FUEL_RATE", 8, 16, "waarde", scale=0.05, unit="L/h", fn=lambda c: c.st.fuel_rate_lh, obd=0x5E,
              meaning="brandstofverbruik"),
            F("INTAKE_AIR", 24, 8, "waarde", offset=-40, unit="°C", fn=lambda c: c.st.iat_c, obd=0x0F,
              meaning="inlaatluchttemperatuur"),
            F("MAP", 32, 8, "waarde", scale=2.0, unit="kPa", fn=lambda c: c.st.map_kpa, obd=0x0B,
              meaning="inlaatdruk"),
            F("PHASE", 40, 4, "waarde", fn=_phase_index,
              meaning="rijfase: 0 uit, 1 stationair, 2 optrekken, 3 constant, 4 remmen, 5 stil, 6 achteruit"),
            F("COUNTER", 44, 4, "teller", modulo=16, meaning="rolling counter 0-15"),
            res(48, 8),
            F("CHECKSUM", 56, 8, "checksum", algorithm="crc8_j1850", meaning="CRC-8 J1850 over bytes 0-6"),
        ], extended=True, meaning="29-bit bericht in J1939-stijl (verzonnen id)"),
    ]


MESSAGES: list[Msg] = _msgs()
BY_ID: dict[tuple[int, int, bool], Msg] = {(m.bus, m.id, m.extended): m for m in MESSAGES}


def validate() -> list[str]:
    """Problems with the definitions (overlap, gaps, bad kinds). Empty = fine. Run by the tests."""
    problems: list[str] = []
    for m in MESSAGES:
        branches: dict[int | None, list[Fld]] = {}
        for f in m.fields:
            branches.setdefault(f.mux[1] if f.mux else None, []).append(f)
        common = branches.get(None, [])
        for key, extra in branches.items():
            used: dict[tuple[int, int], str] = {}
            for f in (common if key is None else common + extra):
                if f.kind not in KINDS:
                    problems.append(f"{m.name}.{f.name}: onbekende soort {f.kind}")
                try:
                    pos = positions(f.start, f.length, f.order)
                except Exception as e:  # noqa: BLE001
                    problems.append(f"{m.name}.{f.name}: {e}")
                    continue
                for p in pos:
                    if p[0] >= m.dlc:
                        problems.append(f"{m.name}.{f.name}: valt buiten {m.dlc} bytes")
                        break
                    if p in used:
                        problems.append(f"{m.name}.{f.name} overlapt met {used[p]}")
                        break
                    used[p] = f.name
            if (key is not None or len(branches) == 1) and len(used) != m.dlc * 8:
                problems.append(f"{m.name}: {m.dlc * 8 - len(used)} bits niet beschreven (tak {key})")
    return problems


class VarietyTraffic:
    """Encodes the SYN_* messages for the broadcast scheduler (one send counter per message)."""

    def __init__(self, car: "VirtualCar", seed: int = 1):
        self.car = car
        self.messages = MESSAGES
        self._n = [0] * len(self.messages)
        self._rng = [random.Random(seed * 7919 + m.id) for m in self.messages]

    def encode(self, index: int) -> CanFrame:
        m = self.messages[index]
        ctx = Ctx(self.car, self.car.state.t, self._n[index], self._rng[index])
        self._n[index] += 1
        return m.frame(ctx)


# ---- the truth table --------------------------------------------------------------------------------------
def _field_row(f: Fld) -> dict:
    row: dict[str, Any] = {"name": f.name, "start": f.start, "len": f.length, "order": f.order, "signed": f.signed,
                           "kind": f.kind, "scale": f.scale, "offset": f.offset, "unit": f.unit,
                           "meaning_nl": f.meaning or None}
    if f.kind == "constant":
        row["raw"] = f.const or 0
        row["value"] = (f.const or 0) * f.scale + f.offset
    if f.obd is not None:
        row["obd_pid"] = f.obd
    if f.mux is not None:
        row["mux"] = {"field": f.mux[0], "value": f.mux[1]}
    if f.noise_lsb:
        row["noise_lsb"] = f.noise_lsb
    if f.modulo:
        row["modulo"] = f.modulo
    if f.algorithm:
        row["algorithm"] = f.algorithm
    return row


def _dbc_rows(car: "VirtualCar") -> list[dict]:
    from .broadcast import Broadcast, COUNTER_NAMES, CHECKSUM_NAMES
    b = Broadcast(car, seed=car.seed)
    rows = []
    for item in b.items:
        msg = item.message
        fields = []
        if item.static_bytes is not None:
            fields.append({"name": "RAW", "start": 0, "len": msg.length * 8, "order": "little", "signed": False,
                           "kind": "constant", "scale": 1.0, "offset": 0.0, "unit": "", "meaning_nl": None,
                           "raw": int.from_bytes(item.static_bytes, "little")})
        else:
            known = item.values(msg.name, car.state)
            for sig in msg.signals:
                if sig.name in COUNTER_NAMES:
                    kind = "teller"
                elif sig.name in CHECKSUM_NAMES:
                    kind = "checksum"
                elif sig.is_multiplexer:
                    kind = "waarde"
                elif sig.name in known or item.sigs[sig.name].kind == "wave":
                    kind = "vlag" if sig.length == 1 else "waarde"
                else:
                    kind = "constant"
                row = {"name": sig.name, "start": sig.start, "len": sig.length,
                       "order": "big" if sig.byte_order == "big_endian" else "little", "signed": bool(sig.is_signed),
                       "kind": kind, "scale": sig.scale, "offset": sig.offset, "unit": sig.unit or "",
                       "meaning_nl": (str(sig.comment).strip() if sig.comment else None)}
                if kind == "constant":
                    s = item.sigs[sig.name]
                    row["value"] = s.base
                if sig.multiplexer_ids:
                    row["mux"] = {"field": item.mux_name, "value": sig.multiplexer_ids[0]}
                fields.append(row)
        rows.append({"bus": item.bus, "id": msg.frame_id, "extended": bool(msg.is_extended_frame), "name": msg.name,
                     "dlc": msg.length, "period_ms": int(round(item.period * 1000)), "truth": "dbc",
                     "source": "opendbc fca_giorgio.dbc (MIT)" if item.bus == 0 else "autocan_giulia_body_sim.dbc",
                     "meaning_nl": (str(msg.comment).strip() if msg.comment else None), "fields": fields})
    return rows


def truth_table(car: "VirtualCar | None" = None, include_dbc: bool = True) -> list[dict]:
    """The ground truth of the simulated broadcast traffic, one entry per message:
    {bus, id, extended, name, dlc, period_ms, truth: "exact"|"dbc", source, meaning_nl, fields:[{name, start, len,
    order, signed, kind, scale, offset, unit, meaning_nl, (raw, value) for constants, obd_pid, mux, noise_lsb, modulo,
    algorithm}]}. Entries with truth "exact" are the SYN_* messages (only on the car when `variety` is on); entries with
    "dbc" follow the bundled DBCs (see the module docstring). A copy: callers may change it."""
    rows = []
    for m in MESSAGES:
        rows.append({"bus": m.bus, "id": m.id, "extended": m.extended, "name": m.name, "dlc": m.dlc,
                     "period_ms": m.period_ms, "truth": "exact", "source": "autocan.sim.variety",
                     "meaning_nl": m.meaning, "fields": [_field_row(f) for f in m.fields]})
    if include_dbc:
        if car is None:
            from .car import VirtualCar
            car = VirtualCar(seed=1)
        rows += _dbc_rows(car)
    return rows


def decode_frame(entry: dict, data: bytes) -> dict[str, float | int]:
    """Reference decoder of one frame by a truth-table entry: {field name: physical value}. Multiplexed fields only
    appear for the selector value in the frame. Counters and checksums come back as their raw number."""
    fields = entry["fields"]
    names = {f["mux"]["field"] for f in fields if f.get("mux")}
    sel = {f["name"]: get_raw(data, f["start"], f["len"], f["order"]) for f in fields if f["name"] in names}
    out: dict[str, float | int] = {}
    for f in fields:
        m = f.get("mux")
        if m is not None and sel.get(m["field"]) != m["value"]:
            continue
        raw = get_raw(data, f["start"], f["len"], f["order"])
        out[f["name"]] = raw if f["kind"] in ("teller", "checksum") else from_raw(raw, f["scale"], f["offset"],
                                                                                    f["len"], f["signed"])
    return out


def truth_markdown(entries: list[dict] | None = None) -> str:
    """The truth table as a readable Markdown document (printed by `python -m autocan.sim --truth`)."""
    entries = entries if entries is not None else truth_table()
    lines = ["# Simulator: waarheidstabel van de broadcast-berichten", "",
             "Veldnummering = DBC-nummering (`little`: startbit = laagste bit; `big`: startbit = hoogste bit). "
             "`exact` = door constructie zeker; `dbc` = zo als in de meegeleverde DBC.", ""]
    for e in entries:
        ident = f"0x{e['id']:X}" + (" (29-bit)" if e["extended"] else "")
        lines += [f"## {e['name']} - {ident}, bus {e['bus']}, {e['dlc']} bytes, elke {e['period_ms']} ms [{e['truth']}]", ""]
        if e.get("meaning_nl"):
            lines += [e["meaning_nl"], ""]
        lines += ["| veld | start | lengte | volgorde | teken | soort | schaal | offset | eenheid | betekenis |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for f in e["fields"]:
            extra = []
            if "mux" in f:
                extra.append(f"als {f['mux']['field']}={f['mux']['value']}")
            if "obd_pid" in f:
                extra.append(f"volgt OBD PID {f['obd_pid']:02X}")
            if "noise_lsb" in f:
                extra.append(f"ruis ~{f['noise_lsb']} stappen")
            if "algorithm" in f:
                extra.append(f["algorithm"])
            meaning = " ".join(filter(None, [f.get("meaning_nl") or "", ("(" + ", ".join(extra) + ")") if extra else ""]))
            lines.append(f"| {f['name']} | {f['start']} | {f['len']} | {f['order']} | {'ja' if f['signed'] else 'nee'} | "
                         f"{f['kind']} | {f['scale']:g} | {f['offset']:g} | {f['unit']} | {meaning} |")
        lines.append("")
    return "\n".join(lines)
