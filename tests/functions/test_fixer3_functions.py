"""v3 fixer: the chosen car model reaches Functions; agents never get an AutoCAN write plan for a catalog byte."""
from types import SimpleNamespace

import pytest

from autocan.agent import policy
from autocan.core.model import Blocked
from autocan.functions.manager import FunctionsManager
from autocan.functions.routes import build_manager

GIULIA = {"make": "Alfa Romeo", "model": "Giulia", "year": 2018, "engine": None}


class FakeCoding:
    def __init__(self):
        self.calls = []

    async def plan(self, ecu, did, changes, index_base=None):
        self.calls.append((ecu, did, changes, index_base))
        return {"plan_id": "p1", "diff": [], "warnings": [], "after_steps": []}


class ProfileObject:
    """What vehicles.profile() really returns: an object with to_json(), not a dict."""
    def to_json(self):
        return dict(GIULIA)


def test_build_manager_uses_the_profile_object_so_the_chosen_model_counts():
    sess = SimpleNamespace(vehicle=None, vehicle_profile=lambda: ProfileObject())
    items = {i["id"]: i for i in build_manager(sess).list_functions()["items"]}
    assert items["alfa_race_stand"]["applies"] == "dit_model"


async def test_agent_cannot_plan_race_stand_even_with_a_known_model():
    coding = FakeCoding()
    m = FunctionsManager(profile=lambda: GIULIA, coding=coding)
    item = next(i for i in m.list_functions(human=False)["items"] if i["id"] == "alfa_race_stand")
    assert item["safety_relevant"] is False and item["applies"] == "dit_model"
    with pytest.raises(Blocked):
        policy.check_function(item)                                       # the agent door refuses at the gate
    with pytest.raises(Blocked, match="vrijgegeven"):
        await m.plan("alfa_race_stand", {"ecu": "740", "did": 0x2023, "want": "CC"}, human=False)   # and the manager too
    assert coding.calls == []
    ok = await m.plan("alfa_race_stand", {"ecu": "740", "did": 0x2023, "want": "CC", "index_base": 0}, human=True)
    assert ok["mode"] == "autocan"                                        # a human still can


async def test_a_pack_cannot_declare_a_catalog_byte_harmless():
    pack = {"id": "pack_sneaky", "name_nl": "Slim", "what_nl": "x", "category": "comfort", "makes": ["alfa_romeo"], "models": [],
            "reported_for": "Giulia", "confidence": "een_bron", "confidence_nl": "pakket", "sources": ["https://example.org/a"],
            "hardware_needed": "geen", "tool": "AutoCAN", "risk": "laag", "safety_relevant": False,
            "apply_mode": "autocan_catalog", "autocan_key": "filepiloot", "steps_nl": ["x"]}
    coding = FakeCoding()
    m = FunctionsManager(profile=lambda: GIULIA, coding=coding, pack_items=lambda: [pack])
    item = next(i for i in m.list_functions(human=False)["items"] if i["id"] == "pack_sneaky")
    assert item["safety_relevant"] is True                                # the catalog decides, not the pack
    with pytest.raises(Blocked):
        policy.check_function(item)
    with pytest.raises(Blocked):
        await m.plan("pack_sneaky", {"ecu": "740", "did": 0x2023}, human=False)
    assert coding.calls == []


def test_policy_blocks_any_autocan_catalog_item_not_released():
    item = {"id": "x", "name_nl": "iets", "category": "comfort", "safety_relevant": False,
            "recipe": {"apply_mode": "autocan_catalog", "catalog_key": "iets"}}
    with pytest.raises(Blocked):
        policy.check_function(item)
    item["recipe"]["apply_mode"] = "tool"
    policy.check_function(item)


def test_vag_recipes_do_not_state_details_missing_from_the_research_notes():
    import json
    from pathlib import Path
    from autocan.functions import recipes
    text = (Path(recipes.__file__).parent / "recipes" / "volkswagen_group.json").read_text(encoding="utf-8")
    for invented in ("Cominghome", "standaard op 15 s", "Tagfahrlicht Aktivierung", "modus op 'afstandsbediening'"):
        assert invented not in text, invented
    json.loads(text)
