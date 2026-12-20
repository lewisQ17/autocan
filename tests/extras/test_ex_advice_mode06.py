import pytest

from autocan.extras import dtc_advice as da
from autocan.extras import mode06 as m6
from autocan.session.errors import BadRequest


def test_p0420_is_not_just_replace_the_cat_and_points_at_p0171():
    a = da.advice("P0420", ["P0171"])
    assert a["drive"] == "ja" and "niet meteen" in a["why"]
    seen = [c for r in a["related"] if r["relation"] == "kan_gevolg_zijn" for c in r["codes_present"]]
    assert seen == ["P0171"]
    assert "Los die eerst op" in a["order_nl"] and "P0171" in a["order_nl"]
    assert a["cost_hint"]["level"] == "wisselend" and "geen offerte" in a["cost_hint"]["note_nl"]
    assert any("P0171" in c for c in a["first_checks"])


def test_p0171_can_cause_p0420_and_misfire():
    a = da.advice("P0171", ["P0420", "P0301"])
    cause = [r for r in a["related"] if r["relation"] == "kan_oorzaak_zijn"]
    assert {c for r in cause for c in r["codes_present"]} == {"P0420", "P0301"}
    assert a["order_nl"] is None                      # it IS the cause: nothing to solve first
    assert a["conditions"] and a["conditions"][0]["then"] == "nee"


def test_misfire_flashing_light_raises_advice_to_nee():
    calm = da.advice("P0301")
    assert calm["drive"] == "voorzichtig" and calm["conditions"][0]["then"] == "nee"
    flash = da.advice("P0300", mil_flashing=True)
    assert flash["drive"] == "nee" and "knippert" in flash["why"]


def test_ranges_and_fallbacks():
    assert da.advice("P0451")["drive"] == "ja"           # EVAP range
    assert da.advice("B0010")["drive"] == "voorzichtig"  # airbag range: drives, airbag may not work
    assert "airbag" in da.advice("B0010")["why"]
    assert da.advice("U0100")["drive"] == "nee"
    assert da.advice("U0121")["drive"] == "voorzichtig"
    odd = da.advice("P1234", make="Alfa Romeo")
    assert odd["drive"] == "voorzichtig" and odd["confidence"] == "laag" and "Alfa Romeo" in odd["first_checks"][0]
    assert odd["cost_hint"] is None                       # no invented costs


def test_severity_fallback_for_codes_without_entry():
    assert da.advice("P0110")["drive"] in ("voorzichtig", "ja", "nee")    # exists in kb; uses its severity
    for code in ("P0100", "P0105", "P0480"):
        a = da.advice(code)
        assert a["drive"] in ("ja", "voorzichtig", "nee") and a["disclaimer_nl"]


def test_bad_codes_and_normalising():
    with pytest.raises(BadRequest):
        da.advice("hallo")
    assert da.advice("p0420")["code"] == "P0420"
    assert da.advice("P0420", ["bla", None, 5, "p0171"])["order_nl"]      # junk in the others list is ignored


def test_triage_puts_causes_first():
    t = da.triage(["P0420", "P0171", "P0128"])
    codes = [i["code"] for i in t["items"]]
    assert codes.index("P0171") < codes.index("P0420")
    assert next(i for i in t["items"] if i["code"] == "P0420")["is_probably_consequence"] is True
    assert t["drive"] in ("voorzichtig", "ja")
    assert da.triage([])["items"] == [] and da.triage([])["drive"] is None


def test_every_advice_entry_is_well_formed():
    for code, e in da.ADV.items():
        assert e["drive"] in ("ja", "voorzichtig", "nee") and e["why"] and e["first_checks"], code
        assert e["cost"] in (None, *da.COST), code
        for c in e["conditions"]:
            assert c["then"] in ("voorzichtig", "nee") and c["if_nl"] and c["why_nl"], code


# ---- mode 06 ----------------------------------------------------------------------------------------------------------------
def rec(mid, tid, val, lo, hi, uas=0x01):
    return {"mid": mid, "tid": tid, "uasid": uas, "value": val, "min": lo, "max": hi, "passed": lo <= val <= hi}


def test_judge_levels():
    assert m6.judge(rec(0x21, 0x80, 100, 0, 1000))["status"] == "slaagt"
    j = m6.judge(rec(0x21, 0x80, 960, 0, 1000))
    assert j["status"] == "dicht_bij_grens" and j["margin_pct"] == pytest.approx(4.0)
    f = m6.judge(rec(0x21, 0x80, 1200, 0, 1000))
    assert f["status"] == "faalt" and "boven het maximum" in f["text_nl"]
    assert m6.judge(rec(0x21, 0x80, 5, 10, 1000))["status"] == "faalt"
    assert m6.judge(rec(0x21, 0x80, 100, 0, 65535))["status"] == "slaagt"          # no meaningful limit: no margin invented
    assert m6.judge(rec(0x21, 0x80, 5, 1000, 10))["status"] == "onbekend"          # min > max: refuse to judge
    sgn = m6.judge(rec(0x01, 0x80, -50, -100, 100, uas=0x81))
    assert sgn["status"] in ("slaagt", "dicht_bij_grens") and sgn["margin_pct"] is not None


def test_interpret_groups_orders_and_never_converts_units():
    raw = {0x7E8: [rec(0x21, 0x80, 960, 0, 1000), rec(0xA1, 0x80, 3, 0, 100), rec(0x39, 0x80, 2000, 0, 1000), rec(0x7F, 0x01, 1, 0, 10)]}
    r = m6.interpret(raw, lambda rx: "Motor")
    mons = r["ecus"][0]["monitors"]
    assert [m["status"] for m in mons][0] == "faalt" and mons[0]["group_nl"].startswith("Brandstofdamp")
    assert r["counts"] == {"faalt": 1, "dicht_bij_grens": 1, "slaagt": 2, "onbekend": 0}
    assert all(t["unit"] is None for m in mons for t in m["tests"])
    assert "ruwe getallen" in r["unit_note_nl"] and "falen" in r["verdict_nl"]
    unknown = next(m for m in mons if m["mid"] == 0x7F)
    assert unknown["group_nl"] == "Overige tests" and unknown["name_nl"].startswith("Monitor 0x7F")
    assert m6.interpret({})["verdict_nl"] == "Er zijn geen testresultaten gelezen."


async def test_mode06_reader_degrades_politely():
    assert (await m6.Mode06(lambda: None).read())["available"] is False

    class NoDiag:
        connected = True

        def has(self, c):
            return False
    r = await m6.Mode06(lambda: NoDiag()).read()
    assert r["available"] is False and "geen diagnose" in r["reason_nl"]
