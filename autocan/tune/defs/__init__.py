"""Calibration map definitions: XDF, A2L (subset), RomRaider/ECUFlash XML, AutoCAN JSON (docs/V4.md).

`load_def(data, filename)` sniffs the format from the content (the filename is only a hint for error texts) and returns a
CalDef whose addresses are image offsets. All parsers are hardened: size caps, no DOCTYPE/ENTITY in XML, no file access,
safe scaling expressions (tune/scaling.py). Unknown or unsafe tables are skipped with a Dutch warning, never guessed.
"""
from __future__ import annotations

from ...i18n import t as _t
import hashlib
import json
import os
import re

from ..model import CalDef
from . import a2l, csvlist, json_def, mappack, romraider, xdf
from ._common import MAX_DEF_BYTES, DefError, Node, parse_xml_safe
from .json_def import to_json_def

__all__ = ["load_def", "sniff_format", "DefError", "MAX_DEF_BYTES", "to_json_def", "rebase_def"]

_A2L_HINT = re.compile(rb"ASAP2_VERSION|/begin\s+(?:PROJECT|MODULE)", re.I)


def _is_text_xml(head: bytes) -> bool:
    h = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    return h[:1] == b"<" or h[:2] in (b"\xff\xfe", b"\xfe\xff")


def _mappack(data: bytes) -> list | None:
    """The maps of a shared JSON map list, or None when the file is something else (an own definition, broken JSON)."""
    if data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")[:1] not in (b"{", b"["):
        return None
    try:
        return mappack.list_of(json.loads(data.decode("utf-8-sig")))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None


def sniff_format(data: bytes, filename: str = "") -> str:
    """"xdf" | "a2l" | "romraider" | "json" | "mappack" | "csv"; DefError when none matches. Content decides, the extension only breaks ties."""
    head = data[:4096]
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    if len(data) <= MAX_DEF_BYTES and _mappack(data) is not None:
        return "mappack"
    if stripped[:1] == b"{":
        return "json"
    if _is_text_xml(head):
        root = parse_xml_safe(data)
        return _xml_kind(root)
    if csvlist.looks_like_csv_list(data):
        return "csv"
    if _A2L_HINT.search(data[:2_000_000]):
        return "a2l"
    ext = os.path.splitext(filename)[1].lower()
    if ext == ".a2l":
        return "a2l"
    raise DefError(_t("Het bestandsformaat is niet herkend (verwacht XDF, A2L, RomRaider/ECUFlash-XML of AutoCAN-JSON)."))


def _xml_kind(root: Node) -> str:
    if root.tag == "xdfformat":
        return "xdf"
    if root.tag in ("roms", "rom"):
        return "romraider"
    raise DefError(_t("Dit XML-bestand is geen bekende kaartdefinitie (XDF of RomRaider/ECUFlash)."))


def load_def(data: bytes, filename: str = "", *, base_address: int | None = None, big_endian: bool | None = None,
             rom_id: str | None = None) -> CalDef:
    """Parse a definition file.

    base_address: A2L only - ECU address of image offset 0 (subtracted from all addresses). For the other formats addresses
        are already image offsets (XDF BASEOFFSET is applied; JSON has its own base_address field).
    big_endian: A2L only - byte order when the file does not say.
    rom_id: RomRaider/ECUFlash only - xmlid of the rom to load when the file has several.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise DefError(_t("Geen bestandsinhoud ontvangen."))
    data = bytes(data)
    if not data.strip():
        raise DefError(_t("Het bestand is leeg."))
    if len(data) > MAX_DEF_BYTES:
        raise DefError(_t("Het bestand is te groot (maximaal {v} MB).", v=MAX_DEF_BYTES // (1024 * 1024)))
    stem = os.path.splitext(os.path.basename(filename or ""))[0][:80]
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    maps = _mappack(data)
    if maps is not None:
        d = mappack.parse_mappack(maps, data, stem)
    elif head[:1] == b"{":
        d = json_def.parse_json_def(data, stem)
    elif _is_text_xml(data[:4096]):
        root = parse_xml_safe(data)
        kind = _xml_kind(root)
        d = xdf.from_tree(root, data, stem) if kind == "xdf" else romraider.from_tree(root, data, stem, rom_id)
    elif csvlist.looks_like_csv_list(data):
        d = csvlist.parse_csv_list(data, stem)
    elif sniff_format(data, filename) == "a2l":
        d = a2l.parse_a2l(data, stem, base_address, big_endian)
    else:                                              # pragma: no cover - sniff_format raises first
        raise DefError(_t("Het bestandsformaat is niet herkend."))
    if base_address is not None and d.fmt != "a2l":
        d = rebase_def(d, base_address)
    from ..tables import mark_axes_editable
    mark_axes_editable(d.tables)
    return d


def rebase_def(d: CalDef, base: int) -> CalDef:
    """Return a copy with `base` subtracted from every address (tables that would go negative are dropped, with a warning)."""
    from dataclasses import replace
    from ._common import rebase_table
    if not isinstance(base, int) or isinstance(base, bool) or base < 0:
        raise DefError(_t("Het basisadres is ongeldig."))
    tables, warns = [], list(d.warnings)
    for t in d.tables:
        t2 = replace(t, x_axis=replace(t.x_axis) if t.x_axis else None, y_axis=replace(t.y_axis) if t.y_axis else None)
        if rebase_table(t2, base):
            tables.append(t2)
        else:
            warns.append(f"Kaart '{t.name}' ligt onder het basisadres en is weggelaten.")
    return replace(d, tables=tables, base_address=d.base_address + base, warnings=warns)
