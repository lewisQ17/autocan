"""Sample definition files and images written by the tests themselves (no real proprietary files)."""
from __future__ import annotations

import struct

from autocan.tune.model import CalImage


def make_image(size: int = 0x800) -> bytearray:
    return bytearray(size)


def put(img: bytearray, addr: int, fmt: str, values) -> None:
    for i, v in enumerate(values):
        struct.pack_into(fmt, img, addr + i * struct.calcsize(fmt[-1]), v)


def as_image(data: bytes | bytearray) -> CalImage:
    return CalImage(id="x", size=len(data), source="import", data=bytes(data))


# ---- XDF -------------------------------------------------------------------------------------------------------------------
XDF = b"""<?xml version="1.0" encoding="ISO-8859-1"?>
<XDFFORMAT version="1.60">
 <XDFHEADER>
  <flags>0x1</flags>
  <deftitle>Testdefinitie XDF</deftitle>
  <DEFAULTS datasizeinbits="8" sigdigits="2" outputtype="1" signed="0" lsbfirst="1" float="0"/>
  <REGION type="0xFFFFFFFF" startaddress="0x0" size="0x800" regionflags="0x0" name="Binary File" desc="x"/>
  <CATEGORY index="0x0" name="Boost &amp; Air"/>
  <CATEGORY index="0x1" name="Ignition"/>
 </XDFHEADER>
 <XDFTABLE uniqueid="0x10" flags="0x0">
  <title>Boost target</title>
  <description>Doeldruk van de turbo</description>
  <CATEGORYMEM index="0" category="1"/>
  <XDFAXIS id="x" uniqueid="0x0">
   <EMBEDDEDDATA mmedaddress="0x100" mmedelementsizebits="16" mmedcolcount="4" mmedmajorstridebits="0" mmedminorstridebits="0" mmedtypeflags="0x02"/>
   <units>rpm</units><indexcount>4</indexcount>
   <MATH equation="X*0.5"><VAR id="X"/></MATH>
  </XDFAXIS>
  <XDFAXIS id="y" uniqueid="0x0">
   <indexcount>3</indexcount><units>%</units>
   <LABEL index="0" value="10"/><LABEL index="1" value="50"/><LABEL index="2" value="100"/>
  </XDFAXIS>
  <XDFAXIS id="z">
   <EMBEDDEDDATA mmedaddress="0x200" mmedelementsizebits="16" mmedrowcount="3" mmedcolcount="4" mmedmajorstridebits="0" mmedminorstridebits="0" mmedtypeflags="0x02"/>
   <units>kPa</units>
   <MATH equation="X*0.1"><VAR id="X"/></MATH>
  </XDFAXIS>
 </XDFTABLE>
 <XDFTABLE uniqueid="0x11">
  <title>Ontsteking basis</title>
  <CATEGORYMEM index="0" category="2"/>
  <XDFAXIS id="x"><EMBEDDEDDATA mmedaddress="0x300" mmedelementsizebits="8" mmedcolcount="3"/><indexcount>3</indexcount><MATH equation="X*50"><VAR id="X"/></MATH></XDFAXIS>
  <XDFAXIS id="z"><EMBEDDEDDATA mmedaddress="0x310" mmedelementsizebits="8" mmedcolcount="3" mmedtypeflags="0x01"/><units>graden</units><MATH equation="X/2-10"><VAR id="X"/></MATH></XDFAXIS>
 </XDFTABLE>
 <XDFTABLE uniqueid="0x12">
  <title>Onbekende vlag</title>
  <XDFAXIS id="z"><EMBEDDEDDATA mmedaddress="0x320" mmedelementsizebits="8" mmedcolcount="2" mmedtypeflags="0x10000"/></XDFAXIS>
 </XDFTABLE>
 <XDFTABLE uniqueid="0x13">
  <title>Verwijst naar andere data</title>
  <XDFAXIS id="z"><EMBEDDEDDATA mmedaddress="0x330" mmedelementsizebits="8" mmedcolcount="2"/>
   <MATH equation="X+Y"><VAR id="X"/><VAR id="Y" type="address" address="0x400"/></MATH></XDFAXIS>
 </XDFTABLE>
 <XDFTABLE uniqueid="0x14">
  <title>Boost target</title>
  <XDFAXIS id="z"><EMBEDDEDDATA mmedaddress="0x340" mmedelementsizebits="8" mmedcolcount="2"/></XDFAXIS>
 </XDFTABLE>
 <XDFCONSTANT uniqueid="0x20">
  <title>Toerentalbegrenzer</title><description>Max toeren</description>
  <EMBEDDEDDATA mmedaddress="0x350" mmedelementsizebits="16" mmedtypeflags="0x00"/>
  <units>rpm</units><MATH equation="X*1"><VAR id="X"/></MATH>
 </XDFCONSTANT>
 <XDFFLAG uniqueid="0x30"><title>vlag</title><EMBEDDEDDATA mmedaddress="0x360" mmedelementsizebits="8"/><mask>0x1</mask></XDFFLAG>
</XDFFORMAT>
"""


def xdf_image() -> bytearray:
    img = make_image()
    put(img, 0x100, "<H", [1000, 2000, 3000, 4000])                 # x axis raw (LSB first), *0.5 -> 500..2000
    put(img, 0x200, "<H", [100, 110, 120, 130, 200, 210, 220, 230, 300, 310, 320, 330])   # *0.1 -> 10..33
    put(img, 0x300, "B", [10, 20, 30])
    put(img, 0x310, "b", [0, 20, -20])
    put(img, 0x350, ">H", [6500])
    return img


# ---- RomRaider -------------------------------------------------------------------------------------------------------------
ROMRAIDER = b"""<?xml version="1.0" encoding="UTF-8"?>
<roms>
 <scalingbase name="Raw" units="" expression="x" to_byte="x" format="%d" min="0" max="65535" storagetype="uint16" endian="big"/>
 <scaling name="Boost" base="Raw" units="kPa" expression="x*0.1" to_byte="x/0.1" min="0" max="400"/>
 <scaling name="RPM" units="rpm" expression="x*1" to_byte="x*1" storagetype="uint16" endian="big"/>
 <scaling name="Deg" units="deg" expression="x/2-10" to_byte="(x+10)*2" storagetype="int8" endian="big"/>
 <scaling name="Odd" units="" expression="foo(x)" storagetype="uint8" endian="big"/>
 <rom>
  <romid><xmlid>BASE</xmlid><make>Testmerk</make></romid>
  <table name="Basis boost" category="Turbo" type="3D" storageaddress="0x200" sizex="4" sizey="3" scaling="Boost">
   <table name="Toeren" type="X Axis" storageaddress="0x100" scaling="RPM"/>
   <table name="Pedaal" type="Static Y Axis" scaling="RPM"><data>10</data><data>50</data><data>100</data></table>
   <description>Doeldruk</description>
  </table>
  <table name="Ontsteking" category="Ignition" type="2D" storageaddress="0x310" sizey="3" scaling="Deg">
   <table name="Toeren" type="Y Axis" storageaddress="0x300" storagetype="uint8" scaling="RPM"/>
  </table>
 </rom>
 <rom>
  <romid><xmlid>TESTROM</xmlid><internalidstring>G54310</internalidstring><ecuid>G54310</ecuid><caseid>HW232</caseid><model>Giulia</model><filesize>2kb</filesize></romid>
  <include>BASE</include>
  <table name="Basis boost" storageaddress="0x240"/>
  <table name="Waarde" type="1D" storageaddress="0x350" scaling="RPM"/>
  <table name="Gedraaid" type="3D" storageaddress="0x400" sizex="2" sizey="2" scaling="Raw" swapxy="true"/>
  <table name="Slecht type" type="3D" storageaddress="0x400" sizex="2" sizey="2" storagetype="bloblist"/>
  <table name="Slechte formule" type="2D" storageaddress="0x400" sizey="2" scaling="Odd"/>
  <table name="Schakelaar" type="Switch" storageaddress="0x400"/>
 </rom>
</roms>
"""


def romraider_image() -> bytearray:
    img = make_image()
    put(img, 0x100, ">H", [500, 1000, 1500, 2000])
    put(img, 0x240, ">H", [100, 110, 120, 130, 200, 210, 220, 230, 300, 310, 320, 330])
    put(img, 0x300, "B", [10, 20, 30])
    put(img, 0x310, "b", [0, 20, -20])
    put(img, 0x350, ">H", [6500])
    return img


# ---- A2L -------------------------------------------------------------------------------------------------------------------
A2L_BASE = 0x80000000
A2L = b"""/* test A2L written by the test itself */
ASAP2_VERSION 1 71
/begin PROJECT TestProject "project // not a comment"
  /begin HEADER "x" VERSION "1" /end HEADER
  /begin MODULE TestModule "module"
    /begin MOD_COMMON "comment" BYTE_ORDER MSB_FIRST ALIGNMENT_BYTE 1 ALIGNMENT_WORD 1 /end MOD_COMMON
    /begin MOD_PAR "x" /begin MEMORY_SEGMENT Data "data" DATA FLASH INTERN 0x80000000 0x800 -1 -1 -1 -1 -1 /end MEMORY_SEGMENT /end MOD_PAR
    /begin MEASUREMENT meas1 "a measurement" UWORD NO_COMPU_METHOD 0 0 0 65535 ECU_ADDRESS 0x80000700 /end MEASUREMENT

    /begin COMPU_METHOD CM_ID "identity" IDENTICAL "%5.0" "" /end COMPU_METHOD
    /begin COMPU_METHOD CM_BOOST "boost" LINEAR "%6.1" "kPa" COEFFS_LINEAR 0.1 0 /end COMPU_METHOD
    /begin COMPU_METHOD CM_RPM "rpm" RAT_FUNC "%6.0" "rpm" COEFFS 0 2 0 0 0 1 /end COMPU_METHOD
    /begin COMPU_METHOD CM_TEMP "temp" RAT_FUNC "%6.1" "degC" COEFFS 0 1 48 0 0 0.75 /end COMPU_METHOD
    /begin COMPU_METHOD CM_FORM "formula" FORM "%6.1" "deg" /begin FORMULA "X1/2-10" /end FORMULA /end COMPU_METHOD
    /begin COMPU_METHOD CM_QUAD "quad" RAT_FUNC "%6.1" "x" COEFFS 1 0 0 0 0 1 /end COMPU_METHOD
    /begin COMPU_METHOD CM_VERB "verb" TAB_VERB "%2.0" "" COMPU_TAB_REF tab1 /end COMPU_METHOD
    /begin COMPU_METHOD CM_INTP "interp" TAB_INTP "%2.0" "" COMPU_TAB_REF tab2 /end COMPU_METHOD
    /begin COMPU_TAB tab1 "t" TAB_VERB 2 0 "uit" 1 "aan" /end COMPU_TAB

    /begin RECORD_LAYOUT RL_VAL FNC_VALUES 1 UWORD COLUMN_DIR DIRECT /end RECORD_LAYOUT
    /begin RECORD_LAYOUT RL_VAL8 FNC_VALUES 1 SBYTE COLUMN_DIR DIRECT /end RECORD_LAYOUT
    /begin RECORD_LAYOUT RL_AXIS AXIS_PTS_X 1 UWORD INDEX_INCR DIRECT /end RECORD_LAYOUT
    /begin RECORD_LAYOUT RL_MAP
      NO_AXIS_PTS_X 1 UWORD
      NO_AXIS_PTS_Y 2 UWORD
      AXIS_PTS_X 3 UWORD INDEX_INCR DIRECT
      AXIS_PTS_Y 4 UWORD INDEX_INCR DIRECT
      FNC_VALUES 5 UWORD ROW_DIR DIRECT
    /end RECORD_LAYOUT
    /begin RECORD_LAYOUT RL_MAPCOL
      AXIS_PTS_X 1 UWORD INDEX_INCR DIRECT
      AXIS_PTS_Y 2 UWORD INDEX_INCR DIRECT
      FNC_VALUES 3 UWORD COLUMN_DIR DIRECT
    /end RECORD_LAYOUT
    /begin RECORD_LAYOUT RL_CURVE
      AXIS_PTS_X 1 UBYTE INDEX_INCR DIRECT
      FNC_VALUES 2 SBYTE COLUMN_DIR DIRECT
    /end RECORD_LAYOUT
    /begin RECORD_LAYOUT RL_COMCURVE FNC_VALUES 1 UWORD COLUMN_DIR DIRECT /end RECORD_LAYOUT
    /begin RECORD_LAYOUT RL_ALT FNC_VALUES 1 UWORD ALTERNATE_CURVES DIRECT /end RECORD_LAYOUT
    /begin RECORD_LAYOUT RL_64 FNC_VALUES 1 A_UINT64 COLUMN_DIR DIRECT /end RECORD_LAYOUT
    /begin RECORD_LAYOUT RL_RIP FNC_VALUES 1 UWORD COLUMN_DIR DIRECT SRC_ADDR_X 2 /end RECORD_LAYOUT

    /begin CHARACTERISTIC ch_rev "Toerentalbegrenzer" VALUE 0x80000020 RL_VAL 0 CM_RPM 0 8000
      /begin ANNOTATION /begin ANNOTATION_TEXT "note" /end ANNOTATION_TEXT /end ANNOTATION
      READ_ONLY
    /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_map "Boost map" MAP 0x80000100 RL_MAP 0 CM_BOOST 0 400
      /begin AXIS_DESCR STD_AXIS in_rpm CM_RPM 4 0 8000 /end AXIS_DESCR
      /begin AXIS_DESCR STD_AXIS in_ped CM_ID 3 0 100 /end AXIS_DESCR
      PHYS_UNIT "kPa abs"
    /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_mapcol "Kolomgewijs" MAP 0x80000200 RL_MAPCOL 0 CM_ID 0 100
      /begin AXIS_DESCR STD_AXIS in_a CM_ID 2 0 100 /end AXIS_DESCR
      /begin AXIS_DESCR STD_AXIS in_b CM_ID 3 0 100 /end AXIS_DESCR
      BYTE_ORDER MSB_LAST
    /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_curve "Temp curve" CURVE 0x80000300 RL_CURVE 0 CM_FORM -10 100
      /begin AXIS_DESCR STD_AXIS in_t CM_TEMP 3 -50 200 /end AXIS_DESCR
    /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_com "Gedeelde as" CURVE 0x80000320 RL_COMCURVE 0 CM_ID 0 100
      /begin AXIS_DESCR COM_AXIS in_r CM_RPM 4 0 8000 AXIS_PTS_REF ap_rpm /end AXIS_DESCR
    /end CHARACTERISTIC
    /begin AXIS_PTS ap_rpm "rpm axis" 0x80000340 in_r RL_AXIS 0 CM_RPM 4 0 8000 /end AXIS_PTS
    /begin CHARACTERISTIC ch_blk "Vector" VAL_BLK 0x80000360 RL_VAL8 0 CM_ID -128 127 MATRIX_DIM 3 1 1 /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_blk2 "Matrix" VAL_BLK 0x80000370 RL_VAL8 0 CM_ID -128 127 MATRIX_DIM 3 2 1 /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_str "Tekst" ASCII 0x80000380 RL_VAL 0 CM_ID 0 0 NUMBER 8 /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_alt "Alt" VALUE 0x80000390 RL_ALT 0 CM_ID 0 100 /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_64 "Zestigvier" VALUE 0x80000398 RL_64 0 CM_ID 0 100 /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_rip "Rip" VALUE 0x800003A0 RL_RIP 0 CM_ID 0 100 /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_quad "Kwadratisch" VALUE 0x800003A8 RL_VAL 0 CM_QUAD 0 100 /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_intp "Tabelconversie" VALUE 0x800003B0 RL_VAL 0 CM_INTP 0 100 /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_verb "Aan/uit" VALUE 0x800003B8 RL_VAL 0 CM_VERB 0 1 /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_nolay "Geen layout" VALUE 0x800003C0 RL_NOPE 0 CM_ID 0 100 /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_nocm "Geen conversie" VALUE 0x800003C8 RL_VAL 0 CM_NOPE 0 100 /end CHARACTERISTIC
    /begin CHARACTERISTIC ch_bits "Bits" VALUE 0x800003D0 RL_VAL 0 CM_ID 0 100 BIT_MASK 0x0F /end CHARACTERISTIC
  /end MODULE
/end PROJECT
"""


def a2l_image() -> bytearray:
    img = make_image()
    put(img, 0x20, ">H", [3250])                                     # rev: CM_RPM  COEFFS 0 2 0 0 0 1: INT=2*PHYS -> 1625
    # MAP at 0x100: no_x, no_y, axis_x[4], axis_y[3], fnc[12] (ROW_DIR: x fastest)
    put(img, 0x100, ">H", [4, 3])
    put(img, 0x104, ">H", [2000, 4000, 6000, 8000])
    put(img, 0x10C, ">H", [10, 50, 100])
    put(img, 0x112, ">H", [100, 110, 120, 130, 200, 210, 220, 230, 300, 310, 320, 330])
    # column-wise map at 0x200 (little endian): axis_x[2], axis_y[3], fnc[6] COLUMN_DIR: y fastest
    put(img, 0x200, "<H", [1, 2])
    put(img, 0x204, "<H", [10, 20, 30])
    put(img, 0x20A, "<H", [11, 12, 13, 21, 22, 23])
    # curve at 0x300: axis_x u8 [3], fnc s8 [3]
    put(img, 0x300, "B", [48, 98, 148])
    put(img, 0x303, "b", [20, 40, -20])
    put(img, 0x320, ">H", [5, 6, 7, 8])                                # COM_AXIS curve values
    put(img, 0x340, ">H", [1000, 2000, 3000, 4000])                   # shared axis points
    put(img, 0x360, "b", [1, -2, 3])
    return img
