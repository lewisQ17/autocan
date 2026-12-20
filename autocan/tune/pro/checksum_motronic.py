"""Bosch Motronic (BMW DME, 32/64 KB EPROM images) checksum plug-ins, re-implemented from matiss/motronic-checksum (MIT).

Source: https://github.com/matiss/motronic-checksum (files bmw_checksum.go, bmw_validate.go, util.go, cmd/motronic/main.go;
read 2026-12-16). Copyright (c) 2020 Matiss Kiris, MIT License; notice in docs/research/tune-pro-bronnen.md.

Algorithm (util.go Checksum16bit): 16-bit sum of the BYTES of one or two inclusive regions, starting from an initial value,
stored big-endian in two bytes. A file is only handled when the recognition bytes of that exact hardware/software variant
match (bmw_validate.go); otherwise nothing is verified or fixed (the source does the same: "The tool will not try to
calculate checksum if it can't recognise firmware/ROM"). One plug-in per variant, so the bytes fix() rewrites are fixed.
Nothing here has been tested on a real car or ECU.
"""
from __future__ import annotations

from ...i18n import t as _t
import struct
from dataclasses import dataclass

from ..checksum import ChecksumError
from .checksum_algos import add8_u16

SOURCE = "https://github.com/matiss/motronic-checksum"
LICENCE = "MIT"
NOT_TESTED = "Niet getest op een echte auto of ECU."


@dataclass(frozen=True, slots=True)
class Variant:
    hw: str                                  # Bosch part number 0 261 2xx xxx
    sw: str                                  # chip / software code as the source names it ("" = not distinguished)
    size: int
    marks: tuple[tuple[int, bytes], ...]     # (offset, expected bytes) recognition, from bmw_validate.go
    regions: tuple[tuple[int, int], ...]     # inclusive (start, end)
    init: int
    store: int                               # big-endian u16


_R1 = bytes([0x03, 0x9F, 0x23, 0x01])        # bytes 0x1EFC..0x1EFF in the two-region family
_TWO = ((0x0000, 0x1EFF), (0x2000, 0x7FFF))  # BMW173Checksum regions, init 0xB51F, stored at 0x1F00


def _two(hw: str, sw: str, reg2: bytes, hwnum: bytes | None) -> Variant:
    marks = [(0x1EFC, _R1), (0x2000, reg2)] + ([(0x1F02, hwnum)] if hwnum else [])
    return Variant(hw, sw, 0x8000, tuple(marks), _TWO, 0xB51F, 0x1F00)


def _one(hw: str, sw: str, size: int, start: int, start_mark: bytes, end: int, end_mark: bytes) -> Variant:
    return Variant(hw, sw, size, ((start, start_mark), (end - 3, end_mark)), ((start, end),), 0, end + 1)


_Z3 = bytes(3)
_Z2 = bytes([0x00, 0x00, 0x02])
_E_4F = bytes([0x40, 0x22, 0x13, 0x4F])
_E_44 = bytes([0xFF, 0xFF, 0xFF, 0x44])

VARIANTS: dict[str, Variant] = {
    "157_165": _two("0 261 200 157", "165", bytes([0x02, 0x25, 0x59, 0xFF]), b"751"),
    "173": _two("0 261 200 173", "", bytes([0x02, 0x25, 0x52, 0xFF]), None),
    "590_597": _two("0 261 203 590", "597", bytes([0x02, 0x27, 0xD1, 0xFF]), b"095"),
    "950_167": _two("0 261 200 950", "167", bytes([0x02, 0x26, 0xB0, 0xFF]), b"059"),
    "990_070": _two("0 261 200 990", "070", bytes([0x02, 0x26, 0xB0, 0xFF]), b"099"),
    "402_098": _one("0 261 200 402", "098", 0x8000, 0x6AFE, _Z3, 0x7B15, _E_4F),
    "402_599": _one("0 261 200 402", "599", 0x8000, 0x6AFE, _Z3, 0x7B31, _E_44),
    "403_547": _one("0 261 200 403", "547", 0x8000, 0x69FE, _Z3, 0x797F, _E_4F),
    "403_950": _one("0 261 200 403", "950", 0x8000, 0x69FE, _Z3, 0x799B, _E_4F),
    "404_689": _one("0 261 200 404", "689", 0x10000, 0xBFFE, _Z3, 0xD147, _E_44),
    "405_951": _one("0 261 200 405", "951", 0x10000, 0x69FE, _Z3, 0x799B, bytes([0x45, 0xA1, 0x53, 0x48])),
    "413_609": _one("0 261 200 413", "609", 0x10000, 0xE000, _Z2, 0xF7A5, _E_44),
    "413_623": _one("0 261 200 413", "623", 0x10000, 0xD000, _Z2, 0xE7AF, _E_44),
    "413_715": _one("0 261 200 413", "715", 0x10000, 0xD000, _Z2, 0xE7C1, _E_44),
    "484_582": _one("0 261 203 484", "582", 0x10000, 0xDBFE, _Z3, 0xED5F, bytes([0x37, 0xEC, 0x49, 0xEC])),
}


class MotronicPlugin:
    verifies = True
    source = SOURCE
    licence = LICENCE

    def __init__(self, key: str, var: Variant):
        self.key = key
        self.var = var
        self.name = f"motronic_bmw_{key}"
        self.families = (f"bosch_motronic_{key}",)
        sw = f", software {var.sw}" if var.sw else ""
        self.description_nl = (f"Bosch Motronic (BMW DME {var.hw}{sw}): controleert en corrigeert de 16-bit bytesom op "
                               f"0x{var.store:X}, zoals motronic-checksum (MIT). Alleen als de herkenningsbytes van precies "
                               f"deze variant kloppen. {NOT_TESTED}")

    def _recognised(self, data: bytes) -> str | None:
        v = self.var
        if len(data) != v.size:
            return f"Verkeerde grootte: {len(data)} bytes, verwacht {v.size}."
        for at, want in v.marks:
            if data[at:at + len(want)] != want:
                return f"Herkenningsbytes op 0x{at:X} kloppen niet: dit is niet de variant {v.hw} {v.sw}".rstrip() + "."
        return None

    def _sum(self, data: bytes) -> tuple[int, int]:
        v = self.var
        s = v.init
        for a, b in v.regions:
            s = add8_u16(data[a:b + 1], s)
        return struct.unpack_from(">H", data, v.store)[0], s

    def output_spans(self, size: int) -> list[tuple[int, int]]:
        return [(self.var.store, self.var.store + 2)] if size == self.var.size else []

    def report(self, data: bytes) -> dict:
        data = bytes(data)
        why = self._recognised(data)
        base = {"plugin": self.name, "source": SOURCE, "licence": LICENCE, "tested": NOT_TESTED,
                "view": {"variant": self.key, "hw": self.var.hw, "sw": self.var.sw}}
        if why:
            return {**base, "ok": False, "text": why, "checks": []}
        st, co = self._sum(data)
        area = ", ".join(f"0x{a:X}-0x{b:X}" for a, b in self.var.regions)
        check = {"name": "Bytesom 16 bit", "area": area, "stored": f"0x{st:04X}", "computed": f"0x{co:04X}",
                 "ok": st == co, "source": ""}
        return {**base, "ok": st == co, "checks": [check],
                "text": "Checksum klopt." if st == co else "Checksum klopt niet."}

    def verify(self, data: bytes) -> bool:
        return self.report(data)["ok"] is True

    def fix(self, data: bytes) -> bytes:
        why = self._recognised(bytes(data))
        if why:
            raise ChecksumError(_t("Niet gecorrigeerd: {why}", why=why))
        buf = bytearray(data)
        _st, co = self._sum(bytes(buf))
        buf[self.var.store:self.var.store + 2] = struct.pack(">H", co)
        out = bytes(buf)
        if not self.verify(out):
            raise ChecksumError(_t("Corrigeren lukte niet (de checksumplaats ligt in het gesommeerde gebied)."))
        return out


PLUGINS = tuple(MotronicPlugin(k, v) for k, v in VARIANTS.items())
_BY_FAMILY = {p.families[0]: p for p in PLUGINS}


def plugin_for(family: str) -> MotronicPlugin | None:
    return _BY_FAMILY.get(family)
