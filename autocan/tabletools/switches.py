"""Switches, bit flags and patches of a definition: XDF XDFFLAG / XDFPATCH and RomRaider switches. Show, apply, undo.

Written from general knowledge of both formats; not verified against real files. Anything unclear is skipped.
Safety (fail closed):
* tune/policy.py reads name, description, category and state names: emissions, immobiliser, odometer, VIN and fault-code
  switches are locked;
* a switch whose bytes touch a forbidden table (or another locked switch) is locked;
* a switch whose bytes lie in a table of the definition is locked: that table is edited under the normal limits;
* a change is only made when the image holds exactly the bytes of one known state. A patch whose original bytes do not
  match is refused. Applying makes a new image; export and writing still check it like any other edited image.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..i18n import t as _t
from ..session.errors import BadRequest, NotFound
from ..tune.defs import romraider, xdf
from ..tune.defs._common import DefError, Node, Warnings, clip, one_line, parse_int, parse_xml_safe
from ..tune.model import CalDef, TableDef
from ..tune.policy import classify
from . import defedit

MAX_SWITCHES = 2000
MAX_PATCH_BYTES = 1 << 20


@dataclass(slots=True)
class Part:
    address: int
    states: dict[str, bytes]           # state name -> bytes
    mask: int | None = None            # bit flag: only these bits of the word count

    def span(self) -> tuple[int, int]:
        return self.address, self.address + len(next(iter(self.states.values())))


@dataclass(slots=True)
class Switch:
    id: str
    name: str
    kind: str                          # "vlag" | "patch" | "schakelaar"
    parts: list[Part] = field(default_factory=list)
    description: str = ""
    category: str = ""

    def states(self) -> list[str]:
        return list(self.parts[0].states) if self.parts else []


def _hexbytes(s: str | None) -> bytes:
    s = re.sub(r"\s+|0[xX]", "", s or "")
    if not s or len(s) % 2 or len(s) > 2 * MAX_PATCH_BYTES or not re.fullmatch(r"[0-9a-fA-F]+", s):
        raise ValueError
    return bytes.fromhex(s)


def _from_xdf(root: Node, w: Warnings) -> list[Switch]:
    ctx = xdf._Ctx(root, Warnings())
    out: list[Switch] = []
    for n in root.findall("xdfflag"):
        title = clip(n.child_text("title"), 120) or "naamloos"
        try:
            ed = n.find("embeddeddata")
            addr = parse_int(ed.get("mmedaddress")) + ctx.offset
            size = parse_int(ed.get("mmedelementsizebits") or ctx.bits) // 8
            flags = parse_int(ed.get("mmedtypeflags") or (2 if ctx.lsb else 0))
            mask = parse_int(n.child_text("mask"))
            if size not in (1, 2, 4) or addr < 0 or not 0 < mask < 1 << (8 * size):
                raise ValueError
        except (AttributeError, ValueError, DefError):
            w.add(f"Bitvlag '{title}' overgeslagen: adres of masker is niet leesbaar.")
            continue
        order = "little" if flags & 2 else "big"
        part = Part(addr, {"uit": bytes(size), "aan": mask.to_bytes(size, order)},
                    mask=int.from_bytes(mask.to_bytes(size, order), "big"))
        out.append(Switch(f"vlag:{len(out)}", title, "vlag", [part], one_line(n.child_text("description")),
                          clip(ctx.category_of(n), 80)))
    for n in root.findall("xdfpatch"):
        title = clip(n.child_text("title"), 120) or "naamloos"
        parts, names = [], []
        try:
            for e in n.findall("xdfpatchentry"):
                new, base = _hexbytes(e.get("patchdata")), _hexbytes(e.get("basedata"))
                addr = parse_int(e.get("address")) + ctx.offset
                size = parse_int(e.get("datasize") or len(new))
                if len(new) != size or len(base) != size or addr < 0:
                    raise ValueError
                parts.append(Part(addr, {"origineel": base, "toegepast": new}))
                names.append(clip(e.get("name"), 80))
            if not parts:
                raise ValueError
        except (ValueError, DefError):
            w.add(f"Patch '{title}' overgeslagen: de originele of nieuwe bytes ontbreken of zijn niet leesbaar.")
            continue
        desc = " ".join([one_line(n.child_text("description")), *names]).strip()
        out.append(Switch(f"patch:{len(out)}", title, "patch", parts, desc, clip(ctx.category_of(n), 80)))
    return out


def _from_romraider(root: Node, w: Warnings, base: int) -> list[Switch]:
    roms = root.findall("rom") if root.tag == "roms" else [root]

    def xmlid(r: Node) -> str:
        rid = r.find("romid")
        return rid.child_text("xmlid") if rid is not None else ""
    by_id: dict[str, Node] = {}
    for r in roms:
        if xmlid(r):
            by_id.setdefault(xmlid(r), r)
    included = {i.text.strip() for r in roms for i in r.findall("include")} | {
        r.attrib["base"].strip() for r in roms if r.attrib.get("base")}
    rom = ([r for r in roms if xmlid(r) not in included] or roms)[0]        # the same rom the table reader loads
    out: list[Switch] = []
    for t in romraider._rom_tables(rom, by_id, Warnings()).values():
        if t.attrib.get("type", "").lower() != "switch":
            continue
        name = clip(t.attrib.get("name"), 120)
        try:
            addr = int(str(t.attrib.get("storageaddress") or t.attrib.get("address")).lower().removeprefix("0x"), 16) - base
            states = {clip(s.attrib.get("name"), 60): _hexbytes(s.attrib.get("data")) for s in t.children if s.tag == "state"}
            if addr < 0 or len(states) < 2 or len({len(v) for v in states.values()}) != 1 or "" in states:
                raise ValueError
        except ValueError:
            w.add(f"Schakelaar '{name}' overgeslagen: adres of standen zijn niet leesbaar.")
            continue
        desc = one_line(next((c.text for c in t.children if c.tag == "description"), ""))
        out.append(Switch(f"schakelaar:{len(out)}", name, "schakelaar", [Part(addr, states)], desc,
                          clip(t.attrib.get("category"), 80)))
    return out


def parse(data: bytes, fmt: str, base_address: int = 0) -> tuple[list[Switch], list[str]]:
    w = Warnings()
    if fmt not in ("xdf", "romraider"):
        return [], []
    try:
        root = parse_xml_safe(data)
        found = _from_xdf(root, w) if fmt == "xdf" else _from_romraider(root, w, base_address or 0)
    except DefError as e:
        raise BadRequest(str(e)) from None
    return found[:MAX_SWITCHES], w.result()


def classify_switch(s: Switch, d: CalDef, locked_spans: list[tuple[int, int, str]]) -> str | None:
    """Why this switch may not be changed (Dutch), or None."""
    probe = TableDef(name=s.name, address=0, description=" | ".join([s.description, *s.states()]),
                     category=s.category or "overig")
    why = classify(probe)[1]
    if why:
        return why
    mine = [p.span() for p in s.parts]
    if any(defedit.overlaps(mine, [(a, b)]) for a, b, _c in locked_spans):
        return "Deze schakelaar raakt bytes van iets dat verboden is (uitlaat, kilometerstand, startonderbreker of foutcodes)."
    for t in d.tables:
        if defedit.overlaps(mine, defedit.spans(t)):
            return classify(t)[1] or (f"Deze schakelaar raakt de tabel '{t.name}'. Wijzig die in de tabeleditor, daar gelden "
                                      "de grenzen.")
    return None


def state_of(data: bytes, s: Switch) -> str | None:
    """The state whose bytes the image holds in every part, or None (something else: nothing may be done)."""
    for name in s.states():
        ok = True
        for p in s.parts:
            a, b = p.span()
            if b > len(data):
                return None
            have = data[a:b]
            if p.mask is None:
                ok = ok and have == p.states[name]
            else:
                ok = ok and int.from_bytes(have, "big") & p.mask == int.from_bytes(p.states[name], "big")
        if ok:
            return name
    return None


def load(mgr, def_id: str) -> tuple[CalDef, list[Switch], list[str], list[tuple[int, int, str]]]:
    meta, data, d = defedit.read_def_bytes(mgr, def_id)
    found, warns = parse(data, d.fmt, meta.get("base_address") or 0)
    locked = defedit.forbidden_spans([d])
    for s in found:                       # bytes of a forbidden switch are locked for every other switch too
        probe = TableDef(name=s.name, address=0, description=" | ".join([s.description, *s.states()]),
                         category=s.category or "overig")
        cat, why = classify(probe)
        if why:
            locked += [(*p.span(), cat) for p in s.parts]
    return d, found, warns, locked


def listing(mgr, image_id: str, def_id: str) -> dict:
    img, _ = mgr._pair(image_id, def_id)
    d, found, warns, locked = load(mgr, def_id)
    items = []
    for s in found:
        why = classify_switch(s, d, locked)
        items.append({"id": s.id, "name": s.name, "kind": s.kind, "description": s.description, "states": s.states(),
                      "state": state_of(img.data, s), "forbidden_reason": why,
                      "bytes": sum(p.span()[1] - p.span()[0] for p in s.parts), "address": s.parts[0].address})
    return {"items": items, "warnings": warns}


def change(data: bytes, s: Switch, state: str) -> bytes:
    """New image bytes with the switch in `state`. Refused when the image is in none of the known states."""
    if state not in s.states():
        raise BadRequest(_t("Deze stand bestaat niet."))
    current = state_of(data, s)
    if current is None:
        raise BadRequest(_t("De bytes in dit bestand komen niet overeen met de definitie (geen originele en geen "
                            "toegepaste bytes). AutoCAN wijzigt hier niets."))
    if current == state:
        raise BadRequest(_t("Dit staat al zo in het bestand."))
    buf = bytearray(data)
    for p in s.parts:
        a, b = p.span()
        if p.mask is None:
            buf[a:b] = p.states[state]
        else:
            v = int.from_bytes(buf[a:b], "big") & ~p.mask | int.from_bytes(p.states[state], "big")
            buf[a:b] = v.to_bytes(b - a, "big")
    return bytes(buf)


def apply(mgr, image_id: str, def_id: str, switch_id: str, state: str) -> dict:
    from ..tune import checksum as ck
    from ..tune.manager import family_of_key, image_json
    from ..tune.model import EditSet
    img, _ = mgr._pair(image_id, def_id)
    d, found, _w, locked = load(mgr, def_id)
    s = next((s for s in found if s.id == switch_id), None)
    if s is None:
        raise NotFound(_t("Deze schakelaar staat niet in de definitie."))
    why = classify_switch(s, d, locked)
    if why:
        raise BadRequest(why)
    data = change(img.data, s, state)
    family = family_of_key(img.ecu_key)
    cks = ck.for_family(family)
    if cks is not None and getattr(cks, "verifies", True) and cks.verify(img.data):
        try:
            data = cks.fix(data)
        except ck.ChecksumError as e:
            raise BadRequest(_t("Niet toegepast: de checksum kon niet gecorrigeerd worden ({e}). Er is niets bewaard.", e=e)) from None
    new = mgr.store.save_edited(img.id, EditSet(author="mens", note=f"{s.name}: {state}"), data)
    mgr._state["edited_def"][new.id] = d.id
    mgr._save_state()
    return {"image": image_json(new), "state": state}


def allowed_spans(mgr, def_id: str, stock: bytes, image: bytes) -> list[tuple[int, int]]:
    """Byte ranges outside the tables that differ from stock only because an unlocked switch was set: both files hold a
    known state there and, for a bit flag, no bit outside the flag changed. For the export check in tune/manager.py, which
    refuses every other changed byte; not used until that check calls it."""
    d, found, _warns, locked = load(mgr, def_id)
    out = []
    for s in found:
        if classify_switch(s, d, locked) or state_of(stock, s) is None or state_of(image, s) is None:
            continue
        for p in s.parts:
            a, b = p.span()
            if p.mask is not None and b <= len(image) and b <= len(stock):
                other = ~p.mask
                if int.from_bytes(stock[a:b], "big") & other != int.from_bytes(image[a:b], "big") & other:
                    continue
            out.append((a, b))
    return out
