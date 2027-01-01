"""Message descriptions that are not a DBC (LDF, FIBEX, EDS/DCF, NMEA 2000) in the one form the rest of AutoCAN already knows: cantools
messages. The DBC manager keeps them next to the DBC files, so the monitor, the graphs and a recording show their values by themselves.

`kind` says on which bus the ids live: "can", "lin", "flexray", "canopen" (PDO) or "n2k" (boats). Ids of LIN and FlexRay never mix with CAN.
"""
from __future__ import annotations

import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ...i18n import t as _t

MAX_MESSAGES = 20_000
SUFFIXES = (".ldf", ".eds", ".dcf", ".fibex", ".xml")


@dataclass
class Described:
    """What cantools calls a database: `messages`. Plus what only some kinds have."""
    kind: str
    messages: list
    left_out: list[str] = field(default_factory=list)
    slots: dict[int, list[tuple[int, int, Any]]] = field(default_factory=dict)        # flexray: slot -> [(first cycle, every, message)]
    decoder: Callable[..., tuple[str, list[dict]] | None] | None = None               # n2k: values cantools cannot hold (text, dates)
    any_node: bool = False                                                            # canopen: an EDS fits every node with the standard ids
    objects: dict = field(default_factory=dict)                                       # canopen: (index, sub) -> (name, data type, value)


def signal(name: str, start: int, length: int, *, big: bool = False, signed: bool = False, factor: float = 1, offset: float = 0,
           unit: str = "", choices: dict[int, str] | None = None, floating: bool = False) -> Any:
    from cantools.database.can import Signal
    from cantools.database.conversion import BaseConversion
    whole = lambda v: int(v) if float(v).is_integer() else float(v)          # noqa: E731 - a whole scale keeps whole values
    return Signal(name=name, start=start, length=length, byte_order="big_endian" if big else "little_endian", is_signed=signed, unit=unit or None,
                  conversion=BaseConversion.factory(scale=whole(factor), offset=whole(offset), choices=choices or None, is_float=floating))


def message(ident: int, name: str, length: int, signals: list, *, extended: bool = False) -> Any:
    from cantools.database.can import Message
    return Message(frame_id=ident, name=name, length=length, signals=signals, is_extended_frame=extended, is_fd=length > 8, strict=False)


def text_of(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def parse(data: bytes, suffix: str, node: int | None = None) -> Described:
    """The messages of a file; runs in a worker thread. `node` = CANopen node number chosen by the user."""
    from . import canopen, fibex, ldf
    suffix = suffix.lower()
    if suffix == ".ldf":
        out = ldf.parse(text_of(data))
    elif suffix in (".eds", ".dcf"):
        out = canopen.parse_eds(text_of(data), node)
    else:
        out = fibex.parse(data)
    if not out.messages and not out.objects:
        raise BadRequest(_t("In dit bestand staat geen enkel bericht dat AutoCAN kan gebruiken."))
    if len(out.messages) > MAX_MESSAGES:
        raise BadRequest(_t("In dit bestand staan te veel berichten."))
    return out


def parse_file(path: Path, node: int | None = None) -> Described:
    return parse(Path(path).read_bytes(), Path(path).suffix, node)


# ---- the loaded descriptions, for decoders that have no session at hand (a recording, a conversation) -------------------------------
_active: Callable[[], Any] = lambda: None


def set_active(manager: Any) -> None:
    global _active
    _active = weakref.ref(manager)


def manager() -> Any:
    """The DBC manager that is in use, or None."""
    return _active()


def decode(kind: str, ident: int, data: bytes, cycle: int | None = None) -> tuple[str, list[dict]] | None:
    """(message name, [{name, value, unit, text}]) with the files the user loaded, or None when nothing describes this id."""
    m = manager()
    return m.decode(ident, False, data, kind=kind, cycle=cycle) if m is not None else None


from ...session.errors import BadRequest  # noqa: E402 - last on purpose: loading the session loads this module again, and by then it is complete
