"""The facts of the Giulia and Stelvio that V9 added: for the right car, with a source, in both languages."""
import json
import re
from pathlib import Path

from autocan.kb import model_facts as mf
from autocan.kb.vin_models import giorgio_details

F = json.loads((mf.DATA / "model_giorgio.json").read_text("utf-8"))
EN = Path(mf.__file__).resolve().parent.parent / "web" / "i18n" / "en"


def values(car, group=None):
    return " ".join(f"{s['label_nl']}: {s['value_nl']}" for s in car["specs"] if group in (None, s["group_nl"]))


def test_the_engine_of_another_make_is_not_named_after_an_alfa(monkeypatch):
    golf = {"make": "Volkswagen", "models": ["Golf"], "collected": "x", "sources": {}, "codes": {}, "do": [{"id": "a", "title_nl": "t", "steps_nl": [], "sources": [], "models": ["Golf"], "years": None, "engines": []}]}
    monkeypatch.setattr(mf, "_files", lambda: (golf, F))
    mf._engine_codes.cache_clear()
    f = mf.for_car("Volkswagen", "Golf", 2018, "2.0 TDI")
    assert f["engine"] is None and len(f["do"]) == 1 and f["dealer"] == [] and f["bulletins"] == 0
