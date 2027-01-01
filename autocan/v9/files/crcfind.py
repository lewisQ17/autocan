"""Which checksum does a message carry? Found from recorded payloads only.

A CRC is linear: for two messages of the same length, crc(a) XOR crc(b) depends only on a XOR b. The start value, the final XOR and
a hidden number that is counted along (the "data ID" of AUTOSAR end-to-end protection) all drop out. So every one of the 256
polynomials, normal and mirrored, can be tried on differences between messages, without knowing any of those. With a counter in the
message only messages with the same counter value are compared first, because some makers use another hidden number per counter value.
What the CRC of a message has on top of that is then one fixed number per counter value, which is shown.

Only the integrity check against transmission errors. A code made with a secret key (MAC) never fits a polynomial: then nothing is
found and AutoCAN says so.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Callable, Iterable

from ...i18n import t as _t
from ...session.learn import detect_counters

MAX_FRAMES = 4000
MAX_PAIRS = 64
MIN_RANK = 3                          # independent differences needed; with 4 a chance hit is as good as impossible
NAMES8 = {(0x1D, False): "CRC-8 SAE J1850", (0x2F, False): "CRC-8 AUTOSAR (0x2F)", (0x07, False): "CRC-8 (0x07)",
          (0x31, True): "CRC-8 Maxim", (0x31, False): "CRC-8 (0x31)", (0x9B, False): "CRC-8 (0x9B)", (0xD5, False): "CRC-8 DVB-S2",
          (0x39, True): "CRC-8 DARC", (0x01, False): "XOR"}
POLY16 = ((0x1021, False, "CRC-16 CCITT"), (0x1021, True, "CRC-16 CCITT"), (0x8005, True, "CRC-16"), (0x8005, False, "CRC-16"),
          (0xC867, False, "CRC-16 (0xC867)"), (0x3D65, True, "CRC-16 DNP"))


def _mirror(v: int, bits: int) -> int:
    return int(f"{v:0{bits}b}"[::-1], 2)


def crc_table(poly: int, bits: int, reflected: bool) -> list[int]:
    out = []
    top, mask = 1 << (bits - 1), (1 << bits) - 1
    for b in range(256):
        if reflected:
            c, p = b, _mirror(poly, bits)
            for _ in range(8):
                c = c >> 1 ^ p if c & 1 else c >> 1
        else:
            c = b << (bits - 8)
            for _ in range(8):
                c = (c << 1 ^ poly if c & top else c << 1) & mask
        out.append(c)
    return out


def crc(table: list[int], bits: int, reflected: bool, data: Iterable[int]) -> int:
    c, mask = 0, (1 << bits) - 1
    for b in data:
        c = table[(c ^ b) & 0xFF] ^ c >> 8 if reflected else table[(c >> (bits - 8) ^ b) & 0xFF] ^ c << 8 & mask
    return c


def _rank(rows: list[bytes]) -> int:
    """How many of these differences are really different (rank over GF(2))."""
    basis: list[int] = []
    for r in rows:
        v = int.from_bytes(r, "big")
        for b in basis:
            v = min(v, v ^ b)
        if v:
            basis.append(v)
            basis.sort(reverse=True)
    return len(basis)


def _pairs(groups: list[list[bytes]], where: Callable[[bytes], bytes]) -> list[bytes]:
    """Differences between messages of one group that have different contents; the most telling ones first."""
    out: list[bytes] = []
    for g in groups:
        for a, b in zip(g, g[1:]):
            if where(a) != where(b):
                out.append(bytes(x ^ y for x, y in zip(a, b)))
    out = list(dict.fromkeys(out))
    step = max(1, len(out) // MAX_PAIRS)
    return out[::step][:MAX_PAIRS]


_TABLES8: list[tuple[int, bool, list[int]]] = []


def _tables8() -> list[tuple[int, bool, list[int]]]:
    if not _TABLES8:
        order = [k for k in NAMES8] + [(p, r) for p in range(1, 256) for r in (False, True) if (p, r) not in NAMES8]
        _TABLES8.extend((p, r, crc_table(p, 8, r)) for p, r in order)
    return _TABLES8


def find(payloads: list[bytes]) -> dict[str, Any]:
    """{"found": [...], "reason"?}. Every hit: byte, size, name, poly, mirrored, covers (first, last), extra (the fixed number, per
    counter value when it differs), sure."""
    lengths = Counter(len(p) for p in payloads)
    if not lengths or lengths.most_common(1)[0][1] < 8:
        return {"found": [], "reason": _t("Er zijn te weinig berichten om een controlesom te zoeken.")}
    n = lengths.most_common(1)[0][0]
    data = [p for p in payloads if len(p) == n][:MAX_FRAMES]
    if n < 2:
        return {"found": [], "reason": _t("Dit bericht is te kort voor een controlesom.")}
    counter = next(iter(sorted(detect_counters(data[:64]), key=lambda c: -c[2])), None) if n <= 64 else None

    def tick(p: bytes) -> int:
        return p[counter[0]] >> counter[1] & (1 << min(4, counter[2])) - 1 if counter else 0

    groups: dict[int, list[bytes]] = {}
    for p in data:
        groups.setdefault(tick(p), []).append(p)
    hits: list[dict] = []
    few = False
    for size in (1, 2) if n >= 4 else (1,):
        for pos in range(0, n - size + 1):
            if len({p[pos:pos + size] for p in data}) < 4:
                continue
            bits = 8 * size
            for first, last, label in ((0, n, "all"), (0, pos, "before"), (pos + size, n, "after")):
                if last - first - (size if label == "all" else 0) < 1:
                    continue

                def body(p: bytes, first=first, last=last) -> bytes:
                    return p[first:pos] + p[pos + size:last] if first <= pos < last else p[first:last]

                if label != "all" and any(h["byte"] == pos for h in hits):
                    continue
                pairs = _pairs(list(groups.values()), body)
                per_counter = True
                if _rank([body(d) for d in pairs]) < MIN_RANK:
                    pairs, per_counter = _pairs([data], body), False
                rank = _rank([body(d) for d in pairs])
                if rank < MIN_RANK:
                    few = True
                    continue
                todo = _tables8() if size == 1 else [(p, r, crc_table(p, 16, r)) for p, r, _n in POLY16]
                for poly, mirrored, table in todo:
                    # a secret number (data id) that is counted after the message moves every bit: that is the same as zeros there
                    for order, tail in [(o, k) for k in range(1 if poly == 1 else 1 + size) for o in (("big", "little") if size == 2 else ("big",))]:
                        end = bytes(tail)
                        if all(crc(table, bits, mirrored, body(d) + end) == int.from_bytes(d[pos:pos + size], order) for d in pairs):
                            extra: dict[int, Counter] = {}
                            for p in data:
                                left = crc(table, bits, mirrored, body(p) + end) ^ int.from_bytes(p[pos:pos + size], order)
                                extra.setdefault(tick(p) if per_counter else 0, Counter())[left] += 1
                            good = sum(c.most_common(1)[0][1] for c in extra.values())
                            if good < 0.98 * len(data):
                                continue
                            fixed = {k: c.most_common(1)[0][0] for k, c in sorted(extra.items())}
                            if len(set(fixed.values())) == 1:
                                fixed = {0: next(iter(fixed.values()))}
                            name = next((x for p, r, x in POLY16 if (p, r) == (poly, mirrored)), "CRC-16") if size == 2 \
                                else NAMES8.get((poly, mirrored), "CRC-8")
                            hits.append({"byte": pos, "size": size, "order": order, "name": name, "poly": poly, "mirrored": mirrored,
                                         "covers": label, "tail": tail, "extra": list(fixed.values()), "per_counter": len(fixed) > 1,
                                         "counter_byte": counter[0] if counter and len(fixed) > 1 else None, "frames": len(data),
                                         "share": round(good / len(data), 4), "sure": rank > MIN_RANK})
    hits = _best(hits)
    if hits:
        return {"found": hits}
    return {"found": [], "reason": _t("De inhoud verandert te weinig om een controlesom te herkennen. Neem langer op.") if few else
            _t("Geen gekende controlesom gevonden. Misschien heeft dit bericht er geen, of is het een code met een geheime sleutel. "
               "Daar zoekt AutoCAN niet verder naar.")}


def _best(hits: list[dict]) -> list[dict]:
    """One answer per place when one stands out: a wider cover and a known name before the rest. More than one stays visible."""
    out = []
    for key in sorted({(h["byte"], h["size"]) for h in hits}):
        here = [h for h in hits if (h["byte"], h["size"]) == key]
        here.sort(key=lambda h: (not h["sure"], h["tail"], h["per_counter"], h["name"] in ("CRC-8", "CRC-16")))
        # an XOR over all bytes is the same wherever it stands: every byte then looks like the checksum
        here[0]["others"] = len(here) - 1
        out.append(here[0])
    xor = [h for h in out if h["name"] == "XOR"]
    if len(xor) > 1:
        keep = xor[-1]
        out = [h for h in out if h["name"] != "XOR" or h is keep]
        keep["any_byte"] = True
    return out


def of_track(track: Any) -> dict:
    """The same for one id of an opened recording (analyse/index.py Track)."""
    return find([track.frame(i)[2] for i in range(min(track.n, MAX_FRAMES))])
