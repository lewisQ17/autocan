import pytest

from autocan.tune.defs import DefError, load_def
from autocan.tune.model import DataType
from autocan.tune.tables import read_table

import defs_samples as S


@pytest.fixture(scope="module")
def d():
    return load_def(S.XDF, "test.xdf")


def by_name(d, name):
    return next(t for t in d.tables if t.name == name)


def test_header(d):
    assert d.fmt == "xdf" and d.name == "Testdefinitie XDF"
    assert d.image_size == 0x800
    assert len(d.id) == 64
    assert any("niet gecontroleerd" in w for w in d.warnings)


def test_3d_table(d):
    t = by_name(d, "Boost target")
    assert (t.address, t.rows, t.cols, t.dtype, t.big_endian) == (0x200, 3, 4, DataType.U16, False)
    assert t.unit == "kPa" and t.scale == "X*0.1"
    assert t.x_axis.address == 0x100 and t.x_axis.count == 4 and t.x_axis.unit == "rpm"
    assert t.y_axis.values == [10, 50, 100] and t.y_axis.address is None
    assert "Doeldruk" in t.description
    assert t.category == "lucht_turbo"
    assert "Boost & Air" in t.description            # original label kept for policy.classify keyword matching
    v = read_table(S.as_image(S.xdf_image()), t)
    assert v.x == [500, 1000, 1500, 2000] and v.y == [10, 50, 100]
    assert v.values[0] == pytest.approx([10, 11, 12, 13]) and v.values[2] == pytest.approx([30, 31, 32, 33])


def test_signed_8bit_table_with_default_big_endian(d):
    t = by_name(d, "Ontsteking basis")
    assert (t.dtype, t.cols, t.rows) == (DataType.S8, 3, 1)
    v = read_table(S.as_image(S.xdf_image()), t)
    assert v.values == [[-10.0, 0.0, -20.0]] and v.x == [500, 1000, 1500]
    assert t.category == "ontsteking"


def test_constant_is_1x1(d):
    t = by_name(d, "Toerentalbegrenzer")
    assert (t.rows, t.cols, t.dtype, t.big_endian) == (1, 1, DataType.U16, True)
    assert read_table(S.as_image(S.xdf_image()), t).values == [[6500.0]]


def test_unknown_flags_and_foreign_data_skipped_with_reason(d):
    names = {t.name for t in d.tables}
    assert "Onbekende vlag" not in names and "Verwijst naar andere data" not in names
    assert any("Onbekende vlag" in w and "vlaggen" in w for w in d.warnings)
    assert any("Verwijst naar andere data" in w for w in d.warnings)
    assert any("XDFFLAG" in w for w in d.warnings)


def test_duplicate_names_made_unique(d):
    assert {"Boost target", "Boost target (2)"} <= {t.name for t in d.tables}
    assert len({t.name for t in d.tables}) == len(d.tables)


def test_baseoffset_applied_and_subtract():
    plus = S.XDF.replace(b"<DEFAULTS", b'<BASEOFFSET offset="0x10" subtract="0"/><DEFAULTS', 1)
    d1 = load_def(plus, "a.xdf")
    assert next(t for t in d1.tables if t.name == "Toerentalbegrenzer").address == 0x360
    assert any("BASEOFFSET" in w for w in d1.warnings)
    minus = S.XDF.replace(b"<DEFAULTS", b'<BASEOFFSET offset="0x10" subtract="1"/><DEFAULTS', 1)
    assert next(t for t in load_def(minus, "a.xdf").tables if t.name == "Toerentalbegrenzer").address == 0x340


def test_odd_element_size_skipped():
    x = S.XDF.replace(b'mmedaddress="0x350" mmedelementsizebits="16"', b'mmedaddress="0x350" mmedelementsizebits="12"')
    d = load_def(x, "a.xdf")
    assert "Toerentalbegrenzer" not in {t.name for t in d.tables}


def test_stride_not_contiguous_skipped():
    x = S.XDF.replace(b'mmedcolcount="3" mmedtypeflags="0x01"', b'mmedcolcount="3" mmedminorstridebits="32" mmedtypeflags="0x01"')
    assert "Ontsteking basis" not in {t.name for t in load_def(x, "a.xdf").tables}


def test_axis_count_mismatch_drops_axis_with_warning():
    x = S.XDF.replace(b"<indexcount>3</indexcount><MATH", b"<indexcount>5</indexcount><MATH")
    d = load_def(x, "a.xdf")
    t = by_name(d, "Ontsteking basis")
    assert t.x_axis is None
    assert any("As X" in w for w in d.warnings)


def test_float_table():
    x = b"""<XDFFORMAT><XDFHEADER><DEFAULTS datasizeinbits="32" signed="0" lsbfirst="0" float="1"/></XDFHEADER>
    <XDFTABLE><title>F</title><XDFAXIS id="z"><EMBEDDEDDATA mmedaddress="0x10" mmedelementsizebits="32" mmedcolcount="2"/></XDFAXIS></XDFTABLE></XDFFORMAT>"""
    d = load_def(x, "f.xdf")
    assert d.tables[0].dtype is DataType.F32 and d.tables[0].big_endian


def test_bad_xdf_root_and_empty():
    with pytest.raises(DefError):
        load_def(b"<foo/>", "x.xdf")
    with pytest.raises(DefError):
        load_def(b"", "x.xdf")
    with pytest.raises(DefError, match="ongeldig"):
        load_def(b"<XDFFORMAT><XDFHEADER></XDFFORMAT>", "x.xdf")


def test_bad_numbers_skip_table_not_crash():
    x = S.XDF.replace(b'mmedaddress="0x350"', b'mmedaddress="zzz"')
    d = load_def(x, "a.xdf")
    assert "Toerentalbegrenzer" not in {t.name for t in d.tables}
    x = S.XDF.replace(b'mmedaddress="0x350"', b'mmedaddress="0x1FFFFFFFFFF"')
    assert "Toerentalbegrenzer" not in {t.name for t in load_def(x, "a.xdf").tables}


def test_windows_1252_declared_encoding_falls_back():
    x = S.XDF.replace(b"ISO-8859-1", b"windows-1252").replace(b"Doeldruk", "Doeldruk \xe9".encode("latin-1"))
    d = load_def(x, "a.xdf")
    assert "é" in by_name(d, "Boost target").description
