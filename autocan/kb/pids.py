"""SAE J1979 mode 01 (and 02) PIDs 0x00-0xC8: definitions, byte lengths, formulas and Dutch explanations.

Formulas and byte lengths: Wikipedia "OBD-II PIDs" (https://en.wikipedia.org/wiki/OBD-II_PIDs, service 01 tables and the
"bitwise encoded / enumerated PIDs" sections) which mirrors SAE J1979 / J1979-DA. The PIDs 0x64-0xC8 (diesel, turbo,
multi-sensor, WWH-OBD) are only partly published; for those the byte *length* is flagged in ``PidDef.length_certain`` and
layouts that are not publicly documented are returned as a raw hex value instead of being invented.

Public API (see docs/ARCHITECTURE.md): get, all, decode, bitmap_to_pids. Everything is pure; ``decode`` never raises.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

from . import dtc as _dtc
from . import obd_info
from . import ranges as _ranges
from ._fmt import hex_text, num_text
from ._pid_texts import TEXTS

log = logging.getLogger("autocan.kb.pids")

# categories
MOTOR, BRANDSTOF, LUCHT, TEMP = "motor", "brandstof", "lucht", "temperatuur"
UITLAAT, ELEKTRISCH, SNELHEID, STATUS = "uitlaat/emissie", "elektrisch", "snelheid/afstand", "status"
HYBRIDE, DIESEL = "hybride/EV", "diesel"
CATEGORIES = (MOTOR, BRANDSTOF, LUCHT, TEMP, UITLAAT, ELEKTRISCH, SNELHEID, STATUS, HYBRIDE, DIESEL)


@dataclass(frozen=True, slots=True)
class PidDef:
    pid: int
    key: str
    name_nl: str
    name_en: str
    unit: str                 # unit of the main value ("" when none / several)
    min: float | None
    max: float | None
    category: str
    explain_nl: str
    normal_nl: str
    bytes: int                # data bytes after the PID byte
    multi: bool               # True: decode() returns more than one Value
    formula: str = ""         # human readable formula(s), English/maths
    length_certain: bool = True   # False: layout/length of this PID is not reliably published; do not batch it
    fields: tuple[tuple[str, str, str], ...] = ()   # (value key, Dutch label, unit) when known statically

    def as_dict(self) -> dict:
        return {"pid": self.pid, "key": self.key, "name_nl": self.name_nl, "name_en": self.name_en,
                "unit": self.unit, "min": self.min, "max": self.max, "category": self.category,
                "explain_nl": self.explain_nl, "normal_nl": self.normal_nl, "bytes": self.bytes,
                "multi": self.multi, "formula": self.formula, "length_certain": self.length_certain,
                "fields": [{"key": k, "label_nl": l, "unit": u} for k, l, u in self.fields],
                "ranges": _ranges.pid_entry(self.pid)}


@dataclass(slots=True)
class Value:
    key: str
    label_nl: str
    value: float | int | str | bool | None
    unit: str
    text: str
    pid: int
    ok: bool = True

    def to_json(self) -> dict:
        return {"pid": self.pid, "key": self.key, "label_nl": self.label_nl, "value": self.value,
                "unit": self.unit, "text": self.text, "ok": self.ok}


# --------------------------------------------------------------------------------------------------
# decoding helpers
_SKIP = object()          # a field that does not apply (e.g. sensor not supported)


@dataclass(slots=True)
class _F:
    """One decoded output value: fn(data) -> number | str | bool | None | _SKIP."""
    key: str
    label: str
    fn: Callable[[bytes], object]
    unit: str = ""
    dec: int = 0


def _u16(d: bytes, i: int = 0) -> int:
    return (d[i] << 8) | d[i + 1]


def _s16(d: bytes, i: int = 0) -> int:
    v = _u16(d, i)
    return v - 0x10000 if v & 0x8000 else v


def _u32(d: bytes, i: int = 0) -> int:
    return (d[i] << 24) | (d[i + 1] << 16) | (d[i + 2] << 8) | d[i + 3]


def _make_value(pid: int, f: _F, raw: object) -> Value:
    if raw is _SKIP:
        raise _Skip
    if raw is None:
        return Value(f.key, f.label, None, f.unit, "niet in gebruik", pid, True)
    if isinstance(raw, bool):
        return Value(f.key, f.label, raw, f.unit, "ja" if raw else "nee", pid, True)
    if isinstance(raw, str):
        return Value(f.key, f.label, raw, f.unit, raw, pid, True)
    fv = float(raw)
    v: float | int = round(fv, 3)
    if v.is_integer():
        v = int(v)
    return Value(f.key, f.label, v, f.unit, num_text(fv, f.dec, f.unit), pid, True)


class _Skip(Exception):
    pass


def _run_fields(pid: int, fields: list[_F], data: bytes) -> list[Value]:
    out: list[Value] = []
    for f in fields:
        try:
            out.append(_make_value(pid, f, f.fn(data)))
        except _Skip:
            continue
    return out


def _bad(pid: int, d: PidDef, text: str) -> list[Value]:
    return [Value(d.key, d.name_nl, None, d.unit, text, pid, False)]


# --------------------------------------------------------------------------------------------------
_DEFS: dict[int, PidDef] = {}
_DEC: dict[int, Callable[[bytes], list[Value]]] = {}


def _add(pid: int, key: str, unit: str, lo: float | None, hi: float | None, cat: str, nbytes: int,
         fields: list[_F] | None = None, *, formula: str = "", certain: bool = True,
         custom: Callable[[bytes], list[Value]] | None = None, multi: bool | None = None) -> None:
    name_nl, name_en, explain, normal = TEXTS[pid]
    flds = fields or []
    is_multi = multi if multi is not None else len(flds) > 1
    _DEFS[pid] = PidDef(pid, key, name_nl, name_en, unit, lo, hi, cat, explain, normal, nbytes, is_multi,
                        formula, certain, tuple((f.key, f.label, f.unit) for f in flds))
    if custom is not None:
        _DEC[pid] = custom
    else:
        _DEC[pid] = lambda data, _p=pid, _f=flds: _run_fields(_p, _f, data)


def _one(pid: int, key: str, unit: str, lo, hi, cat: str, nbytes: int, fn: Callable[[bytes], object], *,
         dec: int = 0, formula: str = "", label: str | None = None, certain: bool = True) -> None:
    lab = label or TEXTS[pid][0]
    _add(pid, key, unit, lo, hi, cat, nbytes, [_F(key, lab, fn, unit, dec)], formula=formula, certain=certain,
         multi=False)


def _raw_decoder(pid: int, key: str, note: str) -> Callable[[bytes], list[Value]]:
    def dec(data: bytes) -> list[Value]:
        return [Value(f"{key}_raw", f"{TEXTS[pid][0]} (ruwe bytes)", data.hex(), "", hex_text(data), pid, True)]
    dec.note = note  # type: ignore[attr-defined]
    return dec


# ---- bitmaps 0x00, 0x20, ... ------------------------------------------------------------------------
def bitmap_to_pids(base: int, data: bytes) -> set[int]:
    """Bitmap reply of PID 0x00/0x20/0x40/... -> set of supported PIDs. ``base`` is the PID asked for
    (0x00 -> PIDs 0x01-0x20). Bit A7 is PID base+1, D0 is PID base+32. Never raises."""
    out: set[int] = set()
    try:
        for i, byte in enumerate(bytes(data)[:4]):
            for bit in range(8):
                if byte & (0x80 >> bit):
                    out.add(base + i * 8 + bit + 1)
    except (TypeError, ValueError):
        log.warning("bitmap_to_pids: bad input %r", data)
    return out


def _bitmap_decoder(pid: int):
    def dec(data: bytes) -> list[Value]:
        sup = sorted(bitmap_to_pids(pid, data))
        txt = ", ".join(f"{p:02X}" for p in sup) if sup else "geen"
        return [Value(_DEFS[pid].key, _DEFS[pid].name_nl, txt, "", txt, pid, True)]
    return dec


for _p in (0x00, 0x20, 0x40, 0x60, 0x80, 0xA0, 0xC0):
    _add(_p, f"supported_{_p + 1:02x}_{_p + 0x20:02x}", "", None, None, STATUS, 4,
         formula="bit A7 = PID base+1 ... bit D0 = PID base+0x20", multi=False,
         custom=lambda d: [])
    _DEC[_p] = _bitmap_decoder(_p)

# ---- 0x01 / 0x41 monitor status -----------------------------------------------------------------
def _dec_monitor(pid: int):
    def dec(data: bytes) -> list[Value]:
        out: list[Value] = []
        if pid == 0x01:
            mil, count = bool(data[0] & 0x80), data[0] & 0x7F
            out.append(Value("mil", "Motorlampje", mil, "", "aan" if mil else "uit", pid))
            out.append(Value("dtc_count", "Aantal opgeslagen storingen", count, "", str(count), pid))
        diesel = bool(data[1] & 0x08)
        out.append(Value("engine_type", "Motortype", "diesel" if diesel else "benzine", "",
                         "Diesel (compressie-ontsteking)" if diesel else "Benzine (vonk-ontsteking)", pid))
        summary = obd_info.readiness_summary(data)
        out.append(Value("monitors", "Keuringstests", summary, "", summary, pid))
        return out
    return dec


_add(0x01, "monitor_status", "", None, None, STATUS, 4, formula="A7 MIL; A6..A0 DTC count; B/C/D monitor bits",
     custom=_dec_monitor(0x01), multi=True)
_add(0x41, "monitor_status_cycle", "", None, None, STATUS, 4, formula="as PID 01, A = 0",
     custom=_dec_monitor(0x41), multi=True)


# ---- 0x02 freeze frame DTC -------------------------------------------------------------------------
def _dec_ff_dtc(data: bytes) -> list[Value]:
    if data[0] == 0 and data[1] == 0:
        return [Value("freeze_dtc", "Storingscode freeze frame", None, "", "geen", 0x02)]
    code = _dtc.from_obd_bytes(data[:2])
    return [Value("freeze_dtc", "Storingscode freeze frame", code, "", code, 0x02)]


_add(0x02, "freeze_dtc", "", None, None, STATUS, 2, custom=_dec_ff_dtc, multi=False, formula="decoded like mode 03")


# ---- 0x03 fuel system status ----------------------------------------------------------------------
def _fuel_sys(i: int):
    def fn(d: bytes):
        if i == 1 and d[1] == 0:
            return _SKIP
        return obd_info.FUEL_SYSTEM_STATUS.get(d[i], f"Onbekende status (0x{d[i]:02X})")
    return fn


_add(0x03, "fuel_system", "", None, None, BRANDSTOF, 2,
     [_F("fuel_system_1", "Brandstofsysteem 1", _fuel_sys(0)), _F("fuel_system_2", "Brandstofsysteem 2", _fuel_sys(1))],
     formula="A, B = enum 0/1/2/4/8/16", multi=True)

# ---- simple single-value PIDs ----------------------------------------------------------------------
_one(0x04, "engine_load", "%", 0, 100, MOTOR, 1, lambda d: d[0] * 100 / 255, dec=1, formula="100/255 * A")
_one(0x05, "coolant_temp", "°C", -40, 215, TEMP, 1, lambda d: d[0] - 40, formula="A - 40")
for _pid, _nm, _bk, _kind in ((0x06, "stft_b1", 1, "Korte"), (0x07, "ltft_b1", 1, "Lange"),
                              (0x08, "stft_b2", 2, "Korte"), (0x09, "ltft_b2", 2, "Lange")):
    _one(_pid, _nm, "%", -100, 99.2, BRANDSTOF, 1, lambda d: d[0] * 100 / 128 - 100, dec=1,
         formula="100/128 * A - 100")
_one(0x0A, "fuel_pressure", "kPa", 0, 765, BRANDSTOF, 1, lambda d: d[0] * 3, formula="3 * A")
_one(0x0B, "map", "kPa", 0, 255, LUCHT, 1, lambda d: d[0], formula="A")
_one(0x0C, "rpm", "tpm", 0, 16383.75, MOTOR, 2, lambda d: _u16(d) / 4, dec=0, formula="(256 A + B) / 4")
_one(0x0D, "speed", "km/u", 0, 255, SNELHEID, 1, lambda d: d[0], formula="A")
_one(0x0E, "timing_advance", "°", -64, 63.5, MOTOR, 1, lambda d: d[0] / 2 - 64, dec=1, formula="A/2 - 64")
_one(0x0F, "intake_temp", "°C", -40, 215, TEMP, 1, lambda d: d[0] - 40, formula="A - 40")
_one(0x10, "maf", "g/s", 0, 655.35, LUCHT, 2, lambda d: _u16(d) / 100, dec=2, formula="(256 A + B) / 100")
_one(0x11, "throttle", "%", 0, 100, MOTOR, 1, lambda d: d[0] * 100 / 255, dec=1, formula="100/255 * A")


# 0x12 secondary air
def _sec_air(d: bytes):
    return obd_info.SECONDARY_AIR_STATUS.get(d[0], f"Onbekende status (0x{d[0]:02X})")


_one(0x12, "secondary_air", "", None, None, UITLAAT, 1, _sec_air, formula="enum 1/2/4/8")


# 0x13 / 0x1D oxygen sensor presence
def _dec_o2_present(pid: int):
    def dec(data: bytes) -> list[Value]:
        names: list[str] = []
        if pid == 0x13:
            for bank in (1, 2):
                for s in range(4):
                    if data[0] & (1 << ((bank - 1) * 4 + s)):
                        names.append(f"Bank {bank} sensor {s + 1}")
        else:
            for i in range(8):
                if data[0] & (1 << i):
                    names.append(f"Bank {i // 2 + 1} sensor {i % 2 + 1}")
        txt = ", ".join(names) if names else "geen"
        return [Value(_DEFS[pid].key, _DEFS[pid].name_nl, txt, "", txt, pid)]
    return dec


_add(0x13, "o2_present", "", None, None, UITLAAT, 1, custom=_dec_o2_present(0x13), multi=False,
     formula="A0..A3 bank 1 sensors 1-4, A4..A7 bank 2 sensors 1-4")
_add(0x1D, "o2_present_4", "", None, None, UITLAAT, 1, custom=_dec_o2_present(0x1D), multi=False,
     formula="A0..A7 = B1S1,B1S2,B2S1,B2S2,B3S1,B3S2,B4S1,B4S2")
_one(0x1C, "obd_standard", "", None, None, STATUS, 1, lambda d: obd_info.obd_standard_text(d[0]),
     formula="enum (see obd_info.OBD_STANDARDS)")
_one(0x1E, "aux_input", "", None, None, STATUS, 1, lambda d: bool(d[0] & 1), label="Aftakas (PTO) actief",
     formula="A0 = PTO active")
_one(0x1F, "run_time", "s", 0, 65535, MOTOR, 2, lambda d: _u16(d), formula="256 A + B")
_one(0x21, "dist_mil", "km", 0, 65535, SNELHEID, 2, lambda d: _u16(d), formula="256 A + B")
_one(0x22, "fuel_rail_pressure_rel", "kPa", 0, 5177.265, BRANDSTOF, 2, lambda d: _u16(d) * 0.079, dec=1,
     formula="0.079 * (256 A + B)")
_one(0x23, "fuel_rail_pressure_gauge", "kPa", 0, 655350, BRANDSTOF, 2, lambda d: _u16(d) * 10,
     formula="10 * (256 A + B)")

# ---- oxygen sensors 0x14-0x1B, 0x24-0x2B, 0x34-0x3B --------------------------------------------------
for _i in range(8):
    _n = _i + 1

    def _trim(d: bytes):
        return None if d[1] == 0xFF else d[1] * 100 / 128 - 100

    _add(0x14 + _i, f"o2_s{_n}", "V", 0, 1.275, UITLAAT, 2,
         [_F(f"o2_s{_n}_voltage", f"Zuurstofsensor {_n} spanning", lambda d: d[0] / 200, "V", 3),
          _F(f"o2_s{_n}_trim", f"Zuurstofsensor {_n} korte trim", _trim, "%", 1)],
         formula="A/200 V; 100/128 B - 100 % (B = FF: not used in trim)", multi=True)

    def _lam(d: bytes):
        return 2 / 65536 * _u16(d)

    _add(0x24 + _i, f"lambda_s{_n}_v", "", 0, 2, UITLAAT, 4,
         [_F(f"lambda_s{_n}", f"Lambdasensor {_n} lambda", _lam, "", 3),
          _F(f"lambda_s{_n}_voltage", f"Lambdasensor {_n} spanning", lambda d: 8 / 65536 * _u16(d, 2), "V", 3)],
         formula="2/65536 (256 A + B); 8/65536 (256 C + D)", multi=True)
    _add(0x34 + _i, f"lambda_s{_n}_i", "", 0, 2, UITLAAT, 4,
         [_F(f"lambda_s{_n}", f"Lambdasensor {_n} lambda", _lam, "", 3),
          _F(f"lambda_s{_n}_current", f"Lambdasensor {_n} stroom", lambda d: _u16(d, 2) / 256 - 128, "mA", 2)],
         formula="2/65536 (256 A + B); (256 C + D)/256 - 128", multi=True)

# ---- 0x2C ... 0x33 --------------------------------------------------------------------------------
_one(0x2C, "egr_commanded", "%", 0, 100, UITLAAT, 1, lambda d: d[0] * 100 / 255, dec=1, formula="100/255 * A")
_one(0x2D, "egr_error", "%", -100, 99.2, UITLAAT, 1, lambda d: d[0] * 100 / 128 - 100, dec=1, formula="100/128 A - 100")
_one(0x2E, "evap_purge", "%", 0, 100, UITLAAT, 1, lambda d: d[0] * 100 / 255, dec=1, formula="100/255 * A")
_one(0x2F, "fuel_level", "%", 0, 100, BRANDSTOF, 1, lambda d: d[0] * 100 / 255, dec=1, formula="100/255 * A")
_one(0x30, "warmups", "", 0, 255, STATUS, 1, lambda d: d[0], formula="A")
_one(0x31, "dist_since_clear", "km", 0, 65535, SNELHEID, 2, lambda d: _u16(d), formula="256 A + B")
_one(0x32, "evap_vapor_pressure", "Pa", -8192, 8191.75, UITLAAT, 2, lambda d: _s16(d) / 4, dec=2,
     formula="(256 A + B) / 4, signed")
_one(0x33, "baro", "kPa", 0, 255, LUCHT, 1, lambda d: d[0], formula="A")
for _i, _pid in enumerate((0x3C, 0x3D, 0x3E, 0x3F)):
    _one(_pid, f"cat_temp_{_i}", "°C", -40, 6513.5, TEMP, 2, lambda d: _u16(d) / 10 - 40, dec=1,
         formula="(256 A + B)/10 - 40")

# ---- 0x42 ... 0x5F --------------------------------------------------------------------------------
_one(0x42, "ecu_voltage", "V", 0, 65.535, ELEKTRISCH, 2, lambda d: _u16(d) / 1000, dec=2, formula="(256 A + B)/1000")
_one(0x43, "abs_load", "%", 0, 25700, MOTOR, 2, lambda d: _u16(d) * 100 / 255, dec=1, formula="100/255 (256 A + B)")
_one(0x44, "lambda_commanded", "", 0, 2, UITLAAT, 2, lambda d: 2 / 65536 * _u16(d), dec=3, formula="2/65536 (256 A + B)")
_one(0x45, "throttle_rel", "%", 0, 100, MOTOR, 1, lambda d: d[0] * 100 / 255, dec=1, formula="100/255 A")
_one(0x46, "ambient_temp", "°C", -40, 215, TEMP, 1, lambda d: d[0] - 40, formula="A - 40")
for _pid, _nm in ((0x47, "throttle_b"), (0x48, "throttle_c"), (0x49, "pedal_d"), (0x4A, "pedal_e"),
                  (0x4B, "pedal_f"), (0x4C, "throttle_cmd")):
    _one(_pid, _nm, "%", 0, 100, MOTOR, 1, lambda d: d[0] * 100 / 255, dec=1, formula="100/255 A")
_one(0x4D, "time_mil_on", "min", 0, 65535, STATUS, 2, lambda d: _u16(d), formula="256 A + B")
_one(0x4E, "time_since_clear", "min", 0, 65535, STATUS, 2, lambda d: _u16(d), formula="256 A + B")
_add(0x4F, "max_values", "", None, None, STATUS, 4,
     [_F("max_lambda", "Max. lambda", lambda d: d[0], "", 0), _F("max_o2_voltage", "Max. zuurstofsensorspanning", lambda d: d[1], "V", 0),
      _F("max_o2_current", "Max. zuurstofsensorstroom", lambda d: d[2], "mA", 0),
      _F("max_map", "Max. inlaatdruk", lambda d: d[3] * 10, "kPa", 0)],
     formula="A, B, C, D*10", multi=True)
_add(0x50, "max_maf", "g/s", 0, 2550, LUCHT, 4,
     [_F("max_maf", "Max. luchtmassa", lambda d: d[0] * 10, "g/s", 0)],
     formula="A*10 (B, C, D reserved)", multi=False)
_one(0x51, "fuel_type", "", None, None, BRANDSTOF, 1, lambda d: obd_info.fuel_type_text(d[0]), formula="enum")
_one(0x52, "ethanol", "%", 0, 100, BRANDSTOF, 1, lambda d: d[0] * 100 / 255, dec=1, formula="100/255 A")
_one(0x53, "evap_abs_pressure", "kPa", 0, 327.675, UITLAAT, 2, lambda d: _u16(d) / 200, dec=2, formula="(256 A + B)/200")
_one(0x54, "evap_pressure_alt", "Pa", -32768, 32767, UITLAAT, 2, lambda d: _s16(d), formula="256 A + B, signed")
for _pid, _nm, _la, _lb in ((0x55, "sec_o2_trim_st", "Korte trim bank 1", "Korte trim bank 3"),
                            (0x56, "sec_o2_trim_lt", "Lange trim bank 1", "Lange trim bank 3"),
                            (0x57, "sec_o2_trim_st_b24", "Korte trim bank 2", "Korte trim bank 4"),
                            (0x58, "sec_o2_trim_lt_b24", "Lange trim bank 2", "Lange trim bank 4")):
    _add(_pid, _nm, "%", -100, 99.2, UITLAAT, 2,
         [_F(f"{_nm}_a", "Secundaire O2 " + _la.lower(), lambda d: d[0] * 100 / 128 - 100, "%", 1),
          _F(f"{_nm}_b", "Secundaire O2 " + _lb.lower(), lambda d: d[1] * 100 / 128 - 100, "%", 1)],
         formula="100/128 A - 100; 100/128 B - 100", multi=True)
_one(0x59, "fuel_rail_abs", "kPa", 0, 655350, BRANDSTOF, 2, lambda d: _u16(d) * 10, formula="10 (256 A + B)")
_one(0x5A, "pedal_rel", "%", 0, 100, MOTOR, 1, lambda d: d[0] * 100 / 255, dec=1, formula="100/255 A")
_one(0x5B, "hybrid_batt_life", "%", 0, 100, HYBRIDE, 1, lambda d: d[0] * 100 / 255, dec=1, formula="100/255 A")
_one(0x5C, "oil_temp", "°C", -40, 210, TEMP, 1, lambda d: d[0] - 40, formula="A - 40")
_one(0x5D, "inj_timing", "°", -210, 301.992, MOTOR, 2, lambda d: _u16(d) / 128 - 210, dec=2, formula="(256 A + B)/128 - 210")
_one(0x5E, "fuel_rate", "L/u", 0, 3212.75, BRANDSTOF, 2, lambda d: _u16(d) / 20, dec=2, formula="(256 A + B)/20")
_one(0x5F, "emission_req", "", 0, 255, UITLAAT, 1, lambda d: d[0], label="Emissie-eis (code)", formula="enum/bit field")
_DEC[0x5F] = lambda d: [Value("emission_req", "Emissie-eis (code)", d[0], "", f"code 0x{d[0]:02X}", 0x5F)]

# ---- 0x61 ... 0x63 torque -----------------------------------------------------------------------
_one(0x61, "torque_demand", "%", -125, 130, MOTOR, 1, lambda d: d[0] - 125, formula="A - 125")
_one(0x62, "torque_actual", "%", -125, 130, MOTOR, 1, lambda d: d[0] - 125, formula="A - 125")
_one(0x63, "torque_ref", "N·m", 0, 65535, MOTOR, 2, lambda d: _u16(d), formula="256 A + B")
_add(0x64, "torque_data", "%", -125, 130, MOTOR, 5,
     [_F("torque_idle", "Koppel stationair", lambda d: d[0] - 125, "%"),
      _F("torque_p1", "Koppel werkpunt 1", lambda d: d[1] - 125, "%"),
      _F("torque_p2", "Koppel werkpunt 2", lambda d: d[2] - 125, "%"),
      _F("torque_p3", "Koppel werkpunt 3", lambda d: d[3] - 125, "%"),
      _F("torque_p4", "Koppel werkpunt 4", lambda d: d[4] - 125, "%")],
     formula="A..E - 125", multi=True)


def _aux_io(d: bytes) -> list[Value]:
    names = ("Aftakas (PTO)", "Automaat neutraal/drive", "Handbak neutraal", "Gloeilampje")
    out = []
    for i, n in enumerate(names):
        if d[0] & (1 << i):
            out.append(Value(f"aux_{i}", n, bool(d[1] & (1 << i)), "", "actief" if d[1] & (1 << i) else "niet actief", 0x65))
    return out or [Value("aux_none", "Hulpingangen", None, "", "geen ondersteund", 0x65)]


_add(0x65, "aux_io", "", None, None, STATUS, 2, custom=_aux_io, multi=True, formula="A support bits, B state bits")


def _mk_slot(pid, key, labels, conv, unit, dec, width):
    def f(data: bytes) -> list[Value]:
        out = []
        slots = max(0, (len(data) - 1) // width)
        for i in range(min(slots, len(labels))):
            if data[0] and not (data[0] & (1 << i)):
                continue
            chunk = data[1 + i * width:1 + (i + 1) * width]
            fld = _F(f"{key}_{i + 1}", labels[i], lambda _d: None, unit, dec)
            out.append(_make_value(pid, fld, conv(chunk)))
        return out or [Value(key, TEXTS[pid][0], None, unit, "geen sensor ondersteund", pid)]
    return f


_add(0x66, "maf_ab", "g/s", 0, 2047.96875, LUCHT, 5,
     custom=_mk_slot(0x66, "maf", ["Luchtmassa sensor A", "Luchtmassa sensor B"], lambda c: _u16(c) / 32, "g/s", 2, 2),
     multi=True, formula="(256 B + C)/32 ; (256 D + E)/32", certain=True)
_add(0x67, "coolant_temp_12", "°C", -40, 215, TEMP, 3,
     custom=_mk_slot(0x67, "coolant", ["Koelvloeistof sensor 1", "Koelvloeistof sensor 2"], lambda c: c[0] - 40, "°C", 0, 1),
     multi=True, formula="B - 40 ; C - 40")
_add(0x68, "intake_temp_multi", "°C", -40, 215, TEMP, 3,
     custom=_mk_slot(0x68, "intake", [f"Inlaattemperatuur sensor {i}" for i in range(1, 7)], lambda c: c[0] - 40, "°C", 0, 1),
     multi=True, formula="B..G - 40", certain=False)
# --------------------------------------------------------------------------------------------------
# PIDs whose bytes are only partly published: byte length per Wikipedia, value shown as raw hex.
_RAW_PIDS: list[tuple[int, str, str, int]] = [
    # pid, key, category, bytes
    (0x69, "egr_data", UITLAAT, 7), (0x6A, "diesel_air_flow", DIESEL, 5), (0x6B, "egr_temperature", UITLAAT, 5), (0x6C, "throttle_cmd_data", MOTOR, 5),
    (0x6D, "fuel_pressure_ctrl", BRANDSTOF, 11), (0x6E, "inj_pressure_ctrl", DIESEL, 9),
    (0x6F, "turbo_inlet_pressure", DIESEL, 3), (0x71, "vgt_control", DIESEL, 6), (0x72, "wastegate", DIESEL, 5),
    (0x75, "turbo_temp_a", DIESEL, 7), (0x76, "turbo_temp_b", DIESEL, 7),
    (0x7A, "dpf_diff_pressure_b1", DIESEL, 7), (0x7B, "dpf_b2", DIESEL, 7),
    (0x7D, "nox_nte_status", DIESEL, 1), (0x7E, "pm_nte_status", DIESEL, 1),
    (0x81, "aecd_1_5", DIESEL, 41), (0x82, "aecd_6_10", DIESEL, 41), (0x85, "nox_reagent", DIESEL, 10),
    (0x87, "map_ab", LUCHT, 5), (0x88, "scr_induce", DIESEL, 13), (0x89, "aecd_11_15", DIESEL, 41),
    (0x8A, "aecd_16_20", DIESEL, 41), (0x8B, "diesel_aftertreatment", DIESEL, 7), (0x8C, "o2_wide_range", UITLAAT, 17),
    (0x8F, "pm_sensor_b12", DIESEL, 7), (0x90, "wwh_info_1", STATUS, 3), (0x91, "wwh_info_2", STATUS, 5),
    (0x92, "fuel_system_control", BRANDSTOF, 2), (0x93, "wwh_counters", STATUS, 3),
    (0x94, "nox_warning_system", DIESEL, 12), (0x98, "egt_sensor_a", DIESEL, 9), (0x99, "egt_sensor_b", DIESEL, 9),
    (0x9A, "hybrid_ev_data", HYBRIDE, 6), (0x9B, "def_sensor", DIESEL, 4), (0x9C, "o2_sensor_data", UITLAAT, 17),
    (0x9F, "fuel_system_use", BRANDSTOF, 9), (0xA1, "nox_corrected", DIESEL, 9), (0xA3, "evap_pressure_ext", UITLAAT, 9),
    (0xA7, "nox_conc_34", DIESEL, 4), (0xA8, "nox_corr_34", DIESEL, 4),
    (0xC3, "fuel_level_ab", BRANDSTOF, 2), (0xC4, "dpf_diag", DIESEL, 8), (0xC5, "fuel_pressure_ab", BRANDSTOF, 4),
    (0xC6, "dpf_inducement", DIESEL, 7), (0xC8, "ncd_pcd_lamp", DIESEL, 1),
]
for _pid, _key, _cat, _n in _RAW_PIDS:
    _add(_pid, _key, "", None, None, _cat, _n, custom=_raw_decoder(_pid, _key, "layout not public"),
         multi=False, certain=False, formula="raw bytes (layout in SAE J1979-DA, not decoded)")


# ---- PIDs 0x70-0x9E with a known layout ------------------------------------------------------------
def _dec_boost(data: bytes) -> list[Value]:
    names = [("cmd_a", "Gevraagde turbodruk A"), ("act_a", "Werkelijke turbodruk A"),
             ("cmd_b", "Gevraagde turbodruk B"), ("act_b", "Werkelijke turbodruk B")]
    out = []
    for i, (k, lab) in enumerate(names):
        off = 1 + i * 2
        if off + 1 < len(data) and (data[0] == 0 or data[0] & (1 << i)):
            out.append(_make_value(0x70, _F(f"boost_{k}", lab, lambda _d: None, "kPa", 2), _u16(data, off) / 32))
    return out or [Value("boost", "Turbodruk", None, "kPa", "niet ondersteund", 0x70)]


_add(0x70, "boost_control", "kPa", 0, 2047.96875, DIESEL, 10, custom=_dec_boost, multi=True, certain=False,
     formula="(256 B + C)/32 kPa per value (cmd A, act A, cmd B, act B); remaining bytes: status")


def _bank_pair(pid: int, key: str, labels: list[str], conv, unit: str, dec: int, width: int):
    return _mk_slot(pid, key, labels, conv, unit, dec, width)


_add(0x73, "exhaust_pressure", "kPa", 0, 655.35, UITLAAT, 5,
     custom=_bank_pair(0x73, "exh_p", ["Uitlaatdruk bank 1", "Uitlaatdruk bank 2"], lambda c: _u16(c) / 100, "kPa", 2, 2),
     multi=True, formula="(256 B + C)/100 ; (256 D + E)/100", certain=True)
_add(0x74, "turbo_rpm", "tpm", 0, 655350, DIESEL, 5,
     custom=_bank_pair(0x74, "turbo_rpm", ["Turbo A toerental", "Turbo B toerental"], lambda c: _u16(c) * 10, "tpm", 0, 2),
     multi=True, formula="10 (256 B + C) ; 10 (256 D + E)", certain=True)
_add(0x77, "cac_temp", "°C", -40, 215, TEMP, 5,
     custom=_bank_pair(0x77, "cact", ["Intercooler bank 1 sensor 1", "Intercooler bank 1 sensor 2",
                                      "Intercooler bank 2 sensor 1", "Intercooler bank 2 sensor 2"],
                       lambda c: c[0] - 40, "°C", 0, 1),
     multi=True, formula="B..E - 40", certain=True)
for _pid, _bk in ((0x78, 1), (0x79, 2)):
    _add(_pid, f"egt_b{_bk}", "°C", -40, 6513.5, UITLAAT, 9,
         custom=_bank_pair(_pid, f"egt_b{_bk}", [f"Uitlaattemperatuur bank {_bk} sensor {i}" for i in range(1, 5)],
                           lambda c: _u16(c) / 10 - 40, "°C", 1, 2),
         multi=True, formula="(256 B + C)/10 - 40 per sensor; A = support bits")


def _dec_dpf_temp(data: bytes) -> list[Value]:
    labels = ["DPF inlaat bank 1", "DPF uitlaat bank 1", "DPF inlaat bank 2", "DPF uitlaat bank 2"]
    return _mk_slot(0x7C, "dpf_temp", labels, lambda c: _u16(c) / 10 - 40, "°C", 1, 2)(data)


_add(0x7C, "dpf_temp", "°C", -40, 6513.5, DIESEL, 9, custom=_dec_dpf_temp, multi=True,
     formula="(256 B + C)/10 - 40 per sensor", certain=True)


def _dec_runtime(data: bytes) -> list[Value]:
    names = ("Totale looptijd", "Stationaire looptijd", "Looptijd met aftakas (PTO)")
    out = []
    for i, n in enumerate(names):
        off = 1 + i * 4
        if off + 3 < len(data):
            out.append(_make_value(0x7F, _F(f"runtime_{i}", n, lambda _d: None, "s", 0), _u32(data, off)))
    return out


_add(0x7F, "engine_run_time", "s", 0, 4294967295, MOTOR, 13, custom=_dec_runtime, multi=True,
     formula="B*2^24 + C*2^16 + D*2^8 + E s (total); F..I idle; J..M PTO")


def _dec_nox(data: bytes) -> list[Value]:
    labels = ["NOx bank 1 sensor 1", "NOx bank 1 sensor 2", "NOx bank 2 sensor 1", "NOx bank 2 sensor 2"]
    return _mk_slot(0x83, "nox", labels, lambda c: _u16(c), "ppm", 0, 2)(data)


_add(0x83, "nox_sensor", "ppm", 0, 65535, DIESEL, 9, custom=_dec_nox, multi=True, certain=False,
     formula="256 B + C ppm per sensor")
_one(0x84, "manifold_surface_temp", "°C", -40, 215, TEMP, 1, lambda d: d[0] - 40, formula="A - 40", certain=False)
_add(0x86, "pm_sensor", "mg/m³", 0, 819.1875, DIESEL, 5,
     custom=_bank_pair(0x86, "pm", ["Fijnstof bank 1", "Fijnstof bank 2"], lambda c: _u16(c) / 80, "mg/m³", 2, 2),
     multi=True, certain=False, formula="(256 B + C)/80 mg/m³")
_one(0x8D, "throttle_g", "%", 0, 100, MOTOR, 1, lambda d: d[0] * 100 / 255, dec=1, formula="100/255 A")
_one(0x8E, "friction_torque", "%", -125, 130, MOTOR, 1, lambda d: d[0] - 125, formula="A - 125")
_add(0x9D, "fuel_rate_g", "g/s", 0, 1310.7, BRANDSTOF, 4,
     [_F("engine_fuel_rate", "Brandstofverbruik motor", lambda d: _u16(d) / 50, "g/s", 2),
      _F("vehicle_fuel_rate", "Brandstofverbruik voertuig", lambda d: _u16(d, 2) / 50, "g/s", 2)],
     formula="(256 A + B)/50 ; (256 C + D)/50", multi=True, certain=False)
_one(0x9E, "exhaust_flow", "kg/u", 0, 13107.0, UITLAAT, 2, lambda d: _u16(d) / 5, dec=1, formula="(256 A + B)/5", certain=False)
_one(0xA2, "cyl_fuel_rate", "mg/slag", 0, 2047.96875, BRANDSTOF, 2, lambda d: _u16(d) / 32, dec=2, formula="(256 A + B)/32")
_one(0xA4, "gear_ratio", "", 0, 65.535, MOTOR, 4, lambda d: _u16(d, 2) / 1000, dec=3, formula="(256 C + D)/1000",
     certain=False, label="Overbrengingsverhouding")
_one(0xA5, "def_dosing", "%", 0, 127.5, DIESEL, 4, lambda d: d[1] / 2, dec=1, formula="B/2", certain=False,
     label="Gevraagde AdBlue-dosering")
_one(0xB2, "hv_battery_health", "%", 0, 100, HYBRIDE, 1, lambda d: d[0] * 100 / 255, dec=1, formula="100/255 A")
_one(0xA6, "odometer", "km", 0, 429496729.5, SNELHEID, 4, lambda d: _u32(d) / 10, dec=1,
     formula="(A*2^24 + B*2^16 + C*2^8 + D)/10")
_one(0xA9, "abs_disable", "", None, None, STATUS, 4,
     lambda d: bool(d[1] & 1) if d[0] & 1 else "niet ondersteund", label="ABS uitgeschakeld", formula="[A0] supported; [B0] yes/no",
     certain=False)
_one(0xC7, "dist_since_reflash", "km", 0, 65535, SNELHEID, 2, lambda d: _u16(d), formula="256 A + B", certain=False)
# partial decoders for raw-length PIDs where one field is documented
_DEC[0x85] = lambda d: [Value("nox_reagent_level", "AdBlue-tank niveau", round(d[5] * 100 / 255, 1) if len(d) > 5 else None, "%",
                              num_text(d[5] * 100 / 255, 1, "%") if len(d) > 5 else "–", 0x85, len(d) > 5),
                        Value("nox_reagent_raw", "NOx-reagentsysteem (ruwe bytes)", d.hex(), "", hex_text(d), 0x85)]
_DEC[0x9B] = lambda d: [Value("def_level", "AdBlue-tank niveau", round(d[3] * 100 / 255, 1), "%", num_text(d[3] * 100 / 255, 1, "%"), 0x9B),
                        Value("def_raw", "AdBlue-sensor (ruwe bytes)", d.hex(), "", hex_text(d), 0x9B)]
_DEFS[0x85] = PidDef(**{**{f: getattr(_DEFS[0x85], f) for f in PidDef.__dataclass_fields__}, "multi": True,
                        "formula": "F = tank level 100/255 %, other bytes raw"})
_DEFS[0x9B] = PidDef(**{**{f: getattr(_DEFS[0x9B], f) for f in PidDef.__dataclass_fields__}, "multi": True,
                        "unit": "%", "formula": "D = tank level 100/255 %, other bytes raw"})

# --------------------------------------------------------------------------------------------------
# public API
_MAX_PID = 0xC8


def get(pid: int) -> PidDef | None:
    """PidDef for a mode 01/02 PID, or None when unknown / out of range."""
    return _DEFS.get(pid)


def all() -> list[PidDef]:  # noqa: A001 - name fixed by the contract
    return [_DEFS[p] for p in sorted(_DEFS)]


def decode(pid: int, data: bytes) -> list[Value]:
    """Decode the data bytes after the PID byte into Values. Never raises: bad input gives ok=False values."""
    try:
        pid = int(pid)
        data = bytes(data or b"")
    except (TypeError, ValueError):
        return [Value("error", "Ongeldige invoer", None, "", "Ongeldige gegevens", 0, False)]
    d = _DEFS.get(pid)
    if d is None:
        return [Value(f"pid_{pid:02x}", f"Onbekende PID 0x{pid:02X}", data.hex() or None, "",
                      hex_text(data), pid, False)]
    if len(data) < d.bytes:
        return _bad(pid, d, f"Te weinig data ({len(data)} van {d.bytes} bytes)")
    try:
        vals = _DEC[pid](data)
        return vals
    except Exception as exc:  # decoding bug must never take the app down
        log.warning("decode PID 0x%02X failed on %s: %s", pid, data.hex(), exc, exc_info=True)
        return _bad(pid, d, "Kon de waarde niet lezen")
