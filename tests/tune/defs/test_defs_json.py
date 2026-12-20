import json

import pytest

from autocan.tune.defs import DefError, load_def, rebase_def, sniff_format, to_json_def
from autocan.tune.model import DataType
from autocan.tune.tables import read_table

import defs_samples as S


def doc(**over):
    d = {"format": "autocan-caldef", "version": 1, "name": "Sim", "family": "sim", "base_address": 0, "image_size": 0x800,
         "ecu_match": {"software": "SW1", "hardware": "HW1"},
         "defaults": {"dtype": "u16", "big_endian": True},
         "tables": [{"name": "Koppel", "address": "0x100", "rows": 3, "cols": 4, "scale": "X*0.1", "unit": "Nm",
                     "description": "Koppelgrens", "category": "koppel", "role": "torque_limit", "phys_min": 0, "phys_max": 400,
                     "id": "t1",
                     "x_axis": {"name": "Toeren", "unit": "rpm", "address": 0x80, "count": 4, "scale": "X*0.5"},
                     "y_axis": {"name": "Pedaal", "unit": "%", "values": [0, 50, 100]}},
                    {"name": "Limiet", "address": 0x180, "dtype": "s8", "scale": "X-10"}]}
    d.update(over)
    return d


def enc(d):
    return json.dumps(d).encode()


def test_loads_and_reads():
    d = load_def(enc(doc()), "sim.json")
    assert d.fmt == "json" and d.family == "sim" and d.image_size == 0x800 and d.ecu_match == {"software": "SW1", "hardware": "HW1"}
    t = d.tables[0]
    assert (t.address, t.rows, t.cols, t.role, t.category, t.source_id) == (0x100, 3, 4, "torque_limit", "koppel", "t1")
    assert (t.phys_min, t.phys_max) == (0, 400) and t.dtype is DataType.U16
    assert t.x_axis.address == 0x80 and t.y_axis.values == [0, 50, 100]
    assert d.tables[1].dtype is DataType.S8 and (d.tables[1].rows, d.tables[1].cols) == (1, 1)
    img = bytearray(0x800)
    S.put(img, 0x100, ">H", range(100, 1300, 100))
    S.put(img, 0x80, ">H", [1000, 2000, 3000, 4000])
    v = read_table(S.as_image(img), t)
    assert v.values[0][:2] == pytest.approx([10, 20]) and v.x == [500, 1000, 1500, 2000]


def test_defaults_apply_and_can_be_overridden():
    d = load_def(enc(doc(defaults={"dtype": "u8", "big_endian": False, "scale": "X*2"})), "x.json")
    assert d.tables[1].dtype is DataType.S8 and d.tables[0].scale == "X*0.1"
    assert d.tables[0].dtype is DataType.U8 and not d.tables[0].big_endian


def test_base_address_subtracted():
    d = load_def(enc(doc(base_address=0x8000_0000, tables=[{"name": "A", "address": 0x8000_0100,
                                                          "x_axis": {"address": "0x80000080", "count": 1}}])), "x.json")
    assert d.tables[0].address == 0x100 and d.tables[0].x_axis.address == 0x80 and d.base_address == 0x8000_0000
    with pytest.raises(DefError, match="onder base_address"):
        load_def(enc(doc(base_address=0x1000, tables=[{"name": "A", "address": 0x10}])), "x.json")


def test_roundtrip_through_to_json_def():
    d = load_def(enc(doc()), "sim.json")
    d2 = load_def(to_json_def(d), "again.json")
    assert d2.tables == d.tables and d2.family == d.family and d2.ecu_match == d.ecu_match and d2.image_size == d.image_size


def test_roundtrip_of_other_formats_and_base():
    for data, kw in ((S.XDF, {}), (S.ROMRAIDER, {}), (S.A2L, {"base_address": S.A2L_BASE})):
        d = load_def(data, "f", **kw)
        d2 = load_def(to_json_def(d), "again.json")
        assert d2.fmt == "json" and d2.tables == d.tables and d2.base_address == d.base_address


@pytest.mark.parametrize("patch,msg", [
    ({"format": "other"}, "geen AutoCAN"), ({"version": 2}, "Versie"), ({"tables": {}}, "lijst"), ({"base_address": -1}, "ongeldig"),
    ({"ecu_match": {"a": [1]}}, "ecu_match"), ({"defaults": 3}, "defaults"),
    ({"tables": [{"address": 1}]}, "name"), ({"tables": [{"name": "A"}]}, "address"),
    ({"tables": [{"name": "A", "address": 1, "dtype": "u64"}]}, "gegevenstype"),
    ({"tables": [{"name": "A", "address": 1, "scale": "eval(X)"}]}, "Kaart 'A'"),
    ({"tables": [{"name": "A", "address": 1, "rows": 0}]}, "afmetingen"),
    ({"tables": [{"name": "A", "address": 1, "rows": 100000, "cols": 100000}]}, "te groot"),
    ({"tables": [{"name": "A", "address": 1, "role": "hack"}]}, "rol"),
    ({"tables": [{"name": "A", "address": 1, "big_endian": "yes"}]}, "true of false"),
    ({"tables": [{"name": "A", "address": 2 ** 40}]}, "ongeldig"),
    ({"tables": [{"name": "A", "address": "zzz"}]}, "Ongeldig"),
    ({"tables": [{"name": "A", "address": 1, "phys_min": 5, "phys_max": 1}]}, "phys_min"),
    ({"tables": [{"name": "A", "address": 1, "cols": 3, "x_axis": {"address": 4, "count": 2}}]}, "x_axis heeft 2"),
    ({"tables": [{"name": "A", "address": 1, "rows": 2, "y_axis": {"values": [1]}}]}, "y_axis heeft 1"),
    ({"tables": [{"name": "A", "address": 1, "x_axis": {"name": "x"}}]}, "adres of een lijst"),
    ({"tables": [{"name": "A", "address": 1, "x_axis": {"values": [1, "a"]}}]}, "Ongeldig"),
    ({"tables": [{"name": "A", "address": 1, "x_axis": 5}]}, "object zijn"),
])
def test_rejected(patch, msg):
    with pytest.raises(DefError, match=msg):
        load_def(enc(doc(**patch)), "x.json")


def test_unknown_fields_and_categories_warn_but_load():
    d = load_def(enc(doc(tables=[{"name": "A", "address": 1, "category": "iets", "zzz": 1}])), "x.json")
    assert d.tables[0].category == "overig"
    assert any("zzz" in w for w in d.warnings) and any("iets" in w for w in d.warnings)


def test_forbidden_category_labels_pass_through_for_policy():
    d = load_def(enc(doc(tables=[{"name": "A", "address": 1, "category": "verboden_emissie"}])), "x.json")
    assert d.tables[0].category == "verboden_emissie"


def test_duplicate_names_unique():
    d = load_def(enc(doc(tables=[{"name": "A", "address": 1}, {"name": "A", "address": 5}])), "x.json")
    assert [t.name for t in d.tables] == ["A", "A (2)"]


def test_invalid_json_and_types():
    for bad in (b"{", b"[]", b'{"a": 1}', b"\xff\xfe{", b"{" * 100000 + b"}" * 100000):
        with pytest.raises(DefError):
            load_def(bad, "x.json")


def test_utf8_bom_ok():
    assert load_def(b"\xef\xbb\xbf" + enc(doc()), "x.json").tables


def test_rebase_def_helper():
    d = load_def(enc(doc()), "x.json")
    r = rebase_def(d, 0x90)
    assert r.base_address == 0x90 and {t.name for t in r.tables} == {"Limiet"}   # Koppel's x axis (0x80) goes negative
    assert any("Koppel" in w for w in r.warnings)
    assert d.tables[0].address == 0x100                                            # original untouched
    r2 = load_def(enc(doc(tables=[{"name": "A", "address": 0x100}])), "x.json", base_address=0x100)
    assert r2.tables[0].address == 0 and r2.base_address == 0x100
    with pytest.raises(DefError):
        rebase_def(d, -5)


def test_sniff():
    assert sniff_format(enc(doc())) == "json"
    assert sniff_format(S.XDF) == "xdf" and sniff_format(S.ROMRAIDER) == "romraider" and sniff_format(S.A2L) == "a2l"
    with pytest.raises(DefError, match="niet herkend"):
        sniff_format(b"hello world", "x.bin")
    with pytest.raises(DefError, match="geen bekende"):
        sniff_format(b"<html/>")
    assert sniff_format(b"junk with nothing", "x.a2l") == "a2l"
