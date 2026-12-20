"""Checksum registry: only "sim" (CRC32 regions) and "none"; "none" never verifies."""
from __future__ import annotations

import zlib

import pytest

from autocan.tune import checksum as ck


@pytest.fixture(autouse=True)
def _builtins_only():
    """These tests pin the built-in registry. The v5 pro plug-ins (tune/pro/checksums.register_all, run by every make_app) are
    taken out for the test and put back after it, so test order never matters."""
    from autocan.tune.pro import checksums
    ours = [p for p in checksums.PLUGINS if ck.get(p.name) is p]
    for p in ours:
        ck.unregister(p.name)
    yield
    for p in ours:
        if ck.get(p.name) is None:
            ck.register(p)


def sim_image(n=256):
    body = bytes(range(256)) * (n // 256) + bytes(n % 256)
    body = body[:n - 4]
    return body + (zlib.crc32(body) & 0xFFFFFFFF).to_bytes(4, "big")


def test_only_builtins_registered():
    names = {p["name"] for p in ck.plugins()}
    assert {"sim", "none"} <= names
    assert ck.for_family("sim").name == "sim"


@pytest.mark.parametrize("family", ["mm10ja", "bosch_med17", "bosch_mg1", "simos18", "zf_8hp", None, "", "none"])
def test_real_or_unknown_families_have_no_plugin(family):
    assert ck.for_family(family) is None


def test_sim_verify_and_fix():
    p = ck.for_family("sim")
    good = sim_image(1024)
    assert p.verify(good)
    bad = bytearray(good)
    bad[10] ^= 1
    assert not p.verify(bytes(bad))
    fixed = p.fix(bytes(bad))
    assert p.verify(fixed) and fixed[:-4] == bytes(bad)[:-4]


def test_sim_matches_simulator_layout():
    from autocan.sim import tune_ecu
    assert len(tune_ecu.SIM_CHECKSUM_REGIONS) == len(ck.SIM_REGIONS) == 1
    reg = tune_ecu.SIM_CHECKSUM_REGIONS[0]
    size = tune_ecu.SIM_FLASH_SIZE
    assert ck.SIM_REGIONS[0].resolve(size) == (reg["start"], reg["end"], reg["crc_offset"])


def test_sim_too_small_image_is_not_verified():
    assert ck.for_family("sim").verify(b"\x00\x01") is False
    with pytest.raises(ck.ChecksumError):
        ck.for_family("sim").fix(b"\x00")


def test_multiple_regions():
    regs = (ck.ChecksumRegion(0, 8, 8), ck.ChecksumRegion(12, -4, -4))
    p = ck.SimCrc32Plugin(regs)
    data = p.fix(bytes(range(40)))
    assert p.verify(data)
    assert [s == c for s, c in ck.crc32_regions(data, regs)] == [True, True]


def test_overlapping_region_refused():
    with pytest.raises(ck.ChecksumError):
        ck.ChecksumRegion(0, 10, 4).resolve(20)


def test_none_never_verifies():
    p = ck.get("none")
    assert p.verifies is False and p.families == ()
    assert p.verify(sim_image()) is False
    with pytest.raises(ck.ChecksumError):
        p.fix(b"abc")


def test_status():
    assert ck.status(sim_image(), "sim")["ok"] is True
    st = ck.status(b"abc", "mm10ja")
    assert st["ok"] is False and st["plugin"] == "none" and "niet" in st["text"]
    assert ck.status(b"\x00" * 64, "sim")["ok"] is False


class _User:
    name = "user_test"
    families = ("user_fam",)
    verifies = True
    description_nl = "test"

    def verify(self, data):
        raise RuntimeError("boom")

    def fix(self, data):
        return data


def test_register_user_plugin_and_failures_are_not_ok():
    ck.register(_User())
    try:
        assert ck.for_family("user_fam").name == "user_test"
        st = ck.status(b"x", "user_fam")
        assert st["ok"] is False and "faalde" in st["text"]
        with pytest.raises(ck.ChecksumError):
            ck.register(_User())                 # duplicate name
    finally:
        ck.unregister("user_test")
    assert ck.for_family("user_fam") is None


def test_builtins_cannot_be_replaced_or_removed():
    class Fake(_User):
        name = "sim"
    with pytest.raises(ck.ChecksumError):
        ck.register(Fake())
    with pytest.raises(ck.ChecksumError):
        ck.unregister("sim")
    with pytest.raises(ck.ChecksumError):
        ck.unregister("none")


def test_invalid_plugin_refused():
    class Bad:
        name = ""
        families = ()
    with pytest.raises(ck.ChecksumError):
        ck.register(Bad())
