"""Conventions found in REAL public definition files (docs/research/tune-defs-validatie.md), reproduced with minimal
self-written fixtures (no third-party file content): hexadecimal RomRaider/ECUFlash addresses, nested <scaling>, rom base,
DOCTYPE roms with plain entities, XDF label axes, text baseoffset, column-major stride, A2L MATRIX_DIM with one value, and
the definition category reaching policy.classify through the description."""
import pytest

from autocan.tune.defs import DefError, load_def
from autocan.tune.model import DataType
from autocan.tune.policy import classify

# ------------------------------------------------------------------ RomRaider / ECUFlash
RR = b"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE roms [
<!ELEMENT roms ( rom+ ) >
<!ENTITY deg    "&#176;" ><!-- degree sign -->
<!ATTLIST table type NMTOKENS #IMPLIED name CDATA #IMPLIED >
]>
<roms>
  <rom>
    <romid><xmlid>BASE</xmlid></romid>
    <table type="3D" name="Spark Map" category="Ignition" storagetype="uint8" endian="little" sizex="3" sizey="2">
      <scaling category="Metric" units="&deg;C" expression="x*.75-48" to_byte="(x+48)/.75" format="0.0" />
      <scaling category="Imperial" units="F" expression="(x*.75-48)*1.8+32" to_byte="x" format="0.0" />
      <table type="X Axis" name="Load" storagetype="uint8" endian="little">
        <scaling units="g" expression="x*2" to_byte="x/2" format="0" />
      </table>
      <table type="Y Axis" name="Rpm" storagetype="uint8" endian="little">
        <scaling units="rpm" expression="x*50" to_byte="x/50" format="0" />
      </table>
    </table>
    <table type="2D" name="Rail" storagetype="uint16" endian="big" sizey="4">
      <scaling units="kPa" expression="x" to_byte="x" format="0" />
      <table type="Static Y Axis" name="Idx"><data>Low</data><data>Mid</data><data>High</data><data>Max</data></table>
    </table>
  </rom>
  <rom base="BASE">
    <romid><xmlid>CAR1</xmlid><filesize>512kb</filesize></romid>
    <table name="Spark Map" storageaddress="C0B4C">
      <table type="X Axis" storageaddress="0x1F0" />
      <table type="Y Axis" storageaddress="1F8" />
    </table>
    <table name="Rail" storageaddress="02a018" />
  </rom>
  <rom base="BASE">
    <romid><xmlid>CAR1</xmlid><filesize>32kb</filesize></romid>
    <table name="Spark Map" storageaddress="10" />
  </rom>
</roms>
"""


def _rr(**kw):
    return load_def(RR, "x.xml", **kw)


def test_doctype_roms_with_plain_entity_loads_and_entity_expands():
    d = _rr()
    t = next(t for t in d.tables if t.name == "Spark Map")
    assert t.unit == "°C"                       # &deg; resolved from the internal DTD subset


def test_hex_addresses_with_and_without_prefix():
    d = _rr()
    t = next(t for t in d.tables if t.name == "Spark Map")
    assert t.address == 0xC0B4C and t.x_axis.address == 0x1F0 and t.y_axis.address == 0x1F8
    assert next(t for t in d.tables if t.name == "Rail").address == 0x02A018


def test_nested_scaling_first_wins_and_is_reported():
    d = _rr()
    t = next(t for t in d.tables if t.name == "Spark Map")
    assert t.scale == "x*.75-48" and t.dtype == DataType.U8 and t.big_endian is False
    assert t.x_axis.scale == "x*2" and t.y_axis.scale == "x*50"
    assert any("meerdere schalen" in w and "Spark Map" in w for w in d.warnings)


def test_rom_base_inheritance_and_static_text_labels_skipped():
    d = _rr()
    assert d.name == "CAR1" and d.image_size == 512 * 1024
    r = next(t for t in d.tables if t.name == "Rail")
    assert (r.rows, r.cols, r.dtype, r.big_endian) == (1, 4, DataType.U16, True) and r.x_axis is None
    assert any("aslabels zijn tekst" in w for w in d.warnings)


def test_same_xmlid_other_filesize_selectable():
    d = _rr(rom_id="CAR1@32kb")
    assert d.image_size == 32 * 1024
    assert next(t for t in d.tables if t.name == "Spark Map").address == 0x10
    with pytest.raises(DefError):
        _rr(rom_id="CAR1@999kb")


def test_unresolved_base_is_reported_and_tables_skipped():
    xml = b'<roms><rom base="NOPE"><romid><xmlid>A</xmlid></romid><table name="T" storageaddress="C0" sizex="2" sizey="2"/></rom></roms>'
    d = load_def(xml, "x.xml")
    assert d.tables == [] and any("basisdefinitie 'NOPE'" in w for w in d.warnings)


@pytest.mark.parametrize("doc", [
    b'<!DOCTYPE roms [<!ENTITY a "&amp;b">]><roms><rom/></roms>',                       # nested reference in the value
    b'<!DOCTYPE roms [<!ENTITY a SYSTEM "file:///etc/passwd">]><roms><rom/></roms>',
    b'<!DOCTYPE roms SYSTEM "http://example.invalid/x.dtd"><roms><rom/></roms>',
    b'<!DOCTYPE roms [<!ENTITY % p "x"> %p;]><roms><rom/></roms>',
    b'<!DOCTYPE roms [<!ENTITY a "aaaaaaaaaaaaaaaaaaaa">]><roms><rom/></roms>',          # too long
    b'<!DOCTYPE roms><roms><rom/></roms>',                                              # no internal subset
    b'<!DOCTYPE other [<!ENTITY a "x">]><roms><rom/></roms>',
])
def test_roms_doctype_exception_stays_narrow(doc):
    with pytest.raises(DefError, match="DOCTYPE"):
        load_def(doc, "x.xml")


def test_too_many_entities_refused():
    ents = "".join(f'<!ENTITY e{i} "x">' for i in range(25)).encode()
    with pytest.raises(DefError, match="DOCTYPE"):
        load_def(b"<!DOCTYPE roms [" + ents + b"]><roms><rom/></roms>", "x.xml")


# ------------------------------------------------------------------ XDF
XDF = b"""<!-- Written by hand -->
<XDFFORMAT version="1.60">
  <XDFHEADER>
    <deftitle>t</deftitle>
    <baseoffset>16</baseoffset>
    <DEFAULTS datasizeinbits="8" signed="0" lsbfirst="0" float="0" />
    <CATEGORY index="0x0" name="Spark" />
    <CATEGORY index="0x1" name="Fuel" />
  </XDFHEADER>
  <XDFTABLE uniqueid="0x1">
    <title>Label map</title>
    <CATEGORYMEM index="0" category="2" />
    <XDFAXIS id="x"><EMBEDDEDDATA mmedelementsizebits="8" mmedmajorstridebits="-32" /><indexcount>3</indexcount>
      <LABEL index="0" value="1000" /><LABEL index="1" value="2000" /><LABEL index="2" value="3000" /></XDFAXIS>
    <XDFAXIS id="y"><EMBEDDEDDATA mmedelementsizebits="8" mmedmajorstridebits="-32" /><indexcount>2</indexcount>
      <LABEL index="0" value="" /><LABEL index="1" value="(null)" /></XDFAXIS>
    <XDFAXIS id="z"><EMBEDDEDDATA mmedaddress="0x100" mmedelementsizebits="8" mmedrowcount="2" mmedcolcount="3" />
      <MATH equation="X*0.5"><VAR id="X" /></MATH></XDFAXIS>
  </XDFTABLE>
  <XDFTABLE uniqueid="0x2">
    <title>Column major</title>
    <XDFAXIS id="z"><EMBEDDEDDATA mmedaddress="0x200" mmedelementsizebits="8" mmedrowcount="4" mmedcolcount="3" mmedmajorstridebits="8" /></XDFAXIS>
  </XDFTABLE>
  <XDFTABLE uniqueid="0x3">
    <title>Emissions EGR valve</title>
    <description>Plain description</description>
    <XDFAXIS id="z"><EMBEDDEDDATA mmedaddress="0x300" mmedelementsizebits="16" mmedtypeflags="0x02" mmedrowcount="1" mmedcolcount="4" />
    </XDFAXIS>
  </XDFTABLE>
</XDFFORMAT>
"""


def test_xdf_label_axis_text_baseoffset_and_category_one_based():
    d = load_def(XDF, "x.xdf")
    t = next(t for t in d.tables if t.name == "Label map")
    assert t.address == 0x110                       # <baseoffset>16</baseoffset> as text
    assert t.x_axis is not None and t.x_axis.address is None and t.x_axis.values == [1000.0, 2000.0, 3000.0]
    assert t.y_axis is None                         # empty / (null) labels: axis skipped, table kept
    assert any("aslabels zijn leeg" in w for w in d.warnings)
    assert "Categorie in definitie: Fuel" in t.description      # CATEGORYMEM category 2 -> second category (1-based)


def test_xdf_column_major_is_read_column_major_with_warning():
    d = load_def(XDF, "x.xdf")
    t = next(t for t in d.tables if t.name == "Column major")
    assert t.column_major and t.rows == 4 and t.cols == 3
    assert any("kolom voor kolom" in w for w in d.warnings)


def test_xdf_typeflags_0x02_is_little_endian():
    t = next(t for t in load_def(XDF, "x.xdf").tables if t.name == "Emissions EGR valve")
    assert t.dtype == DataType.U16 and t.big_endian is False


def test_warning_text_names_what_was_checked():
    for blob, name in ((XDF, "x.xdf"), (RR, "x.xml")):
        ws = load_def(blob, name).warnings
        assert any("echte, openbare" in w and "niet gecontroleerd" in w for w in ws)


# ------------------------------------------------------------------ A2L
A2L = b"""ASAP2_VERSION 1 61
/begin PROJECT P ""
 /begin MODULE M ""
  /begin MOD_COMMON "" BYTE_ORDER MSB_FIRST /end MOD_COMMON
  /begin COMPU_METHOD CM "" IDENTICAL "%5.0" "" /end COMPU_METHOD
  /begin RECORD_LAYOUT RL FNC_VALUES 1 UWORD ROW_DIR DIRECT /end RECORD_LAYOUT
  /begin CHARACTERISTIC blk "one-dim block" VAL_BLK 0x100 RL 0 CM 0 1000
    MATRIX_DIM 5
  /end CHARACTERISTIC
  /begin CHARACTERISTIC blk3 "three-dim form" VAL_BLK 0x200 RL 0 CM 0 1000 MATRIX_DIM 4 1 1 /end CHARACTERISTIC
 /end MODULE
/end PROJECT
"""


def test_a2l_matrix_dim_with_one_value():
    d = load_def(A2L, "x.a2l", base_address=0)
    got = {t.name: (t.rows, t.cols) for t in d.tables}
    assert got == {"blk": (1, 5), "blk3": (1, 4)}
    assert any("echte, openbare" in w for w in d.warnings)


# ------------------------------------------------------------------ definition category -> policy (def_category without model change)
@pytest.mark.parametrize("cat", ["Emissions", "EGR", "Catalyst Heating", "Secondary Air injection", "Emissie", "Abgasrückführung"])
def test_definition_category_in_description_makes_harmless_names_forbidden(cat):
    xml = (b'<roms><rom><romid><xmlid>A</xmlid></romid><table type="2D" name="Duration On" category="' + cat.encode("utf-8") +
           b'" storagetype="uint8" endian="big" sizex="4" storageaddress="10"><scaling units="s" expression="x" to_byte="x"/>'
           b'</table></rom></roms>')
    t = load_def(xml, "x.xml").tables[0]
    assert f"Categorie in definitie: {cat}" in t.description
    cat_out, reason = classify(t)
    assert cat_out.startswith("verboden_") and reason, (cat, cat_out)


def test_harmless_definition_category_does_not_flag():
    xml = (b'<roms><rom><romid><xmlid>A</xmlid></romid><table type="2D" name="Duration On" category="Cooling fan" '
           b'storagetype="uint8" endian="big" sizex="4" storageaddress="10"><scaling units="s" expression="x" to_byte="x"/>'
           b'</table></rom></roms>')
    assert classify(load_def(xml, "x.xml").tables[0])[1] is None
