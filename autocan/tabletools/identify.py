"""Which stored definition belongs to an image, by the internal identification inside the image.

A definition may name an id string at an address (RomRaider/ECUFlash internalidaddress + internalidstring) or a software/
hardware version. Only what is really found in the bytes counts; nothing is guessed from a file name or a size.
"""
from __future__ import annotations

import re

_HEXSTR = re.compile(r"0[xX]((?:[0-9a-fA-F]{2}){2,32})")
MIN_TEXT = 5


def match_one(data: bytes, ecu_match: dict, image_size: int | None) -> tuple[str, str] | None:
    """(how, found text): how = "id" (at the stated address) or "versie" (version text somewhere in the image)."""
    if image_size and image_size != len(data):
        return None
    want = str(ecu_match.get("internalidstring") or "").strip()
    if want:
        hexm = _HEXSTR.fullmatch(want)
        needle = bytes.fromhex(hexm.group(1)) if hexm else want.encode("ascii", "ignore")
        addr = str(ecu_match.get("internalidaddress") or "").strip().lower().removeprefix("0x")
        if needle and re.fullmatch(r"[0-9a-f]{1,8}", addr):
            a = int(addr, 16)                       # hex by the convention of these files
            return ("id", want) if data[a:a + len(needle)] == needle else None
    for key in ("software", "hardware"):
        v = str(ecu_match.get(key) or "").strip()
        if len(v) >= MIN_TEXT and v.encode("ascii", "ignore") in data:
            return "versie", v
    return None


def matches(data: bytes, metas: list[dict]) -> list[dict]:
    """Stored definitions that fit this image, the surest first."""
    out = []
    for m in metas:
        hit = match_one(data, m.get("ecu_match") or {}, m.get("image_size"))
        if hit:
            out.append({"def": m["id"], "name": m.get("name"), "how": hit[0], "found": hit[1]})
    out.sort(key=lambda x: x["how"] != "id")
    return out
