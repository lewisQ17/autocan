"""Flash data out of ODX-F (XML) and PDX (a zip with ODX files and their data), ISO 22901-1.

Only what can be placed with certainty: DATABLOCK -> SEGMENT (SOURCE-START-ADDRESS + size) + FLASHDATA in BINARY, HEX, INTEL-HEX or
MOTOROLA-S form. Encrypted, packed, signed, filtered or address-shifted data is recognised and refused in plain words.

The input is hostile until proven otherwise: no DOCTYPE or entities at all, limits on size, depth and element count, every zip
member is read through a limit (its declared size is not believed) and nothing is ever unpacked to disk.
"""
from __future__ import annotations

import io
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from typing import Callable
from xml.parsers.expat import ExpatError, ParserCreate

from ..i18n import t as _t
from ..tune.pro.formats import MAX_IMAGE, FormatError, Segments, parse_ihex, parse_srec

MAX_XML = 48 * 1024 * 1024
MAX_ELEMENTS = 400_000
MAX_DEPTH = 80
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_TOTAL = 96 * 1024 * 1024
MAX_SEGMENTS = 4096
ENCRYPTED_NL = "De gegevens in dit bestand zijn versleuteld. AutoCAN leest geen versleutelde bestanden."


@dataclass(slots=True)
class El:
    tag: str
    attr: dict[str, str]
    kids: list["El"] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(self.parts).strip()

    def all(self, tag: str) -> list["El"]:
        out, stack = [], list(reversed(self.kids))
        while stack:
            e = stack.pop()
            if e.tag == tag:
                out.append(e)
            stack.extend(reversed(e.kids))
        return out

    def one(self, tag: str) -> "El | None":
        return next((k for k in self.kids if k.tag == tag), None)

    def value(self, tag: str) -> str:
        e = self.one(tag)
        return e.text if e is not None else ""


def _local(name: str) -> str:
    return name.rsplit(":", 1)[-1].upper()


def parse_xml(data: bytes) -> El:
    if len(data) > MAX_XML:
        raise FormatError(_t("Het bestand is te groot."))
    root: list[El] = []
    stack: list[El] = []
    count = [0]

    def forbid(*_a: object) -> None:
        raise FormatError(_t("Het bestand bevat een DOCTYPE of ENTITY. Dat is om veiligheidsredenen niet toegestaan."))

    def start(name: str, attrs: dict[str, str]) -> None:
        count[0] += 1
        if count[0] > MAX_ELEMENTS or len(stack) >= MAX_DEPTH:
            raise FormatError(_t("Het XML-bestand is te groot of te diep genest."))
        e = El(_local(name), {_local(k): v for k, v in attrs.items()})
        (stack[-1].kids if stack else root).append(e)
        stack.append(e)

    def end(_name: str) -> None:
        stack.pop()

    def chars(text: str) -> None:
        if stack:
            stack[-1].parts.append(text)

    p = ParserCreate()
    p.buffer_text = True
    p.StartDoctypeDeclHandler = p.EntityDeclHandler = p.NotationDeclHandler = p.ExternalEntityRefHandler = forbid
    p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = start, end, chars
    try:
        p.Parse(bytes(data), True)
    except ExpatError as e:
        raise FormatError(_t("Het XML-bestand is ongeldig ({v}).", v=str(e)[:120])) from None
    if not root:
        raise FormatError(_t("Het XML-bestand is leeg."))
    return root[0]


def _hex(raw: str, what: str) -> int:
    raw = raw.strip()
    if not re.fullmatch(r"(?:0[xX])?[0-9A-Fa-f]{1,8}", raw):
        raise FormatError(_t("{what} in dit bestand is geen geldig adres.", what=what))
    return int(raw, 16)


def _size(raw: str) -> int | None:
    raw = raw.strip()
    return int(raw) if re.fullmatch(r"\d{1,10}", raw) else None


def _check_method(e: El) -> None:
    """ENCRYPT-COMPRESS-METHOD: only an explicit zero means "as is"."""
    for m in e.all("ENCRYPT-COMPRESS-METHOD"):
        raw = m.text.replace(" ", "")
        if re.fullmatch(r"(?:0[xX])?0*", raw):
            continue
        digits = raw[2:] if raw[:2].lower() == "0x" else raw
        if re.fullmatch(r"[0-9A-Fa-f]{1,2}", digits) and not int(digits, 16) & 0x0F:
            raise FormatError(_t("De gegevens in dit bestand zijn ingepakt op een manier die alleen de maker kent. AutoCAN kan ze niet lezen."))
        raise FormatError(_t(ENCRYPTED_NL))


def _payload(fd: El, fetch: Callable[[str], bytes] | None) -> tuple[str, bytes]:
    fmt = fd.one("DATAFORMAT")
    how = ((fmt.attr.get("SELECTION") if fmt is not None else None) or "").strip().upper()
    if how not in ("BINARY", "HEX", "INTEL-HEX", "MOTOROLA-S"):
        raise FormatError(_t("De gegevens in dit bestand staan in een vorm die alleen de maker kent ({vorm}).", vorm=how[:30] or "?"))
    ref = fd.one("DATAFILE")
    inline = fd.one("DATA")
    if ref is not None and ref.text:
        if fetch is None:
            raise FormatError(_t("De gegevens staan in een apart bestand ({naam}). Open het volledige PDX-pakket.", naam=ref.text[:80]))
        return how, fetch(ref.text)
    if inline is None:
        raise FormatError(_t("Een blok in dit bestand heeft geen gegevens."))
    if how == "BINARY":
        raise FormatError(_t("Een blok in dit bestand heeft geen gegevens."))
    return how, inline.text.encode("latin-1", "replace")


def _place(block: El, how: str, raw: bytes, seg: Segments) -> None:
    if how == "INTEL-HEX" or how == "MOTOROLA-S":
        sub = (parse_ihex if how == "INTEL-HEX" else parse_srec)(raw.decode("latin-1"))
        if sub.incomplete:
            raise FormatError(sub.incomplete)
        seg.runs.extend(sub.runs)
        return
    if how == "HEX":
        clean = re.sub(rb"\s+", b"", raw)
        if len(clean) % 2 or not re.fullmatch(rb"[0-9A-Fa-f]*", clean):
            raise FormatError(_t("De hexadecimale gegevens in dit bestand zijn beschadigd."))
        raw = bytes.fromhex(clean.decode("ascii"))
    parts = block.all("SEGMENT")
    if not parts or len(parts) > MAX_SEGMENTS:
        raise FormatError(_t("Een blok in dit bestand zegt niet op welk adres het hoort."))
    spans: list[tuple[int, int | None, int | None]] = []
    for p in parts:
        start = _hex(p.value("SOURCE-START-ADDRESS"), "SOURCE-START-ADDRESS")
        packed, plain = _size(p.value("COMPRESSED-SIZE")), _size(p.value("UNCOMPRESSED-SIZE"))
        if packed is not None and plain is not None and packed != plain:
            raise FormatError(_t("De gegevens in dit bestand zijn ingepakt op een manier die alleen de maker kent. AutoCAN kan ze niet lezen."))
        last = p.value("SOURCE-END-ADDRESS")
        spans.append((start, plain if plain is not None else packed, _hex(last, "SOURCE-END-ADDRESS") if last else None))
    # Files differ in whether the end address is the last byte or the one after it; the length of the data decides.
    for extra in (1, 0):
        sizes = [n if n is not None else (e - s + extra if e is not None else -1) for s, n, e in spans]
        if all(n > 0 for n in sizes) and sum(sizes) == len(raw):
            break
    else:
        raise FormatError(_t("De lengte van de gegevens past niet bij de adressen in dit bestand; het is beschadigd of niet volledig."))
    at = 0
    for (s, _n, _e), n in zip(spans, sizes):
        seg.runs.append((s, raw[at:at + n]))
        at += n


def parse_odx(data: bytes, fetch: Callable[[str], bytes] | None = None) -> Segments:
    """Flash data of one ODX document. `fetch(name)`: a data file next to it (only inside a PDX)."""
    root = parse_xml(data)
    if root.tag != "ODX":
        raise FormatError(_t("Dit is geen ODX-bestand."))
    seg = Segments("odx")
    mems = [m for m in root.all("ECU-MEM") if m.all("DATABLOCK")] or ([root] if root.all("DATABLOCK") else [])
    if not mems:
        raise FormatError(_t("Dit ODX-bestand bevat geen inhoud voor het geheugen van een computer, alleen een beschrijving."))
    if len(mems) > 1:
        raise FormatError(_t("Dit bestand bevat gegevens voor meer dan één computer. AutoCAN kiest niet; gebruik een bestand voor precies jouw computer."))
    mem = mems[0]
    flash = {f.attr.get("ID", ""): f for f in root.all("FLASHDATA")}
    if any(s.text for s in mem.all("FW-SIGNATURE")):
        raise FormatError(_t("De gegevens in dit bestand zijn ondertekend door de maker. De computer controleert die handtekening zelf, en AutoCAN zet zulke bestanden niet om en omzeilt niets."))
    if any(s.text for s in mem.all("FW-CHECKSUM")):
        seg.notes.append("Dit bestand noemt een eigen controlesom waarvan AutoCAN de berekening niet kent; die is niet gecontroleerd.")
    for block in mem.all("DATABLOCK"):
        if block.all("FILTER") or block.one("TARGET-ADDR-OFFSET") is not None:
            raise FormatError(_t("Dit bestand past gegevens of adressen aan tijdens het laden. AutoCAN weet dan niet zeker wat waar hoort en weigert het."))
        _check_method(block)
        ref = block.one("FLASHDATA-REF")
        fd = flash.get(ref.attr.get("ID-REF", "")) if ref is not None else None
        if fd is None:
            raise FormatError(_t("Een blok in dit bestand verwijst naar gegevens die er niet in staan."))
        _check_method(fd)
        _place(block, *_payload(fd, fetch), seg)
        if seg.total_bytes() > MAX_IMAGE:
            raise FormatError(_t("Het bestand bevat te veel gegevens."))
    name = mem.value("SHORT-NAME")
    seg.header = re.sub(r"[^\w .\-]", "", name)[:60]
    if not seg.runs:
        raise FormatError(_t("Dit ODX-bestand bevat geen inhoud voor het geheugen van een computer, alleen een beschrijving."))
    return seg


def parse_pdx(data: bytes) -> Segments:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except (zipfile.BadZipFile, ValueError, OSError, RuntimeError, NotImplementedError):
        raise FormatError(_t("Dit PDX-pakket is beschadigd.")) from None
    if len(infos) > MAX_ZIP_ENTRIES:
        raise FormatError(_t("Dit pakket bevat te veel bestanden."))
    by_name: dict[str, zipfile.ZipInfo] = {}
    for i in infos:
        name = i.filename.replace("\\", "/")
        if name.startswith("/") or ":" in name or ".." in name.split("/"):
            raise FormatError(_t("Dit pakket bevat verdachte bestandsnamen en wordt geweigerd."))
        if i.flag_bits & 0x1:
            raise FormatError(_t(ENCRYPTED_NL))
        if not i.is_dir():
            by_name[name] = i
    left = [MAX_ZIP_TOTAL]

    def read(info: zipfile.ZipInfo) -> bytes:
        cap = min(left[0], MAX_XML)
        try:
            with z.open(info) as fh:
                out = fh.read(cap + 1)
        except (zipfile.BadZipFile, zlib.error, ValueError, OSError, EOFError, RuntimeError, NotImplementedError):
            raise FormatError(_t("Dit PDX-pakket is beschadigd.")) from None
        if len(out) > cap:
            raise FormatError(_t("Dit pakket is uitgepakt te groot."))
        left[0] -= len(out)
        return out

    def fetch(ref: str) -> bytes:
        want = ref.replace("\\", "/").rsplit("/", 1)[-1]
        hits = [i for n, i in by_name.items() if n == ref] or [i for n, i in by_name.items() if n.rsplit("/", 1)[-1] == want]
        if len(hits) != 1:
            raise FormatError(_t("Het bestand {naam} met de gegevens zit niet (of dubbel) in dit pakket.", naam=want[:80]))
        return read(hits[0])

    docs = [i for n, i in sorted(by_name.items()) if n.lower().endswith((".odx-f", ".odx", ".xml")) and
            n.rsplit("/", 1)[-1].lower() != "index.xml"]
    found: list[bytes] = []
    for i in docs:
        raw = read(i)
        if b"DATABLOCK" in raw:
            found.append(raw)
    if not found:
        raise FormatError(_t("Dit pakket bevat geen inhoud voor het geheugen van een computer, alleen beschrijvingen."))
    if len(found) > 1:
        raise FormatError(_t("Dit bestand bevat gegevens voor meer dan één computer. AutoCAN kiest niet; gebruik een bestand voor precies jouw computer."))
    seg = parse_odx(found[0], fetch)
    seg.fmt = "pdx"
    return seg
