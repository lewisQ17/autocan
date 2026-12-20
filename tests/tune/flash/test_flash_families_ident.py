"""families.py (research-only facts) and ident.py (read-only identification)."""
import pytest

from autocan.core.model import AdapterError, NotConnected
from autocan.protocols.uds import UdsNegative
from autocan.sim.tune_ecu import SIM_IDENT, TUNE_ECU_TX_ID
from autocan.tune import families as fam
from autocan.tune.ident import IDENT_DIDS, decode_did, ident_from_dids, ident_json, identify
from autocan.tune.model import EcuIdent
from flash_helpers import sim_adapter, uds_for


def test_family_list_shape():
    keys = [f.key for f in fam.FAMILIES]
    assert keys[0] == "mm10ja"
    assert set(keys) == {"mm10ja", "bosch_med17", "bosch_mg1_md1", "simos18", "zf_8hp", "sim"}
    assert len(set(keys)) == len(keys)
    for f in fam.FAMILIES:
        assert f.sources, f.key
        assert f.kind in ("motor", "versnellingsbak")
        assert f.confidence in ("hoog", "middel", "laag")
        assert f.notes_nl
        for v in (f.obd_read, f.obd_write, f.bench, f.boot):
            assert v in (True, False, None)
        if f.key != "sim":
            assert all(s.startswith("https://") for s in f.sources), f.key
            assert f.autocan == "lezen_importeren"


def test_only_sim_is_fully_supported():
    assert [f.key for f in fam.FAMILIES if f.autocan == "volledig"] == ["sim"]


def test_mm10ja_facts_from_research():
    f = fam.get_family("mm10ja")
    assert f.supplier == "Magneti Marelli"
    assert "https://www.autotuner.com/blogs/news/magneti-marelli-10ja" in f.sources
    assert "https://www.alientech-tools.com/?p=103044" in f.sources
    assert any("Autotuner" in t for t in f.tools) and any("KESS3" in t for t in f.tools)
    assert "onbekend" in f.notes_nl.lower()
    j = fam.family_json(f)
    assert j["key"] == "mm10ja" and "match" not in j


def test_unknown_stays_none():
    assert fam.get_family("bosch_mg1_md1").obd_read is None
    assert fam.get_family("zf_8hp").obd_write is None
    assert fam.get_family("nope") is None and fam.get_family(None) is None


@pytest.mark.parametrize("ident,key,conf", [
    (EcuIdent(0x7E0, hardware="MM10JAHW232", software="G54310"), "mm10ja", "middel"),
    (EcuIdent(0x7E0, dids={"F187": "x mm10ja y"}), "mm10ja", "middel"),
    (EcuIdent(0x7E0, supplier="Magneti Marelli"), "mm10ja", "laag"),
    (EcuIdent(0x7E0, supplier="BOSCH", hardware="0261S12345"), None, "onbekend"),
    (EcuIdent(0x7E0), None, "onbekend"),
    (EcuIdent(0x18DA5AF1, True, dids={"F187": "SIMTUNE-0001"}, supplier="AUTOCAN SIMULATIE"), "sim", "hoog"),
    # the existing sim ECM reports "SIMULATIE" as supplier but no SIMTUNE part: not the flashable sim family
    (EcuIdent(0x7E0, dids={"F187": "50557591AB"}, supplier="SIMULATIE"), None, "onbekend"),
    (EcuIdent(0x7E0, dids={"F187": "SIMTUNE-1"}, supplier="Iemand"), None, "onbekend"),
])
def test_match_family(ident, key, conf):
    f, c = fam.match_family(ident)
    assert (f.key if f else None) == key and c == conf
    m = fam.apply_match(ident)
    assert m.family == key and m.family_confidence == conf


def test_decode_did():
    assert decode_did(b"ABC\x00\x00") == "ABC"
    assert decode_did(b"ABC  ") == "ABC"
    assert decode_did(b"\x01\x02") == "0102"
    assert decode_did(b"") == ""


class FakeUds:
    def __init__(self, answers, fail=None):
        self.answers = answers
        self.fail = fail
        self.calls = []

    async def read_did(self, did, timeout=1.0):
        self.calls.append(did)
        if self.fail:
            raise self.fail
        if did in self.answers:
            return self.answers[did]
        raise UdsNegative(0x22, 0x31)

    async def request(self, *a, **k):     # must never be used by identify
        raise AssertionError("identify mag alleen 0x22 lezen")


async def test_identify_reads_only_dids_and_tolerates_missing():
    u = FakeUds({0xF18C: b"SER1", 0xF18A: b"Magneti Marelli", 0xF191: b"MM10JAHW232", 0xF195: b"G54310"})
    ident = await identify(lambda addr: u, 0x7E0)
    assert u.calls == list(IDENT_DIDS)
    assert ident.serial == "SER1" and ident.hardware == "MM10JAHW232" and ident.software == "G54310"
    assert not ident.extended and ident.family == "mm10ja" and ident.family_confidence == "middel"
    assert ident.vin is None
    assert ident_json(ident)["key"] == ident.key


async def test_identify_errors():
    with pytest.raises(AdapterError):
        await identify(lambda a: FakeUds({}), 0x7E0)
    with pytest.raises(NotConnected):
        await identify(lambda a: FakeUds({}, fail=NotConnected("weg")), 0x7E0)
    for bad in (0x7DF, 0x18DB33F1, -1, True, "7E0"):
        with pytest.raises(AdapterError):
            await identify(lambda a: FakeUds({}), bad)


def test_ident_from_dids_fallbacks():
    i = ident_from_dids(0x18DA10F1, True, {"F192": "HW2", "F194": "SW2"})
    assert i.hardware == "HW2" and i.software == "SW2" and i.extended


async def test_identify_sim_ecu_over_adapter():
    a = await sim_adapter()
    try:
        ident = await identify(lambda addr: uds_for(a), TUNE_ECU_TX_ID)
    finally:
        await a.close()
    assert ident.extended and ident.serial == SIM_IDENT[0xF18C]
    assert ident.family == "sim" and ident.family_confidence == "hoog"
    assert len(ident.vin) == 17
    assert "F1A0" not in ident.dids          # not answered by the sim: stays absent
