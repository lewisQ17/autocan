"""FIBEX descriptions of a FlexRay network (.xml, .fibex): which signals sit in which slot and cycle. Own reader.

The layout was learned from the FIBEX reader of canmatrix (BSD-2-Clause, Copyright (c) Eduard Broecker) and two public FIBEX example
files; the ASAM text itself is not public. Multiplexed PDUs are left out and named. CAN clusters in a FIBEX file are left out too.
"""
from __future__ import annotations

import re
from itertools import islice
from typing import Any, Iterator
from xml.etree import ElementTree

from ...i18n import t as _t
from ...session.errors import BadRequest
from . import described
from .described import Described, message, signal

MAX_SIZE = 20 * 1024 * 1024
_ENTITY = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.I)


def decode(slot: int, data: bytes, cycle: int | None = None) -> tuple[str, list[dict]] | None:
    """A FlexRay frame with the FIBEX files that are loaded. A slot that is shared between cycles needs the cycle: without it only the
    names of the candidates come back."""
    return described.decode("flexray", slot, data, cycle)


def _tag(e: Any) -> str:
    return e.tag.rsplit("}", 1)[-1] if isinstance(e.tag, str) else ""


def _all(e: Any, tag: str) -> Iterator[Any]:
    return (x for x in e.iter() if _tag(x) == tag)


def _text(e: Any, tag: str, default: str | None = None) -> str | None:
    found = next((x for x in e if _tag(x) == tag), None) if e is not None else None
    return (found.text or "").strip() if found is not None else default


def _ref(e: Any, tag: str, ids: dict[str, Any]) -> Any:
    found = next(_all(e, tag), None)
    return ids.get(found.get("ID-REF", "")) if found is not None else None


def _signal(inst: Any, base: int, ids: dict[str, Any]) -> Any:
    sig = _ref(inst, "SIGNAL-REF", ids)
    coding = _ref(sig, "CODING-REF", ids)
    coded = next(_all(coding, "CODED-TYPE"))
    kind = next((v for k, v in coded.attrib.items() if k.endswith("BASE-DATA-TYPE")), "")
    size = int(next(_all(coded, "BIT-LENGTH")).text)
    factor, offset, unit, choices = 1.0, 0.0, "", {}
    for method in _all(coding, "COMPU-METHOD"):
        category = _text(method, "CATEGORY")
        u = _ref(method, "UNIT-REF", ids)
        unit = (_text(u, "DISPLAY-NAME", "") or "") if u is not None else unit
        if category == "LINEAR":
            top = [float(v.text) for v in _all(next(_all(method, "COMPU-NUMERATOR")), "V")]
            low = next(_all(method, "COMPU-DENOMINATOR"), None)
            by = float(next(_all(low, "V")).text) if low is not None else 1.0
            offset, factor = top[0] / by, top[1] / by
        elif category == "TEXTTABLE":
            for scale in _all(method, "COMPU-SCALE"):
                word = next(_all(scale, "VT"), None)
                if word is not None and word.text:
                    choices[int(float(_text(scale, "LOWER-LIMIT") or ""))] = word.text.strip()
        elif category not in (None, "IDENTICAL", "TEXTTABLE"):
            unit = ""                                                        # a formula we do not read: the raw number, without a unit
    big = _text(inst, "IS-HIGH-LOW-BYTE-ORDER", "false") == "true"
    if not 1 <= size <= 64 or not factor:
        raise ValueError("maat")
    return signal(_text(sig, "SHORT-NAME") or "?", base + int(_text(inst, "BIT-POSITION") or ""), size, big=big, signed="A_INT" in kind, factor=factor,
                  offset=offset, unit=unit, choices=choices, floating="FLOAT" in kind)


MAX_SIGNALS = 254 * 8                          # a FlexRay frame carries 254 bytes at most
MAX_TOTAL = 60_000


def parse(data: bytes) -> Described:
    if len(data) > MAX_SIZE:
        raise BadRequest(_t("Dit bestand is te groot."))
    if _ENTITY.search(data.replace(b"\0", b"")):
        raise BadRequest(_t("Dit bestand bevat verwijzingen naar andere inhoud. Om veiligheidsredenen leest AutoCAN het niet."))
    try:
        root = ElementTree.fromstring(data)
    except (ElementTree.ParseError, ValueError, LookupError) as e:
        raise BadRequest(_t("Dit XML-bestand is beschadigd.")) from e
    if _tag(root) != "FIBEX":
        raise BadRequest(_t("Dit is geen FIBEX-bestand. Een ARXML-bestand heeft de extensie .arxml.")) from None
    ids = {e.get("ID"): e for e in root.iter() if e.get("ID")}
    out, seen = Described("flexray", []), {}
    inside: dict[int, list | None] = {}                                      # PDU -> its signals, None = switched parts
    layout: dict[int, list | None] = {}                                      # frame -> its signals with their place, None = not readable
    total = 0

    def leave_out(what: str) -> None:
        if what not in out.left_out:
            out.left_out.append(what)

    def places_of(frame: Any, name: str) -> list | None:
        nonlocal total
        places = [(i, 0) for i in islice(_all(frame, "SIGNAL-INSTANCE"), MAX_SIGNALS + 1)]
        total += 1 + len(places)
        for place in _all(frame, "PDU-INSTANCE"):
            pdu = _ref(place, "PDU-REF", ids)
            if pdu is not None and id(pdu) not in inside:
                switched = next(_all(pdu, "MULTIPLEXER"), None) is not None
                inside[id(pdu)] = None if switched else list(islice(_all(pdu, "SIGNAL-INSTANCE"), MAX_SIGNALS + 1))
            got = inside[id(pdu)] if pdu is not None else None
            total += 1 + len(got or ())                                      # an empty or refused one costs time too
            if total > MAX_TOTAL:
                return None
            if got is None:
                leave_out((_text(pdu, "SHORT-NAME") if pdu is not None else None) or name)
                continue
            places += [(i, int(_text(place, "BIT-POSITION", "0") or 0)) for i in got]
            if len(places) > MAX_SIGNALS:                                    # more than one signal per bit: not a real frame
                return None
        return places
    for trigger in _all(root, "FRAME-TRIGGERING"):
        timings = list(_all(trigger, "ABSOLUTELY-SCHEDULED-TIMING"))
        frame = _ref(trigger, "FRAME-REF", ids)
        if not timings or frame is None:                                     # a CAN cluster has an identifier instead of a slot
            continue
        name = _text(frame, "SHORT-NAME") or "?"
        for timing in timings:
            try:
                slot, first = int(_text(timing, "SLOT-ID") or ""), int(_text(timing, "BASE-CYCLE", "0") or 0)
                every = max(1, int(_text(timing, "CYCLE-REPETITION", "1") or 1))
                if not 0 < slot <= 2047:
                    raise ValueError("slot")
                m = seen.get((slot, name))
                if m is None:
                    if id(frame) not in layout:
                        layout[id(frame)] = None                             # stays so when reading it fails
                        layout[id(frame)] = places_of(frame, name)
                    places = layout[id(frame)]
                    total += 1 + len(places or ())
                    if total > MAX_TOTAL:
                        break
                    if places is None:
                        raise ValueError("signals")
                    signals = [_signal(i, at, ids) for i, at in places]
                    m = seen[(slot, name)] = message(slot, name, int(_text(frame, "BYTE-LENGTH") or ""), signals)
                    out.messages.append(m)
                out.slots.setdefault(slot, []).append((first, every, m))
            except Exception:  # noqa: BLE001 - one odd frame must not cost the whole file: it is named
                leave_out(name)
        if total > MAX_TOTAL:
            raise BadRequest(_t("Dit bestand is te groot."))
    return out


def pick(entries: list[tuple[int, int, Any]], cycle: int | None) -> list[Any]:
    """The messages that can be in this slot in this cycle (all of them when the cycle is not known)."""
    found: list[Any] = []
    for first, every, m in entries:
        if (cycle is None or cycle % every == first % every) and m not in found:
            found.append(m)
    return found
