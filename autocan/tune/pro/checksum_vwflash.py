"""Checksum plug-ins re-implemented from bri3d/VW_Flash (BSD 2-Clause): Simos CAL (CRC header + ECM3 sum), DSG DQ250-MQB,
DSG DQ381 and Haldex Gen5 (4motion).

Simos8 and Simos10 (added 2027-01-01 from lib/modules/simos8.py and simos10.py, commit 293f46d): same CAL header, other block
layout (CAL is block 3, a 2 MiB image). The same CRC and ECM3 rules apply.

Source: https://github.com/bri3d/VW_Flash , files lib/checksum.py, lib/fastcrc.py, lib/dsg_checksum.py,
lib/dq381_checksum.py, lib/haldex_checksum.py and the layout numbers in lib/modules/{simos18,simos1810,simos16,simos12,
simosshared,dq250mqb,dq381,haldex4motion}.py (read 2026-12-16). Copyright (c) 2022-2024, Brian Ledbetter and contributors,
BSD 2-Clause; the full notice is in docs/research/tune-pro-bronnen.md. Only integrity checksums were taken: NOT the
encryption keys, NOT the RSA/CBOOT patches, NOT the seed-key scripts, NOT the LZSS code (GPL) of that project (T1).

Behaviour is VW_Flash's, with these documented differences (all fail closed):
- an image size that is neither the block length nor the "full bin" size of a layout is refused ("onbekend");
- a CRC header with 0 areas, or areas outside the block, counts as not verified (VW_Flash would crash or accept);
- ECM3 addresses: first from the CAL itself (VW_Flash's own first choice when ASW1 is present), else from ASW1 in a full
  image, else from VW_Flash's box_codes.csv by calibration version; none found = not verified, never guessed;
- the 64-bit ECM3 sum is kept modulo 2**64 (VW_Flash would raise on overflow when writing);
- fix() re-verifies its own result and raises when it does not verify.
Nothing here has been tested on a real car or ECU.
"""
from __future__ import annotations

from ...i18n import t as _t
import struct
import zlib
from dataclasses import dataclass

from ..checksum import ChecksumError
from .checksum_algos import crc32_msb, inverted_add16_le, jamcrc
from .checksum_vwflash_ecm3 import ECM3_BY_CAL_VERSION

SOURCE = "https://github.com/bri3d/VW_Flash"
LICENCE = "BSD-2-Clause"
NOT_TESTED = "Niet getest op een echte auto of ECU."
M64 = (1 << 64) - 1


def _u32le(b: bytes, at: int) -> int:
    return struct.unpack_from("<I", b, at)[0]


def _check(name: str, area: str, stored: int | None, computed: int | None, ok: bool | None, source: str = "",
           digits: int = 8) -> dict:
    fmt = (lambda x: None if x is None else f"0x{x:0{digits}X}")
    return {"name": name, "area": area, "stored": fmt(stored), "computed": fmt(computed), "ok": ok, "source": source}


class _Base:
    """Common report/verify/fix plumbing. Subclasses implement _checks(data) -> (checks, view) and _fix(buf)."""
    name = ""
    families: tuple[str, ...] = ()
    verifies = True
    description_nl = ""
    source = SOURCE
    licence = LICENCE

    def report(self, data: bytes) -> dict:
        data = bytes(data)
        try:
            checks, view = self._checks(data)
        except ChecksumError as e:
            return {"plugin": self.name, "ok": False, "text": str(e), "checks": [], "view": None,
                    "source": self.source, "licence": self.licence, "tested": NOT_TESTED}
        ok = bool(checks) and all(c["ok"] is True for c in checks)
        text = ("Alle checksums in het gecontroleerde gebied kloppen." if ok else
                "Niet bevestigd: " + "; ".join(f"{c['name']}: {'klopt niet' if c['ok'] is False else 'onbekend'}"
                                               for c in checks if c["ok"] is not True) + ".")
        return {"plugin": self.name, "ok": ok, "text": text, "checks": checks, "view": view, "source": self.source,
                "licence": self.licence, "tested": NOT_TESTED}

    def verify(self, data: bytes) -> bool:
        return self.report(data)["ok"] is True

    def fix(self, data: bytes) -> bytes:
        buf = bytearray(data)
        self._fix(buf)
        out = bytes(buf)
        rep = self.report(out)
        if not rep["ok"]:
            raise ChecksumError(_t("Corrigeren lukte niet ({name}): {v}", name=self.name, v=rep['text']))
        return out

    # subclasses
    def _checks(self, data: bytes) -> tuple[list[dict], dict]:  # pragma: no cover - abstract
        raise NotImplementedError

    def _fix(self, buf: bytearray) -> None:  # pragma: no cover - abstract
        raise NotImplementedError


# ---------------------------------------------------------------------------------------------------------------------
# Simos CAL
# ---------------------------------------------------------------------------------------------------------------------
CRC_HEADER = 0x300            # simosshared.checksum_block_location[5]
ECM3_AT = 0x400               # simosshared.ecm3_cal_monitor_checksum
ECM3_OLD_AT = ECM3_AT + 56    # "oldschool" location when CAL[0x438] > 0 (checksum.validate_ecm3)
ECM3_ASW1 = 0x520             # simosshared.ecm3_cal_monitor_addresses
ECM3_ASW1_EARLY = 0x540       # simosshared.ecm3_cal_monitor_addresses_early
ECM3_CACHED = 0x20000000      # simosshared.ecm3_cal_monitor_offset_cached
VERSION_AT = (0x23, 0x2B)     # simosshared.software_version_location_simos[5]
MAX_AREAS = 64


@dataclass(frozen=True, slots=True)
class SimosLayout:
    label: str
    cal_base: int
    cal_len: int
    full_size: int
    full_cal: int
    asw1_base: int
    full_asw1: int


# Numbers from VW_Flash lib/modules/*.py (base_addresses_*, block_lengths_*, *_binfile_offsets, *_binfile_size).
L_S18_1 = SimosLayout("Simos18.1/18.6", 0xA0800000, 0x7FC00, 4194304, 0x200000, 0x80040000, 0x40000)
L_S16 = SimosLayout("Simos16", 0xA0800000, 0x7FC00, 4194304, 0x200000, 0x80040000, 0x40000)
L_S18_10 = SimosLayout("Simos18.10/18.41", 0xA0820000, 0x9FC00, 4194304, 0x220000, 0x80020000, 0x20000)
L_S12 = SimosLayout("Simos12/12.2", 0xA0040000, 0x6FC00, 4194304, 0x40000, 0x800C0000, 0xC0000)
L_S8 = SimosLayout("Simos8", 0xA0040000, 0x3C000, 2097152, 0x40000, 0x80080000, 0x80000)
L_S10 = SimosLayout("Simos10", 0xA01C0000, 0x3C000, 2097152, 0x1C0000, 0x80020000, 0x20000)


class SimosCalPlugin(_Base):
    def __init__(self, name: str, families: tuple[str, ...], layouts: tuple[SimosLayout, ...]):
        self.name = name
        self.families = families
        self.layouts = layouts
        labels = ", ".join(sorted({lay.label for lay in layouts}))
        self.description_nl = (
            f"Continental {labels}: controleert en corrigeert de CRC32 van het kalibratieblok (CAL, kop op 0x300) en de "
            "ECM3-som (0x400) zoals het open-source project VW_Flash (BSD-2-Clause) dat doet. Alleen het CAL-blok wordt "
            "gecontroleerd, ook in een volledig beeld; ASW/CBOOT en een eventuele handtekening niet. Zonder bekende "
            f"ECM3-adressen geldt het beeld als niet gecontroleerd. {NOT_TESTED}")

    # view = where the CAL block sits in `data`
    def _views(self, size: int) -> list[tuple[SimosLayout, int, str]]:
        out = []
        for lay in self.layouts:
            if size == lay.cal_len:
                out.append((lay, 0, "cal"))
            elif size == lay.full_size:
                out.append((lay, lay.full_cal, "volledig"))
        uniq = {(lay.cal_base, lay.cal_len, lay.full_cal, lay.asw1_base, lay.full_asw1, off, m): (lay, off, m)
                for lay, off, m in out}
        return list(uniq.values())

    def _view(self, size: int) -> tuple[SimosLayout, int, str]:
        views = self._views(size)
        if not views:
            sizes = sorted({lay.cal_len for lay in self.layouts} | {lay.full_size for lay in self.layouts})
            raise ChecksumError(_t("Onbekend formaat: {size} bytes. Verwacht een CAL-blok of volledig beeld van {v} bytes.", size=size, v=', '.join(str(s) for s in sizes)))
        if len(views) > 1:
            raise ChecksumError(_t("Deze grootte past bij meer dan één Simos-indeling: kies de precieze familie (bijvoorbeeld simos18_1 of simos18_10)."))
        return views[0]

    def output_spans(self, size: int) -> list[tuple[int, int]]:
        try:
            _lay, off, _m = self._view(size)
        except ChecksumError:
            return []
        # The ECM3 sum sits at 0x400 or (old layout) 0x438; which one depends on the data, so both are declared.
        return [(off + CRC_HEADER + 4, off + CRC_HEADER + 8), (off + ECM3_AT, off + ECM3_AT + 8),
                (off + ECM3_OLD_AT, off + ECM3_OLD_AT + 8)]

    # ---- CRC header
    @staticmethod
    def _crc(cal: bytes, base: int) -> tuple[int, int]:
        stored = _u32le(cal, CRC_HEADER + 4)
        count = cal[CRC_HEADER + 8]
        if count == 0:
            raise ChecksumError(_t("De CRC-kop noemt geen gebieden."))
        if CRC_HEADER + 12 + count * 8 > len(cal):
            raise ChecksumError(_t("De CRC-kop valt buiten het blok."))
        blob = bytearray()
        for i in range(count):
            a = _u32le(cal, CRC_HEADER + 12 + 8 * i) - base
            b = _u32le(cal, CRC_HEADER + 16 + 8 * i) - base
            if not (0 <= a <= b < len(cal)):
                raise ChecksumError(_t("Een CRC-gebied ligt buiten het CAL-blok (verkeerde familie of beschadigd beeld)."))
            blob += cal[a:b + 1]
        return stored, crc32_msb(bytes(blob), 0)

    # ---- ECM3
    @staticmethod
    def _to_cal(addr: int, base: int) -> int:
        off = addr - base
        return addr + ECM3_CACHED - base if off < 0 else off

    def _ecm3_addresses(self, data: bytes, lay: SimosLayout, off: int, mode: str) -> tuple[list[int], str] | None:
        cal = data[off:off + lay.cal_len]
        count = _u32le(cal, ECM3_AT + 16)
        if 0 < count <= MAX_AREAS and _u32le(cal, ECM3_AT + 24) > 0:
            addrs = [self._to_cal(_u32le(cal, ECM3_AT + 24 + 4 * i), lay.cal_base) for i in range(count * 2)]
            if addrs[0] >= 0:
                return addrs, "adressen uit het CAL-blok"
        if mode == "volledig" and 0 < count <= MAX_AREAS:
            asw1 = data[lay.full_asw1:]
            for at, what in ((ECM3_ASW1, "ASW1 (0x520)"), (ECM3_ASW1_EARLY, "ASW1 vroege versie (0x540)")):
                if at + 8 * count > len(asw1):
                    continue
                addrs = [self._to_cal(_u32le(asw1, at + 4 * i), lay.cal_base) for i in range(count * 2)]
                if addrs[0] >= 0:
                    return addrs, f"adressen uit {what}"
        try:
            version = cal[VERSION_AT[0]:VERSION_AT[1]].decode("ascii")
        except UnicodeDecodeError:
            return None
        row = ECM3_BY_CAL_VERSION.get(version)
        if row is not None:
            return [row[0], row[1]], f"VW_Flash box_codes.csv ({version}, {row[2]})"
        return None

    @staticmethod
    def _ecm3_sum(cal: bytes, addrs: list[int]) -> tuple[int, int, int]:
        """(stored, computed, stored_at)."""
        s = (_u32le(cal, ECM3_AT + 8) << 32) + _u32le(cal, ECM3_AT + 12)
        for i in range(0, len(addrs), 2):
            a, b = addrs[i], addrs[i + 1]
            if not (0 <= a <= b <= len(cal)) or b - a > len(cal):
                raise ChecksumError(_t("Een ECM3-gebied ligt buiten het CAL-blok."))
            for j in range(a, b, 4):
                if j + 4 > len(cal):
                    raise ChecksumError(_t("Een ECM3-gebied ligt buiten het CAL-blok."))
                s += _u32le(cal, j)
        at = ECM3_OLD_AT if cal[ECM3_OLD_AT] > 0 else ECM3_AT
        stored = (_u32le(cal, at) << 32) + _u32le(cal, at + 4)
        return stored, s & M64, at

    def _checks(self, data: bytes) -> tuple[list[dict], dict]:
        lay, off, mode = self._view(len(data))
        cal = data[off:off + lay.cal_len]
        view = {"layout": lay.label, "mode": mode, "cal_offset": off, "cal_size": lay.cal_len}
        checks = []
        try:
            st, co = self._crc(cal, lay.cal_base)
            checks.append(_check("CRC32 (CAL-kop 0x300)", f"0x{off + CRC_HEADER + 4:X}", st, co, st == co))
        except ChecksumError as e:
            checks.append(_check("CRC32 (CAL-kop 0x300)", str(e), None, None, None))
        found = self._ecm3_addresses(data, lay, off, mode)
        if found is None:
            checks.append(_check("ECM3-som", "onbekend: geen ECM3-adressen gevonden (niet in CAL, ASW1 of de "
                                 "VW_Flash-lijst)", None, None, None, "", 16))
        else:
            addrs, src = found
            try:
                st, co, at = self._ecm3_sum(cal, addrs)
                checks.append(_check("ECM3-som", f"0x{off + at:X}", st, co, st == co, src, 16))
            except ChecksumError as e:
                checks.append(_check("ECM3-som", str(e), None, None, None, src, 16))
        return checks, view

    def _fix(self, buf: bytearray) -> None:
        data = bytes(buf)
        lay, off, mode = self._view(len(data))
        found = self._ecm3_addresses(data, lay, off, mode)
        if found is None:
            raise ChecksumError(_t("ECM3-adressen onbekend: AutoCAN corrigeert dit beeld niet (anders zou alleen de CRC kloppen en de ECM3-som niet)."))
        cal = bytearray(buf[off:off + lay.cal_len])
        _st, co, at = self._ecm3_sum(bytes(cal), found[0])          # ECM3 first: the CRC area can include it
        cal[at:at + 4] = struct.pack("<I", co >> 32)
        cal[at + 4:at + 8] = struct.pack("<I", co & 0xFFFFFFFF)
        _st, crc = self._crc(bytes(cal), lay.cal_base)
        cal[CRC_HEADER + 4:CRC_HEADER + 8] = struct.pack("<I", crc)
        buf[off:off + lay.cal_len] = cal


# ---------------------------------------------------------------------------------------------------------------------
# Block-based plug-ins (DSG DQ250-MQB, DQ381, Haldex)
# ---------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Block:
    name: str
    length: int | None        # None = variable (Haldex CAL)
    full_offset: int | None   # offset in a full image; None = full image not supported for this block


class _BlockPlugin(_Base):
    blocks: tuple[Block, ...] = ()
    full_size: int | None = None

    def _layout(self, size: int) -> list[tuple[Block, int, int]]:
        """[(block, offset, length)] for this image size."""
        if self.full_size is not None and size == self.full_size:
            out = []
            for b in self.blocks:
                if b.full_offset is None or b.length is None:
                    raise ChecksumError(_t("Volledig beeld: de lengte van een blok is niet vast, dus AutoCAN controleert alleen losse blokken voor deze familie."))
                out.append((b, b.full_offset, b.length))
            return out
        for b in self.blocks:
            if b.length == size:
                return [(b, 0, size)]
        var = [b for b in self.blocks if b.length is None]
        if var:
            return [(var[0], 0, size)]
        sizes = sorted({b.length for b in self.blocks if b.length} | ({self.full_size} if self.full_size else set()))
        raise ChecksumError(_t("Onbekend formaat: {size} bytes (verwacht {v} bytes).", size=size, v=', '.join(str(s) for s in sizes)))

    def output_spans(self, size: int) -> list[tuple[int, int]]:
        try:
            return [(off + a, off + b) for blk, off, ln in self._layout(size) for a, b in [self._slot(blk, ln)]]
        except ChecksumError:
            return []

    def _checks(self, data: bytes) -> tuple[list[dict], dict]:
        lay = self._layout(len(data))
        checks = []
        for blk, off, ln in lay:
            part = data[off:off + ln]
            try:
                st, co = self._block(blk, part)
                a, _b = self._slot(blk, ln)
                checks.append(_check(f"Blok {blk.name}", f"0x{off + a:X}", st, co, st == co, "", self._digits))
            except ChecksumError as e:
                checks.append(_check(f"Blok {blk.name}", str(e), None, None, None))
        mode = "volledig" if len(lay) > 1 or (lay and lay[0][1] > 0) else "blok"
        return checks, {"mode": mode, "blocks": [b.name for b, _o, _l in lay]}

    def _fix(self, buf: bytearray) -> None:
        for blk, off, ln in self._layout(len(buf)):
            part = bytes(buf[off:off + ln])
            _st, co = self._block(blk, part)
            a, b = self._slot(blk, ln)
            buf[off + a:off + b] = self._pack(co)

    _digits = 8

    def _slot(self, blk: Block, ln: int) -> tuple[int, int]:  # pragma: no cover - abstract
        raise NotImplementedError

    def _block(self, blk: Block, part: bytes) -> tuple[int, int]:  # pragma: no cover - abstract
        raise NotImplementedError

    def _pack(self, value: int) -> bytes:  # pragma: no cover - abstract
        raise NotImplementedError


class Dq250MqbPlugin(_BlockPlugin):
    """dsg_checksum.validate: JAMCRC over the block minus its last 4 bytes, stored little-endian in those 4 bytes."""
    name = "vwflash_dq250_mqb"
    families = ("dq250_mqb",)
    # dq250mqb.block_lengths_dsg / dsg_binfile_offsets / dsg_binfile_size; DRIVER (block 2) has no internal checksum.
    blocks = (Block("CAL", 0x20000, 0x30000), Block("ASW", 0x130000, 0x50000))
    full_size = 1572864
    description_nl = ("VW DSG DQ250 (MQB): controleert en corrigeert de JAMCRC aan het einde van het CAL- en ASW-blok, "
                      f"zoals VW_Flash (BSD-2-Clause). Een eventuele handtekening wordt niet gecontroleerd. {NOT_TESTED}")

    def _slot(self, blk, ln):
        return ln - 4, ln

    def _block(self, blk, part):
        return _u32le(part, len(part) - 4), jamcrc(part[:-4])

    def _pack(self, value):
        return struct.pack("<I", value)


class Dq381Plugin(_BlockPlugin):
    """dq381_checksum.validate: CRC-32 (zlib) over [start, end] (big-endian addresses at 0x38/0x3C minus the block base),
    stored big-endian at 0x44."""
    name = "vwflash_dq381"
    families = ("dq381",)
    # dq381.block_base_address_dsg (= full image offsets) and block_lengths_dsg.
    blocks = (Block("BOOT", 0x1FE00, 0x010200), Block("ASW", 0x10FE00, 0x030200), Block("CAL", 0x3FE00, 0x140200))
    full_size = 0x180000
    description_nl = ("VW DSG DQ381: controleert en corrigeert de CRC32 van BOOT-, ASW- en CAL-blok (adressen in de blokkop), "
                      f"zoals VW_Flash (BSD-2-Clause). Een eventuele handtekening wordt niet gecontroleerd. {NOT_TESTED}")

    def _slot(self, blk, ln):
        return 0x44, 0x48

    def _block(self, blk, part):
        if len(part) < 0x48:
            raise ChecksumError(_t("Het blok is te klein voor een DQ381-kop."))
        base = blk.full_offset or 0
        a = struct.unpack_from(">I", part, 0x38)[0] - base
        b = struct.unpack_from(">I", part, 0x3C)[0] - base
        if not (0 <= a <= b < len(part)):
            raise ChecksumError(_t("Het CRC-gebied in de blokkop ligt buiten het blok."))
        return struct.unpack_from(">I", part, 0x44)[0], zlib.crc32(part[a:b + 1]) & 0xFFFFFFFF

    def _pack(self, value):
        return struct.pack(">I", value)


class HaldexPlugin(_BlockPlugin):
    """haldex_checksum.validate: 0xFFFF minus the 16-bit sum of LE words of the block without its 10-byte checksum record,
    stored little-endian at record + 8."""
    name = "vwflash_haldex4motion"
    families = ("haldex4motion",)
    # haldex4motion.checksum_block_location (CAL 0x10, ASW 0x200) and block_lengths_haldex (ASW 0x3DB80; CAL varies with
    # the software version according to VW_Flash, so a full 327680-byte image is refused).
    blocks = (Block("ASW", 0x3DB80, None), Block("CAL", None, None))
    full_size = 327680
    _digits = 4
    _LOC = {"CAL": 0x10, "ASW": 0x200}
    description_nl = ("VW Haldex Gen5 (4motion): controleert en corrigeert de 16-bitsom van een los CAL- of ASW-blok, zoals "
                      "VW_Flash (BSD-2-Clause). Een volledig beeld wordt niet gecontroleerd: de lengte van het CAL-blok "
                      f"verschilt per softwareversie. {NOT_TESTED}")

    def _slot(self, blk, ln):
        loc = self._LOC[blk.name]
        return loc + 8, loc + 10

    def _block(self, blk, part):
        loc = self._LOC[blk.name]
        if len(part) < loc + 0xA:
            raise ChecksumError(_t("Het blok is te klein voor een Haldex-checksum."))
        if len(part) % 2:
            raise ChecksumError(_t("Oneven lengte: dit is geen Haldex-blok (de som werkt op 16-bitwoorden)."))
        rest = part[:loc] + part[loc + 0xA:]
        return struct.unpack_from("<H", part, loc + 8)[0], inverted_add16_le(rest)

    def _pack(self, value):
        return struct.pack("<H", value)


SIMOS18_1 = SimosCalPlugin("vwflash_simos18_1", ("simos18_1",), (L_S18_1,))
SIMOS18_10 = SimosCalPlugin("vwflash_simos18_10", ("simos18_10", "simos18_41"), (L_S18_10,))
SIMOS16 = SimosCalPlugin("vwflash_simos16", ("simos16",), (L_S16,))
SIMOS12 = SimosCalPlugin("vwflash_simos12", ("simos12", "simos12_2"), (L_S12,))
SIMOS8 = SimosCalPlugin("vwflash_simos8", ("simos8",), (L_S8,))
SIMOS10 = SimosCalPlugin("vwflash_simos10", ("simos10",), (L_S10,))
# The existing family key "simos18" (families.py) does not say which Simos18 layout: CAL blocks are told apart by length,
# a 4 MiB full image is refused as ambiguous.
SIMOS18_ANY = SimosCalPlugin("vwflash_simos18", ("simos18",), (L_S18_1, L_S18_10))
DQ250_MQB = Dq250MqbPlugin()
DQ381 = Dq381Plugin()
HALDEX4MOTION = HaldexPlugin()

PLUGINS = (SIMOS18_ANY, SIMOS18_1, SIMOS18_10, SIMOS16, SIMOS12, SIMOS10, SIMOS8, DQ250_MQB, DQ381, HALDEX4MOTION)
