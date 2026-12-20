"""Checksum plug-ins per ECU family (docs/V4.md, CAL).

Facts (docs/research/tune-ecu.md section 5): checksum and signature schemes are OEM-specific; for the Marelli MM10JA they
are unknown. AutoCAN therefore ships only two plug-ins:

- "sim": CRC32 over declared regions of the simulator ECU image (our own invention, matches sim/tune_ecu.py only).
- "none": a placeholder status for images without a checksum plug-in. It NEVER reports an image as verified, so a flash
  that requires a verified checksum stays refused (fail closed).

Real families: none. Users may register their own plug-ins at runtime (loaded by tune/plugins.py from the user plug-in
folder); nothing for a real ECU is shipped in this repository. v7: the owner may also save a checksum scheme he derived
from his own images (tune/owner_checksum.py, JSON, sha256-pinned, human-approved); it is added with register_owner().
"""
from __future__ import annotations

from ..i18n import t as _t
import threading
import zlib
from dataclasses import dataclass
from typing import Protocol, runtime_checkable


class ChecksumError(Exception):
    """Dutch message for the user."""


@runtime_checkable
class ChecksumPlugin(Protocol):
    name: str
    families: tuple[str, ...]
    verifies: bool          # False = this plug-in can never confirm an image (e.g. "none")
    description_nl: str

    def verify(self, data: bytes) -> bool: ...

    def fix(self, data: bytes) -> bytes: ...


@dataclass(frozen=True, slots=True)
class ChecksumRegion:
    """CRC32 (zlib/IEEE, big-endian stored) over data[start:end], stored at crc_at. Negative offsets count from the end."""
    start: int
    end: int
    crc_at: int

    def resolve(self, size: int) -> tuple[int, int, int]:
        start = self.start + size if self.start < 0 else self.start
        end = self.end + size if self.end < 0 else self.end
        at = self.crc_at + size if self.crc_at < 0 else self.crc_at
        if not (0 <= start < end <= size) or not (0 <= at and at + 4 <= size):
            raise ChecksumError(_t("Het beeld ({size} bytes) is te klein voor het checksumgebied {start}-{end}.", size=size, start=start, end=end))
        if start < at + 4 and at < end:
            raise ChecksumError(_t("Checksumgebied en checksumplaats overlappen (fout in de plug-in)."))
        return start, end, at


# Layout of the simulator ECU image (AutoCAN's own simulator, not a real ECU): one CRC32 over everything except the last
# four bytes, stored big-endian in the last four bytes. sim/tune_ecu.py must build its image with this layout.
SIM_REGIONS: tuple[ChecksumRegion, ...] = (ChecksumRegion(start=0, end=-4, crc_at=-4),)


def crc32_regions(data: bytes, regions: tuple[ChecksumRegion, ...]) -> list[tuple[int, int]]:
    """[(stored, computed)] per region."""
    out = []
    for r in regions:
        start, end, at = r.resolve(len(data))
        out.append((int.from_bytes(data[at:at + 4], "big"), zlib.crc32(data[start:end]) & 0xFFFFFFFF))
    return out


class SimCrc32Plugin:
    name = "sim"
    families: tuple[str, ...] = ("sim",)
    verifies = True
    description_nl = ("CRC32 over de gedeclareerde gebieden van het simulator-ECU-beeld. Alleen voor de simulator; "
                      "geen echte ECU gebruikt dit schema.")

    def __init__(self, regions: tuple[ChecksumRegion, ...] = SIM_REGIONS):
        self.regions = tuple(regions)

    def verify(self, data: bytes) -> bool:
        try:
            return all(s == c for s, c in crc32_regions(bytes(data), self.regions))
        except ChecksumError:
            return False

    def fix(self, data: bytes) -> bytes:
        buf = bytearray(data)
        for r in self.regions:
            start, end, at = r.resolve(len(buf))
            buf[at:at + 4] = (zlib.crc32(bytes(buf[start:end])) & 0xFFFFFFFF).to_bytes(4, "big")
        return bytes(buf)


class NoChecksumPlugin:
    """Status placeholder: no known checksum. verify() is always False so nothing is ever flashed on its word."""
    name = "none"
    families: tuple[str, ...] = ()
    verifies = False
    description_nl = ("Geen checksum-plug-in: AutoCAN kent het checksumschema van deze ECU niet en kan het beeld dus niet "
                      "controleren of corrigeren. Schrijven via AutoCAN blijft geweigerd; de tool die het beeld schrijft, "
                      "moet de checksum zelf corrigeren.")

    def verify(self, data: bytes) -> bool:
        return False

    def fix(self, data: bytes) -> bytes:
        raise ChecksumError(_t("Geen checksum-plug-in voor deze ECU: AutoCAN kan de checksum niet corrigeren."))


_LOCK = threading.Lock()
_REGISTRY: dict[str, ChecksumPlugin] = {}


def _valid(p: object) -> bool:
    return (isinstance(getattr(p, "name", None), str) and bool(p.name.strip())
            and isinstance(getattr(p, "families", None), (tuple, list))
            and all(isinstance(f, str) for f in p.families)
            and callable(getattr(p, "verify", None)) and callable(getattr(p, "fix", None)))


def register(plugin: ChecksumPlugin) -> None:
    """Add a plug-in. A name that is already registered is refused (a user plug-in cannot replace "sim" or "none")."""
    if not _valid(plugin):
        raise ChecksumError(_t("Ongeldige checksum-plug-in: naam, families, verify en fix zijn verplicht."))
    with _LOCK:
        if plugin.name in _REGISTRY:
            raise ChecksumError(_t("Er bestaat al een checksum-plug-in met de naam '{name}'.", name=plugin.name))
        _REGISTRY[plugin.name] = plugin


def register_owner(plugin: ChecksumPlugin) -> None:
    """Add or replace an owner checksum definition (tune/owner_checksum.py). It must carry `owner = True`. It may only
    replace another owner plug-in of the same name, and never serve a family that a non-owner plug-in already serves."""
    if not _valid(plugin) or getattr(plugin, "owner", False) is not True:
        raise ChecksumError(_t("Ongeldige eigen checksumdefinitie."))
    with _LOCK:
        cur = _REGISTRY.get(plugin.name)
        if cur is not None and getattr(cur, "owner", False) is not True:
            raise ChecksumError(_t("De naam '{name}' is al in gebruik door een ingebouwde checksum-plug-in.", name=plugin.name))
        for other in _REGISTRY.values():
            if other is cur:
                continue
            clash = set(other.families) & set(plugin.families)
            if clash:
                raise ChecksumError(_t("Voor familie '{v}' bestaat al een checksum-plug-in ('{name}').", v=sorted(clash)[0], name=other.name))
        _REGISTRY[plugin.name] = plugin


def unregister(name: str) -> None:
    """Remove a user plug-in (tests, plug-in reload). Built-ins stay."""
    if name in ("sim", "none"):
        raise ChecksumError(_t("De ingebouwde checksum-plug-ins kunnen niet verwijderd worden."))
    with _LOCK:
        _REGISTRY.pop(name, None)


def get(name: str) -> ChecksumPlugin | None:
    with _LOCK:
        return _REGISTRY.get(name)


def for_family(family: str | None) -> ChecksumPlugin | None:
    """The plug-in that declares this family, or None (unknown family = no plug-in; "none" is never returned here)."""
    if not family:
        return None
    with _LOCK:
        for p in _REGISTRY.values():
            if family in p.families:
                return p
    return None


def output_spans(family: str | None, size: int) -> list[tuple[int, int]]:
    """Byte ranges [start, end) that the family's checksum plug-in itself rewrites in fix(): the stored checksum bytes. A
    plug-in declares them with `regions` (ChecksumRegion list) or `output_spans(size)`. Anything else = none, so a changed
    byte outside the edited tables is never excused as "just the checksum"."""
    p = for_family(family)
    if p is None or not getattr(p, "verifies", True):
        return []
    try:
        fn = getattr(p, "output_spans", None)
        if callable(fn):
            return [(int(a), int(b)) for a, b in fn(size)]
        return [(at, at + 4) for _s, _e, at in (r.resolve(size) for r in getattr(p, "regions", ()))]
    except Exception:  # noqa: BLE001 - a user plug-in must never crash the caller; no excuse granted
        return []


def plugins() -> list[dict]:
    with _LOCK:
        return [{"name": p.name, "families": list(p.families), "verifies": bool(getattr(p, "verifies", True)),
                 "description": getattr(p, "description_nl", "")} for p in _REGISTRY.values()]


def status(data: bytes, family: str | None) -> dict:
    """Checksum status for the export manifest / flash preflight. ok is True only when a verifying plug-in confirmed it."""
    p = for_family(family)
    if p is None:
        none = _REGISTRY["none"]
        return {"plugin": "none", "ok": False, "text": none.description_nl}
    if not getattr(p, "verifies", True):
        return {"plugin": p.name, "ok": False, "text": getattr(p, "description_nl", "")}
    try:
        ok = bool(p.verify(bytes(data)))
    except Exception as e:  # a user plug-in must never crash the caller; treat as not verified
        return {"plugin": p.name, "ok": False, "text": f"De checksum-plug-in '{p.name}' faalde: {e}"}
    return {"plugin": p.name, "ok": ok,
            "text": "Checksum klopt." if ok else "Checksum klopt niet: corrigeer hem vóór het schrijven."}


register(SimCrc32Plugin())
register(NoChecksumPlugin())
