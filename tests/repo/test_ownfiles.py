"""The person's own folder: same path wins, new names are added, code and links out of the folder are not read, recipes never come from it."""
import json

import pytest

from autocan import ownfiles
from autocan.functions import recipes
from autocan.kb import model_facts

DATA = model_facts.DATA


@pytest.fixture
def own(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_EIGEN", str(tmp_path / "eigen"))
    d = tmp_path / "eigen" / "kb" / "data"
    d.mkdir(parents=True)
    return d


def test_same_name_wins_and_new_names_are_added(own):
    assert ownfiles.path(DATA / "model_giorgio.json") == DATA / "model_giorgio.json" and ownfiles.listing() == []
    (own / "model_giorgio.json").write_text("{}")
    (own / "model_zzz.json").write_text("{}")
    assert ownfiles.path(DATA / "model_giorgio.json") == own / "model_giorgio.json"
    names = ownfiles.files(DATA, "model_*.json")
    assert own / "model_zzz.json" in names and own / "model_giorgio.json" in names and DATA / "model_giorgio.json" not in names
    assert ownfiles.listing() == ["kb/data/model_giorgio.json", "kb/data/model_zzz.json"]


def test_switched_off_and_no_way_out_of_the_folder(own, tmp_path, monkeypatch):
    (tmp_path / "elders.json").write_text("{}")
    (own / "model_giorgio.json").symlink_to(tmp_path / "elders.json")
    (own / "model_code.py").write_text("x = 1")
    assert ownfiles.path(DATA / "model_giorgio.json") == DATA / "model_giorgio.json" and ownfiles.listing() == []
    (own / "model_zzz.json").write_text("{}")
    monkeypatch.setenv("AUTOCAN_EIGEN", "0")
    assert ownfiles.listing() == [] and all(p.parent == DATA for p in ownfiles.files(DATA, "model_*.json"))


def test_explanation_of_bytes_may_come_from_it_but_recipes_never(own):
    src = recipes.RECIPE_DIR / "alfa_romeo.json"
    hint = {"byte": 200, "topic_nl": "mijn eigen uitleg", "source": "https://example.org/x"}
    (own / "readings_alfa_romeo.json").write_text(json.dumps({"byte_hints": [hint], "items": [{"id": "stiekem"}]}))
    fdir = own.parent.parent / "functions" / "recipes"
    fdir.mkdir(parents=True)
    (fdir / "stiekem.json").write_text(src.read_text("utf-8"))
    g = recipes.load_group(src)
    assert g["byte_hints"] == [hint] and g["byte_readings"] and "stiekem" not in {i["id"] for i in g["items"]}
    assert "stiekem" not in {x["group"] for x in recipes.load_all()["groups"]} and not any("stiekem" in e for e in recipes.load_all()["errors"])
