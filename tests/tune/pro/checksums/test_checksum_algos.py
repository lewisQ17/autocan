"""Checksum building blocks against published catalogue check values and independent reference code."""
from __future__ import annotations

import zlib

import pytest

from autocan.tune.pro import checksum_algos as ca
from tests.tune.pro.checksums.vectors import ref_bosch_crc, ref_crc32_msb, rnd

CHECK = b"123456789"


def test_crc32_msb_matches_catalogue_mpeg2_and_bzip2():
    # reveng catalogue: CRC-32/MPEG-2 check 0x0376E6E7, CRC-32/BZIP2 check 0xFC891918 (same engine, other init/xorout)
    assert ca.crc32_msb(CHECK, 0xFFFFFFFF) == 0x0376E6E7
    assert ca.crc32_msb(CHECK, 0xFFFFFFFF) ^ 0xFFFFFFFF == 0xFC891918


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_crc32_msb_init0_matches_bitwise_reference(seed):
    d = bytes(rnd(777, seed))
    assert ca.crc32_msb(d, 0) == ref_crc32_msb(d, 0)
    assert ca.crc32_msb(b"", 0) == 0 and ca.crc32_msb(bytes(64), 0) == 0


def test_jamcrc_and_ieee_catalogue_values():
    assert ca.crc32_ieee(CHECK) == 0xCBF43926
    assert ca.jamcrc(CHECK) == 0x340BC6D9


def test_bosch_crc_is_reflected_update_without_inversion_over_whole_dwords():
    d = bytes(rnd(258, 4))
    assert ca.bosch_crc32_dwords(d, 0xFADECAFE) == ref_bosch_crc(d, 0xFADECAFE)
    assert ca.bosch_crc32_dwords(d[:256], 0xFADECAFE) == ca.bosch_crc32_dwords(d, 0xFADECAFE)   # tail ignored


def test_add_family():
    assert ca.add8_u16(bytes([0xFF, 0xFF, 0x02]), 0xFFFF) == (0xFF + 0xFF + 0x02 + 0xFFFF) & 0xFFFF
    assert ca.add32_le(bytes.fromhex("01000000 02000000"), 0xFFFFFFFF) == 2
    assert ca.add16_bosch(bytes.fromhex("0100 0200 0300 0400"), 0) == 1 + 2 + 3 + (4 << 16)
    assert ca.inverted_add16_le(bytes.fromhex("0100 0200")) == 0xFFFF - 3
    with pytest.raises(ca.ChecksumError):
        ca.inverted_add16_le(b"\x01\x02\x03")


def test_calculator_range_and_errors():
    d = bytes(rnd(4096, 7))
    r = ca.calculate(d, "crc32_ieee", 16, 1040)
    assert r["value"] == zlib.crc32(d[16:1040]) and r["hex"] == f"0x{zlib.crc32(d[16:1040]):08X}" and r["bytes"] == 1024
    assert ca.calculate(d, "crc32_msb", 0, 100, init=0)["value"] == ref_crc32_msb(d[:100], 0)
    assert {a["id"] for a in ca.algorithms()} >= {"crc32_ieee", "jamcrc", "crc32_msb", "bosch_crc32", "add8_u16",
                                                   "add16_le", "add16_be", "add32_le", "add32_be"}
    for bad in [("nope", 0, 4), ("crc32_ieee", 10, 5), ("crc32_ieee", 0, 5000), ("crc32_ieee", -1, 4)]:
        with pytest.raises(ca.ChecksumError):
            ca.calculate(d, *bad)
    with pytest.raises(ca.ChecksumError):
        ca.calculate(d, "add32_le", 0, 6)          # not a whole number of 32-bit words
