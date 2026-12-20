"""kb/dtc_packs.py: open DTC data layered on kb.dtc without losing existing Dutch titles."""
import gzip
import json

import pytest

from autocan.kb import dtc, dtc_packs
from autocan.kb.dtc_curated import CURATED


def test_pack_sizes_and_sources():
    s = dtc_packs.stats()
    assert s["generic_codes"] == 9533 and s["fca_codes"] >= 300
    assert {x["license"] for x in s["sources"]} == {"CC0-1.0", "MIT"}


def test_existing_dutch_titles_are_never_replaced():
    for code, (title, *_rest) in list(CURATED.items())[:40]:
        assert dtc_packs.existing_nl_title(code) == title
        j = dtc_packs.describe_with_packs(code)
        assert j["title_nl"] == dtc.describe(code).title_nl == title
    generic = json.loads((dtc.Path(dtc.__file__).parent / "data" / "dtc_generic.json").read_text())
    for code in list(generic)[:300]:
        if code not in CURATED:
            assert dtc_packs.describe_with_packs(code)["title_nl"] == dtc.describe(code).title_nl


def test_pack_supplies_titles_for_codes_the_kb_lacks():
    assert "B0006" not in json.loads((dtc.Path(dtc.__file__).parent / "data" / "dtc_generic.json").read_text())
    x = dtc_packs.lookup("B0006")
    assert x["title_en"] and x["title_nl"] and x["nl_auto"] is True and "automatisch" in x["nl_source"]
    assert dtc_packs.describe_with_packs("B0006")["title_nl"] == x["title_nl"]


def test_causes_symptoms_repair_and_related_from_obdex():
    x = dtc_packs.lookup("P0420")
    assert x["causes"] and all(c["likelihood"] in ("vaak", "soms", "zelden") for c in x["causes"])
    assert x["symptoms"] and x["repair"]["difficulty"] and x["repair"]["cost_eur"][0] <= x["repair"]["cost_eur"][1]
    assert x["flags"]["emissie"] is True and isinstance(x["related"], list)


def test_english_stays_marked_english():
    codes = [c for c in list(dtc_packs._obdex()["codes"])[:3000]]
    sy = [s for c in codes for s in dtc_packs.lookup(c)["symptoms"]]
    translated = [s for s in sy if s["label_nl"]]
    assert sy and translated and len(translated) < len(sy)                    # some Dutch, the rest honestly English (label_nl None)
    assert all(s["label_en"] for s in sy)


def test_wal33d_chrysler_family_codes_per_make_without_merging():
    x = dtc_packs.lookup("P1031", "Chrysler")
    assert x["make_specific"]["chrysler"][0]["title_en"].startswith("HO2S Heater Current Monitor")
    assert dtc_packs.lookup("P1031", "Jeep") is None                          # not listed for jeep: no invented meaning
    two = dtc_packs.lookup("P1105", "Dodge")["make_specific"]["dodge"]
    assert len(two) == 1
    all_makes = dtc_packs.lookup("P1105")["make_specific"]
    assert len(all_makes) >= 2 and all_makes["chrysler"][0]["title_en"] != all_makes["dodge"][0]["title_en"]


def test_manufacturer_code_gets_a_sourced_title_but_never_changes_curated_text():
    j = dtc_packs.describe_with_packs("P1031", None, "Chrysler")
    assert "HO2S" in j["title_en"] and "Wal33D" in j["source"] and j["pack"]["sources"][0]["license"] == "MIT"
    plain = dtc.describe("P1031", None, "Chrysler")
    assert plain.title_en == "Manufacturer specific code"                       # kb.dtc itself is unchanged
    cur = dtc_packs.describe_with_packs("P0420")
    assert cur["curated"] is True and cur["explain_nl"] == dtc.describe("P0420").explain_nl


def test_invalid_codes_and_unknown_codes_are_quiet():
    assert dtc_packs.lookup("XYZ") is None and dtc_packs.lookup("P9999") is None
    assert dtc_packs.describe_with_packs("nope")["title_nl"] == "Ongeldige storingscode"


def test_licence_files_are_bundled():
    d = dtc_packs.DATA
    assert "CC0" in (d / "LICENSE-OBDex-CC0").read_text() and "MIT License" in (d / "LICENSE-Wal33D-MIT").read_text()
    assert json.loads(gzip.open(d / "obdex_generic.json.gz", "rt").read())["license"] == "CC0-1.0"


@pytest.mark.parametrize("make", ["Alfa Romeo", "BMW", None, ""])
def test_chrysler_titles_are_not_the_meaning_for_other_makes(make):
    j = dtc_packs.describe_with_packs("P1031", None, make)
    assert j["title_en"] == "Manufacturer specific code"
    assert "Wal33D" not in j["source"]
    assert "chrysler" in j["pack"]["make_specific"]                         # still visible, but labelled per make
    assert "title_en" not in j["pack"] or "HO2S" not in j["pack"].get("title_en", "")


@pytest.mark.parametrize("make", ["Jeep", "Dodge", "RAM Trucks", "Chrysler"])
def test_chrysler_family_still_gets_the_sourced_title(make):
    j = dtc_packs.describe_with_packs("P1031" if make in ("Chrysler",) else "P1105", None, make)
    assert j["title_en"] != "Manufacturer specific code"


def test_session_kb_dtc_uses_the_scanned_make():
    from types import SimpleNamespace
    from autocan.session.core import Session
    fake = SimpleNamespace(vehicle={"vin_info": {"manufacturer": "Alfa Romeo"}})
    assert Session.kb_dtc(fake, "P1031")["title_en"] == "Manufacturer specific code"
    fake.vehicle = {"vin_info": {"manufacturer": "Chrysler"}}
    assert "HO2S" in Session.kb_dtc(fake, "P1031")["title_en"]
