"""Pure helper functions of the script language: lists, text, bits and checksums. No state, no I/O.

Lists are tuples of numbers or texts, byte lists are numbers 0..255. A function that cannot answer raises Unknown with a
Dutch sentence; the interpreter turns that into a warning and the value "onbekend".
"""
from __future__ import annotations

import math
from typing import Any

from . import limits as L


class Unknown(Exception):
    pass


def num(v: Any) -> float:
    if isinstance(v, (bool, int, float)):
        return float(v)
    raise Unknown("Hier hoort een getal.")


def whole(v: Any, low: int = 0, high: int = 2**48) -> int:
    f = num(v)
    if f != int(f) or not low <= f <= high:
        raise Unknown(f"Hier hoort een heel getal van {low} tot en met {high}.")
    return int(f)


def byte_list(v: Any) -> bytes:
    if not isinstance(v, tuple):
        raise Unknown("Hier hoort een lijst van bytes, bijvoorbeeld [0x22, 0xF1, 0x90].")
    return bytes(whole(x, 0, 255) for x in v)


def sized(v: Any) -> Any:
    """Results stay within the limits of the language."""
    if isinstance(v, str) and len(v) > L.MAX_STRING_LEN:
        raise Unknown(f"Deze tekst wordt te lang (maximum {L.MAX_STRING_LEN} tekens).")
    if isinstance(v, tuple) and len(v) > L.MAX_LIST:
        raise Unknown(f"Deze lijst wordt te lang (maximum {L.MAX_LIST} waarden).")
    return v


def _seq(v: Any) -> Any:
    if isinstance(v, (str, tuple)):
        return v
    raise Unknown("Hier hoort een tekst of een lijst.")


def _list(v: Any) -> tuple:
    if isinstance(v, tuple):
        return v
    raise Unknown("Hier hoort een lijst.")


def _text(v: Any) -> str:
    if isinstance(v, str):
        return v
    raise Unknown("Hier hoort tekst.")


def _numbers(args: tuple) -> list[float]:
    vals = args[0] if len(args) == 1 and isinstance(args[0], tuple) else args
    if not vals:
        raise Unknown("Deze lijst is leeg.")
    return [num(x) for x in vals]


def crc8(data: Any, poly: Any = 0x1D, start: Any = 0xFF, xorout: Any = 0xFF) -> float:
    """SAE J1850 by default."""
    p, crc, out = whole(poly, 0, 255), whole(start, 0, 255), whole(xorout, 0, 255)
    for b in byte_list(data):
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ p) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return float(crc ^ out)


def _bits(args: tuple, op) -> float:
    acc = whole(args[0])
    for x in args[1:]:
        acc = op(acc, whole(x))
    return float(acc)


def _xor(*args: Any) -> float:
    vals = [whole(x) for x in _numbers(args)]
    acc = 0
    for x in vals:
        acc ^= x
    return float(acc)


def _part(v: Any, start: Any, n: Any = None) -> Any:
    s = _seq(v)
    a = whole(start, 0, L.MAX_STRING_LEN)
    return s[a:] if n is None else s[a:a + whole(n, 0, L.MAX_STRING_LEN)]


def _join(v: Any, sep: Any = " ") -> str:
    return _text(sep).join(format_value(x) for x in _list(v))


def format_value(v: Any) -> str:
    if isinstance(v, bool):
        return "ja" if v else "nee"
    if isinstance(v, (int, float)):
        f = float(v)
        if abs(f) < 1e15 and f == int(f):
            return str(int(f))
        return f"{f:.2f}".rstrip("0").rstrip(".")
    if isinstance(v, tuple):
        return "[" + ", ".join(format_value(x) for x in v) + "]"
    return str(v)


def _to_number(v: Any) -> float:
    if isinstance(v, str):
        try:
            f = float(int(v, 16)) if v.strip().lower().startswith("0x") else float(v.strip().replace(",", "."))
        except (ValueError, OverflowError):
            raise Unknown("Deze tekst is geen getal.") from None
        if not math.isfinite(f):
            raise Unknown("Deze tekst is geen getal.")
        return f
    return num(v)


def _hex(v: Any, digits: Any = 2) -> str:
    width = whole(digits, 0, 16)
    if isinstance(v, tuple):
        return " ".join(f"{b:02X}" for b in byte_list(v))
    return f"{whole(v):0{width}X}"


def _find(v: Any, x: Any) -> float:
    s = _seq(v)
    if isinstance(s, str):
        return float(s.find(_text(x)))
    return float(s.index(x)) if x in s else -1.0


# name: (min args, max args, function, usage, help)
TABLE: dict[str, tuple] = {
    "lengte": (1, 1, lambda v: float(len(_seq(v))), "lengte(x)", "Aantal tekens van een tekst of waarden van een lijst."),
    "som": (1, 32, lambda *a: float(sum(_numbers(a))), "som(lijst) of som(a, b, ...)", "Alles bij elkaar opgeteld."),
    "xor": (1, 32, _xor, "xor(lijst) of xor(a, b, ...)", "Alle waarden met XOR samengevoegd (controlebyte)."),
    "crc8": (1, 4, crc8, "crc8(lijst, poly, start, xor-uit)", "CRC-8 over een bytelijst; standaard SAE J1850 (0x1D, 0xFF, 0xFF)."),
    "laagste": (1, 1, lambda v: min(_numbers((_list(v),))), "laagste(lijst)", "Kleinste waarde in een lijst."),
    "hoogste": (1, 1, lambda v: max(_numbers((_list(v),))), "hoogste(lijst)", "Grootste waarde in een lijst."),
    "bit": (2, 2, lambda v, n: bool(whole(v) >> whole(n, 0, 63) & 1), "bit(x, n)", "Waar als bit n (vanaf 0) aan staat."),
    "bits_en": (2, 8, lambda *a: _bits(a, lambda x, y: x & y), "bits_en(a, b)", "Bitsgewijze EN."),
    "bits_of": (2, 8, lambda *a: _bits(a, lambda x, y: x | y), "bits_of(a, b)", "Bitsgewijze OF."),
    "schuif_links": (2, 2, lambda v, n: float((whole(v) << whole(n, 0, 48)) & 0xFFFFFFFFFFFF), "schuif_links(x, n)", "Bits naar links."),
    "schuif_rechts": (2, 2, lambda v, n: float(whole(v) >> whole(n, 0, 63)), "schuif_rechts(x, n)", "Bits naar rechts."),
    "tekst": (1, 1, format_value, "tekst(x)", "Waarde als tekst."),
    "getal": (1, 1, _to_number, "getal(tekst)", "Tekst als getal."),
    "deel": (2, 3, _part, "deel(x, start, aantal)", "Stuk van een tekst of lijst, vanaf 0."),
    "zoek": (2, 2, _find, "zoek(x, waarde)", "Plaats van een waarde (vanaf 0), of -1."),
    "bevat": (2, 2, lambda v, x: _find(v, x) >= 0, "bevat(x, waarde)", "Waar als de tekst of lijst de waarde bevat."),
    "hoofdletters": (1, 1, lambda v: _text(v).upper(), "hoofdletters(tekst)", "Alles in hoofdletters."),
    "kleine_letters": (1, 1, lambda v: _text(v).lower(), "kleine_letters(tekst)", "Alles in kleine letters."),
    "splits": (2, 2, lambda v, s: tuple(_text(v).split(_text(s) or None)), "splits(tekst, teken)", "Tekst in stukken als lijst."),
    "samen": (1, 2, _join, "samen(lijst, teken)", "Lijst als één tekst."),
    "voeg_toe": (2, 2, lambda v, x: (*_list(v), x), "voeg_toe(lijst, waarde)", "Nieuwe lijst met de waarde achteraan."),
    "hex": (1, 2, _hex, "hex(x, cijfers)", "Getal of bytelijst als hexadecimale tekst."),
    "heel": (1, 1, lambda v: float(math.floor(num(v))), "heel(x)", "Naar beneden afgerond."),
}
