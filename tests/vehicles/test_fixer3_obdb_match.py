"""v3 fixer: the profile resolver does not match the wrong car (model prefixes, JV / truck / motorcycle makes)."""
import pytest

from autocan.functions.recipes import normalize_makes
from autocan.vehicles.obdb import ObdbBundle

B = ObdbBundle()


@pytest.mark.parametrize("typed", ["M340i", "M240i", "M550i", "320d", "X50"])
def test_a_model_is_not_a_prefix_of_another_model(typed):
    assert B.find_model("bmw", typed) == (None, False)


@pytest.mark.parametrize("typed,model", [("M3", "M3"), ("m3 competition", "M3"), ("3 Series", "3 Series"), ("3-series", "3 Series"),
                                         ("X5 M", "X5 M")])
def test_whole_word_matches_still_work(typed, model):
    assert B.find_model("bmw", typed)[0] == model
    assert B.find_model("jeep", "grand cherokee")[0] == "Grand Cherokee"


@pytest.mark.parametrize("text", ["Renault Samsung", "Renault Trucks", "Volvo Trucks", "Mitsubishi Fuso", "BMW Motorrad",
                                  "Honda motorfiets", "Dongfeng Yueda Kia", "GAC Toyota", "Changan Ford"])
def test_trucks_motorcycles_and_joint_venture_badges_match_no_make(text):
    assert B.find_make(text) is None
    assert normalize_makes(text) == []


@pytest.mark.parametrize("text,key", [("Alfa Romeo", "alfaromeo"), ("Mercedes-Benz", "mercedesbenz"), ("Chrysler / Jeep / Dodge", "chrysler"),
                                      ("Opel / Vauxhall", "vauxhallopel"), ("Volkswagen SUV", "volkswagen"), ("Ford (Duitsland)", "ford"),
                                      ("Škoda", "skoda"), ("Land Rover", "landrover")])
def test_normal_manufacturer_strings_still_resolve(text, key):
    assert B.find_make(text) == key


def test_ram_trucks_is_still_ram():
    assert normalize_makes("Ram Trucks") == ["ram"] and B.find_make("RAM Trucks") == "ram"
