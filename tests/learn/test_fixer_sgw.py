"""Regression tests: the SGW detector must not over-claim (NRC 33, generic 'gateway' names, traffic-only verdicts)."""
import pytest

from autocan.core.model import CanFrame, DiagRequest, DiagResponse
from autocan.session.sgw import SgwDetector
from learn_fakes import FakeSettings


def vehicle(make="Alfa Romeo", year=2018, f197=None):
    ecus = [{"identification": [{"did": 0xF197, "value": f197}]}] if f197 else []
    return {"vin_info": {"manufacturer": make, "model_year": year}, "ecus": ecus}


def nrc33(d):
    d.observe_uds(DiagRequest(b"\x22\x51\x1a", tx_id=0x740), DiagResponse(0x748, b"\x7f\x22\x33"))


def test_one_protected_did_on_an_old_car_is_not_a_gateway():
    d = SgwDetector(FakeSettings())
    d.observe_vehicle(vehicle("Volkswagen", 2014))
    nrc33(d)
    assert d.status()["detected"]["state"] == "onbekend"


def test_nrc33_on_a_new_fca_does_not_upgrade_waarschijnlijk_to_aanwezig():
    d = SgwDetector(FakeSettings())
    d.observe_vehicle(vehicle())
    nrc33(d)
    s = d.status()
    assert s["detected"]["state"] == "waarschijnlijk" and s["effective"] == "waarschijnlijk"


@pytest.mark.parametrize("name", ["CAN Gateway", "GATEWAY MODULE", "Central gateway"])
def test_a_generic_gateway_module_is_not_a_security_gateway(name):
    d = SgwDetector(FakeSettings())
    d.observe_vehicle(vehicle("Fiat", 2012, f197=name))
    assert d.status()["detected"]["state"] == "onbekend"


@pytest.mark.parametrize("name", ["SGW", "Security Gateway Module", "FCA SECURITY  GATEWAY"])
def test_a_named_security_gateway_is_present(name):
    d = SgwDetector(FakeSettings())
    d.observe_vehicle(vehicle("Fiat", 2012, f197=name))
    assert d.status()["detected"]["state"] == "aanwezig"


def test_traffic_alone_never_says_bypass_or_surely_absent():
    for v in (None, vehicle()):
        d = SgwDetector(FakeSettings())
        if v:
            d.observe_vehicle(v)
        for i in range(30):
            d.observe_frame(CanFrame(0x123, b"\x00", ts=float(i)))
        s = d.status()
        assert s["detected"]["state"] in ("ongefilterd", "waarschijnlijk_afwezig")
        assert s["effective"] not in ("omzeild", "afwezig")


def test_bypass_and_absent_are_what_the_user_says():
    d = SgwDetector(FakeSettings(sgw="bypass"))
    assert d.status()["effective"] == "omzeild"
    d = SgwDetector(FakeSettings(sgw="afwezig"))
    assert d.status()["effective"] == "afwezig"
