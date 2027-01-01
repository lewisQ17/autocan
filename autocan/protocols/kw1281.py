"""KW1281 (also KWP1281): Volkswagen, Audi, SEAT and Skoda modules of about 1990-2005 on the K-line. Blocking code: it runs in the
worker thread of adapters/kline.py, because every single byte has to be answered within milliseconds.

Checked against https://www.blafusel.de/obd/obd2_kw1281.html (its example bytes are the test): the address goes out at 5 baud with odd
parity, the module answers 55 01 8A, we send 75 (the complement of 8A). Then both sides send blocks in turn:

  length counter title data.. 03     length counts everything but the 03; the counter goes up with every block of either side;
                                     every byte but the 03 is answered with its complement
  titles: 05 clear codes, 06 end, 07 read codes, 09 acknowledge, 29 group reading, E7 its answer, F6 text, FC the codes
  codes: three bytes each (number high, number low, status), FF FF 88 = none

The page's author found that about 5 ms of rest before each byte is needed and that a silence of roughly half a second ends the talk.
Never tried on a real car; a USB serial cable adds delays of its own, so this needs a test with hardware.
"""
from __future__ import annotations

import time
from typing import Protocol

from ..core.model import AdapterError, NoData
from ..i18n import t as _t
from . import vagblocks

CLEAR, END, CODES, ACK, GROUP = 0x05, 0x06, 0x07, 0x09, 0x29
TEXT, CODES_ANSWER, GROUP_ANSWER = 0xF6, 0xFC, 0xE7
BAUDS = (10400, 9600, 4800)
BYTE_REST = 0.005
BYTE_TIMEOUT = 0.5
BLOCK_TIMEOUT = 1.0
MAX_BLOCKS = 64
SPEED_GROUPS = range(1, 31)


class Port(Protocol):
    """What the protocol needs of the cable (adapters/kline.py KlinePort)."""

    def set_baud(self, baud: int) -> None: ...
    def five_baud(self, address: int, odd_parity: bool) -> None: ...
    def read1(self, timeout: float) -> int | None: ...
    def write(self, data: bytes) -> None: ...


class Kw1281Error(AdapterError):
    pass


class Kw1281:
    def __init__(self, port: Port):
        self._p = port
        self._counter = 0
        self.texts: list[str] = []

    # ---- bytes and blocks ----
    def _byte(self, timeout: float = BYTE_TIMEOUT) -> int:
        b = self._p.read1(timeout)
        if b is None:
            raise Kw1281Error(_t("De module stopte midden in het gesprek. Probeer het opnieuw."))
        return b

    def _say(self, b: int) -> None:
        time.sleep(BYTE_REST)
        self._p.write(bytes([b]))

    def connect(self, address: int) -> list[str]:
        """Wake the module, learn its speed, and take in the text it introduces itself with."""
        for baud in BAUDS:
            self._p.set_baud(baud)
            self._p.five_baud(address, odd_parity=True)
            first = self._p.read1(BLOCK_TIMEOUT)
            if first is None and baud == BAUDS[0]:
                raise NoData(_t("Geen antwoord van de module. Staat het contact aan, en bestaat dit adres in deze auto?"))
            if first != 0x55:
                continue                                       # another speed: the bytes arrive as noise
            low, high = self._p.read1(0.3), self._p.read1(0.3)
            if low is None or high is None:
                continue
            if (low & 0x7F, high & 0x7F) != (0x01, 0x0A):
                raise Kw1281Error(_t("Deze module spreekt een andere taal dan KW1281. Probeer KWP2000 via de K-lijn."))
            time.sleep(0.025)
            self._p.write(bytes([high ^ 0xFF]))
            self._counter = 0
            self.texts = [t for title, data in self._listen() if title == TEXT and (t := _text(data))]
            return self.texts
        raise Kw1281Error(_t("De module antwoordt, maar onleesbaar. Controleer de kabel en probeer het opnieuw."))

    def _read_block(self) -> tuple[int, bytes]:
        length = self._byte(BLOCK_TIMEOUT)
        if not 3 <= length <= 0x40:
            raise Kw1281Error(_t("De module stuurde een onleesbaar bericht. Probeer het opnieuw."))
        got = [length]
        self._say(length ^ 0xFF)
        for _ in range(length - 1):
            got.append(b := self._byte())
            self._say(b ^ 0xFF)
        if self._byte() != 0x03 or got[1] != (self._counter + 1) & 0xFF:
            raise Kw1281Error(_t("De module stuurde een onleesbaar bericht. Probeer het opnieuw."))
        self._counter = got[1]
        return got[2], bytes(got[3:])

    def _write_block(self, title: int, data: bytes = b"") -> None:
        self._counter = (self._counter + 1) & 0xFF
        for b in bytes([3 + len(data), self._counter, title]) + data:
            self._say(b)
            if self._byte() != b ^ 0xFF:
                raise Kw1281Error(_t("De module verstond de vraag niet. Probeer het opnieuw."))
        self._say(0x03)

    def _listen(self) -> list[tuple[int, bytes]]:
        """Every block until the module has nothing more to say (its own acknowledge)."""
        out = []
        for _ in range(MAX_BLOCKS):
            title, data = self._read_block()
            if title == ACK:
                return out
            out.append((title, data))
            self._write_block(ACK)
        raise Kw1281Error(_t("De module blijft praten. AutoCAN stopt met lezen."))

    # ---- what a person asks ----
    def dtcs(self) -> list[dict]:
        self._write_block(CODES)
        raw = b"".join(data for title, data in self._listen() if title == CODES_ANSWER)
        return [{"code": str(raw[i] << 8 | raw[i + 1]), "status": f"{raw[i + 2]:02X}"}
                for i in range(0, len(raw) - 2, 3) if raw[i:i + 3] != b"\xff\xff\x88"]

    def group(self, number: int) -> bytes | None:
        """The raw triples of one measuring group, None when the module does not have it."""
        self._write_block(GROUP, bytes([number]))
        title, data = self._read_block()
        return data if title == GROUP_ANSWER else None

    def block(self, number: int) -> dict | None:
        data = self.group(number)
        return None if data is None else {"id": f"{number:02X}", "hex": data.hex(" ").upper(), "bytes": list(data),
                                          "values": vagblocks.decode(data)}

    def speed(self) -> float | None:
        """Road speed from the first measuring group that has one (the highest, if it has more than one wheel in it)."""
        for number in SPEED_GROUPS:
            speeds = [v["value"] for v in vagblocks.decode(self.group(number) or b"") if v["kind"] == vagblocks.SPEED]
            if speeds:
                return max(speeds)
        return None

    def clear(self) -> None:
        self._write_block(CLEAR)
        self._listen()

    def end(self) -> None:
        self._write_block(END)


def _text(data: bytes) -> str:
    return "".join(chr(b & 0x7F) if 0x20 <= b & 0x7F < 0x7F else " " for b in data).strip()
