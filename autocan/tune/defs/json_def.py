"""AutoCAN JSON calibration definition (own format, versioned).

```json
{"format": "autocan-caldef", "version": 1, "name": "...", "family": "sim", "base_address": 0, "image_size": 4096,
 "ecu_match": {"software": "...", "hardware": "..."},
 "defaults": {"dtype": "u16", "big_endian": true, "scale": "X"},
 "tables": [{"name": "Koppelbegrenzing", "address": "0x100", "rows": 4, "cols": 8, "dtype": "u16", "big_endian": true,
             "scale": "X*0.1", "unit": "Nm", "description": "...", "category": "koppel", "role": "torque_limit",
             "column_major": false, "phys_min": 0, "phys_max": 400, "id": "t1",
             "x_axis": {"name": "Toerental", "unit": "rpm", "address": "0x80", "count": 8, "dtype": "u16", "scale": "X"},
             "y_axis": {"name": "Pedaal", "unit": "%", "values": [0, 25, 50, 100]}}]}
```
Addresses are decimal ints or "0x.." strings in the address space of the file; `base_address` is subtracted when loading, so
CalDef addresses are image offsets. `to_json_def` writes the inverse. A broken table is an error (hand-written file): the
message names the table.
"""
from __future__ import annotations

from ...i18n import t as _t
import hashlib
import json
from typing import Any

from ..model import CATEGORIES, ROLES, Axis, CalDef, DataType, TableDef
from ._common import (MAX_ADDRESS, MAX_AXIS, MAX_DEF_BYTES, MAX_TABLES, DefError, NameBook, Warnings, check_address,
                      check_dims, clip, parse_dtype, parse_float, parse_int, validate_scale)

FORMAT = "autocan-caldef"
VERSION = 1
_TABLE_KEYS = {"name", "address", "rows", "cols", "dtype", "big_endian", "scale", "unit", "description", "category", "role",
               "column_major", "phys_min", "phys_max", "id", "x_axis", "y_axis"}
_AXIS_KEYS = {"name", "unit", "address", "count", "dtype", "big_endian", "scale", "values"}


def _bool(v: Any, what: str) -> bool:
    if isinstance(v, bool):
        return v
    raise DefError(_t("{what} moet true of false zijn.", what=what))


def _axis(raw: Any, tname: str, which: str, dflt: dict, base: int, w: Warnings) -> Axis:
    if not isinstance(raw, dict):
        raise DefError(_t("Tabel '{tname}': {which} moet een object zijn.", tname=tname, which=which))
    for k in raw:
        if k not in _AXIS_KEYS:
            w.add(f"Onbekend veld '{k}' in {which} van '{tname}' genegeerd.")
    dtype = parse_dtype(raw.get("dtype", dflt.get("dtype", "u16")))
    big = _bool(raw.get("big_endian", dflt.get("big_endian", True)), "big_endian")
    scale = str(raw.get("scale", dflt.get("scale", "X")))
    msg = validate_scale(scale, dtype)
    if msg:
        raise DefError(_t("Tabel '{tname}', {which}: {msg}", tname=tname, which=which, msg=msg))
    name = clip(str(raw.get("name", which)), 120)
    unit = clip(str(raw.get("unit", "")), 40)
    if raw.get("address") is None:
        vals = raw.get("values")
        if not isinstance(vals, list) or not vals or len(vals) > MAX_AXIS:
            raise DefError(_t("Tabel '{tname}', {which}: geef een adres of een lijst 'values'.", tname=tname, which=which))
        fixed = [parse_float(v, f"asewaarde in {which}") for v in vals]
        return Axis(name=name, unit=unit, address=None, count=len(fixed), dtype=dtype, big_endian=big, scale=scale, values=fixed)
    addr = check_address(parse_int(raw["address"], f"adres van {which}"), f"{which} van '{tname}'") - base
    if addr < 0:
        raise DefError(_t("Tabel '{tname}', {which}: adres ligt onder base_address.", tname=tname, which=which))
    count = parse_int(raw.get("count", 1), f"count van {which}")
    if not 1 <= count <= MAX_AXIS:
        raise DefError(_t("Tabel '{tname}', {which}: ongeldig aantal punten ({count}).", tname=tname, which=which, count=count))
    return Axis(name=name, unit=unit, address=addr, count=count, dtype=dtype, big_endian=big, scale=scale, values=None)


def parse_json_def(data: bytes, name_hint: str = "") -> CalDef:
    if len(data) > MAX_DEF_BYTES:
        raise DefError(_t("Het bestand is te groot (maximaal {v} MB).", v=MAX_DEF_BYTES // (1024 * 1024)))
    try:
        doc = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise DefError(_t("Het JSON-bestand is ongeldig (geen geldige UTF-8 JSON).")) from None
    if not isinstance(doc, dict):
        raise DefError(_t("Het JSON-bestand moet een object zijn."))
    if doc.get("format") != FORMAT:
        raise DefError(_t("Dit JSON-bestand is geen AutoCAN-definitie (verwacht \"format\": \"{FORMAT}\").", FORMAT=FORMAT))
    if doc.get("version") != VERSION:
        raise DefError(_t("Versie {v} van de definitie wordt niet ondersteund (alleen {VERSION}).", v=repr(doc.get('version')), VERSION=VERSION))
    w = Warnings()
    base = parse_int(doc.get("base_address", 0), "base_address")
    check_address(base, "base_address")
    dflt = doc.get("defaults", {})
    if not isinstance(dflt, dict):
        raise DefError(_t("'defaults' moet een object zijn."))
    raw_tables = doc.get("tables")
    if not isinstance(raw_tables, list):
        raise DefError(_t("'tables' moet een lijst zijn."))
    if len(raw_tables) > MAX_TABLES:
        raise DefError(_t("Te veel kaarten in de definitie."))
    ecu = doc.get("ecu_match", {})
    if not isinstance(ecu, dict) or any(not isinstance(k, str) or not isinstance(v, (str, int, float)) for k, v in ecu.items()):
        raise DefError(_t("'ecu_match' moet een object met tekstwaarden zijn."))
    names = NameBook(w)
    tables: list[TableDef] = []
    for i, rt in enumerate(raw_tables):
        if not isinstance(rt, dict) or not rt.get("name"):
            raise DefError(_t("Kaart nummer {v}: een object met een 'name' is verplicht.", v=i + 1))
        tname = clip(str(rt["name"]), 120)
        for k in rt:
            if k not in _TABLE_KEYS:
                w.add(f"Onbekend veld '{k}' in '{tname}' genegeerd.")
        if "address" not in rt:
            raise DefError(_t("Kaart '{tname}': 'address' ontbreekt.", tname=tname))
        dtype = parse_dtype(rt.get("dtype", dflt.get("dtype", "u16")))
        big = _bool(rt.get("big_endian", dflt.get("big_endian", True)), "big_endian")
        scale = str(rt.get("scale", dflt.get("scale", "X")))
        msg = validate_scale(scale, dtype)
        if msg:
            raise DefError(_t("Kaart '{tname}': {msg}", tname=tname, msg=msg))
        rows, cols = parse_int(rt.get("rows", 1), "rows"), parse_int(rt.get("cols", 1), "cols")
        check_dims(rows, cols, f"'{tname}'")
        addr = check_address(parse_int(rt["address"], f"adres van '{tname}'"), f"'{tname}'") - base
        if addr < 0:
            raise DefError(_t("Kaart '{tname}': adres ligt onder base_address.", tname=tname))
        role = rt.get("role")
        if role is not None and role not in ROLES:
            raise DefError(_t("Kaart '{tname}': onbekende rol {role}.", tname=tname, role=repr(role)))
        cat = rt.get("category", "overig")
        if cat not in CATEGORIES:
            w.add(f"Onbekende categorie {str(cat)[:30]!r} bij '{tname}'; 'overig' gebruikt.")
            cat = "overig"
        pmin = parse_float(rt["phys_min"], "phys_min") if rt.get("phys_min") is not None else None
        pmax = parse_float(rt["phys_max"], "phys_max") if rt.get("phys_max") is not None else None
        if pmin is not None and pmax is not None and pmin > pmax:
            raise DefError(_t("Kaart '{tname}': phys_min is groter dan phys_max.", tname=tname))
        xa = _axis(rt["x_axis"], tname, "x_axis", dflt, base, w) if rt.get("x_axis") is not None else None
        ya = _axis(rt["y_axis"], tname, "y_axis", dflt, base, w) if rt.get("y_axis") is not None else None
        if xa is not None and xa.count != cols:
            raise DefError(_t("Kaart '{tname}': x_axis heeft {count} punten maar cols is {cols}.", tname=tname, count=xa.count, cols=cols))
        if ya is not None and ya.count != rows:
            raise DefError(_t("Kaart '{tname}': y_axis heeft {count} punten maar rows is {rows}.", tname=tname, count=ya.count, rows=rows))
        tables.append(TableDef(
            name=names.unique(tname), address=addr, rows=rows, cols=cols, dtype=dtype, big_endian=big, scale=scale,
            unit=clip(str(rt.get("unit", "")), 40), description=clip(str(rt.get("description", ""))), category=cat, role=role,
            x_axis=xa, y_axis=ya, column_major=_bool(rt.get("column_major", False), "column_major"),
            phys_min=pmin, phys_max=pmax, source_id=clip(str(rt.get("id", "")), 120)))
    size = doc.get("image_size")
    return CalDef(
        id=hashlib.sha256(data).hexdigest(), name=clip(str(doc.get("name") or name_hint or "AutoCAN-definitie"), 160),
        fmt="json", tables=tables, base_address=base,
        image_size=parse_int(size, "image_size") if size is not None else None,
        family=clip(str(doc["family"]), 60) if doc.get("family") else None,
        ecu_match={str(k): str(v) for k, v in ecu.items()}, warnings=w.result())


def _axis_json(ax: Axis, base: int) -> dict:
    out: dict = {"name": ax.name, "unit": ax.unit, "dtype": ax.dtype.value, "big_endian": ax.big_endian, "scale": ax.scale}
    if ax.address is None:
        out["values"] = list(ax.values or [])
    else:
        out["address"] = ax.address + base
        out["count"] = ax.count
    return out


def to_json_def(d: CalDef) -> bytes:
    """Serialise a CalDef (any source format) as an AutoCAN JSON definition (round-trips through parse_json_def)."""
    base = d.base_address
    tables = []
    for t in d.tables:
        j: dict = {"name": t.name, "address": t.address + base, "rows": t.rows, "cols": t.cols, "dtype": t.dtype.value,
                   "big_endian": t.big_endian, "scale": t.scale, "unit": t.unit, "description": t.description,
                   "category": t.category, "role": t.role, "column_major": t.column_major, "id": t.source_id}
        if t.phys_min is not None:
            j["phys_min"] = t.phys_min
        if t.phys_max is not None:
            j["phys_max"] = t.phys_max
        if t.x_axis is not None:
            j["x_axis"] = _axis_json(t.x_axis, base)
        if t.y_axis is not None:
            j["y_axis"] = _axis_json(t.y_axis, base)
        tables.append(j)
    doc = {"format": FORMAT, "version": VERSION, "name": d.name, "family": d.family, "base_address": base,
           "image_size": d.image_size, "ecu_match": d.ecu_match, "tables": tables}
    return json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8")
