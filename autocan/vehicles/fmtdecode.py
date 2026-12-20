"""Decode one OBDb signal (`fmt`) from the data bytes of an answer.

Rules, from the OBDb schema (https://github.com/OBDb/.schemas signals.json) and checked against real signals in
docs/research/datasources.md:
- `bix` counts bits from the most significant bit of the first *data* byte (the bytes after the service byte and the
  PID/DID echo): `bix 4, len 4` is the low nibble of byte 0. Default `bix` is 0. Example from OBDb `SAEJ1979`: `MIL`
  bix 0 len 1 and `DTC_CNT` bix 1 len 7 of the answer to `01 01`.
- Value = raw * `mul` / `div` + `add` (ATF temperature `22 04FE`: mul 1.8, add -40, unit fahrenheit: raw 90 -> 122 F).
- `sign` = two's complement over `len` bits. `blsb` = byte order little-endian (only whole bytes are supported).
- `min`/`max` bound the scaled value; `nullmin`/`nullmax` mark "no value" (<= nullmin or >= nullmax, on the scaled value).
- `map` turns an integer into text; an integer that is not in the map stays unknown.
Anything outside the answer, a value out of range or an unmapped integer is returned as unknown (value None) with a state,
never as a guess.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

# OBDb unit -> (AutoCAN unit text as used by kb.pids, converter from the OBDb unit)
_F_TO_C = lambda v: (v - 32.0) / 1.8  # noqa: E731
_UNITS: dict[str, tuple[str, Any]] = {
    "celsius": ("°C", None), "fahrenheit": ("°C", _F_TO_C), "kelvin": ("°C", lambda v: v - 273.15),
    "kilometersPerHour": ("km/u", None), "milesPerHour": ("km/u", lambda v: v * 1.609344),
    "metersPerSecond": ("m/s", None), "metersPerSecondSquared": ("m/s²", None),
    "rpm": ("tpm", None), "percent": ("%", None), "volts": ("V", None), "millivolts": ("mV", None), "kilovolts": ("kV", None),
    "amps": ("A", None), "milliamps": ("mA", None), "kiloamps": ("kA", None),
    "kilopascal": ("kPa", None), "bars": ("bar", None), "psi": ("kPa", lambda v: v * 6.894757),
    "kilometers": ("km", None), "miles": ("km", lambda v: v * 1.609344), "meters": ("m", None),
    "feet": ("m", lambda v: v * 0.3048), "yards": ("m", lambda v: v * 0.9144), "centimeters": ("cm", None),
    "millimeters": ("mm", None), "inches": ("mm", lambda v: v * 25.4),
    "liters": ("L", None), "gallons": ("L", lambda v: v * 3.785411784), "litersPerHour": ("L/u", None),
    "gallonsPerHour": ("L/u", lambda v: v * 3.785411784), "kilogramsPerHour": ("kg/u", None),
    "gramsPerSecond": ("g/s", None), "gramsPerLiter": ("g/L", None),
    "kilowatts": ("kW", None), "watts": ("W", None), "milliwatts": ("mW", None),
    "kilowattHours": ("kWh", None), "ampereHours": ("Ah", None), "milliampereHours": ("mAh", None),
    "kiloampereHours": ("kAh", None), "kilojoules": ("kJ", None), "joules": ("J", None), "coulombs": ("C", None),
    "kilowattHoursPer100Kilometers": ("kWh/100 km", None),
    "kilowattHoursPer100Miles": ("kWh/100 km", lambda v: v / 1.609344),
    "milesPerKilowattHour": ("km/kWh", lambda v: v * 1.609344),
    "newtonMeters": ("N·m", None), "poundFoot": ("N·m", lambda v: v * 1.3558179), "inchPound": ("N·m", lambda v: v * 0.1129848),
    "degrees": ("°", None), "radians": ("rad", None), "gravity": ("g", None),
    "hertz": ("Hz", None), "kilohertz": ("kHz", None), "megahertz": ("MHz", None), "gigahertz": ("GHz", None),
    "millihertz": ("mHz", None), "microhertz": ("µHz", None), "nanohertz": ("nHz", None), "terahertz": ("THz", None),
    "seconds": ("s", None), "milliseconds": ("ms", None), "minutes": ("min", None), "hours": ("u", None),
    "ohms": ("Ω", None), "kiloohms": ("kΩ", None), "megaohms": ("MΩ", None), "milliohms": ("mΩ", None), "microohms": ("µΩ", None),
    "milligramsPerStroke": ("mg/slag", None), "milligramsPerDeciliter": ("mg/dL", None), "framesPerSecond": ("fps", None),
    "scalar": ("", None), "hex": ("", None), "ascii": ("", None), "unknown": ("", None),
    "yesno": ("", None), "noyes": ("", None), "onoff": ("", None), "offon": ("", None), "normal": ("", None),
}
_BOOL_UNITS = {"yesno": ("nee", "ja"), "noyes": ("nee", "ja"), "offon": ("uit", "aan"), "onoff": ("aan", "uit")}
# For yesno/noyes the first word is the meaning of raw 0 in the name: `noyes` = 0 -> no, 1 -> yes; `yesno` = 0 -> yes.
_BOOL_UNITS["yesno"] = ("ja", "nee")
_BOOL_UNITS["onoff"] = ("aan", "uit")


@dataclass(frozen=True, slots=True)
class Decoded:
    value: float | int | str | None
    unit: str
    state: str            # "ok" | "onbekend" | "buiten_bereik" | "leeg" | "te_kort" | "niet_ondersteund"
    raw: int | None = None
    text: str | None = None
    obdb_unit: str | None = None

    @property
    def ok(self) -> bool:
        return self.state == "ok" and self.value is not None


def unit_text(obdb_unit: str | None) -> str:
    return _UNITS.get(obdb_unit or "", ("", None))[0]


def extract_raw(data: bytes, bix: int, length: int, blsb: bool = False, sign: bool = False) -> int | None:
    """Integer of `length` bits starting at bit `bix` (MSB-first numbering). None when the data is too short."""
    if length <= 0 or length > 64 or bix < 0:
        return None
    end = bix + length
    if end > len(data) * 8:
        return None
    first, last = bix // 8, (end - 1) // 8
    chunk = bytes(data[first:last + 1])
    if blsb:
        if bix % 8 or length % 8:
            return None
        chunk = chunk[::-1]
        value = int.from_bytes(chunk, "big")
    else:
        total = int.from_bytes(chunk, "big")
        value = (total >> ((last + 1) * 8 - end)) & ((1 << length) - 1)
    if sign and value >= 1 << (length - 1):
        value -= 1 << length
    return value


def decode_fmt(fmt: dict, data: bytes) -> Decoded:
    """Decode with an OBDb `fmt` dict. Never raises."""
    try:
        return _decode(fmt, data)
    except (TypeError, ValueError, ArithmeticError, KeyError):
        return Decoded(None, "", "onbekend")


def _num(fmt: dict, key: str) -> float | None:
    v = fmt.get(key)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _decode(fmt: dict, data: bytes) -> Decoded:
    length = int(fmt["len"])
    bix = int(fmt.get("bix", 0))
    obdb_unit = fmt.get("unit") if isinstance(fmt.get("unit"), str) else None
    if fmt.get("blsb") and (bix % 8 or length % 8):
        return Decoded(None, "", "niet_ondersteund", None, None, obdb_unit)
    raw = extract_raw(data, bix, length, bool(fmt.get("blsb")), bool(fmt.get("sign")))
    if raw is None:
        return Decoded(None, unit_text(obdb_unit), "te_kort", None, None, obdb_unit)
    mapping = fmt.get("map")
    if isinstance(mapping, dict):
        item = mapping.get(str(raw))
        if item is None:
            return Decoded(None, "", "onbekend", raw, None, obdb_unit)
        text = item.get("description") if isinstance(item, dict) else str(item)
        code = item.get("value") if isinstance(item, dict) else None
        return Decoded(code if code is not None else text, "", "ok", raw, text, obdb_unit)
    value = float(raw)
    mul, div, add = _num(fmt, "mul"), _num(fmt, "div"), _num(fmt, "add")
    if mul is not None:
        value *= mul
    if div:
        value /= div
    if add is not None:
        value += add
    if not math.isfinite(value):
        return Decoded(None, unit_text(obdb_unit), "onbekend", raw, None, obdb_unit)
    nmin, nmax = _num(fmt, "nullmin"), _num(fmt, "nullmax")
    if (nmin is not None and value <= nmin) or (nmax is not None and value >= nmax):
        return Decoded(None, unit_text(obdb_unit), "leeg", raw, None, obdb_unit)
    lo, hi = _num(fmt, "min"), _num(fmt, "max")
    eps = 1e-9 * max(1.0, abs(value))
    if (lo is not None and value < lo - eps) or (hi is not None and value > hi + eps):
        return Decoded(None, unit_text(obdb_unit), "buiten_bereik", raw, None, obdb_unit)
    unit, conv = _UNITS.get(obdb_unit or "", ("", None))
    if conv is not None:
        value = conv(value)
    if obdb_unit in _BOOL_UNITS and length == 1:
        word = _BOOL_UNITS[obdb_unit][raw]
        # the value is the MEANING (True = ja / aan), not the raw bit: for yesno / onoff raw 0 means ja / aan
        return Decoded(word in ("ja", "aan"), "", "ok", raw, word, obdb_unit)
    if value == int(value) and abs(value) < 1e15 and conv is None and not (mul and mul != int(mul)):
        value = int(value)
    else:
        value = round(value, 4)
    return Decoded(value, unit, "ok", raw, None, obdb_unit)
