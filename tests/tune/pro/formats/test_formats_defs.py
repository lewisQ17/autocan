"""Column-major XDF/RomRaider read-back and A2L fixed axes + unsupported summary."""
from __future__ import annotations

import struct

from autocan.tune.defs import load_def
from autocan.tune.model import CalImage
from autocan.tune.tables import read_table

XDF = b"""<XDFFORMAT version="1.60"><XDFHEADER><deftitle>t</deftitle></XDFHEADER>
<XDFTABLE uniqueid="0x1"><title>CM</title>
<XDFAXIS id="z"><EMBEDDEDDATA mmedaddress="0x10" mmedelementsizebits="8" mmedrowcount="2" mmedcolcount="3" mmedmajorstridebits="8"/></XDFAXIS>
</XDFTABLE>
<XDFTABLE uniqueid="0x2"><title>Bad</title>
<XDFAXIS id="z"><EMBEDDEDDATA mmedaddress="0x10" mmedelementsizebits="8" mmedrowcount="2" mmedcolcount="3" mmedmajorstridebits="16"/></XDFAXIS>
</XDFTABLE></XDFFORMAT>"""


def _img(b: bytes) -> CalImage:
    return CalImage(id="a" * 64, size=len(b), source="import", data=b)


def test_xdf_column_major_values_and_bad_minor_stride_skipped():
    d = load_def(XDF, "x.xdf")
    assert [t.name for t in d.tables] == ["CM"]
    data = bytearray(0x40)
    data[0x10:0x16] = bytes([1, 2, 3, 4, 5, 6])      # column after column: col0 = (1,2), col1 = (3,4), col2 = (5,6)
    assert read_table(_img(bytes(data)), d.tables[0]).values == [[1, 3, 5], [2, 4, 6]]
    assert any("stride" in w for w in d.warnings)


A2L = b"""ASAP2_VERSION 1 61
/begin PROJECT P ""
/begin MODULE M ""
/begin MOD_COMMON "" BYTE_ORDER MSB_FIRST /end MOD_COMMON
/begin RECORD_LAYOUT L FNC_VALUES 1 UWORD COLUMN_DIR DIRECT /end RECORD_LAYOUT
/begin RECORD_LAYOUT BAD FNC_VALUES 1 FLOAT64_IEEE ROW_DIR DIRECT /end RECORD_LAYOUT
/begin COMPU_METHOD CM "" IDENTICAL "%6.1" "rpm" /end COMPU_METHOD
/begin CHARACTERISTIC Kaart "" MAP 0x100 L 0 CM 0 65535
  /begin AXIS_DESCR FIX_AXIS NO_INPUT_QUANTITY CM 3 0 6000 FIX_AXIS_PAR_DIST 1000 500 3 /end AXIS_DESCR
  /begin AXIS_DESCR FIX_AXIS NO_INPUT_QUANTITY CM 2 0 100
     /begin FIX_AXIS_PAR_LIST 20 40 /end FIX_AXIS_PAR_LIST
  /end AXIS_DESCR
/end CHARACTERISTIC
/begin CHARACTERISTIC Kaart2 "" CURVE 0x200 L 0 CM 0 65535
  /begin AXIS_DESCR FIX_AXIS NO_INPUT_QUANTITY CM 4 0 6000 FIX_AXIS_PAR 0 2 4 /end AXIS_DESCR
/end CHARACTERISTIC
/begin CHARACTERISTIC Dubbel "" VALUE 0x300 BAD 0 CM 0 1 /end CHARACTERISTIC
/begin CHARACTERISTIC Bits "" VALUE 0x310 L 0 CM 0 1 BIT_MASK 0xF /end CHARACTERISTIC
/end MODULE
/end PROJECT"""


def test_a2l_fixed_axes_column_dir_and_unsupported_summary():
    d = load_def(A2L, "x.a2l")
    t = {t.name: t for t in d.tables}
    assert set(t) == {"Kaart", "Kaart2"}
    assert t["Kaart"].x_axis.values == [1000.0, 1500.0, 2000.0] and t["Kaart"].y_axis.values == [20.0, 40.0]
    assert t["Kaart"].column_major and t["Kaart"].rows == 2 and t["Kaart"].cols == 3
    assert t["Kaart2"].x_axis.values == [0.0, 4.0, 8.0, 12.0]
    data = bytearray(0x400)
    data[0x100:0x10C] = struct.pack(">6H", 1, 2, 3, 4, 5, 6)      # column-major 2 rows x 3 cols
    assert read_table(_img(bytes(data)), t["Kaart"]).values == [[1, 3, 5], [2, 4, 6]]
    text = " ".join(d.warnings)
    assert "FLOAT64_IEEE" in text and "BIT_MASK" in text and "vaste as" in text
