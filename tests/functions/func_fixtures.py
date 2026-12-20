"""TEST FIXTURES. Everything in this file is FABRICATED to exercise the parser and the state logic. None of it was read from
a real car or copied from a real proxi dump. The byte positions come from the recipe sources, the values are invented."""
from __future__ import annotations

SIZE = 210
TEST_FIXTURE_NOTE = "TEST FIXTURE: verzonnen, niet van een echte auto"


def fabricated_proxi(base: int = 0, output_sit: bool = True, overrides: dict[int, int] | None = None) -> bytes:
    """A made-up block. `base` is the numbering the byte numbers of the recipes are counted from; the data is laid out so
    that byte number N sits at index N - base."""
    data = bytearray(0x00 for _ in range(SIZE))

    def put(byte_no: int, value: int) -> None:
        data[byte_no - base] = value

    if output_sit:
        for k, ch in enumerate(b"OUTPUT-SIT"):
            put(12 + k, ch)
    put(58, 0x12)      # comfort windows: bit 1 set -> aan
    put(63, 0x0B)      # battery type nibble 0B -> H8 AGM
    put(88, 0xAC)      # race stand: fabriek
    put(118, 0x80)     # parking sensors: alleen achter
    put(126, 0x20)     # after-wipe: bit 5 = 1 -> uit (inverted polarity)
    put(146, 0x00)     # mirror auto fold: uit
    put(156, 0x00)     # paddle logic: EU
    put(166, 0x20)     # ADAS byte: bits 4-5 stand 2
    for n, v in (overrides or {}).items():
        put(n, v)
    return bytes(data)


def as_text(data: bytes, style: str = "spaced") -> str:
    """The same bytes the way different tools might show them."""
    if style == "spaced":
        return " ".join(f"{b:02X}" for b in data)
    if style == "rows":
        return "\n".join(" ".join(f"{b:02X}" for b in data[i:i + 16]) for i in range(0, len(data), 16))
    if style == "addr":
        lines = []
        for i in range(0, len(data), 16):
            chunk = data[i:i + 16]
            asc = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in chunk)
            lines.append(f"{i:04X}: " + " ".join(f"{b:02x}" for b in chunk) + f"  |{asc}|")
        return "\n".join(lines)
    if style == "0x":
        return ", ".join(f"0x{b:02X}" for b in data)
    if style == "solid":
        return data.hex().upper()
    raise ValueError(style)
