"""A loaded CAN description as DBC, KCD or SYM, for people who work with other tools.

Written by cantools (already a dependency) and read back: a message that would come out different is left out and named, never
written wrong. The same rule as session/dbcconvert.py has for the other direction, and the same comparison.
"""
from __future__ import annotations

from typing import Any

from ...i18n import t as _t
from ...session.dbcconvert import _shape
from ...session.errors import BadRequest

FORMATS = ("dbc", "kcd", "sym")


def write(db: Any, fmt: str) -> tuple[bytes, list[str]]:
    """(the file, names of messages this format cannot hold)."""
    from cantools import database                    # local import: keeps startup fast
    from cantools.database.can import Database
    if fmt not in FORMATS:
        raise BadRequest(_t("Kies als formaat dbc, kcd of sym."))
    code = "cp1252" if fmt != "kcd" else "utf-8"

    def make(messages: list) -> tuple[str, dict]:
        made = Database(messages=messages, nodes=list(getattr(db, "nodes", [])), version=getattr(db, "version", None) or "", strict=False)
        text = {"dbc": made.as_dbc_string, "kcd": made.as_kcd_string, "sym": made.as_sym_string}[fmt]()
        back = database.load_string(text.encode(code, "replace").decode(code), database_format=fmt, strict=False)
        return text, {(m.frame_id, bool(m.is_extended_frame)): m for m in back.messages}

    def same(m: Any, back: dict) -> bool:
        other = back.get((m.frame_id, bool(m.is_extended_frame)))
        return other is not None and _shape(other) == _shape(m)

    messages = [m for m in db.messages if not getattr(m, "is_container", False)]
    try:
        text, back = make(messages)
        good = [m for m in messages if same(m, back)]
    except Exception:  # noqa: BLE001 - one odd message must not cost the whole file: then each message is tried alone
        text, good = "", []
        for m in messages:
            try:
                if same(m, make([m])[1]):
                    good.append(m)
            except Exception:  # noqa: BLE001
                continue
    if not good:
        raise BadRequest(_t("Geen enkel bericht uit deze beschrijving past in dit formaat."))
    if len(good) < len(messages) or not text:
        text, _back = make(good)
    keep = {id(m) for m in good}
    return text.encode(code, "replace"), [m.name for m in db.messages if id(m) not in keep]
