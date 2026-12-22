import asyncio
import inspect

import pytest

from autocan.core.model import CanFrame, DiagRequest, DiagResponse, NotConnected, NoData
from autocan.kb import coding_giulia as cat
from autocan.protocols.uds import UdsNegative
from autocan.session import sgw as sgw_mod
from autocan.session.didscan import DidScanner, locate_proxi_candidates
from autocan.session.errors import BadRequest
from autocan.session.sgw import SgwDetector
from learn_fakes import FakeAdapter, FakeSettings


def vehicle(make="Alfa Romeo", year=2024, f197=None):
    ecus = [{"identification": [{"did": 0xF197, "value": f197}]}] if f197 else []
    return {"vin_info": {"manufacturer": make, "model_year": year}, "ecus": ecus}


def status(d):
    return d.status()


def test_unknown_by_default():
    d = SgwDetector(FakeSettings())
    s = status(d)
    assert s["setting"] == "auto" and s["detected"] == {"state": "onbekend", "evidence": []}
    assert s["effective"] == "onbekend" and s["effects"]


def test_settings_without_key_mean_auto():
    class Strict:
        def get(self, k):
            raise KeyError(k)
    assert SgwDetector(Strict()).status()["setting"] == "auto"


def test_fca_recent_is_probable():
    d = SgwDetector(FakeSettings())
    d.observe_vehicle(vehicle())
    s = status(d)
    assert s["detected"]["state"] == "waarschijnlijk"
    assert "2024" in s["detected"]["evidence"][0]


def test_old_fca_or_other_make_not_flagged():
    for v in (vehicle(year=2016), vehicle(make="Volkswagen")):
        d = SgwDetector(FakeSettings())
        d.observe_vehicle(v)
        assert status(d)["detected"]["state"] == "onbekend"


def test_unknown_model_year_is_not_a_guess():
    d = SgwDetector(FakeSettings())
    d.observe_vehicle({"vin_info": {"manufacturer": "Alfa Romeo", "model_year": None}})
    assert status(d)["detected"]["state"] == "onbekend"


def test_named_gateway_is_present():
    d = SgwDetector(FakeSettings())
    d.observe_vehicle(vehicle(make="Volkswagen", f197="SECURITY GATEWAY"))
    assert status(d)["detected"]["state"] == "aanwezig"


def test_open_port_without_expectation_is_only_probably_absent():
    d = SgwDetector(FakeSettings())
    for i in range(25):
        d.observe_frame(CanFrame(0x123, b"\x00", ts=float(i)))
    assert status(d)["detected"]["state"] == "waarschijnlijk_afwezig"      # traffic never proves "afwezig"


def test_open_port_on_recent_fca_is_unfiltered_not_claimed_as_bypass():
    d = SgwDetector(FakeSettings())
    d.observe_vehicle(vehicle())
    for i in range(25):
        d.observe_frame(CanFrame(0x123, b"\x00", ts=float(i)))
    s = status(d)
    assert s["detected"]["state"] == "ongefilterd" and s["effective"] == "ongefilterd"
    assert "bypass" not in " ".join(s["effects"][:1]).lower()
    assert any("niet zien" in e or "niet zeker" in e for e in s["detected"]["evidence"])


def test_quiet_port_is_evidence_only():
    d = SgwDetector(FakeSettings())
    for t in (0.0, 3.0, 6.0):
        d.observe_frame(CanFrame(0x7E8, b"\x00", ts=t))
    s = status(d)
    assert s["detected"]["state"] == "onbekend" and any("OBD-poort" in e for e in s["detected"]["evidence"])


def test_other_bus_and_echo_frames_ignored():
    d = SgwDetector(FakeSettings())
    for i in range(30):
        d.observe_frame(CanFrame(0x123, b"\x00", ts=float(i), bus=1))
        d.observe_frame(CanFrame(0x123, b"\x00", ts=float(i), rx=False))
    assert status(d)["detected"]["evidence"] == []


def test_nrc33_on_read_counts_write_only_as_evidence():
    d = SgwDetector(FakeSettings())
    d.observe_uds(b"\x2e\x01\x00", b"\x7f\x2e\x33")
    assert status(d)["detected"]["state"] == "onbekend" and status(d)["detected"]["evidence"]
    d.observe_uds(DiagRequest(b"\x22\xf1\x90", tx_id=0x740), DiagResponse(0x748, b"\x7f\x22\x33"))
    # a single protected DID is ordinary module security: evidence in the list, but no verdict
    assert status(d)["detected"]["state"] == "onbekend" and any("NRC 33" in e for e in status(d)["detected"]["evidence"])


def test_read_no_answer_only_counts_after_earlier_answer():
    d = SgwDetector(FakeSettings())
    req = DiagRequest(b"\x22\xf1\x90", tx_id=0x740)
    for _ in range(3):
        d.observe_uds(req, None)
    assert status(d)["detected"]["evidence"] == []
    d.observe_uds(req, DiagResponse(0x748, b"\x62\xf1\x90A"))
    for _ in range(3):
        d.observe_uds(req, None)
    assert any("zonder antwoord" in e for e in status(d)["detected"]["evidence"])


@pytest.mark.parametrize("setting,effective", [("aanwezig", "aanwezig"), ("afwezig", "afwezig"), ("bypass", "omzeild")])
def test_setting_overrules_detection(setting, effective):
    d = SgwDetector(FakeSettings(sgw=setting))
    d.observe_vehicle(vehicle())
    s = status(d)
    assert s["effective"] == effective and s["setting"] == setting
    assert s["detected"]["state"] == "waarschijnlijk"


def test_detector_cannot_transmit():
    src = inspect.getsource(sgw_mod)
    assert "adapter" not in SgwDetector.__init__.__code__.co_varnames
    for word in (".request(", "send_frame", "write_did"):
        assert word not in src


class Job:
    def __init__(self):
        self.lines, self.progress = [], 0.0

    def update(self, progress=None, step=None, logline=None):
        if progress is not None:
            self.progress = progress

    def note(self, line):
        self.lines.append(line)


ECU = {"key": "740", "tx_id": 0x740, "rx_id": 0x748, "extended": False, "bus": 0}


def scanner(ad, **kw):
    return DidScanner(lambda: ad, pace=0, sweep_gap=0, **kw)


async def test_scan_reports_values_ascii_and_only_reads():
    ad = FakeAdapter({0x0100: b"\x01\x02", 0x0101: b"HELLO"})
    s = scanner(ad)
    await s.run(Job(), ECU, 0x00FF, 0x0102)
    res = s.results("740")
    assert res["complete"] and [d["did"] for d in res["dids"]] == [0x0100, 0x0101]
    assert res["dids"][0] == {"did": 0x100, "length": 2, "value": "0102", "ascii": None, "changed": False}
    assert res["dids"][1]["ascii"] == "HELLO"
    assert {p[0] for p in ad.requests} == {0x22}


async def test_scan_detects_change_between_sweeps():
    class Changing(FakeAdapter):
        n = 0

        async def request(self, req):
            self.n += 1
            self.dids[0x100] = bytes([self.n])
            return await super().request(req)
    s = scanner(Changing({0x100: b"\x00"}))
    await s.run(Job(), ECU, 0x100, 0x100)
    assert s.results("740")["dids"][0]["changed"] is True


async def test_scan_stops_on_repeated_timeouts_keeps_partial():
    class Dying(FakeAdapter):
        n = 0

        async def request(self, req):
            self.n += 1
            if self.n > 3:
                raise NoData("x")
            return await super().request(req)
    ad = Dying({0x100: b"\x01"})
    s = scanner(ad)
    await s.run(Job(), ECU, 0x100, 0x1FF)
    res = s.results("740")
    assert not res["complete"] and "10 keer" in res["stopped"]
    assert [d["did"] for d in res["dids"]] == [0x100]
    assert ad.n < 20


async def test_scan_cancel_keeps_partial():
    ad = FakeAdapter({0x100: b"\x01"})
    s = DidScanner(lambda: ad, pace=0.005, sweep_gap=0)
    t = asyncio.create_task(s.run(Job(), ECU, 0x100, 0x1FFF))
    await asyncio.sleep(0.05)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert [d["did"] for d in s.results("740")["dids"]] == [0x100]


async def test_scan_not_connected_propagates():
    class Gone(FakeAdapter):
        async def request(self, req):
            raise NotConnected("weg")
    with pytest.raises(NotConnected):
        await scanner(Gone({})).run(Job(), ECU, 0, 1)


async def test_scan_counts_protected_dids():
    class Sec(FakeAdapter):
        async def request(self, req):
            return [DiagResponse(0x748, b"\x7f\x22\x33")]
    s = scanner(Sec({}))
    await s.run(Job(), ECU, 0, 4)
    assert s.results("740")["protected"] == 5


@pytest.mark.parametrize("a,b", [(-1, 2), (5, 2), (0, 0x10000), (True, 2), ("1", 2)])
async def test_scan_range_validated(a, b):
    with pytest.raises(BadRequest):
        await scanner(FakeAdapter({})).run(Job(), ECU, a, b)


def test_uds_negative_is_importable_for_callers():
    assert UdsNegative(0x22, 0x31).nrc == 0x31


def proxi_block(base=0, b88=0xAC, length=210):
    b = bytearray(i & 0x7F | 0x80 for i in range(length))
    b[88 - base] = b88
    b[166 - base] = 0x20
    return bytes(b)


def test_candidates_never_certain_and_ranked():
    dids = [{"did": 1, "length": 210, "value": proxi_block().hex()},
            {"did": 2, "length": 210, "value": (b"A" * 210).hex()},
            {"did": 3, "length": 10, "value": (b"\x01" * 10).hex()}]
    res = locate_proxi_candidates(dids)
    assert [c["did"] for c in res] == [1, 2]
    assert all(c["zeker"] is False for c in res)


def test_index_base_from_content_only():
    assert cat.infer_index_base(proxi_block(base=0)) == 0
    assert cat.infer_index_base(proxi_block(base=1)) == 1
    assert cat.infer_index_base(proxi_block(b88=0x11)) is None
    both = bytearray(proxi_block())
    both[87] = 0xAC
    assert cat.infer_index_base(bytes(both)) is None


def test_catalog_matches_contract():
    expected = {166: 0x8C, 159: 0xC0, 167: 0x08, 177: 0x40, 202: 0x01, 108: 0x01}
    for byte, mask in expected.items():
        assert cat.BY_BYTE[byte].mask == mask
    assert set(cat.BY_BYTE[88].values) == {0xCC, 0xEC, 0xAC}
    assert not cat.BY_BYTE[108].plannable and cat.BY_BYTE[108].risk == "hoog"
    assert 66 in cat.FORBIDDEN_BYTES
    joined = " ".join(cat.AFTER_STEPS)
    assert "uitlijning" in joined and "remmodule" in joined and "meeluistert" in joined
    notes = " ".join(cat.BY_BYTE[166].notes_nl)
    assert "stand 2" in notes and "dodehoek" in notes
    assert "N-map" in " ".join(cat.BY_BYTE[88].notes_nl)
