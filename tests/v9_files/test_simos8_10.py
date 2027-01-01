"""Checksums of Simos8 and Simos10 blocks (integrity only). The images are built by the independent reference of the older tests."""
import pytest

from autocan.tune.pro import checksum_families as cf
from autocan.tune.pro import checksum_vwflash as vw
from tests.tune.pro.checksums import vectors as v

CASES = [("vwflash_simos8", "simos8", 0xA0040000, 0x40000), ("vwflash_simos10", "simos10", 0xA01C0000, 0x1C0000)]


@pytest.mark.parametrize("name,family,base,place", CASES)
def test_block_and_whole_image(name, family, base, place):
    plug = next(p for p in vw.PLUGINS if p.name == name)
    assert family in plug.families
    cal = bytes(v.simos_cal(base=base, length=0x3C000))
    assert plug.verify(cal)
    full = bytearray(v.rnd(0x200000, 9))
    full[place:place + len(cal)] = cal
    assert plug.verify(bytes(full)) and plug.report(bytes(full))["view"]["mode"] == "volledig"
    full[place + 0x1000] ^= 0x5A
    bad = bytes(full)
    assert not plug.verify(bad)
    good = plug.fix(bad)
    assert plug.verify(good)
    changed = [i for i in range(len(bad)) if bad[i] != good[i]]
    assert changed and all(any(a <= i < b for a, b in plug.output_spans(len(bad))) for i in changed)
    assert not plug.verify(bytes(cal[:-4])) and not plug.verify(bytes(v.simos_cal(base=base, length=0x3C000, ecm3="none")))


def test_the_list_says_so():
    rows = {r["family"]: r for r in cf.coverage()}
    assert rows["simos8"]["checksum"] == rows["simos10"]["checksum"] == "ja" and "simos8_10" not in rows
