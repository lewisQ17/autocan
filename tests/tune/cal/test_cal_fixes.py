"""Review fixes in the policy keyword sets (T2) and the diff coverage used by the export/flash check."""
import pytest

from autocan.tune.image import diff_images
from autocan.tune.model import CalDef, CalImage, DataType, TableDef
from autocan.tune.policy import classify


@pytest.mark.parametrize("name", [
    "LSU heater", "UEGO heater duty", "LSU heater control", "O2S heater", "Km counter", "km counter value",
    "Kilometer counter", "Kilometerstand", "Wideband sensor monitor enable",
])
def test_review_gaps_in_the_forbidden_keywords_are_closed(name):
    cat, reason = classify(TableDef(name=name, address=0))
    assert reason and cat.startswith("verboden_"), name


@pytest.mark.parametrize("name", ["Lambda WOT target", "Wideband lambda target", "Boost target", "Torque limit"])
def test_full_load_targets_stay_editable(name):
    assert classify(TableDef(name=name, address=0))[1] is None


def _img(data: bytes) -> CalImage:
    return CalImage(id="x", size=len(data), source="import", data=data)


def test_a_change_over_two_touching_tables_is_covered_not_reported_as_bytes():
    a = bytes(64)
    b = bytearray(a)
    b[14:18] = b"\xff\xff\xff\xff"                      # crosses the boundary of two touching tables
    d = CalDef(id="d", name="d", fmt="json", tables=[
        TableDef(name="A", address=8, rows=1, cols=4, dtype=DataType.U16),
        TableDef(name="B", address=16, rows=1, cols=4, dtype=DataType.U16)])
    items = diff_images(_img(a), _img(bytes(b)), d)
    assert {i["kind"] for i in items} == {"tabel"}
    b[40] = 1                                           # a byte in no table at all
    kinds = [i["kind"] for i in diff_images(_img(a), _img(bytes(b)), d)]
    assert kinds.count("bytes") == 1
