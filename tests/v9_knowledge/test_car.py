"""w3, w4, w5, w16: schemes, own values, own model files, jobs without a tool, calibration list, brand catalogues."""
import json

import pytest

from autocan.kb import model_facts
from autocan.service import catalog
from autocan.session.errors import BadRequest
from autocan.v9.knowledge import carbook

MINE = {"make": "Skoda", "models": ["Octavia"], "sources": {"b": {"name": "Mijn boekje", "url": "https://example.org/b"}},
        "specs": [{"group_nl": "Vloeistoffen", "label_nl": "Motorolie", "value_nl": "5W-30", "sources": ["b"]}], "intervals": [{"title_nl": "Olie", "km": 15000, "months": 12, "sources": ["b"]}]}


def test_every_fact_has_a_source_and_every_model_file_loads():
    files = {f["make"]: f for f in model_facts._files()}
    assert {"Volkswagen", "Seat", "Opel", "Peugeot", "Renault", "Dacia", "Fiat", "Hyundai", "Kia", "Nissan", "Toyota"} <= set(files)
    for f in files.values():
        for kind in ("specs", "do", "intervals"):
            for i in f.get(kind) or []:
                assert i["sources"] and set(i["sources"]) <= set(f["sources"]), (f["make"], i)
        if f["make"] != "Alfa Romeo":                 # the Giulia file is kept by its own tests
            assert all(s["url"].startswith("https://") for s in f["sources"].values())
        for i in f.get("intervals") or []:
            assert i["km"] or i["months"]


def test_model_facts_card_works_for_another_make():
    f = model_facts.for_car("Opel", "Astra", 2014)
    assert any("4,0 liter" in s["value_nl"] for s in f["specs"]) and f["do"] and f["recalls"] == [] and f["issues"] == []
    assert model_facts.for_car("Opel", "Astra", 1999)["specs"] == []          # another year gets nothing


async def test_scheme_fits_the_car_and_can_be_taken_over(app):
    car = app.s.extras.garage.create({"name": "Kona", "make": "Hyundai", "model": "Kona", "year": 2019, "fuel_type": "benzine"})
    r = await app.call("GET", f"/car/{car['id']}")
    assert r["intervals"] and all(i["fuel"] != "diesel" for i in r["intervals"])
    i = next(x for x in r["intervals"] if x["preset"] == "olie")
    out = await app.call("POST", "/maintenance", {"car_id": car["id"], "title": i["title_nl"], "preset": i["preset"], "interval_km": i["km"], "interval_months": i["months"],
                                                 "last_km": 10000, "last_date": None, "notes": ""}, base="/api")
    assert out


async def test_own_values(app):
    car = app.s.extras.garage.create({"name": "Mijn auto"})
    p = f"/car/{car['id']}/notes"
    assert (await app.call("PUT", p, {"oil": "0W-20", "tyre_front": "2,3 bar"}))["notes"] == {"oil": "0W-20", "tyre_front": "2,3 bar"}
    assert (await app.call("PUT", p, {"tyre_front": ""}))["notes"] == {"oil": "0W-20"}
    assert [x["label_nl"] for x in app.s.carbook.lines(car["id"])] == ["Motorolie, soort"]
    await app.call("PUT", p, {"onzin": "x"}, status=400)
    await app.call("PUT", p, {"oil": "x"}, human=False, status=403)
    await app.call("PUT", p, {"oil": "x" * 500}, status=400)


async def test_shared_model_file(app):
    car = app.s.extras.garage.create({"name": "O", "make": "Skoda", "model": "Octavia", "year": 2016})
    name = (await app.call("POST", "/models", MINE))["file"]
    r = await app.call("GET", f"/car/{car['id']}")
    assert r["specs"][0]["value_nl"] == "5W-30" and r["intervals"][0]["own"] is True
    await app.call("DELETE", f"/models/{name}")
    assert (await app.call("GET", f"/car/{car['id']}"))["specs"] == []


@pytest.mark.parametrize("change", [{"sources": {"b": {"name": "x", "url": "http://x"}}}, {"specs": [{"group_nl": "a", "label_nl": "b", "value_nl": "c", "sources": []}]},
                                    {"make": "<script>"}, {"intervals": [{"title_nl": "x", "sources": ["b"]}]}, {"models": "Octavia"}])
def test_bad_model_files_are_refused(change):
    with pytest.raises(BadRequest):
        carbook.check_model(json.loads(json.dumps({**MINE, **change})))


async def test_jobs_without_a_tool_put_the_own_make_first(app):
    car = app.s.extras.garage.create({"name": "F", "make": "Fiat", "model": "500"})
    assert app.s.extras.garage.active()["id"] == car["id"]       # the first car is the active one
    r = await app.call("GET", "/procedures")
    assert r["items"][0]["make"] == "Fiat" and len({i["make"] for i in r["items"]}) >= 10
    assert all(i["steps_nl"] and i["sources"] for i in r["items"])


async def test_calibration_list(app):
    r = await app.call("GET", "/adas")
    assert {"camera", "radar", "stuurhoek", "koplampen"} <= {s["id"] for s in r["systems"]} and "AutoCAN niet" in r["intro_nl"]
    assert (await app.call("PUT", "/adas", {"done": ["radar-after0"]}))["done"] == ["radar-after0"]
    await app.call("PUT", "/adas", {"done": ["zomaar"]}, status=400)
    assert app.s.carbook.adas_lines(None)[0]["done"] == ["Geen code meer in de radar"]


@pytest.mark.parametrize("brand", ["vag", "bmw", "ford", "toyota", "psa_stellantis", "mercedes", "hyundai_kia", "renault_dacia", "volvo", "nissan"])
def test_brand_functions_are_there_and_never_invented(brand):
    items, errors = catalog.load_bundled_report()
    mine = [i for i in items if i["group"] == f"brand_{brand}"]
    assert errors == [] and {"remmen", "stuur", "accu", "uitlaat", "olie"} <= {i["category"] for i in mine}
    for r in mine:
        if r["status"] == "leren_nodig":
            assert r["learn_hint_nl"] and all(s.get("rid") is None and s.get("did") is None for s in r["steps"])


async def test_the_list_says_for_which_make_a_recipe_is(app):
    r = await app.call("GET", "/recipes", base="/api/v6")
    assert any("volvo" in i["makes"] for i in r["items"])
