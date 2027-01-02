"""What is known about one model (kb/model_facts.py): right car, right engine, every item with a source, and no promise about this car."""
from autocan.kb import dtc
from autocan.kb.model_facts import _files, about_code, engine_key, for_car


def texts(f, key, field):
    return " ".join(str(i[field]) for i in f[key])


def test_only_for_the_model_and_the_engine_it_belongs_to():
    petrol = for_car("Alfa Romeo", "Giulia", 2024, "2.0 turbo")
    assert petrol["engine"] == "2.0 benzine" and "5,0 liter" in texts(petrol, "specs", "value_nl") and "5W-40" not in texts(petrol, "specs", "value_nl")
    v6 = for_car("Alfa Romeo", "Giulia Quadrifoglio", 2018, "2.9 V6")
    assert "5W-40" in texts(v6, "specs", "value_nl") and "5,2 liter" not in texts(v6, "specs", "value_nl")
    unsure = for_car("Alfa Romeo", "Giulia")
    assert unsure["engine"] is None and {"2.0 benzine"} <= {x for s in unsure["specs"] for x in s["for_nl"]}      # every value says for which engine it is
    assert for_car("Alfa Romeo", "Tonale") is None and for_car("Fiat", "Giulia") is None and for_car(None, None) is None
    assert engine_key("2.0 of 2.9") is None and engine_key("2.2 JTDm") == "2.2"


def test_years_and_model_filter_recalls():
    new, old = for_car("Alfa Romeo", "Giulia", 2024, "2.0"), for_car("Alfa Romeo", "Giulia", 2018, "2.0")
    assert "grootlicht" in texts(new, "recalls", "text_nl") and "brandstofpomp" not in texts(new, "recalls", "text_nl")
    assert "brandstofpomp" in texts(old, "recalls", "text_nl")
    assert "achterklep" not in texts(old, "recalls", "text_nl")                                                      # that one is only for the Stelvio


def test_every_item_has_a_source():
    for f in _files():
        for key in ("issues", "specs", "do"):
            assert all(i["sources"] and all(s in f["sources"] for s in i["sources"]) for i in f[key])
        assert all(r["refs"] for r in f["recalls"]) and all(c["source"] in f["sources"] for c in f["codes"].values())
        assert all((s["url"] or "https://").startswith("https://") for s in f["sources"].values())


def test_fault_codes_get_the_meaning_of_their_own_make():
    d = dtc.describe("C1417", 0x78, "Alfa Romeo").to_json()
    assert d["title_nl"] == "Radar vooraan staat horizontaal scheef" and d["known"][0]["check_nl"] and d["source"] == "Werkplaatsberichten van de fabrikant"
    jeep = dtc.describe("C1417", None, "Jeep").to_json()                                                             # a different part on a Jeep
    assert jeep["title_nl"] == "Fabrikant-specifieke code" and jeep["known"] == []
    std = dtc.describe("P0440", None, "Alfa Romeo").to_json()                                                        # a standard code keeps its own text
    assert std["title_nl"] == dtc.describe("P0440").title_nl and "blijft staan" in std["known"][0]["title_nl"]
    assert about_code("P0420", "Alfa Romeo") is None
