"""CSV map list reader: one table per line, the columns written by export.write_csv. Only `name` and `address` are required;
rows/cols default to 1, the type to u16 big-endian, the formula to X. Separator `,` or `;`. A broken line is an error that
names the line (a hand-made file: nothing is skipped silently). Addresses are image offsets (decimal or 0x hex).
"""
from __future__ import annotations

import csv
import io
import json

from ...i18n import t as _t
from ..model import CalDef
from ._common import MAX_TABLES, DefError
from .json_def import FORMAT, VERSION, parse_json_def

MAX_CSV_BYTES = 4 * 1024 * 1024


def _header(data: bytes) -> tuple[list[str], str]:
    line = data[:4096].decode("utf-8-sig", "replace").split("\n", 1)[0].strip()
    sep = ";" if line.count(";") > line.count(",") else ","
    return [h.strip().strip('"').lower() for h in line.split(sep)], sep


def looks_like_csv_list(data: bytes) -> bool:
    head, _ = _header(data)
    return "name" in head and "address" in head


def _unquote(s: str) -> str:
    return s[1:] if s[:1] == "'" and s[1:2] in ("=", "+", "-", "@", "\t") else s


def _axis(r: dict, p: str) -> dict | None:
    vals, addr = r.get(f"{p}_values", ""), r.get(f"{p}_address", "")
    if not vals and not addr:
        return None
    out = {"name": _unquote(r.get(f"{p}_name", "")) or p, "unit": _unquote(r.get(f"{p}_unit", ""))}
    if not addr:
        out["values"] = vals.split()
        return out
    out.update(address=addr, count=r.get(f"{p}_count") or 1, dtype=r.get(f"{p}_type") or "u16",
               big_endian=(r.get(f"{p}_endian") or "big").lower() != "little", scale=_unquote(r.get(f"{p}_scale", "")) or "X")
    return out


def parse_csv_list(data: bytes, name_hint: str = "") -> CalDef:
    if len(data) > MAX_CSV_BYTES:
        raise DefError(_t("Het bestand is te groot (maximaal {v} MB).", v=MAX_CSV_BYTES // (1024 * 1024)))
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("iso-8859-1")
    head, sep = _header(data)
    rows = csv.reader(io.StringIO(text), delimiter=sep)
    next(rows, None)
    tables = []
    try:
        for row in rows:
            if not any(c.strip() for c in row):
                continue
            if len(tables) >= MAX_TABLES:
                raise DefError(_t("Te veel kaarten in de definitie."))
            r = {k: v.strip() for k, v in zip(head, row)}
            t = {"name": _unquote(r.get("name", "")), "address": r.get("address") or None, "rows": r.get("rows") or 1,
                 "cols": r.get("cols") or 1, "dtype": r.get("type") or "u16",
                 "big_endian": (r.get("endian") or "big").lower() != "little", "scale": _unquote(r.get("scale", "")) or "X",
                 "unit": _unquote(r.get("unit", "")), "category": r.get("category") or "overig", "role": r.get("role") or None,
                 "description": _unquote(r.get("description", "")), "column_major": r.get("column_major") in ("1", "true"),
                 "phys_min": r.get("min") or None, "phys_max": r.get("max") or None}
            for p in ("x", "y"):
                ax = _axis(r, p)
                if ax is not None:
                    t[f"{p}_axis"] = ax
            if not t["name"] or t["address"] is None:
                raise DefError(_t("Regel {n}: naam en adres zijn verplicht.", n=rows.line_num))
            tables.append(t)
    except csv.Error:
        raise DefError(_t("Dit CSV-bestand is niet te lezen.")) from None
    if not tables:
        raise DefError(_t("Dit CSV-bestand bevat geen tabellen."))
    doc = {"format": FORMAT, "version": VERSION, "name": name_hint or "CSV", "tables": tables}
    d = parse_json_def(json.dumps(doc).encode("utf-8"), name_hint)
    d.fmt = "csv"
    return d
