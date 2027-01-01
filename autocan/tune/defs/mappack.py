"""Map lists in JSON as tuning programs share them ("mappack"): {"maps": [...]} or a bare list, with flat dotted keys such as
`Fieldvalues.StartAddr.Cpu`, `DataOrg`, `AxisX.Factor`. Key names after the GPL-3.0 projects romHEX14 and ZedSuite; own code.

Strict: a table is taken over only when its place, size, number type and formula are all stated. Anything else is left out with a
warning that names the table. An axis whose number type is not stated is left out too; the table itself then stays.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from ...i18n import t as _t
from ..model import CalDef
from ._common import MAX_CELLS, MAX_DEF_BYTES, MAX_TABLES, DefError, Warnings, clip, guess_category, protected
from .json_def import FORMAT, VERSION, parse_json_def

# DataOrg -> (bytes per number, high byte first, floating point)
_ORG = {"byte": (1, True, False), "lohi": (2, False, False), "hilo": (2, True, False), "lohilohi": (4, False, False),
        "hilohilo": (4, True, False), "floatlohi": (4, False, True), "floathilo": (4, True, True)}
_LIST_KEYS = ("maps", "Maps")
_HEX = re.compile(r"(?:\$|0[xX])([0-9A-Fa-f]{1,8})")
_NONE = (0, 0xFFFFFFFF)


def list_of(doc: Any) -> list | None:
    """The list of maps of a decoded JSON document, or None when it is something else."""
    if isinstance(doc, dict) and doc.get("format") != FORMAT:
        doc = next((doc[k] for k in _LIST_KEYS if isinstance(doc.get(k), list)), None)
    if not isinstance(doc, list) or not any(isinstance(m, dict) and _get(m, "DataOrg") is not None for m in doc[:200]):
        return None
    return doc


def _get(m: dict, key: str) -> Any:
    if key in m:
        return m[key]
    cur: Any = m
    for part in key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return None if isinstance(cur, (dict, list)) else cur


def _text(m: dict, key: str) -> str:
    v = _get(m, key)
    return "" if v is None else str(v).strip()


def _number(m: dict, key: str, default: float) -> float:
    v = _get(m, key)
    if v is None or v == "":
        return default
    f = float(str(v).strip().replace(",", "."))
    if not math.isfinite(f):
        raise ValueError(key)
    return f


def _flag(m: dict, key: str) -> bool:
    return _text(m, key).lower() in ("1", "true")


def _address(m: dict, key: str) -> int | None:
    v = _get(m, key)
    if isinstance(v, int) and not isinstance(v, bool):
        return v if 0 <= v <= 0xFFFFFFFF else None
    s = "" if v is None else str(v).strip()
    hit = _HEX.fullmatch(s)
    if hit:
        return int(hit[1], 16)
    return int(s) if s.isdigit() and int(s) <= 0xFFFFFFFF else None      # digits without a prefix are decimal, as in the format


def _place(m: dict, prefix: str) -> int | None:
    """The offset in the file goes before the address in the computer; most lists carry only one of them."""
    at = _address(m, prefix)
    return at if at is not None else _address(m, prefix + ".Cpu")


def _kind(org: str, signed: bool) -> tuple[str, bool] | None:
    hit = _ORG.get(org.lower().removeprefix("e"))
    if hit is None:
        return None
    size, big, is_float = hit
    return ("f32" if is_float else f"{'s' if signed else 'u'}{size * 8}"), big


def _scale(m: dict, prefix: str) -> str:
    factor, offset = _number(m, prefix + "Factor", 1.0), _number(m, prefix + "Offset", 0.0)
    if factor == 0:
        raise ValueError("factor")
    return f"X*{factor!r}" + (f"+({offset!r})" if offset else "")


def _axis(m: dict, p: str, count: int, name: str, w: Warnings) -> dict | None:
    at = _place(m, f"{p}.DataAddr")
    if at is None or at in _NONE or count < 2:
        return None
    kind = _kind(_text(m, f"{p}.DataOrg"), _flag(m, f"{p}.bSigned"))
    source = _text(m, f"{p}.DataSrc").lower().removeprefix("e")
    if kind is None or source not in ("", "rom") or _flag(m, f"{p}.bReciprocal"):
        w.add(f"De as van '{name}' is niet overgenomen: het bestand zegt niet duidelijk hoe de getallen staan.")
        return None
    return {"name": _text(m, f"{p}.Name") or p[-1], "unit": _text(m, f"{p}.Unit"), "address": at, "count": count,
            "dtype": kind[0], "big_endian": kind[1], "scale": _scale(m, p + ".")}


def _table(m: dict, name: str, w: Warnings) -> dict | str:
    """The table in AutoCAN's own form, or the reason why it is left out."""
    at = _place(m, "Fieldvalues.StartAddr")
    if at is None:
        return "geen adres"
    kind = _kind(_text(m, "DataOrg"), _flag(m, "bSigned"))
    if kind is None:
        return "onbekend soort getallen"
    if _flag(m, "bReciprocal"):
        return "een omgekeerde formule"
    try:
        rows, cols = int(_number(m, "Rows", 1)), int(_number(m, "Columns", 1))
        if rows < 1 or cols < 1 or rows * cols > MAX_CELLS:
            return "een onmogelijke grootte"
        folder, comment = _text(m, "FolderName"), _text(m, "Comment")
        out = {"name": name, "address": at, "rows": rows, "cols": cols, "dtype": kind[0], "big_endian": kind[1],
               "scale": _scale(m, "Fieldvalues."), "unit": _text(m, "Fieldvalues.Unit"), "category": guess_category(f"{folder} {name}"),
               "description": " · ".join(x for x in (comment, folder, _text(m, "IdName")) if x)}
        for p, key, n in (("AxisX", "x_axis", cols), ("AxisY", "y_axis", rows)):
            ax = _axis(m, p, n, name, w)
            if ax:
                out[key] = ax
    except (ValueError, OverflowError):
        return "een getal dat niet te lezen is"
    return out


def _closed(m: dict, name: str, made: dict | str) -> tuple[str, list[dict]] | None:
    """What policy T2 keeps closed in this table although AutoCAN cannot read it (see `protected`)."""
    def span(place: int | None, org: str, n: float) -> list[tuple[int, int]]:
        known = _ORG.get(_text(m, org).lower().removeprefix("e"))
        ok = place is not None and place not in _NONE and 0 < n <= MAX_CELLS
        return [(place, int(n) * (known[0] if known else 4))] if ok else []

    try:
        rows, cols = _number(m, "Rows", 1), _number(m, "Columns", 1)
    except (ValueError, OverflowError):
        rows = cols = 0
    spans = (span(_place(m, "Fieldvalues.StartAddr"), "DataOrg", rows * cols) or [(-1, 0)]) if isinstance(made, str) else []
    for p, key, n in (("AxisX", "x_axis", cols), ("AxisY", "y_axis", rows)):
        if n > 1 and (isinstance(made, str) or key not in made):
            stated = _text(m, f"{p}.DataAddr") or _text(m, f"{p}.DataAddr.Cpu")
            absent = not stated or _place(m, f"{p}.DataAddr") in _NONE or _text(m, f"{p}.DataSrc").lower().removeprefix("e") not in ("", "rom")
            spans += [] if absent else span(_place(m, f"{p}.DataAddr"), f"{p}.DataOrg", n) or [(-1, 0)]
    return protected(name, " · ".join(_text(m, k) for k in ("Comment", "FolderName", "IdName", "Name")), spans, 0)


def parse_mappack(maps: list, data: bytes, name_hint: str = "") -> CalDef:
    if len(data) > MAX_DEF_BYTES:
        raise DefError(_t("Het bestand is te groot (maximaal {v} MB).", v=MAX_DEF_BYTES // (1024 * 1024)))
    if len(maps) > MAX_TABLES:
        raise DefError(_t("Te veel kaarten in de definitie."))
    w = Warnings()
    tables = []
    for i, m in enumerate(maps):
        name = clip(_text(m, "Name") or _text(m, "IdName"), 120) if isinstance(m, dict) else ""
        made = _table(m, name, w) if name else "geen naam"
        closed = _closed(m, name or f"Kaart {i + 1}", made) if isinstance(m, dict) else None
        if closed is not None:
            tables += closed[1]
            if len(tables) > MAX_TABLES:
                raise DefError(_t("Te veel kaarten in de definitie."))
            if isinstance(made, dict):
                made["category"] = closed[0]
        if isinstance(made, str):
            w.add(f"Kaart '{name or i + 1}' is weggelaten: {made}.")
        else:
            tables.append(made)
    if not tables:
        raise DefError(_t("In dit bestand staat geen enkele tabel die volledig beschreven is."))
    d = parse_json_def(json.dumps({"format": FORMAT, "version": VERSION, "name": name_hint or "Tabellenlijst", "tables": tables}).encode(), name_hint)
    d.fmt, d.id = "mappack", hashlib.sha256(data).hexdigest()
    d.warnings = w.result() + d.warnings
    return d
