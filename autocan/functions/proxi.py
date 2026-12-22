"""Tolerant reader for a pasted proxi dump (Multiecuscan / AlfaOBD hex) and the index-base evidence in it.

Pure functions, no I/O. Nothing here talks to a car and nothing here states a byte meaning: the meanings live in the
recipes, with their sources.

Facts used (docs/research/features.md, 1.1 and 1.3):
* Multiecuscan shows the proxi as hex bytes; bit counting is from the right starting at 0 (ClubAlfa thread).
* Whether the byte numbers in the Giulia lists count from 0 or 1 is NOT stated by any source. One forum poster
  (TazzTham, giuliaforums) says bytes 12-21 are static ASCII "OUTPUT-SIT". That claim is the only extra handle on the
  numbering: when the ASCII text sits at index 12 the numbering counts from 0, at index 11 from 1. It is a claim of one
  poster, so the result is labelled as derived evidence and never as proven.
"""
from __future__ import annotations

import re
from typing import Any

from ..kb import coding_giulia as giulia_cat
from ..session.errors import BadRequest

MAX_CHARS = 200_000
MAX_BYTES = 8192
OUTPUT_SIT = b"OUTPUT-SIT"
OUTPUT_SIT_FIRST_BYTE = 12          # "bytes 12-21" in the forum claim
OUTPUT_SIT_URL = "https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-14"

_HEX_TOKEN = re.compile(r"^(?:0x)?([0-9A-Fa-f]{2})+$")
_ADDR_PREFIX = re.compile(r"^\s*(?:0x)?([0-9A-Fa-f]{4,8})\s*[:|]\s*(?=\S)")
# hexdump -C / xxd-like: "00000008  49 54 ..." the address has no colon, only a wide gap (and usually the ASCII gutter at the end)
_BARE_ADDR = re.compile(r"^\s*(?:0x)?([0-9A-Fa-f]{4,8})\s{2,}(?=\S)")
_LABEL_PREFIX = re.compile(r"^[^:]*[G-Zg-z][^:]*:\s*")        # "PROXI: 00 11 ..." -> label with a non-hex letter
_ASCII_GUTTER = re.compile(r"\|[^|]*\|\s*$")
_SPLIT = re.compile(r"[\s,;]+")


def _is_bare_address_line(line: str, m: re.Match) -> bool:
    """An address column without a colon: followed by an ASCII gutter, or by 2-digit bytes only (at least 4 of them)."""
    rest = line[m.end():]
    if _ASCII_GUTTER.search(rest):
        rest = _ASCII_GUTTER.sub("", rest)
        return bool(rest.strip())
    toks = [t for t in _SPLIT.split(rest.strip()) if t]
    return len(toks) >= 4 and all(re.fullmatch(r"[0-9A-Fa-f]{2}", t) for t in toks)


def parse_dump(text: Any) -> dict:
    """Bytes from pasted text. Accepts spaced hex, 0x prefixes, comma/semicolon lists, one long hex string, lines with an
    address column ("0000: ..") and a trailing ASCII gutter ("|....|"). Lines without any hex byte are ignored.

    Returns {data: bytes, warnings: [str], ignored: [str]}. Raises BadRequest (Dutch) when nothing usable is found, when a
    token is half a byte, or when the dump is too large. Never guesses: an odd-length hex token is an error, not a nibble.
    """
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", errors="replace")
    if not isinstance(text, str) or not text.strip():
        raise BadRequest("Plak de proxi-uitlezing als hex-tekst (AutoCAN of een ander programma kan die tonen).")
    if len(text) > MAX_CHARS:
        raise BadRequest("Deze tekst is te groot voor een proxi-uitlezing.")
    out = bytearray()
    warnings: list[str] = []
    ignored: list[str] = []
    addr_seen: list[int] = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        m = _ADDR_PREFIX.match(line)
        if m:
            addr_seen.append(int(m.group(1), 16))
            line = line[m.end():]
        elif (b := _BARE_ADDR.match(line)) and _is_bare_address_line(line, b):
            addr_seen.append(int(b.group(1), 16))
            line = line[b.end():]
        elif _LABEL_PREFIX.match(line):
            line = _LABEL_PREFIX.sub("", line, count=1)
        line = _ASCII_GUTTER.sub("", line).strip()
        tokens = [t for t in _SPLIT.split(line) if t]
        if not tokens:
            continue
        hexish = [t for t in tokens if _HEX_TOKEN.match(t)]
        if len(hexish) * 2 < len(tokens):
            ignored.append(f"regel {n}: {raw.strip()[:60]}")
            continue
        for t in tokens:
            if not _HEX_TOKEN.match(t):
                if re.fullmatch(r"[0-9A-Fa-f]+|0x[0-9A-Fa-f]+", t):
                    raise BadRequest(f"Regel {n}: '{t}' is een half byte (een oneven aantal hex-tekens). Controleer de tekst.")
                warnings.append(f"Regel {n}: '{t[:20]}' is geen hex en is overgeslagen.")
                continue
            h = t[2:] if t.lower().startswith("0x") else t
            out += bytes.fromhex(h)
        if len(out) > MAX_BYTES:
            raise BadRequest("Dit zijn te veel bytes voor een proxi-uitlezing.")
    if not out:
        raise BadRequest("Er staan geen hex-bytes in deze tekst.")
    if ignored:
        warnings.append(f"{len(ignored)} regel(s) zonder hex-bytes zijn genegeerd.")
    if addr_seen and addr_seen[0] != 0:
        warnings.append("De eerste adreskolom begint niet bij 0000: controleer of je het begin van de proxi hebt geplakt.")
    if addr_seen and len(addr_seen) > 1 and addr_seen != sorted(set(addr_seen)):
        warnings.append("De adreskolom loopt niet netjes op: controleer of er regels ontbreken of dubbel staan.")
    return {"data": bytes(out), "warnings": warnings, "ignored": ignored}


def find_output_sit(data: bytes) -> list[int]:
    """0-based indexes where the ASCII text OUTPUT-SIT starts."""
    hits, start = [], 0
    while True:
        i = data.find(OUTPUT_SIT, start)
        if i < 0:
            return hits
        hits.append(i)
        start = i + 1


def resolve_index_base(data: bytes, user_base: Any = None) -> dict:
    """Which numbering do the byte numbers in the lists use? 0 or 1, or None when it cannot be told.

    Evidence (each only when present): OUTPUT-SIT position, and byte 88 holding a known race value
    (kb.coding_giulia). Two conflicting pieces of evidence give None. A base chosen by the user wins but conflicting
    evidence is reported. Returns {base, method, evidence: [str], conflict: bool, derived_from_claim: bool}.
    """
    evidence: list[str] = []
    votes: dict[str, int] = {}
    claim = False
    hits = find_output_sit(data)
    if hits:
        i = hits[0]
        if i == OUTPUT_SIT_FIRST_BYTE:
            votes["output_sit"] = 0
            evidence.append("De tekst OUTPUT-SIT staat op positie 12 (vanaf 0 geteld): dat past bij bytenummers vanaf 0, "
                            "als de forumbewering klopt dat die tekst op byte 12 tot 21 staat.")
            claim = True
        elif i == OUTPUT_SIT_FIRST_BYTE - 1:
            votes["output_sit"] = 1
            evidence.append("De tekst OUTPUT-SIT staat op positie 11 (vanaf 0 geteld): dat past bij bytenummers vanaf 1, "
                            "als de forumbewering klopt dat die tekst op byte 12 tot 21 staat.")
            claim = True
        else:
            evidence.append(f"De tekst OUTPUT-SIT staat op positie {i} (vanaf 0 geteld). De forumbewering verwacht byte 12, "
                            "dus dit zegt niets over de nummering.")
    else:
        evidence.append("De tekst OUTPUT-SIT staat niet in deze uitlezing: de nummering is er niet uit af te leiden.")
    race = giulia_cat.infer_index_base(data)
    if race is not None:
        votes["byte_88"] = race
        evidence.append(f"Byte 88 bevat een bekende race-waarde als je vanaf {race} telt (uit de projectnotities van de eigenaar).")
    found = set(votes.values())
    conflict = len(found) > 1
    base = next(iter(found)) if len(found) == 1 else None
    method = "+".join(sorted(votes)) if base is not None else None
    if conflict:
        evidence.append("De aanwijzingen spreken elkaar tegen: AutoCAN kiest geen nummering.")
    if user_base is not None:
        if isinstance(user_base, bool) or user_base not in (0, 1):
            raise BadRequest("index_base moet 0 of 1 zijn.")
        if base is not None and base != user_base:
            evidence.append(f"Je koos zelf om vanaf {user_base} te tellen, maar de inhoud wijst naar {base}.")
        elif conflict:
            evidence.append(f"Je koos zelf om vanaf {user_base} te tellen; de aanwijzingen spreken elkaar tegen.")
        base, method = user_base, "gekozen door gebruiker"
    return {"base": base, "method": method, "evidence": evidence, "conflict": conflict and user_base is None,
            "derived_from_claim": claim and "output_sit" in (method or "")}


def bits_text(value: int) -> str:
    """Bit 7 on the left, bit 0 on the right (the way Multiecuscan counts)."""
    return format(value & 0xFF, "08b")


def set_bits(value: int) -> list[int]:
    return [b for b in range(8) if value & (1 << b)]


def mask_bits(mask: int) -> list[int]:
    return set_bits(mask)
