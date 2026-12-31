"""The definition editor: the user's own definitions (stored as AutoCAN JSON through the normal definition store).

An edit writes a new definition file and removes the previous own one (unless an edited image was made with it). Safety:
tune/policy.py recognises forbidden tables by name, description and category, so renaming could hide one. Therefore a
table whose bytes overlap a forbidden table of the definition it came from keeps that forbidden category.
"""
from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from ..i18n import t as _t
from ..session.errors import BadRequest, NotFound
from ..tune.defs import DefError, to_json_def
from ..tune.defs.json_def import FORMAT, VERSION, parse_json_def
from ..tune.model import CalDef, TableDef
from ..tune.policy import classify
from ..tune.tables import axis_span, check_def_against_size, read_table, table_span
from . import store


def own_ids(mgr) -> list[str]:
    return [i for i in store.load(mgr.home, "own_defs", []) if isinstance(i, str)]


def spans(t: TableDef) -> list[tuple[int, int]]:
    out = []
    try:
        out.append(table_span(t))
    except ValueError:
        pass
    for ax in (t.x_axis, t.y_axis):
        s = axis_span(ax) if ax is not None else None
        if s:
            out.append(s)
    return out


def overlaps(a: list[tuple[int, int]], b: list[tuple[int, int]]) -> bool:
    return any(x < d and c < y for x, y in a for c, d in b)


def forbidden_spans(defs: list[CalDef]) -> list[tuple[int, int, str]]:
    """(start, end, forbidden category) of every forbidden table in these definitions."""
    out = []
    for d in defs:
        for t in d.tables:
            cat, why = classify(t)
            if why:
                out += [(a, b, cat) for a, b in spans(t)]
    return out


def keep_locked(tables: list[TableDef], sources: list[CalDef]) -> list[TableDef]:
    locked = forbidden_spans(sources)
    out = []
    for t in tables:
        cat, why = classify(t)
        if not why:
            cat = next((c for a, b, c in locked if overlaps(spans(t), [(a, b)])), None)
        out.append(replace(t, category=cat) if cat and cat.startswith("verboden_") else t)
    return out


def table_json(t: TableDef, base: int = 0) -> dict:
    cat, why = classify(t)
    doc = json.loads(to_json_def(CalDef(id="", name="x", fmt="json", tables=[t], base_address=base)))["tables"][0]
    return {**doc, "forbidden": why is not None, "forbidden_reason": why}


def _tables_from(raw: list[dict]) -> list[TableDef]:
    for t in raw:
        if not isinstance(t, dict):
            raise BadRequest(_t("Een tabel moet een object zijn."))
    doc = {"format": FORMAT, "version": VERSION, "name": "x", "tables": raw}
    try:
        d = parse_json_def(json.dumps(doc).encode("utf-8"))
    except (DefError, TypeError) as e:
        raise BadRequest(str(e)) from None
    if len(d.tables) != len(raw) or any(a.name != str(b.get("name", ""))[:120].strip() for a, b in zip(d.tables, raw)):
        raise BadRequest(_t("Elke tabel moet een eigen naam hebben."))
    return d.tables


def preview(img, raw: dict) -> dict:
    """The values a (not yet saved) table would show in this image."""
    t = _tables_from([raw])[0]
    notes = check_def_against_size([t], img.size)
    if notes:
        raise BadRequest(" ".join(notes))
    try:
        tv = read_table(img, t)
    except ValueError as e:
        raise BadRequest(str(e)) from None
    cat, why = classify(t)
    return {"values": tv.values, "raw": tv.raw, "x": tv.x, "y": tv.y, "unit": tv.unit, "category": cat,
            "forbidden_reason": why}


def save(mgr, name: str, tables: list[TableDef], *, size: int | None, ecu_match: dict, replaces: str | None = None) -> dict:
    name = store.clean(name, 100)
    if not name:
        raise BadRequest(_t("Geef de definitie een naam."))
    if size:
        notes = check_def_against_size(tables, size)
        if notes:
            raise BadRequest(" ".join(notes[:4]))
    match = {str(k)[:40]: store.clean(str(v), 120) for k, v in (ecu_match or {}).items() if str(v).strip()}
    data = to_json_def(CalDef(id="", name=name, fmt="json", tables=tables, image_size=size, ecu_match=match))
    meta = mgr.import_def(data, f"{name}.json")
    with store.LOCK:
        ids = own_ids(mgr)
        if replaces and replaces != meta["id"] and replaces in ids:
            move_notes(mgr, replaces, meta["id"])
            if replaces not in set(mgr._state.get("edited_def", {}).values()):
                mgr.defs.delete(replaces)
                ids.remove(replaces)
        if meta["id"] not in ids:
            ids.append(meta["id"])
        store.save(mgr.home, "own_defs", ids)
    return meta


def move_notes(mgr, old: str, new: str) -> None:
    lib = store.load(mgr.home, "library", {})
    notes = lib.get("tables", {})
    if old in notes:
        notes[new] = {**notes.get(new, {}), **notes.pop(old)}
        store.save(mgr.home, "library", lib)


def get_own(mgr, def_id: str) -> CalDef:
    if def_id not in own_ids(mgr):
        raise BadRequest(_t("Deze definitie is geïmporteerd. Maak eerst een kopie; de kopie kan je wijzigen."))
    return mgr.defs.get(def_id)


def copy_def(mgr, def_id: str, name: str = "") -> dict:
    d = mgr.defs.get(def_id)
    # carry base address offsets as image offsets; what is forbidden stays forbidden in the copy
    tables = keep_locked(d.tables, [d])
    return save(mgr, name or _t("{name} (kopie)", name=d.name), tables, size=d.image_size, ecu_match=d.ecu_match)


def upsert_table(mgr, def_id: str | None, raw: dict, *, replace_name: str | None, name: str, size: int,
                 ecu_match: dict | None = None) -> dict:
    """Add or change one table. def_id None starts a new definition (used by "make a table here")."""
    d = get_own(mgr, def_id) if def_id else None
    new = _tables_from([raw])[0]
    tables = list(d.tables) if d else []
    at = next((i for i, t in enumerate(tables) if t.name == (replace_name or new.name)), None)
    if replace_name and at is None:
        raise NotFound(_t("Deze tabel staat niet in de definitie."))
    if any(t.name == new.name and i != at for i, t in enumerate(tables)):
        raise BadRequest(_t("Er is al een tabel met deze naam."))
    if not replace_name and at is not None:
        raise BadRequest(_t("Er is al een tabel met deze naam."))
    # what overlaps a forbidden table of this definition (also the previous version of this table) stays forbidden
    new = keep_locked([new], [d] if d else [])[0]
    if at is None:
        tables.append(new)
    else:
        tables[at] = new
    return save(mgr, name or (d.name if d else _t("Eigen definitie")), tables, size=(d.image_size if d else None) or size,
                ecu_match=ecu_match if ecu_match is not None else (d.ecu_match if d else {}), replaces=def_id)


def delete_table(mgr, def_id: str, table: str) -> dict:
    d = get_own(mgr, def_id)
    victim = next((t for t in d.tables if t.name == table), None)
    if victim is None:
        raise NotFound(_t("Deze tabel staat niet in de definitie."))
    return save(mgr, d.name, [t for t in d.tables if t.name != table], size=d.image_size, ecu_match=d.ecu_match,
                replaces=def_id)


def delete_def(mgr, def_id: str) -> None:
    with store.LOCK:
        ids = own_ids(mgr)
        if def_id not in ids:
            raise BadRequest(_t("Alleen je eigen definities kan je hier verwijderen."))
        mgr.defs.delete(def_id)
        ids.remove(def_id)
        store.save(mgr.home, "own_defs", ids)


def read_def_bytes(mgr, def_id: str) -> tuple[dict, bytes, CalDef]:
    """(meta, file bytes, parsed) of a stored definition; defs.get() verifies the sha256 first."""
    d = mgr.defs.get(def_id)
    meta = mgr.defs.meta(def_id)
    return meta, (mgr.defs.dir / f"{def_id}.def").read_bytes(), d


