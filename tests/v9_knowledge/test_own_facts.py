"""Type what you know about a car in the garage, share it, and let somebody else add it: also when that list is not there yet, or newer than this version."""
import importlib.util
import json
from pathlib import Path

import pytest

from autocan.service import knowledge
from autocan.service.community import NotThere, Redactor
from autocan.service.contribute import clean_data
from autocan.session.errors import BadRequest
from autocan.v9.knowledge.carbook import CarBook, check_model

ROOT = Path(__file__).resolve().parents[2]
CAR = {"make": "Dacia", "model": "Duster", "fuel": "benzine"}


def test_type_it_see_it_take_it_out(tmp_path):
    b = CarBook(tmp_path)
    oil = b.add_fact(CAR, {"kind": "specs", "label_nl": "Motorolie", "value_nl": "5,4 liter", "source": "mijn boekje, bladzijde 212"})["id"]
    b.add_fact(CAR, {"kind": "issues", "title_nl": "Piept bij regen", "what_nl": "De riem piept.", "check_nl": "Een nieuwe riem hielp.", "from_year": 2019})
    b.add_fact(CAR, {"kind": "do", "title_nl": "Lamp vervangen", "steps": "Open de klep.\n\nDraai de lamp los."})
    b.add_fact(CAR, {"kind": "intervals", "title_nl": "Luchtfilter", "km": 30000})
    got = b.scheme("Dacia", "Duster", 2020, "benzine")
    assert got["specs"][0]["value_nl"] == "5,4 liter" and got["specs"][0]["sources"] == [{"name": "mijn boekje, bladzijde 212", "url": ""}] and got["specs"][0]["typed"]
    assert got["do"][0]["steps_nl"] == ["Open de klep.", "Draai de lamp los."] and got["issues"][0]["years"] == [2019, 2019] and got["intervals"][0]["km"] == 30000
    assert len(list((tmp_path / "modelkennis").glob("*.json"))) == 1 and not b.scheme("Dacia", "Sandero", 2020, None)["specs"]
    b.drop_fact(oil)
    assert not b.scheme("Dacia", "Duster", 2020, None)["specs"] and b.scheme("Dacia", "Duster", 2020, None)["do"]
    with pytest.raises(BadRequest):
        b.drop_fact(oil)


@pytest.mark.parametrize("body", [{"kind": "codes"}, {"kind": "specs", "label_nl": "x"}, {"kind": "do", "title_nl": "x", "steps": " \n"}, {"kind": "intervals", "title_nl": "x"},
                                  {"kind": "specs", "label_nl": "x", "value_nl": "<b>x</b>"}, {"kind": "specs", "label_nl": "x", "value_nl": "y", "url": "http://x.y"}])
def test_refused_and_nothing_written(tmp_path, body):
    b = CarBook(tmp_path)
    with pytest.raises(BadRequest):
        b.add_fact(CAR, body)
    with pytest.raises(BadRequest):
        b.add_fact({"make": "Dacia", "model": ""}, {"kind": "specs", "label_nl": "x", "value_nl": "y"})
    assert not (tmp_path / "modelkennis").exists()


def script():
    spec = importlib.util.spec_from_file_location("contribution", ROOT / "scripts" / "contribution.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_from_one_owner_to_the_next(tmp_path):
    a = CarBook(tmp_path / "a")
    a.add_fact(CAR, {"kind": "specs", "label_nl": "Motorolie", "value_nl": "5,4 liter"})
    data = clean_data("part", {"what": "carfacts", "name": "Dacia Duster", "about": "", "text": json.dumps(a.own_files()[0]), "own_work": True}, Redactor([]))
    folder = tmp_path / "community" / "onderdelen"
    folder.mkdir(parents=True)
    for n in ("index.json", "meer.json"):
        (folder / n).write_bytes((ROOT / "community" / "onderdelen" / n).read_bytes())
    old = (folder / "index.json").read_bytes()
    script().approve_part({"data": data, "car": CAR}, tmp_path / "community")
    assert (folder / "index.json").read_bytes() == old                          # version 1.0.0 reads this one and must keep reading it
    parts = knowledge.parse_parts((folder / "meer.json").read_bytes())
    assert [p["what"] for p in parts] == ["carfacts"]
    b = CarBook(tmp_path / "b")
    b.add_model(json.loads((folder / parts[0]["path"]).read_text()))
    got = b.scheme("Dacia", "Duster", None, None)["specs"]
    assert got[0]["value_nl"] == "5,4 liter" and not got[0]["typed"] and b.own_files() == []
    other = check_model({**a.own_files()[0], "sources": {"x": {"name": "iemand"}}, "specs": [{"group_nl": "g", "label_nl": "Banden", "value_nl": "16 duim", "sources": ["x"]}]})
    b.add_model(other)
    assert len(b.scheme("Dacia", "Duster", None, None)["specs"]) == 2           # two people, one model: both stay
    bad = {**data, "text": '{"make": "x"}'}
    with pytest.raises(Exception, match="modelbestand"):
        script().approve_part({"data": bad, "car": CAR}, tmp_path / "community")


def test_list_of_a_later_version_and_a_missing_list(tmp_path):
    part = {"what": "script", "name": "a", "about": "", "make": "", "model": "", "path": "script/a-1.script", "sha256": "0" * 64}
    later = {**part, "what": "hologram", "path": "hologram/a.bin"}
    assert [p["what"] for p in knowledge.parse_parts(json.dumps({"schema": 1, "parts": [later, part]}).encode())] == ["script"]
    files = {"kennis/index.json": {"schema": 1, "cars": []}, "onderdelen/index.json": {"schema": 1, "parts": [part]}}

    def get(url, _n):
        name = url.split("/community/")[1]
        if name not in files:
            raise NotThere("weg")
        return json.dumps(files[name]).encode()
    k = knowledge.Knowledge(type("S", (), {"home": tmp_path})(), get=get)
    k.fetch()
    assert len(k.data()["parts"]) == 1


def test_damaged_files_and_turned_round_years(tmp_path):
    b = CarBook(tmp_path)
    b.add_fact(CAR, {"kind": "issues", "title_nl": "Piept", "what_nl": "x", "check_nl": "y", "from_year": 2020, "to_year": 2010})
    good = b.own_files()[0]
    assert b.scheme("Dacia", "Duster", 2015, None)["issues"][0]["years"] == [2010, 2020]
    for n, bad in enumerate(({"issues": [{**good["issues"][0], "codes": 5}]}, {"specs": {"a": 1}}, {"sources": 5}, {"issues": [5]})):
        (tmp_path / "modelkennis" / f"stuk{n}.json").write_text(json.dumps({**good, **bad}))
    assert len(b.scheme("Dacia", "Duster", 2015, None)["issues"]) == 1 and len(b.own_files()) == 1


@pytest.mark.parametrize("secret", ["ZARFAEBN7J7512345", "iemand@example.org", "abc\u202edef"])
def test_what_is_hidden_behind_codes_is_not_published(tmp_path, secret):
    b = CarBook(tmp_path / "a")
    b.add_fact(CAR, {"kind": "specs", "label_nl": "Motorolie", "value_nl": "PLEK"})
    text = json.dumps(b.own_files()[0]).replace("PLEK", "".join(f"\\u{ord(c):04x}" for c in secret))
    folder = tmp_path / "community" / "onderdelen"
    folder.mkdir(parents=True)
    for n in ("index.json", "meer.json"):
        (folder / n).write_bytes((ROOT / "community" / "onderdelen" / n).read_bytes())
    data = {"what": "carfacts", "name": "Dacia Duster", "about": "", "text": text, "own_work": True}
    with pytest.raises(Exception):
        script().approve_part({"data": data, "car": CAR}, tmp_path / "community")
    assert not list(folder.rglob("*Duster*")) and knowledge.parse_parts((folder / "meer.json").read_bytes()) == []
