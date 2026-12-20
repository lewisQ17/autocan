import struct

import pytest

from autocan.tune.model import Axis, CalImage, DataType, TableDef
from autocan.tune.tables import (TableError, check_def_against_size, cell_offset, encode_cell, encode_table, is_editable,
                                 outside_def_range, read_table, table_span)

import defs_samples as S


def img_of(b):
    return S.as_image(b)


def tdef(**kw):
    base = dict(name="T", address=0x10, rows=2, cols=3, dtype=DataType.U16, big_endian=True, scale="X")
    base.update(kw)
    return TableDef(**base)


@pytest.mark.parametrize("dtype,fmt,vals", [
    (DataType.U8, "B", [0, 1, 255, 7, 8, 9]), (DataType.S8, "b", [-128, -1, 127, 0, 1, 2]),
    (DataType.U16, "H", [0, 1, 65535, 300, 400, 500]), (DataType.S16, "h", [-32768, -1, 32767, 0, 1, 2]),
    (DataType.U32, "I", [0, 1, 4294967295, 70000, 80000, 90000]), (DataType.S32, "i", [-2147483648, -1, 2147483647, 0, 1, 2]),
    (DataType.F32, "f", [0.5, -1.25, 1000.0, 3.0, 4.0, 5.0]),
])
@pytest.mark.parametrize("big", [True, False])
def test_read_all_dtypes_both_endians(dtype, fmt, vals, big):
    img = bytearray(64)
    S.put(img, 0x10, (">" if big else "<") + fmt, vals)
    t = tdef(dtype=dtype, big_endian=big)
    v = read_table(img_of(img), t)
    assert v.raw == [vals[:3], vals[3:]]
    assert v.values == [list(map(float, vals[:3])), list(map(float, vals[3:]))]


def test_column_major_read_and_encode():
    img = bytearray(64)
    S.put(img, 0x10, ">H", [1, 2, 3, 4, 5, 6])          # column-major 2 rows x 3 cols: col0=(1,2) col1=(3,4) col2=(5,6)
    t = tdef(column_major=True)
    v = read_table(img_of(img), t)
    assert v.values == [[1, 3, 5], [2, 4, 6]]
    encode_table(img, t, [[10, 30, 50], [20, 40, 60]])
    assert struct.unpack_from(">6H", img, 0x10) == (10, 20, 30, 40, 50, 60)
    assert cell_offset(t, 1, 2) == 0x10 + (2 * 2 + 1) * 2


def test_scale_and_axes():
    img = bytearray(128)
    S.put(img, 0x10, ">H", [100, 200, 300, 400, 500, 600])
    S.put(img, 0x30, ">H", [1000, 2000, 3000])
    S.put(img, 0x40, "B", [10, 20])
    t = tdef(scale="X*0.1", x_axis=Axis("rpm", address=0x30, count=3, scale="X*0.5"),
             y_axis=Axis("load", address=0x40, count=2, dtype=DataType.U8, scale="X"))
    v = read_table(img_of(img), t)
    assert v.values[1] == pytest.approx([40, 50, 60]) and v.x == [500, 1000, 1500] and v.y == [10, 20]


def test_fixed_axis_values():
    t = tdef(x_axis=Axis("a", count=3, values=[1, 2, 3]), y_axis=Axis("b", count=2, values=[5, 6]))
    v = read_table(img_of(bytearray(64)), t)
    assert v.x == [1, 2, 3] and v.y == [5, 6]


def test_axis_count_mismatch_and_missing_data():
    with pytest.raises(TableError, match="punten"):
        read_table(img_of(bytearray(64)), tdef(x_axis=Axis("a", count=2, values=[1, 2])))
    with pytest.raises(TableError, match="geen adres"):
        read_table(img_of(bytearray(64)), tdef(x_axis=Axis("a", count=3)))


def test_out_of_image_and_bad_dims():
    with pytest.raises(TableError, match="buiten het beeld"):
        read_table(img_of(bytearray(20)), tdef())
    with pytest.raises(TableError):
        read_table(img_of(bytearray(20)), tdef(rows=0))
    with pytest.raises(TableError):
        read_table(img_of(bytearray(20)), tdef(address=-1))
    with pytest.raises(TableError, match="buiten het beeld"):
        read_table(img_of(bytearray(64)), tdef(x_axis=Axis("a", address=62, count=3)))


def test_bad_scale_expression_is_table_error():
    with pytest.raises(TableError, match="onbruikbaar"):
        read_table(img_of(bytearray(64)), tdef(scale="evil()"))


def test_nan_float_cell_refused():
    img = bytearray(64)
    struct.pack_into(">f", img, 0x10, float("nan"))
    with pytest.raises(TableError, match="ongeldig"):
        read_table(img_of(img), tdef(dtype=DataType.F32))


def test_encode_roundtrip_exact_all_dtypes():
    for dtype, fmt in ((DataType.U8, "B"), (DataType.S16, "h"), (DataType.U16, "H"), (DataType.S32, "i")):
        img = bytearray(64)
        t = tdef(dtype=dtype, scale="X*0.5-3", big_endian=False)
        vals = [[1, 2, 3], [4, 5, 6]]
        S.put(img, 0x10, "<" + fmt, [1, 2, 3, 4, 5, 6])
        before = bytes(img)
        v = read_table(img_of(img), t)
        encode_table(img, t, v.values)
        assert bytes(img) == before


def test_encode_writes_and_reads_back():
    img = bytearray(64)
    t = tdef(scale="X*0.1")
    encode_table(img, t, [[10.0, 11.5, 12.3], [0, 0.1, 6553.5]])
    assert struct.unpack_from(">6H", img, 0x10) == (100, 115, 123, 0, 1, 65535)
    assert read_table(img_of(img), t).values[1][2] == pytest.approx(6553.5)


def test_encode_leaves_other_bytes_alone():
    img = bytearray(b"\xAA" * 64)
    encode_table(img, tdef(), [[1, 2, 3], [4, 5, 6]])
    assert img[:0x10] == b"\xAA" * 0x10 and img[0x1C:] == b"\xAA" * (64 - 0x1C)


@pytest.mark.parametrize("dtype,bad", [(DataType.U8, 256), (DataType.U8, -1), (DataType.S8, 128), (DataType.S8, -129),
                                        (DataType.U16, 70000), (DataType.S16, -40000), (DataType.U32, 4294967296)])
def test_encode_out_of_range_refused_and_atomic(dtype, bad):
    img = bytearray(b"\x11" * 64)
    before = bytes(img)
    with pytest.raises(TableError, match="past niet"):
        encode_table(img, tdef(dtype=dtype), [[1, 2, 3], [4, 5, bad]])
    assert bytes(img) == before                        # all-or-nothing


def test_encode_rounding_nearest_and_lsb_check():
    img = bytearray(64)
    t = tdef(scale="X*0.1")
    encode_table(img, t, [[0.04, 0.06, 0.14], [0.16, 1.0, 2.0]])
    assert struct.unpack_from(">6H", img, 0x10) == (0, 1, 1, 2, 10, 20)


def test_encode_bad_values():
    img = bytearray(64)
    for bad in (float("nan"), float("inf"), True, "5", None):
        with pytest.raises(TableError, match="bruikbaar getal"):
            encode_table(img, tdef(), [[1, 2, 3], [4, 5, bad]])


def test_encode_shape_and_bounds():
    img = bytearray(64)
    with pytest.raises(TableError, match="vorm"):
        encode_table(img, tdef(), [[1, 2, 3]])
    with pytest.raises(TableError, match="vorm"):
        encode_table(img, tdef(), [[1, 2], [3, 4]])
    with pytest.raises(TableError, match="buiten het beeld"):
        encode_table(bytearray(20), tdef(), [[1, 2, 3], [4, 5, 6]])


def test_encode_float32():
    img = bytearray(64)
    t = tdef(dtype=DataType.F32, scale="X*2")
    encode_table(img, t, [[1.0, 2.5, -3.0], [0, 0, 0]])
    assert struct.unpack_from(">3f", img, 0x10) == (0.5, 1.25, -1.5)
    with pytest.raises(TableError, match="32 bit"):
        encode_table(img, tdef(dtype=DataType.F32), [[1e39, 0, 0], [0, 0, 0]])


def test_encode_nonlinear_scale():
    img = bytearray(64)
    t = tdef(scale="sqrt(X)*10")
    encode_table(img, t, [[10, 20, 30], [40, 50, 60]])
    assert struct.unpack_from(">3H", img, 0x10) == (1, 4, 9)
    with pytest.raises(TableError, match="niet worden omgerekend"):
        encode_table(img, tdef(scale="sqrt(X)*10", dtype=DataType.U8), [[1e6, 0, 0], [0, 0, 0]])


def test_encode_cell_and_not_invertible():
    img = bytearray(64)
    t = tdef(scale="X/10")
    encode_cell(img, t, 1, 2, 12.5)
    assert struct.unpack_from(">H", img, cell_offset(t, 1, 2))[0] == 125
    with pytest.raises(TableError, match="buiten"):
        encode_cell(img, t, 2, 0, 1)
    with pytest.raises(TableError):
        encode_table(img, tdef(scale="5"), [[5, 5, 5], [5, 5, 5]])


def test_is_editable():
    assert is_editable(tdef()) == (True, None)
    assert is_editable(tdef(scale="sqrt(X)"))[0]
    ok, why = is_editable(tdef(scale="abs(X-100)", dtype=DataType.U16))
    assert not ok and "omkeerbaar" in why
    assert not is_editable(tdef(scale="5"))[0]
    assert not is_editable(tdef(scale="bogus"))[0]


def test_spans_and_def_checks():
    t = tdef()
    assert table_span(t) == (0x10, 0x1C)
    notes = check_def_against_size([t, tdef(name="U", address=0x100)], 0x80)
    assert len(notes) == 1 and "'U'" in notes[0]


def test_outside_def_range():
    t = tdef(phys_min=0, phys_max=10)
    assert outside_def_range(t, [[1, 11, -1], [5, 10, 0]]) == [(0, 1), (0, 2)]
