import pytest

from autocan.tune.defs import DefError, load_def
from autocan.tune.model import DataType
from autocan.tune.tables import read_table

import defs_samples as S


@pytest.fixture(scope="module")
def d():
    return load_def(S.ROMRAIDER, "defs.xml")


def by_name(d, name):
    return next(t for t in d.tables if t.name == name)


def test_picks_rom_not_included_by_others_and_lists_base(d):
    assert d.fmt == "romraider" and d.name == "TESTROM"
    assert d.ecu_match["ecuid"] == "G54310" and d.ecu_match["caseid"] == "HW232" and d.ecu_match["model"] == "Giulia"
    assert d.image_size == 2048
    assert any("niet gecontroleerd" in w for w in d.warnings)


def test_select_rom_by_id():
    d = load_def(S.ROMRAIDER, "defs.xml", rom_id="BASE")
    assert d.name == "BASE" and {t.name for t in d.tables} == {"Basis boost", "Ontsteking"}
    assert next(t for t in d.tables if t.name == "Basis boost").address == 0x200
    with pytest.raises(DefError, match="staat niet"):
        load_def(S.ROMRAIDER, "defs.xml", rom_id="NOPE")


def test_inherited_table_overridden_by_child_rom(d):
    t = by_name(d, "Basis boost")
    assert t.address == 0x240                      # overridden
    assert (t.rows, t.cols, t.dtype, t.big_endian) == (3, 4, DataType.U16, True)   # inherited
    assert t.x_axis.address == 0x100 and t.y_axis.values == [10, 50, 100]
    assert t.unit == "kPa" and t.category == "lucht_turbo" and "Doeldruk" in t.description
    assert (t.phys_min, t.phys_max) == (0.0, 400.0)  # scaling base inheritance (min/max from the child scaling)


def test_read_values(d):
    img = S.as_image(S.romraider_image())
    v = read_table(img, by_name(d, "Basis boost"))
    assert v.x == [500, 1000, 1500, 2000] and v.y == [10, 50, 100]
    assert v.values[0] == pytest.approx([10, 11, 12, 13])
    v2 = read_table(img, by_name(d, "Ontsteking"))
    assert v2.values == [[-10.0, 0.0, -20.0]] and v2.x == [10, 20, 30]       # 2D: single axis child = columns
    assert read_table(img, by_name(d, "Waarde")).values == [[6500.0]]


def test_scalingbase_chain_gives_storage_type():
    t = by_name(load_def(S.ROMRAIDER, "d.xml", rom_id="BASE"), "Basis boost")
    assert t.dtype is DataType.U16                 # from scalingbase Raw via Boost.base


def test_skipped_with_reasons(d):
    names = {t.name for t in d.tables}
    assert not names & {"Slecht type", "Slechte formule", "Schakelaar"}
    assert by_name(d, "Gedraaid").column_major              # swapxy on a 3D table: column-major since the pro round
    text = " ".join(d.warnings)
    assert "swapxy" in text and "bloblist" in text and "foo" in text and "Switch" in text
    assert ".." not in text


def test_unknown_include_warns():
    x = S.ROMRAIDER.replace(b"<include>BASE</include>", b"<include>ELSEWHERE</include>")
    d = load_def(x, "d.xml", rom_id="TESTROM")
    assert any("ELSEWHERE" in w for w in d.warnings)


def test_circular_include_does_not_hang():
    x = (b"<roms><rom><romid><xmlid>A</xmlid></romid><include>B</include></rom>"
         b"<rom><romid><xmlid>B</xmlid></romid><include>A</include>"
         b'<table name="T" type="1D" storagetype="uint8" storageaddress="0x1"/></rom></roms>')
    d = load_def(x, "c.xml", rom_id="A")
    assert [t.name for t in d.tables] == ["T"]


def test_missing_endian_warns_and_assumes_big():
    x = (b'<roms><rom><romid><xmlid>A</xmlid></romid><table name="T" type="1D" storagetype="uint16" storageaddress="0x10"/></rom></roms>')
    d = load_def(x, "c.xml")
    assert d.tables[0].big_endian and any("endian" in w for w in d.warnings)


def test_ecuflash_toexpr_spelling():
    x = (b'<roms><scaling name="s" units="C" toexpr="x*2" frexpr="x/2" storagetype="uint8" endian="little"/>'
         b'<rom><romid><xmlid>A</xmlid></romid><table name="T" type="1D" storageaddress="0x10" scaling="s"/></rom></roms>')
    t = load_def(x, "c.xml").tables[0]
    assert t.scale == "x*2" and t.unit == "C" and t.dtype is DataType.U8


def test_not_romraider():
    with pytest.raises(DefError):
        load_def(b"<other/>", "x.xml")
    with pytest.raises(DefError, match="geen <rom>"):
        load_def(b"<roms/>", "x.xml")
