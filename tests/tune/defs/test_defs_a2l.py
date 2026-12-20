import time

import pytest

from autocan.tune.defs import DefError, load_def, sniff_format
from autocan.tune.model import DataType
from autocan.tune.tables import read_table

import defs_samples as S


@pytest.fixture(scope="module")
def d():
    return load_def(S.A2L, "test.a2l", base_address=S.A2L_BASE)


def by_name(d, name):
    return next(t for t in d.tables if t.name == name)


IMG = S.as_image(S.a2l_image())


def test_sniffed_and_named(d):
    assert sniff_format(S.A2L, "x.txt") == "a2l"
    assert d.fmt == "a2l" and d.name == "TestModule" and d.base_address == S.A2L_BASE
    assert any("niet gecontroleerd" in w for w in d.warnings)


def test_value_with_rat_func_inverse(d):
    t = by_name(d, "ch_rev")
    assert (t.address, t.rows, t.cols, t.dtype, t.big_endian, t.unit) == (0x20, 1, 1, DataType.U16, True, "rpm")
    assert read_table(IMG, t).values == [[1625.0]]           # COEFFS 0 2 0 0 0 1: INT = 2*PHYS
    assert "alleen-lezen" in t.description
    assert (t.phys_min, t.phys_max) == (0.0, 8000.0)


def test_map_std_axis_with_counts_in_image(d):
    t = by_name(d, "ch_map")
    assert (t.address, t.rows, t.cols, t.column_major) == (0x112, 3, 4, False)
    assert t.x_axis.address == 0x104 and t.x_axis.count == 4 and t.y_axis.address == 0x10C
    assert t.unit == "kPa abs"                                # PHYS_UNIT overrides the conversion unit
    v = read_table(IMG, t)
    assert v.x == [1000, 2000, 3000, 4000]                    # CM_RPM
    assert v.y == [10, 50, 100]
    assert v.values[0] == pytest.approx([10, 11, 12, 13]) and v.values[2] == pytest.approx([30, 31, 32, 33])
    assert any("NO_AXIS_PTS" in w for w in d.warnings)


def test_column_dir_little_endian_per_characteristic(d):
    t = by_name(d, "ch_mapcol")
    assert t.column_major and not t.big_endian and (t.rows, t.cols) == (3, 2)
    v = read_table(IMG, t)
    assert v.values == [[11, 21], [12, 22], [13, 23]]
    assert v.x == [1, 2] and v.y == [10, 20, 30]


def test_curve_with_linear_rat_func_axis_and_formula(d):
    t = by_name(d, "ch_curve")
    assert (t.rows, t.cols, t.dtype) == (1, 3, DataType.S8) and t.scale == "X/2-10"
    v = read_table(IMG, t)
    assert v.values == [[0.0, 10.0, -20.0]]
    assert v.x == pytest.approx([-12.0, 25.5, 63.0])         # COEFFS 0 1 48 0 0 0.75: INT = (P+48)/0.75


def test_com_axis_resolves_axis_pts(d):
    t = by_name(d, "ch_com")
    assert t.x_axis.address == 0x340
    v = read_table(IMG, t)
    assert v.x == [500, 1000, 1500, 2000] and v.values == [[5, 6, 7, 8]]


def test_val_blk_1d_only(d):
    assert read_table(IMG, by_name(d, "ch_blk")).values == [[1, -2, 3]]
    assert "ch_blk2" not in {t.name for t in d.tables}


def test_tab_verb_is_raw_and_unsupported_are_skipped_with_reasons(d):
    assert by_name(d, "ch_verb").scale == "X"
    names = {t.name for t in d.tables}
    for gone in ("ch_str", "ch_alt", "ch_64", "ch_rip", "ch_quad", "ch_intp", "ch_nolay", "ch_nocm", "ch_bits"):
        assert gone not in names
    text = " ".join(d.warnings)
    for needle in ("ALTERNATE", "A_UINT64", "SRC_ADDR_X", "kwadratische", "TAB_INTP", "RL_NOPE", "CM_NOPE", "BIT_MASK", "ASCII"):
        assert needle in text


def test_comments_and_strings_do_not_confuse_the_tokenizer():
    a = (b'/begin MODULE M "x // y /* z"\n // line comment /begin CHARACTERISTIC\n'
         b'/begin RECORD_LAYOUT RL FNC_VALUES 1 UBYTE COLUMN_DIR DIRECT /end RECORD_LAYOUT /* /end MODULE */\n'
         b'/begin CHARACTERISTIC c "a \\"quoted\\" desc" VALUE 0x10 RL 0 NO_COMPU_METHOD 0 255 /end CHARACTERISTIC /end MODULE')
    d = load_def(a, "x.a2l")
    assert [t.name for t in d.tables] == ["c"] and 'a "quoted" desc' in d.tables[0].description


def test_without_base_address_warns_for_ecu_addresses():
    d = load_def(S.A2L, "x.a2l")
    assert any("basisadres" in w for w in d.warnings)
    assert d.base_address == 0


def test_byte_order_default_and_argument():
    a = S.A2L.replace(b"BYTE_ORDER MSB_FIRST ALIGNMENT_BYTE 1 ALIGNMENT_WORD 1", b"")
    d = load_def(a, "x.a2l", base_address=S.A2L_BASE)
    assert by_name(d, "ch_rev").big_endian and any("byte-volgorde" in w for w in d.warnings)
    d = load_def(a, "x.a2l", base_address=S.A2L_BASE, big_endian=False)
    assert not by_name(d, "ch_rev").big_endian and not any("byte-volgorde" in w for w in d.warnings)


def test_base_address_above_table_drops_it():
    d = load_def(S.A2L, "x.a2l", base_address=0x80000200)
    assert "ch_rev" not in {t.name for t in d.tables}
    assert any("onder het basisadres" in w for w in d.warnings)


def test_base_address_invalid():
    with pytest.raises(DefError):
        load_def(S.A2L, "x.a2l", base_address=-1)


def test_second_module_ignored_and_include_not_followed():
    a = S.A2L + b'\n/begin MODULE Second "" /end MODULE\n/include "secret.a2l"\n'
    d = load_def(a, "x.a2l", base_address=S.A2L_BASE)
    assert d.name == "TestModule"
    assert any("meer dan één MODULE" in w for w in d.warnings) and any("secret.a2l" in w and "niet gevolgd" in w for w in d.warnings)


def test_alignment_pads_layout():
    a = (b'/begin MODULE M ""\n/begin RECORD_LAYOUT RL NO_AXIS_PTS_X 1 UBYTE AXIS_PTS_X 2 UWORD INDEX_INCR DIRECT '
         b'FNC_VALUES 3 UWORD ROW_DIR DIRECT ALIGNMENT_WORD 2 /end RECORD_LAYOUT\n'
         b'/begin CHARACTERISTIC c "" CURVE 0x10 RL 0 NO_COMPU_METHOD 0 255 /begin AXIS_DESCR STD_AXIS i NO_COMPU_METHOD 2 0 9 '
         b'/end AXIS_DESCR /end CHARACTERISTIC /end MODULE')
    t = load_def(a, "x.a2l").tables[0]
    # no_x @0x10 (1 byte), axis_x aligned to 0x12, fnc after 2 axis words = 0x16
    assert t.x_axis.address == 0x12 and t.address == 0x16
    assert t.big_endian


def test_unterminated_comment_and_string_tokenize_linearly():
    start = time.time()
    junk = b"/*" * 400_000 + b'\n"' * 100_000
    with pytest.raises(DefError):
        load_def(b'/begin MODULE M "" /end MODULE\n' * 0 + junk, "x.a2l")
    assert time.time() - start < 5


def test_big_file_is_skipped_quickly():
    meas = b'/begin MEASUREMENT m%d "x" UWORD NO_COMPU_METHOD 0 0 0 65535 ECU_ADDRESS 0x1000 /end MEASUREMENT\n'
    body = b"".join(meas % i for i in range(20000))
    a = b'/begin MODULE M ""\n' + body + b"/end MODULE"
    start = time.time()
    d = load_def(a, "x.a2l")
    assert d.tables == [] and time.time() - start < 10


def test_not_a2l():
    with pytest.raises(DefError):
        load_def(b"just some text", "x.txt")
    with pytest.raises(DefError, match="MODULE"):
        load_def(b"ASAP2_VERSION 1 71 /begin PROJECT p \"\" /end PROJECT", "x.a2l")


def test_latin1_a2l_decodes():
    a = S.A2L.replace(b"a measurement", "m\xe9ting".encode("latin-1"))
    assert load_def(a, "x.a2l", base_address=S.A2L_BASE).tables
