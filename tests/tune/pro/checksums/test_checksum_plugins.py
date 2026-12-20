"""Ported checksum plug-ins on self-built images: verify, fix only the declared bytes, fail closed when unsure."""
from __future__ import annotations

import inspect
import re
import struct

import pytest

from autocan.tune import checksum as ck
from autocan.tune.pro import checksum_families as cf
from autocan.tune.pro import checksum_medc17 as med
from autocan.tune.pro import checksum_motronic as mot
from autocan.tune.pro import checksum_vwflash as vw
from autocan.tune.pro import checksums
from tests.tune.pro.checksums import vectors as v


def changed(a: bytes, b: bytes) -> list[int]:
    return [i for i in range(len(a)) if a[i] != b[i]]


def inside(idx: list[int], spans: list[tuple[int, int]]) -> bool:
    return all(any(s <= i < e for s, e in spans) for i in idx)


def flip(b: bytes, at: int) -> bytes:
    x = bytearray(b)
    x[at] ^= 0x5A
    return bytes(x)


# ---- Simos ---------------------------------------------------------------------------------------------------------------
S18 = vw.SIMOS18_1


def test_simos_cal_block_verify_and_fix_with_ecm3_in_cal():
    cal = bytes(v.simos_cal())
    assert S18.verify(cal)
    rep = S18.report(cal)
    assert rep["ok"] and [c["ok"] for c in rep["checks"]] == [True, True]
    bad = flip(cal, 0x1000)                         # inside the CRC area and not in the ECM3 range
    assert not S18.verify(bad)
    fixed = S18.fix(bad)
    assert S18.verify(fixed)
    assert inside(changed(bad, fixed), S18.output_spans(len(cal)))
    bad2 = flip(cal, v.ECM3_RANGE[0] + 8)           # ECM3 range only: the ECM3 sum changes, then the CRC (covers 0x400)
    assert not S18.verify(bad2)
    fixed2 = S18.fix(bad2)
    assert S18.verify(fixed2) and inside(changed(bad2, fixed2), S18.output_spans(len(cal)))
    assert set(range(0x400, 0x408)) & set(changed(bad2, fixed2))


def test_simos_bytes_outside_the_areas_are_not_covered_and_scope_is_said():
    cal = bytes(v.simos_cal())
    assert S18.verify(flip(cal, 0x7F000))           # outside every declared area: the plug-in cannot see it
    assert "CAL" in S18.description_nl and "niet getest" in S18.description_nl.lower()


def test_simos_full_bin_reads_ecm3_addresses_from_asw1():
    full = bytes(v.simos_full_bin())
    assert S18.verify(full)
    rep = S18.report(full)
    assert rep["view"]["mode"] == "volledig" and "ASW1" in rep["checks"][1]["source"]
    bad = flip(full, v.S18_FULL_CAL + 0x1000)
    fixed = S18.fix(bad)
    assert S18.verify(fixed)
    assert inside(changed(bad, fixed), S18.output_spans(len(full)))
    assert all(v.S18_FULL_CAL <= i < v.S18_FULL_CAL + v.S18_CAL_LEN for i in changed(bad, fixed))


def test_simos_ecm3_from_vw_flash_csv_by_calibration_version():
    s12 = vw.SIMOS12
    cal = v.simos_cal(base=v.S12_CAL_BASE, length=v.S12_CAL_LEN, ecm3="none", version=b"SC200EB0", seed=11)
    v._simos_finish(cal, (52420, 58108))            # VW_Flash box_codes.csv row SC200EB0 (Simos12.2)
    cal = bytes(cal)
    assert s12.verify(cal)
    assert "box_codes.csv" in s12.report(cal)["checks"][1]["source"]


def test_simos_unknown_ecm3_fails_closed():
    cal = bytes(v.simos_cal(ecm3="none", version=b"ZZTEST00"))
    rep = S18.report(cal)
    assert not S18.verify(cal) and not rep["ok"]
    assert rep["checks"][0]["ok"] is True and rep["checks"][1]["ok"] is None
    with pytest.raises(ck.ChecksumError):
        S18.fix(cal)


def test_simos_unknown_size_and_ambiguous_layouts_refused():
    assert not S18.verify(bytes(1000))
    with pytest.raises(ck.ChecksumError):
        S18.fix(bytes(1000))
    generic = vw.SIMOS18_ANY
    assert generic.verify(bytes(v.simos_cal()))      # CAL block length is unambiguous
    rep = generic.report(bytes(v.S18_FULL))
    assert rep["ok"] is False and "meer dan één" in rep["text"]
    assert generic.output_spans(v.S18_FULL) == []


def test_simos_garbage_header_is_not_a_crash():
    cal = bytearray(v.simos_cal())
    cal[0x308] = 3
    cal[0x324:0x328] = struct.pack("<I", 0xFFFFFFFF)  # address far outside the CAL
    assert S18.verify(bytes(cal)) is False
    cal[0x308] = 0
    assert S18.verify(bytes(cal)) is False            # no areas = nothing proven


# ---- DSG / Haldex --------------------------------------------------------------------------------------------------------
def test_dq250_block_and_full_bin():
    p = vw.DQ250_MQB
    cal = bytes(v.dq250_block(0x20000, 21))
    assert p.verify(cal)
    bad = flip(cal, 100)
    fixed = p.fix(bad)
    assert p.verify(fixed) and changed(bad, fixed) and inside(changed(bad, fixed), p.output_spans(len(cal)))
    full = bytearray(v.rnd(1572864, 22))
    full[0x30000:0x50000] = v.dq250_block(0x20000, 23)
    full[0x50000:0x180000] = v.dq250_block(0x130000, 24)
    full = bytes(full)
    assert p.verify(full)
    assert len(p.report(full)["checks"]) == 2
    assert not p.verify(flip(full, 0x60000))
    assert p.verify(p.fix(flip(full, 0x60000)))


def test_dq381_block_and_full_bin():
    p = vw.DQ381
    cal = bytes(v.dq381_block(0x3FE00, 0x140200, 31))
    assert p.verify(cal)
    bad = flip(cal, 0x2000)
    fixed = p.fix(bad)
    assert p.verify(fixed) and inside(changed(bad, fixed), p.output_spans(len(cal)))
    full = bytearray(v.rnd(0x180000, 32))
    full[0x10200:0x30000] = v.dq381_block(0x1FE00, 0x10200, 33)
    full[0x30200:0x140000] = v.dq381_block(0x10FE00, 0x30200, 34)
    full[0x140200:0x180000] = v.dq381_block(0x3FE00, 0x140200, 35)
    assert p.verify(bytes(full)) and len(p.report(bytes(full))["checks"]) == 3


def test_haldex_cal_and_asw_blocks_full_bin_refused():
    p = vw.HALDEX4MOTION
    cal = bytes(v.haldex_block(0x333E, 0x10, 41))
    assert p.verify(cal)
    bad = flip(cal, 0x200)
    fixed = p.fix(bad)
    assert p.verify(fixed) and changed(bad, fixed) and set(changed(bad, fixed)) <= {0x18, 0x19}
    asw = bytes(v.haldex_block(0x3DB80, 0x200, 42))
    assert p.verify(asw)
    assert not p.verify(bytes(327680))
    assert "lengte" in p.report(bytes(327680))["text"]
    assert not p.verify(bytes(0x333F))                # odd length: refused


# ---- Motronic ------------------------------------------------------------------------------------------------------------
def test_motronic_173_and_402_variants():
    p173 = mot.plugin_for("bosch_motronic_173")
    img = bytes(v.motronic_173())
    assert p173.verify(img)
    bad = flip(img, 0x4000)
    fixed = p173.fix(bad)
    assert p173.verify(fixed) and inside(changed(bad, fixed), p173.output_spans(len(img)))
    p402 = mot.plugin_for("bosch_motronic_402_098")
    img2 = bytes(v.motronic_402_098())
    assert p402.verify(img2) and not p173.verify(img2)
    with pytest.raises(ck.ChecksumError):
        p173.fix(img2)                                 # wrong variant signature: never "fix" a file we do not recognise
    assert p402.report(img2)["checks"][0]["stored"] == p402.report(img2)["checks"][0]["computed"]


def test_motronic_variant_table_is_complete():
    assert len(mot.VARIANTS) == 15
    assert {p.families[0] for p in mot.PLUGINS} == {f"bosch_motronic_{k}" for k in mot.VARIANTS}


# ---- MED17/EDC17 report (verify only, not a plug-in) ---------------------------------------------------------------------
def test_medc17_report_on_synthetic_block():
    img = bytes(v.medc17_image())
    rep = med.analyse(img)
    assert rep["blocks"] and rep["blocks"][0]["type"] == 0x60
    algos = [c["algorithm"] for c in rep["checks"]]
    assert algos == ["ADD32", "CRC32", "ADD16"] and all(c["ok"] for c in rep["checks"]) and rep["ok"]
    for at in (0x150, 0x250, 0x350):
        r2 = med.analyse(flip(img, at))
        assert not r2["ok"] and sum(1 for c in r2["checks"] if c["ok"] is False) == 1
    assert med.analyse(bytes(4096))["ok"] is False      # no block found = not verified
    assert "RSA" in rep["text"] and "corrigeert" in rep["text"]


# ---- registration + coverage -------------------------------------------------------------------------------------------
def test_register_all_is_idempotent_and_maps_families():
    names = checksums.register_all()
    assert names == checksums.register_all()
    assert ck.for_family("simos18_1") is vw.SIMOS18_1
    assert ck.for_family("dq250_mqb") is vw.DQ250_MQB
    assert ck.for_family("mm10ja") is None             # nothing public: stays without a plug-in
    assert ck.for_family("bosch_med17") is None         # report only, never a verifying plug-in
    assert ck.status(bytes(v.simos_cal()), "simos18_1")["ok"] is True
    spans = ck.output_spans("simos18_1", v.S18_CAL_LEN)
    assert (0x304, 0x308) in spans


def test_coverage_table_is_honest():
    rows = {r["family"]: r for r in cf.coverage()}
    assert rows["mm10ja"]["checksum"] == "nee" and "onbekend" in rows["mm10ja"]["notes_nl"].lower()
    assert rows["bosch_med17"]["checksum"] == "alleen_controle"
    for r in rows.values():
        assert r["checksum"] in ("ja", "alleen_controle", "nee")
        if r["checksum"] != "nee" and r["family"] != "sim":
            assert r["source"].startswith("https://") and r["licence"] in ("BSD-2-Clause", "MIT", "eigen")
    for fam in cf.NEW_FAMILY_KEYS:
        assert re.fullmatch(r"[a-z0-9_]+", fam)


def test_no_forbidden_material_in_ported_code():
    """T1: integrity checksums only. No seed-key, RSA/signature forging, encryption keys or CVN manipulation."""
    for mod in (vw, mot, med, checksums, cf):
        src = inspect.getsource(mod)
        names = re.findall(r"def (\w+)", src) + re.findall(r"^(\w+)\s*=", src, re.M)
        for n in names:
            assert not re.search(r"rsa|forge|bleichen|seed|decrypt|encrypt|aes|cvn|sa2", n, re.I), (mod.__name__, n)
        assert "98D31202" not in src.upper()          # the Simos18 AES key in VW_Flash is not copied
