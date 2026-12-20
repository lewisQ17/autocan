"""Owner checksum definitions (docs/V7.md, owner policy 2026-12-20).

The owner confirms a hypothesis from tune/checksum_find.py on his own images and saves it as a checksum definition for
his ECU family. A definition is plain JSON (no code): algorithm, data range, where the value is stored, byte order and
transform, per region. It lives in <home>/tune/checksums/<name>.json.

Trust path (same idea as tune/plugins.py):
- define() checks every region against every image the owner gave; a region that does not match is refused, and a stored
  value inside a block that looks like a signature is refused ("handtekening: kan niet nagemaakt worden").
- save() is human-only: is_human must be exactly True (UI token + human request, decided by the caller). Agents, MCP and
  scripts may only propose; they never save.
- load_all() registers only files whose sha256 the human approved ({file: sha256}); a changed file is not loaded.
- The registered plug-in is used by the existing checksum pipeline (status, report, fix). Correcting an image goes through
  the existing human-only routes (tune/pro/checksums_routes.py, the tune manager); it always produces a NEW image.
Nothing here has been tested on a real car or ECU.
"""
from __future__ import annotations

from ..i18n import t as _t
import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Iterable

from . import checksum as ck
from . import checksum_find as cf
from .checksum import ChecksumError

log = logging.getLogger("autocan.tune.owner_checksum")

FORMAT = "autocan-eigen-checksum"
VERSION = 1
DIR = ("tune", "checksums")
PREFIX = "eigen-"
MAX_REGIONS = 64
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_FAMILY = re.compile(r"^[A-Za-z0-9_*.-]{1,64}$")


def checksum_dir(home: Path) -> Path:
    return Path(home).joinpath(*DIR)


def _int(v: Any, what: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise ChecksumError(_t("{what} moet een geheel getal zijn.", what=what))
    return v


def _region(h: Any, size: int) -> dict:
    if not isinstance(h, dict):
        raise ChecksumError(_t("Een gebied moet een object zijn."))
    algo = h.get("algorithm")
    if not isinstance(algo, str):
        raise ChecksumError(_t("Elk gebied heeft een algoritme nodig."))
    bits = cf.bits_of(algo)                       # unknown algorithm -> ChecksumError
    width = bits // 8
    start, end, at = _int(h.get("start"), "Begin"), _int(h.get("end"), "Einde"), _int(h.get("store_at"), "Plaats")
    order = h.get("order", "be")
    transform = h.get("transform", "none")
    if order not in ("be", "le"):
        raise ChecksumError(_t("Bytevolgorde moet 'be' of 'le' zijn."))
    if transform not in cf.transforms_of(algo):
        raise ChecksumError(_t("Bewerking '{transform}' past niet bij {algo}.", transform=transform, algo=algo))
    if not (0 <= start < end <= size) or end - start < cf.MIN_LEN:
        raise ChecksumError(_t("Gebied 0x{start}-0x{end} ligt niet binnen het beeld.", start=format(start, "X"), end=format(end, "X")))
    if (end - start) % cf.unit_of(algo):
        raise ChecksumError(_t("De lengte van het gebied past niet bij de woordgrootte van de som."))
    if not (0 <= at and at + width <= size) or (at < end and start < at + width):
        raise ChecksumError(_t("De checksumplaats 0x{at} ligt buiten het beeld of binnen zijn eigen gebied.", at=format(at, "X")))
    return {"algorithm": algo, "start": start, "end": end, "store_at": at, "width": width, "order": order,
            "transform": transform}


def _validate_regions(raw: Any, size: int) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise ChecksumError(_t("Geef minstens één bevestigd gebied."))
    if len(raw) > MAX_REGIONS:
        raise ChecksumError(_t("Te veel gebieden (maximaal {MAX_REGIONS}).", MAX_REGIONS=MAX_REGIONS))
    regions = [_region(h, size) for h in raw]
    seen: list[tuple[int, int]] = []
    for r in regions:
        span = (r["store_at"], r["store_at"] + r["width"])
        if any(a < span[1] and span[0] < b for a, b in seen):
            raise ChecksumError(_t("Twee gebieden schrijven op dezelfde plaats (0x{v}).", v=format(span[0], "X")))
        seen.append(span)
    return regions


def _stored(data: bytes, r: dict) -> int:
    return int.from_bytes(data[r["store_at"]:r["store_at"] + r["width"]], "big" if r["order"] == "be" else "little")


def _computed(data: bytes, r: dict) -> int:
    v = cf.compute(r["algorithm"], data[r["start"]:r["end"]])
    return cf.apply_transform(v, r["transform"], r["width"] * 8)


def _refuse_signature(data: bytes, regions: list[dict]) -> None:
    sigs = cf.signature_candidates(data)
    for r in regions:
        if any(r["store_at"] < e and s < r["store_at"] + r["width"] for s, e in sigs):
            raise ChecksumError(_t("De checksumplaats 0x{v} ligt in een blok dat op een handtekening lijkt: handtekening: kan niet nagemaakt worden.", v=format(r['store_at'], "X")))


def _check_family(family: Any) -> str:
    if not isinstance(family, str) or not _FAMILY.match(family):
        raise ChecksumError(_t("Ongeldige familienaam."))
    cur = ck.for_family(family)
    if cur is not None and getattr(cur, "owner", False) is not True:
        raise ChecksumError(_t("Voor familie '{family}' bestaat al een ingebouwde checksum-plug-in ('{name}').", family=family, name=cur.name))
    return family


def _check_name(name: Any) -> str:
    if not isinstance(name, str) or not _NAME.match(name):
        raise ChecksumError(_t("Ongeldige naam: kleine letters, cijfers, '-' en '_', maximaal 48 tekens."))
    return name


def define(hypotheses: Iterable[dict], *, family: str, name: str, images: Iterable[bytes], note: str = "") -> dict:
    """A definition (dict) from confirmed hypotheses, checked against every image. Read-only; saves nothing."""
    name = _check_name(name)
    family = _check_family(family)
    imgs = [bytes(x) for x in images or []]
    if not imgs:
        raise ChecksumError(_t("Geef minstens één eigen beeld om de definitie te controleren."))
    size = len(imgs[0])
    if any(len(x) != size for x in imgs):
        raise ChecksumError(_t("Alle beelden moeten even groot zijn."))
    regions = _validate_regions(list(hypotheses or []), size)
    for img in imgs:
        _refuse_signature(img, regions)
    independent = None
    for r in regions:
        vals = set()
        for i, img in enumerate(imgs, 1):
            stored, comp = _stored(img, r), _computed(img, r)
            if stored != comp:
                raise ChecksumError(_t("Gebied 0x{v}-0x{v2} klopt niet in beeld {i} (opgeslagen 0x{stored}, berekend 0x{comp}).", v=format(r['start'], "X"), v2=format(r['end'], "X"), i=i, stored=format(stored, "X"), comp=format(comp, "X")))
            vals.add(stored)
        independent = len(vals) if independent is None else min(independent, len(vals))
    return {"format": FORMAT, "version": VERSION, "name": name, "family": family, "image_size": size,
            "regions": regions, "evidence": {"images": len(imgs), "independent": independent or 0},
            "note": str(note)[:500], "created": int(time.time()),
            "warning": "Eigen afleiding uit eigen beelden. Niet getest op een echte auto."}


def _parse(defn: Any) -> dict:
    if not isinstance(defn, dict) or defn.get("format") != FORMAT or defn.get("version") != VERSION:
        raise ChecksumError(_t("Geen geldige eigen checksumdefinitie."))
    size = _int(defn.get("image_size"), "Beeldgrootte")
    if not 0 < size <= cf.MAX_SIZE:
        raise ChecksumError(_t("Ongeldige beeldgrootte."))
    return {**defn, "name": _check_name(defn.get("name")), "family": _check_family(defn.get("family")),
            "image_size": size, "regions": _validate_regions(defn.get("regions"), size)}


def save(home: Path, defn: dict, *, is_human: Any) -> dict:
    """Write the definition as JSON. Human-only. Returns {file, sha256}: the caller pins that sha256 as approved."""
    if is_human is not True:
        raise ChecksumError(_t("Alleen een mens in de app mag een eigen checksumdefinitie bewaren; een agent mag ze alleen voorstellen."))
    d = _parse(defn)
    data = (json.dumps(d, indent=2, sort_keys=True) + "\n").encode()
    folder = checksum_dir(home)
    folder.mkdir(parents=True, exist_ok=True)
    fname = f"{d['name']}.json"
    tmp = folder / f".{fname}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, folder / fname)
    digest = hashlib.sha256(data).hexdigest()
    log.info("tune: eigen checksumdefinitie %s bewaard (sha256 %s)", fname, digest)
    return {"file": fname, "sha256": digest}


class OwnerChecksumPlugin:
    """Checksum plug-in built from an owner definition. Fix rewrites only the stored values (output_spans)."""
    owner = True
    verifies = True

    def __init__(self, d: dict):
        self.name = PREFIX + d["name"]
        self.families: tuple[str, ...] = (d["family"],)
        self.image_size = d["image_size"]
        self.owner_regions: tuple[dict, ...] = tuple(d["regions"])
        self.description_nl = ("Eigen checksumdefinitie, afgeleid uit eigen beelden "
                               f"({len(self.owner_regions)} gebied(en)). Niet getest op een echte auto.")

    def _size_ok(self, data: bytes) -> bool:
        return len(data) == self.image_size

    def verify(self, data: bytes) -> bool:
        data = bytes(data)
        return self._size_ok(data) and all(_stored(data, r) == _computed(data, r) for r in self.owner_regions)

    def fix(self, data: bytes) -> bytes:
        buf = bytearray(data)
        if not self._size_ok(buf):
            raise ChecksumError(_t("Het beeld is {v} bytes; deze definitie is voor {image_size} bytes.", v=len(buf), image_size=self.image_size))
        _refuse_signature(bytes(buf), list(self.owner_regions))
        for _ in range(len(self.owner_regions) + 1):     # nested regions: repeat until stable
            for r in self.owner_regions:
                v = _computed(bytes(buf), r)
                buf[r["store_at"]:r["store_at"] + r["width"]] = v.to_bytes(r["width"],
                                                                           "big" if r["order"] == "be" else "little")
            if self.verify(bytes(buf)):
                return bytes(buf)
        raise ChecksumError(_t("De gebieden van deze definitie hangen in een kring van elkaar af; niet te corrigeren."))

    def output_spans(self, size: int) -> list[tuple[int, int]]:
        return [(r["store_at"], r["store_at"] + r["width"]) for r in self.owner_regions]

    def report(self, data: bytes) -> dict:
        data = bytes(data)
        if not self._size_ok(data):
            return {"plugin": self.name, "ok": False, "checks": [], "can_fix": False,
                    "text": f"Het beeld is {len(data)} bytes; deze definitie is voor {self.image_size} bytes."}
        checks = []
        for r in self.owner_regions:
            s, c = _stored(data, r), _computed(data, r)
            digits = r["width"] * 2
            checks.append({"name": f"{r['algorithm']} 0x{r['start']:X}-0x{r['end']:X}", "at": r["store_at"],
                           "stored": f"{s:0{digits}X}", "computed": f"{c:0{digits}X}", "ok": s == c})
        ok = all(c["ok"] for c in checks)
        return {"plugin": self.name, "ok": ok, "checks": checks, "can_fix": True,
                "text": "Checksum klopt." if ok else "Checksum klopt niet: corrigeer hem vóór het schrijven."}


def load_all(home: Path, approved: dict[str, str] | None) -> tuple[list[str], list[str]]:
    """Register every approved, unchanged definition in <home>/tune/checksums. Returns (plug-in names, Dutch errors).
    approved None = the human never switched this on: nothing is loaded. Owner plug-ins that are no longer approved or
    valid are removed from the registry."""
    from .plugins import _read_safe
    loaded: list[str] = []
    errors: list[str] = []
    if approved is not None:
        folder = checksum_dir(home)
        files = sorted(folder.glob("*.json")) if folder.is_dir() else []
        for path in files:
            want = approved.get(path.name)
            if not want:
                errors.append(f"{path.name}: niet goedgekeurd door een mens; niet geladen.")
                continue
            data, why = _read_safe(path)
            if data is None:
                errors.append(f"{path.name}: {why}")
                continue
            if hashlib.sha256(data).hexdigest() != want:
                errors.append(f"{path.name}: sha256 klopt niet meer (bestand gewijzigd); niet geladen.")
                continue
            try:
                p = OwnerChecksumPlugin(_parse(json.loads(data.decode())))
                ck.register_owner(p)
            except (ChecksumError, ValueError, UnicodeDecodeError) as e:
                errors.append(f"{path.name}: {e}")
                continue
            loaded.append(p.name)
    for info in ck.plugins():
        p = ck.get(info["name"])
        if getattr(p, "owner", False) is True and info["name"] not in loaded:
            ck.unregister(info["name"])
    for e in errors:
        log.warning("tune: eigen checksum: %s", e)
    return loaded, errors
