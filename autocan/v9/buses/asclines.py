"""LIN and FlexRay lines in an ASC log (text). One line in, one message out; a line of another kind gives None.

The maker's description of these lines is not public. The layout was learned from two open readers that agree with each other:
vector_asc (Tobias Lorenz, GPL-3.0, commit c304a20, with a real example of every line) and the FlexRay reader of CANExplorer (MIT).

LIN      <s> Li <id> Rx|Tx <bytes> <data..> checksum = <c> ... CSM = enhanced      (Li or L1 = first LIN bus, L2 = second)
FlexRay  <s> Fr RMSG <cluster> <client> <bus> <mask> <slot> <cycle> Rx|Tx <app> <flags> <type> <state> <crc> <name> <len> <n> <data..>
         <s> Fr 1|2 V9 <slot> <cycle> <preamble> <sync> <crc> <name> <n> <data..>                                     (older files)
Ids, CRCs, lengths and data follow the "base hex|dec" line of the file; `Fr PDU` repeats bytes of the frame and is left out.
"""
from __future__ import annotations

import re

MAX_SLOT, MAX_CYCLE, NULL_FRAME, PDU_ENTRY = 2047, 63, 1, 0x10000
_LIN = re.compile(r"^\s*(\d+(?:\.\d+)?)\s+L(i|\d{1,3})\s+([0-9A-Fa-f]+)x?\s+(?:(Rx|Tx|TxRq)\s+)?(\d)((?:\s+[0-9A-Fa-f]{1,3}){0,8}?)(?=\s+[a-zA-Z]{3,}|\s*$)(.*)$")
_CHECK = re.compile(r"\bchecksum\s*=\s*([0-9A-Fa-f]{1,3})")
_MODEL = re.compile(r"\bCSM\s*=\s*(classic|enhanced)")


def parse(line: str, base: int = 16) -> dict | None:
    """{kind: 'lin'|'flexray', t, bus, id, data, rx, ...} or None. `base` is 16 or 10, from the header of the file."""
    try:
        return _lin(line, base) or _flexray(line.split(), base)
    except (ValueError, IndexError):
        return None


def _bytes(words: list[str], n: int, base: int) -> bytes:
    if len(words) < n:
        raise ValueError("te kort")
    return bytes(int(w, base) for w in words[:n])


def _lin(line: str, base: int) -> dict | None:
    m = _LIN.match(line)
    if m is None:
        return None
    ident, n = int(m[3], base), int(m[5])
    if ident > 0x3F or n > 8 or m[4] == "TxRq":
        return None
    check, model = _CHECK.search(m[7]), _MODEL.search(m[7])
    return {"kind": "lin", "t": float(m[1]), "bus": 0 if m[2] == "i" else max(0, int(m[2]) - 1), "id": ident,
            "data": _bytes(m[6].split(), n, base), "rx": m[4] != "Tx", "checksum": int(check[1], base) if check else None,
            "model": model[1] if model else None}


def _flexray(w: list[str], base: int) -> dict | None:
    if len(w) < 11 or w[1] != "Fr":
        return None
    if w[2] == "RMSG":
        if w[9] not in ("Rx", "Tx") or int(w[11], base) & PDU_ENTRY:      # TxRq = asked, never on the bus
            return None
        mask, slot, cycle, n, at, rx = int(w[6]), int(w[7], base), int(w[8], base), int(w[17], base), 18, w[9] == "Rx"
        name, bus, null = w[15], int(w[5]) - 1, bool(int(w[11], base) & NULL_FRAME)
    elif w[3] == "V9" and w[2] in ("1", "2"):
        mask, slot, cycle, n, at, rx = int(w[2]), int(w[4], base), int(w[5]), int(w[10], base), 11, True
        name, bus, null = w[9], 0, False
    else:
        return None
    if not 0 < slot <= MAX_SLOT or not 0 <= cycle <= MAX_CYCLE or not 0 <= n <= 254:
        return None
    return {"kind": "flexray", "t": float(w[0]), "bus": max(0, bus), "id": slot, "data": _bytes(w[at:], n, base), "rx": rx,
            "cycle": cycle, "channel": {1: "A", 2: "B", 3: "A+B"}.get(mask), "name": None if name == "x" else name, "null": null}
