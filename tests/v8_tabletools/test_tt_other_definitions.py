"""A forbidden table stays forbidden when the chosen definition gives its bytes a neutral name: every stored definition is asked."""
import json

import pytest

from autocan.tune.manager import TuneBlocked, TuneManager

SIZE = 4096


def definition(name, table, **over):
    return json.dumps({"format": "autocan-caldef", "version": 1, "name": name, "image_size": SIZE, "tables": [
        {"name": table, "address": "0x300", "rows": 1, "cols": 4, "dtype": "u8", "unit": "%"}], **over}).encode()


@pytest.fixture
def edited(tmp_path):
    """An image edited through an own definition with a neutral name."""
    m = TuneManager(None, home=tmp_path)
    own = m.defs.import_def(definition("eigen", "Kaart 1"), "eigen.json")["id"]
    m.defs.set_role(own, "Kaart 1", "throttle_response")          # without a role nothing may be changed at all
    stock = m.store.import_image(bytes([10, 12, 14, 16]) * (SIZE // 4), None, "import", "stock")
    m.store.mark_stock(stock.id, human=True, ecu_key="sim:HW:SW:SER")
    res = m.apply({"image": stock.id, "def": own, "profile": "zuinig", "edits": [{"table": "Kaart 1", "row": 0, "col": 1, "value": 11, "reason": "proef"}]}, human=True)
    m.export(res["image"]["id"], own, human=True)             # nothing says that these bytes are forbidden
    return m, own, res["image"]["id"]


def test_another_definition_that_knows_better_stops_it(edited):
    m, own, img = edited
    other = m.defs.import_def(definition("origineel", "EGR doel"), "origineel.json")["id"]
    with pytest.raises(TuneBlocked, match="origineel.json.*EGR doel"):
        m.export(img, own, human=True)
    m.defs._path(other, "forbidden.json").write_text('{"rules": "oud", "spans": []}')      # made with older rules: worked out again
    with pytest.raises(TuneBlocked, match="EGR doel"):
        m.export(img, own, human=True)
    m.defs.delete(other)
    m.export(img, own, human=True)
    assert not list(m.defs.dir.glob(f"{other}*"))


@pytest.mark.parametrize("over", [{"image_size": 8192}, {"ecu_match": {"software": "ANDERS"}}])
def test_a_definition_for_another_computer_does_not_count(edited, over):
    m, own, img = edited
    m.defs.import_def(definition("andere auto", "EGR doel", **over), "andere.json")
    m.export(img, own, human=True)


def test_the_list_of_definitions_is_unchanged(edited):
    m, own, _img = edited
    assert [d["id"] for d in m.defs.list()] == [own]


def test_the_axis_of_a_forbidden_table_counts_too(edited):
    m, own, img = edited
    doc = json.loads(definition("assen", "EGR doel"))
    doc["tables"][0] |= {"address": "0x500", "x_axis": {"name": "Toerental", "unit": "rpm", "address": "0x300", "count": 4, "dtype": "u8"}}
    m.defs.import_def(json.dumps(doc).encode(), "assen.json")
    with pytest.raises(TuneBlocked, match="assen.json"):
        m.export(img, own, human=True)


@pytest.mark.parametrize("ext", ["json", "def"])
def test_a_definition_that_can_not_be_read_stops_it(edited, ext):
    m, own, img = edited
    other = m.defs.import_def(definition("origineel", "Kaart 9"), "origineel.json")["id"]
    m.export(img, own, human=True)
    m.defs._path(other, "forbidden.json").unlink()
    m.defs._path(other, ext).write_bytes(b"kapot")
    with pytest.raises(TuneBlocked, match="onleesbaar"):
        m.export(img, own, human=True)
    if ext == "json":
        assert "Onleesbare" in next(d for d in m.defs.list() if d["id"] == other)["name"]      # visible, so it can be deleted
    m.defs.delete(other)
    m.export(img, own, human=True)
