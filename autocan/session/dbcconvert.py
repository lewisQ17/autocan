"""Other description files for CAN signals (ARXML, KCD, SYM) turned into a DBC, once, while loading.

Everything after this (monitor, search, editor, sending) only knows DBC, so one conversion makes all of it work. Every message is
compared field by field after the conversion; one that would come out different is left out and named, never shown wrong.
"""
from __future__ import annotations

import re

from ..i18n import t as _t
from .errors import BadRequest

KINDS = {".arxml": "arxml", ".kcd": "kcd", ".sym": "sym"}
_ENTITY = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.I)


def _text(data: bytes, kind: str) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    if kind != "sym":
        return data.decode("utf-8-sig", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _shape(m) -> tuple:
    """What decides the value of every signal of a message."""
    def sig(s) -> tuple:
        choices = {int(k): str(v) for k, v in (s.choices or {}).items()}
        return (s.start, s.length, s.byte_order, bool(s.is_signed), bool(s.is_float), float(s.scale), float(s.offset), s.name,
                tuple(sorted(s.multiplexer_ids or ())), bool(s.is_multiplexer), s.multiplexer_signal, tuple(sorted(choices.items())))
    return m.frame_id, bool(m.is_extended_frame), m.length, tuple(sorted((sig(s) for s in m.signals), key=repr))


def to_dbc(data: bytes, suffix: str) -> tuple[bytes, list[str]]:
    """(the same description as a DBC file, names of messages that a DBC can not hold)."""
    from cantools import database                    # local import: keeps startup fast
    from cantools.database.can import Database
    kind = KINDS[suffix.lower()]
    if kind != "sym" and (_ENTITY.search(data) or data[:2] in (b"\xff\xfe", b"\xfe\xff") and _ENTITY.search(data.replace(b"\0", b""))):
        raise BadRequest(_t("Dit bestand bevat verwijzingen naar andere inhoud. Om veiligheidsredenen leest AutoCAN het niet."))
    db = database.load_string(_text(data, kind), database_format=kind, strict=False)

    def make(messages) -> tuple[str, dict]:
        text = Database(messages=messages, nodes=db.nodes, strict=False).as_dbc_string()
        made = database.load_string(text.encode("cp1252", errors="replace").decode("cp1252"), database_format="dbc", strict=False)
        return text, {(m.frame_id, bool(m.is_extended_frame)): m for m in made.messages}

    left_out, good = [], []
    plain = [m for m in db.messages if not getattr(m, "is_container", False)]
    left_out += [m.name for m in db.messages if getattr(m, "is_container", False)]
    try:
        _all, back = make(plain)
    except Exception:  # noqa: BLE001 - one odd message must not cost the whole file: then each message is tried alone below
        back = None
    for m in plain:
        key = (m.frame_id, bool(m.is_extended_frame))
        try:
            other = back.get(key) if back is not None else make([m])[1].get(key)
            same = other is not None and _shape(other) == _shape(m)
        except Exception:  # noqa: BLE001
            same = False
        (good.append(m) if same else left_out.append(m.name))
    if not good:
        raise BadRequest(_t("In dit bestand staat geen enkel bericht dat AutoCAN kan gebruiken."))
    text, _back = make(good)
    return text.encode("cp1252", errors="replace"), left_out
