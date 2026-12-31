"""Shared JSON map lists: what is stated completely is taken over, the rest is left out and named. Invented tables only."""
import json
import struct

import pytest

from autocan.tune.defs import DefError, load_def, sniff_format
from autocan.tune.model import CalImage
from autocan.tune.tables import read_table


def item(**over):
    return {"Name": "Boost target", "FolderName": "Turbo", "DataOrg": "eHiLo", "bSigned": "0", "Columns": "3", "Rows": "2", "Comment": "doel",
            "Fieldvalues.Unit": "mbar", "Fieldvalues.Factor": "0.100000", "Fieldvalues.Offset": "-5", "Fieldvalues.StartAddr.Cpu": "$40",
            "AxisX.Name": "Toeren", "AxisX.Unit": "rpm", "AxisX.Factor": "1", "AxisX.DataSrc": "eRom", "AxisX.DataAddr.Cpu": "$10", "AxisX.DataOrg": "eLoHi",
            "AxisY.Name": "IQ", "AxisY.Factor": "0,01", "AxisY.DataAddr.Cpu": "0x20", "AxisY.DataOrg": "eByte", **over}


def load(*items, **kw):
    return load_def(json.dumps({"maps": list(items)}).encode(), "lijst.json", **kw)


def test_values_and_axes_come_out_right():
    image = bytearray(256)
    image[0x40:0x4C] = struct.pack(">6H", 100, 200, 300, 400, 500, 600)
    image[0x10:0x16] = struct.pack("<3H", 1000, 2000, 3000)
    image[0x20:0x22] = bytes([50, 100])
    d = load(item())
    assert (d.fmt, d.warnings, len(d.tables)) == ("mappack", [], 1)
    t = d.tables[0]
    assert (t.name, t.rows, t.cols, t.unit, t.category) == ("Boost target", 2, 3, "mbar", "lucht_turbo")
    v = read_table(CalImage(id="x", size=len(image), source="import", data=bytes(image)), t)
    assert [x for row in v.values for x in row] == pytest.approx([5, 15, 25, 35, 45, 55])
    assert (v.x, v.y) == ([1000.0, 2000.0, 3000.0], [0.5, 1.0])


@pytest.mark.parametrize(("change", "word"), [
    ({"DataOrg": "eRaar"}, "soort getallen"), ({"Fieldvalues.StartAddr.Cpu": "1F0G"}, "adres"), ({"Rows": "0"}, "grootte"),
    ({"bReciprocal": "1"}, "omgekeerde"), ({"Fieldvalues.Factor": "nan"}, "te lezen"), ({"Fieldvalues.Factor": "0"}, "te lezen"), ({"Name": ""}, "geen naam")])
def test_an_incomplete_table_is_left_out_and_named(change, word):
    d = load(item(**{"Name": "Goed"}), item(**change))
    assert [t.name for t in d.tables] == ["Goed"] and len(d.warnings) == 1 and word in d.warnings[0]


@pytest.mark.parametrize("change", [{"AxisX.DataOrg": ""}, {"AxisX.DataSrc": "eFormula"}, {"AxisX.bReciprocal": "1"}])
def test_an_axis_that_is_not_clear_is_not_guessed(change):
    d = load(item(**change))
    assert d.tables[0].x_axis is None and d.tables[0].y_axis is not None and "as van 'Boost target'" in d.warnings[0]


def test_the_offset_in_the_file_goes_before_the_address_in_the_computer():
    assert load(item(**{"Fieldvalues.StartAddr": "$44", "Fieldvalues.StartAddr.Cpu": "$80000044"})).tables[0].address == 0x44
    assert load(item(**{"Fieldvalues.StartAddr.Cpu": "$80000044", "AxisX.DataAddr.Cpu": "$0", "AxisY.DataAddr.Cpu": "$0"}),
                base_address=0x80000000).tables[0].address == 0x44


def test_a_bare_list_and_nested_fields_and_what_is_something_else():
    nested = {"Name": "Druk", "DataOrg": "eFloatHiLo", "Rows": 1, "Columns": 4, "Fieldvalues": {"StartAddr": 64, "Factor": 2}}
    t = load_def(json.dumps([nested]).encode(), "x.json").tables[0]
    assert (t.address, t.dtype.value, t.scale) == (64, "f32", "X*2.0")
    own = b'{"format": "autocan-caldef", "version": 1, "tables": []}'
    assert sniff_format(own) == "json" and sniff_format(json.dumps([nested]).encode()) == "mappack"
    for other in (b"[1, 2]", b'{"maps": 5}', json.dumps({"maps": [{**nested, "DataOrg": "eRaar"}]}).encode()):
        with pytest.raises(DefError):
            load_def(other, "x.json")
