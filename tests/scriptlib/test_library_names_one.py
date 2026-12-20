"""One name per thing in the Bibliotheek (docs/research/samenvoegplan.md, M2): a pack that belongs to a category carries that
category's name, and the screen's own category map says the same as the backend. Also: the examples that used to sit in the
script editor (and the five alert examples) all have an equivalent in the library, so removing them from the screens lost nothing."""
import re
from pathlib import Path

import pytest

from autocan.extras.alerts import PRESETS
from autocan.script import parse
from autocan.script.bundles import BUNDLES
from autocan.script.library import CATEGORIES, Library
from autocan.script.library.compat import analyze
from autocan.script.names import canonical
from autocan.script.store import list_examples

from lib_helpers import make_manager

WEB = Path(__file__).resolve().parents[2] / "autocan" / "web"
LIB = Library()
CAT_NAME = dict(CATEGORIES)


# ---------------------------------------------------------------- pack names equal category names
@pytest.mark.parametrize("b", [b for b in BUNDLES if b.category], ids=lambda b: b.id)
def test_a_pack_with_a_category_has_that_categorys_name(b):
    assert b.category in CAT_NAME
    assert b.name == CAT_NAME[b.category]


def test_every_category_name_is_used_for_one_thing_only():
    names = [b.name for b in BUNDLES]
    assert len(names) == len(set(names))
    # the old double names are gone
    forbidden = {"Accu bewaken", "Zuinig rijden", "Opname bij problemen", "Track en fun", "Opnames en logboek", "Circuit en plezier"}
    assert not forbidden & (set(names) | set(CAT_NAME.values()))


def test_pack_json_names_its_category():
    mgr, _ = make_manager()
    packs = {p["id"]: p for p in mgr.packs_listing()["items"]}
    assert packs["accu"]["category"] == "accu" and packs["accu"]["name"] == "Accu"
    assert packs["circuit"]["category"] == "track" and packs["circuit"]["name"] == "Circuit en sprint"
    assert packs["dagelijks"]["category"] is None


def test_screen_category_map_equals_backend_categories():
    src = (WEB / "js" / "screens" / "library.js").read_text(encoding="utf-8")
    block = src[src.index("export const CATEGORY = () => ({"):src.index("export const catName")]
    ui = dict(re.findall(r"(\w+): (?:t\()?'([^']+)'", block))
    assert ui == CAT_NAME


# ---------------------------------------------------------------- nothing lost when the example galleries went
EFFECTS = ("doe", "start", "markeer", "melding")


def _facts(text):
    """(signals, effects) of a script: the values it reads and what it does (log, wait and stop are only supporting lines)."""
    needs = analyze(parse(text))
    effects = {w for w in EFFECTS if re.search(rf"^\s+{w}\b", text, re.M)}
    return {canonical(n) for n in needs.signals}, effects


def _covered(example_text, lib_ids):
    sig, eff = _facts(example_text)
    lsig, leff = set(), set()
    for i in lib_ids:
        assert LIB.get(i) is not None, f"{i} is not in the library"
        s, e = _facts(LIB.get(i).text)
        lsig |= s
        leff |= e
    assert sig <= lsig, f"signals {sig - lsig} of the example are not read by {lib_ids}"
    # a notification is a supporting line when the example also marks, starts or presses something (that stays covered)
    must = eff - {"melding"} or eff
    assert must <= leff, f"effects {must - leff} of the example are missing in {lib_ids}"


# the editor examples the UI used to carry as its own list (scripts.js EXAMPLES), kept here as the record of what the library must cover
UI_EXAMPLES = {
    "Spiegels bij achteruit": ('script "Spiegels omlaag bij achteruit"\nals achteruit en snelheid < 15\n  doe spiegels_omlaag\n  melding "Spiegels omlaag"\nanders\n  doe spiegels_terug\n',
                               ["spiegels-omlaag-bij-achteruit"]),
    "Koude motor": ('script "Koude motor"\nals koelvloeistof < 60 en toerental > 3000\n  melding "De motor is nog koud: rustig aan"\n', ["koude-motor-rustig"]),
    "Opname bij nieuwe foutcode": ('script "Opname bij nieuwe foutcode"\nbij foutcode nieuw\n  start opname\n  melding "Nieuwe foutcode: opname gestart"\n', ["opname-bij-foutcode"]),
    "Accu in de gaten": ('script "Accu in de gaten"\nelke 5m\n  als accu < 12\n    melding "De accuspanning is laag"\n', ["accu-onder-12-volt"]),
    "Markering tijdens zware belasting": ('script "Hard optrekken"\nzolang toerental > 4500 en gaspedaal > 70 elke 2s\n  markeer "hard optrekken"\n', ["zware-belasting-markeren"]),
}


@pytest.mark.parametrize("title", UI_EXAMPLES)
def test_every_old_editor_example_has_a_library_script(title):
    text, ids = UI_EXAMPLES[title]
    _covered(text, ids)


# the examples the backend serves to the editor (GET /api/scripts/examples) and the library script that covers each
BACKEND_EXAMPLES = {
    "accu-spanning": ["laadspanning-te-laag"],
    "katalysator-p0420": ["katalysator-code"],
    "koelvloeistof-te-heet": ["motor-te-warm"],
    "koude-motor-sparen": ["koude-motor-rustig"],
    "lang-stationair": ["lang-stationair"],
    "nieuwe-foutcode": ["nieuwe-foutcode"],
    "rit-opnemen": ["elke-rit-opnemen"],
    "spiegels-achteruit": ["spiegels-omlaag-bij-achteruit"],
    "verbruik-loggen": ["verbruik-logboek", "accu-logboek"],
}


def test_the_backend_examples_are_all_mapped():
    assert {e["id"] for e in list_examples()} == set(BACKEND_EXAMPLES)


@pytest.mark.parametrize("eid", sorted(BACKEND_EXAMPLES))
def test_every_backend_editor_example_has_a_library_script(eid):
    text = next(e["text"] for e in list_examples() if e["id"] == eid)
    _covered(text, BACKEND_EXAMPLES[eid])


# the five alert examples of the Meldingen tab (extras/alerts.py PRESETS) and the library script that watches the same value
ALERT_PRESETS = {
    "Koelvloeistof warm": "motor-te-warm",
    "Laadspanning laag": "laadspanning-te-laag",
    "Toerental hoog": "toeren-te-hoog",
    "Olie heet": "olietemperatuur-bewaken",
    "Brandstofpeil laag": "tank-bijna-leeg",
}


def test_every_alert_example_has_a_library_script_on_the_same_value():
    assert {p["name"] for p in PRESETS} == set(ALERT_PRESETS)
    for p in PRESETS:
        sig, eff = _facts(LIB.get(ALERT_PRESETS[p["name"]]).text)
        same = {"ecu_voltage" if k == "afgeleid.accu" else k for k in sig}      # 'accu' in a script and ecu_voltage in a melding are one signal
        assert canonical(p["signal"]) in same, p["name"]
        assert "melding" in eff, p["name"]


def test_the_two_scripts_added_for_the_gap_are_in_a_pack():
    in_packs = {s for b in BUNDLES for s in b.scripts}
    assert {"accu-onder-12-volt", "zware-belasting-markeren"} <= in_packs
