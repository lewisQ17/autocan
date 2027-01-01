"""Reads one value of a CANopen node (SDO upload), when the human asks. There is no function here that writes one."""
from __future__ import annotations

from typing import Any

from ...core.model import NoData, Unsupported
from ...i18n import t as _t
from . import canopen, described
from .link import Link

MAX_BYTES = 8192


async def upload(session: Any, bus: int, node: int, index: int, sub: int) -> dict:
    link = Link(session, bus, canopen.SDO_ASK + node, canopen.SDO_ANSWER + node)
    place = index.to_bytes(2, "little") + bytes([sub])

    async def ask(data: bytes, what: Any) -> bytes:
        d = await link.ask(data, lambda d: len(d) == 8 and (what(d) or d[0] == 0x80))
        if d[0] == 0x80:
            raise Unsupported(_t("Het toestel weigert: {why}.", why=canopen.abort_text(int.from_bytes(d[4:8], "little"))))
        return d
    await link.open()
    try:
        d = await ask(b"\x40" + place + bytes(4), lambda d: d[0] >> 5 == 2 and d[1:4] == place)
        if d[0] & 2:
            raw = d[4:8 - (d[0] >> 2 & 3) if d[0] & 1 else 8]
        else:
            raw, toggle = b"", 0
            while True:
                d = await ask(bytes([0x60 | toggle << 4]) + bytes(7), lambda d, t=toggle: d[0] >> 5 == 0 and d[0] >> 4 & 1 == t)
                raw += d[1:8 - (d[0] >> 1 & 7)]
                if d[0] & 1:
                    break
                if len(raw) > MAX_BYTES:
                    raise NoData(_t("Dit antwoord is te lang."))
                toggle ^= 1
    finally:
        link.close()
    objects = canopen.any_objects(described.manager())
    kind = (objects.get((index, sub)) or ("", 0))[1]
    return {"node": node, "index": index, "sub": sub, "name": canopen.object_name(index, sub, objects), "text": canopen.value_text(raw, kind),
            "data": raw.hex()}
