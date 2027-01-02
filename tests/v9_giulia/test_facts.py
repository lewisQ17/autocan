"""The facts of the Giulia and Stelvio that V9 added: for the right car, with a source, in both languages."""
import json
import re
from pathlib import Path

from autocan import ownfiles
from autocan.kb import model_facts as mf
from autocan.kb.vin_models import giorgio_details

F = json.loads(ownfiles.path(mf.DATA / "model_giorgio.json").read_text("utf-8"))
EN = Path(mf.__file__).resolve().parent.parent / "web" / "i18n" / "en"


def values(car, group=None):
    return " ".join(f"{s['label_nl']}: {s['value_nl']}" for s in car["specs"] if group in (None, s["group_nl"]))


def test_a_stelvio_has_its_own_values_and_not_those_of_the_giulia():
    st, gi = mf.for_car("Alfa Romeo", "Stelvio", 2018, "2.0"), mf.for_car("Alfa Romeo", "Giulia", 2018, "2.0")
    assert "235/60 R18" in values(st, "Banden") and "235/60 R18" not in values(gi, "Banden")
    assert "2300 kg" in values(st, "Maten en gewichten") and "1600 kg" in values(gi, "Maten en gewichten")
    for group in ("Vloeistoffen", "Banden", "Onderhoud", "Accu en zekeringen", "Maten en gewichten", "Motor"):
        assert values(st, group) and values(gi, group), group


def test_engines_do_not_mix():
    diesel = mf.for_car("Alfa Romeo", "Stelvio", 2018, "2.2")
    text = values(diesel)
    assert "9.55535-DS1" in text and "AdBlue" in text and "Bougies" not in text and "5W-40" not in text
    assert "Bougies" in values(mf.for_car("Alfa Romeo", "Stelvio", 2018, "2.0"))
    assert "6500" in values(mf.for_car("Alfa Romeo", "Giulia", 2018, "2.9"), "Motor")


def test_small_jobs_follow_the_model_year():
    ids = lambda m, y: {d["id"] for d in mf.for_car("Alfa Romeo", m, y, "2.0")["do"]}
    assert {"schuifdak17", "acculos", "acculaden", "botsing", "koplamp", "inrijden", "meldingen"} <= ids("Giulia", 2017) and "schuifdak24" not in ids("Giulia", 2017)
    assert "schuifdak24" in ids("Giulia", 2024) and "schuifdak17" not in ids("Giulia", 2024)
    assert "trekhaak" in ids("Stelvio", 2024) and "trekhaak" not in ids("Giulia", 2024)


def test_the_engine_of_another_make_is_not_named_after_an_alfa(monkeypatch):
    golf = {"make": "Volkswagen", "models": ["Golf"], "collected": "x", "sources": {}, "codes": {}, "do": [{"id": "a", "title_nl": "t", "steps_nl": [], "sources": [], "models": ["Golf"], "years": None, "engines": []}]}
    monkeypatch.setattr(mf, "_files", lambda: (golf, F))
    mf._engine_codes.cache_clear()
    f = mf.for_car("Volkswagen", "Golf", 2018, "2.0 TDI")
    assert f["engine"] is None and len(f["do"]) == 1 and f["dealer"] == [] and f["bulletins"] == 0


def test_unproven_things_say_so():
    row = next(s for s in F["specs"] if "pen 16" in s["label_nl"])
    assert row["value_nl"].startswith("Niet bewezen") and "F53" in row["value_nl"]
    assert "F36" in values(mf.for_car("Alfa Romeo", "Giulia", 2019, "2.0"), "Accu en zekeringen")
    head = next(d for d in F["do"] if d["id"] == "koplamp")
    assert "35 watt" in head["note_nl"]


def test_recalls_of_every_register_are_there():
    refs = {v for r in F["recalls"] for v in r["refs"].values()}
    for want in ("21V848", "24V857", "V43", "64B", "Y83", "A12/0176/19", "A12/0237/19", "A12/1553/16", "14789R"):
        assert any(want in x for x in refs), want
    dates = [r["date"] for r in F["recalls"]]
    assert dates == sorted(dates, reverse=True)


def test_dealer_only_list_has_sources_and_engines():
    v6, four = (mf.for_car("Alfa Romeo", "Giulia", 2018, e)["dealer"] for e in ("2.9", "2.0"))
    assert {d["id"] for d in v6} - {d["id"] for d in four} == {"updatev6", "wissers"}
    assert all(d["sources"] and d["text_nl"] for d in v6) and any("B12C7" in d["codes"] for d in four)


def test_messages_are_found_by_code_number_and_word_for_the_right_car():
    hit = mf.bulletins("Alfa Romeo", "Giulia", 2018, "2.0", "p0300")
    assert hit["total"] and all("P0300" in i["codes"] and "Giulia" in i["models"] for i in hit["items"])
    assert mf.bulletins("Alfa Romeo", "Giulia", None, None, "radar")["total"] and mf.bulletins("Alfa Romeo", "Giulia", None, None, "zzz")["total"] == 0
    assert mf.bulletins("Fiat", "Giulia", None, None, "radar") == {"total": 0, "items": []}
    everything = mf.bulletins("Alfa Romeo", None)
    assert 300 < everything["total"] <= 459 and everything["items"] == []                       # hundreds: listed only for a search
    assert len({(i["number"], i["title_nl"], tuple(i["codes"])) for i in hit["items"]}) == len(hit["items"])           # a message filed twice shows once
    one = hit["items"][0]
    assert one["title_nl"] != one["title_en"] and one["date"][:2] == "20"


def test_a_code_page_names_the_messages_after_the_known_problems():
    known = mf.about_code("P1CEA", "Alfa Romeo")["issues"]
    assert known[-1]["title_nl"] == "Berichten van de fabrikant aan garages" and known[-1]["what_en"].startswith("This code is in")
    assert all(s["url"].startswith("https://") for s in known[-1]["sources"])
    assert mf.about_code("P1CEA", "Jeep") is None


def test_the_list_holds_facts_and_no_text_of_the_manufacturer():
    b = json.loads(ownfiles.path(mf.DATA / "bulletins_giorgio.json").read_text("utf-8"))
    assert set().union(*(i.keys() for i in b["items"])) <= {"id", "no", "date", "title", "models", "years", "engines", "codes", "url"}
    assert all(len(nl) < 90 and len(en) < 90 for nl, en in b["titles"])


def test_factory_numbers_and_chassis_number_name_the_engine():
    assert mf.engine_key("motor 55273835") == "2.0" and mf.engine_key("952.AAM24") == "2.9" and mf.engine_key("55266388") == "2.2"
    from autocan.kb.vin import check_digit
    def na(v):
        return v[:8] + check_digit(v) + v[9:]
    d = giorgio_details(na("ZARFANBN0L7000001"))
    assert d["engine"] == "2.0" and "Q4" in d["drive_nl"] and d["plant_nl"].startswith("Cassino")
    assert giorgio_details(na("ZASPAKBV0K7000001"))["engine"] == "2.9"
    wrong = na("ZARFANBN0L7000001")
    assert giorgio_details(wrong[:8] + ("1" if wrong[8] != "1" else "2") + wrong[9:]) is None   # no valid check digit: not a North American car
    assert giorgio_details("ZARPAHLX1K7000001") is None and giorgio_details(None) is None
