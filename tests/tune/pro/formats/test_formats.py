"""Intel HEX / S-record / regions / multi-file RomRaider defs (autocan/tune/pro/formats.py). Self-made data only."""
from __future__ import annotations

import struct

import pytest

from autocan.tune.defs import load_def
from autocan.tune.image import ImageStore  # noqa: F401  (import check)
from autocan.tune.model import CalImage
from autocan.tune.pro import formats as fm
from autocan.tune.tables import read_table

IMG = bytes((i * 7 + 3) & 0xFF for i in range(70000))


def test_ihex_known_record_checksum():
    # the classic example record from the Intel HEX description
    seg = fm.parse_ihex(":10010000214601360121470136007EFE09D2190140\n:00000001FF\n")
    assert seg.runs[0][0] == 0x100 and len(seg.runs[0][1]) == 16


@pytest.mark.parametrize("fmt,base", [("ihex", 0), ("ihex", 0x80000), ("s28", 0x10000), ("s37", 0x80000000), ("s37", 0)])
def test_roundtrip(fmt, base):
    data, ext = fm.export_image(IMG, fmt, base=base, reclen=24)
    seg = fm.parse_records(data)
    out, info = fm.to_image(seg, base=base)
    assert out == IMG and info["gap_count"] == 0 and info["base"] == base


def test_s19_fits_or_refuses():
    data, _ = fm.export_image(IMG[:60000], "s19")
    assert fm.to_image(fm.parse_records(data))[0] == IMG[:60000]
    with pytest.raises(fm.FormatError, match="passen niet"):
        fm.export_image(IMG, "s19")


def test_bad_checksum_and_garbage():
    good = fm.export_ihex(b"\x01\x02\x03").decode().splitlines()
    bad = good[0][:-2] + ("00" if good[0][-2:] != "00" else "01")
    with pytest.raises(fm.FormatError, match="controlesom"):
        fm.parse_ihex(bad + "\n:00000001FF\n")
    s = fm.export_srec(b"\x01\x02\x03").decode().splitlines()
    s[1] = s[1][:-2] + ("00" if s[1][-2:] != "00" else "01")
    with pytest.raises(fm.FormatError, match="controlesom"):
        fm.parse_srec("\n".join(s))
    with pytest.raises(fm.FormatError):
        fm.parse_ihex("not hex")
    with pytest.raises(fm.FormatError, match="telling"):
        fm.parse_srec("\n".join(l for i, l in enumerate(fm.export_srec(b"x" * 100, reclen=10).decode().splitlines()) if i != 3))


def test_gaps_filled_and_reported():
    a = fm.export_ihex(b"\xAA" * 16, base=0x1000).decode().splitlines()[:-1]
    b = fm.export_ihex(b"\xBB" * 16, base=0x1040).decode().splitlines()
    seg = fm.parse_ihex("\n".join(a + b))
    out, info = fm.to_image(seg, fill=0x00)
    assert len(out) == 0x50 and out[16:0x40] == bytes(0x30) and info["gaps"] == [(16, 0x30)] and info["filled_bytes"] == 0x30
    out2, _ = fm.to_image(seg, base=0x1000 - 16)
    assert len(out2) == 0x60 and out2[:16] == b"\xff" * 16


def test_overlap_equal_ok_different_refused():
    r = lambda b: fm.Segments("ihex", runs=[(0, b"\x01\x02"), (1, b)])
    assert fm.to_image(r(b"\x02\x03"))[0] == b"\x01\x02\x03"
    with pytest.raises(fm.FormatError, match="overlappen"):
        fm.to_image(r(b"\x09\x03"))


def test_size_caps_and_base():
    seg = fm.Segments("srec", runs=[(0xF0000000, b"a"), (0xF0000000 + 20 * 1024 * 1024, b"b")])
    with pytest.raises(fm.FormatError, match="te groot"):
        fm.to_image(seg)
    with pytest.raises(fm.FormatError, match="basisadres"):
        fm.to_image(fm.Segments("srec", runs=[(0x100, b"a")]), base=0x200)


def test_sniff_and_proprietary():
    assert fm.sniff_image_format(b"\x00\x01\x02", "x.bin") == "bin"
    assert fm.sniff_image_format(fm.export_ihex(b"ab"), "x") == "ihex"
    assert fm.sniff_image_format(fm.export_srec(b"ab"), "x") == "srec"
    with pytest.raises(fm.FormatError, match="onversleuteld"):
        fm.sniff_image_format(b"\x00" * 10, "auto.SLAVE")
    img, info = fm.import_image_file(b"\x01\x02", "a.ori")
    assert img == b"\x01\x02" and info["format"] == "bin"


def test_regions_split_merge():
    regs = [{"name": "ASW", "start": 0x100, "size": 0x100}, {"name": "CAL", "start": 0, "size": 0x80}]
    img = bytes(range(256)) * 2
    parts = fm.split_regions(img, regs)
    assert [p["name"] for p in parts] == ["CAL", "ASW"] and parts[0]["data"] == img[:0x80]
    merged, m = fm.merge_regions([{"name": p["name"], "start": p["start"], "data": p["data"]} for p in parts], size=0x200, fill=0xFF)
    assert merged[:0x80] == img[:0x80] and merged[0x100:0x200] == img[0x100:0x200] and merged[0x80:0x100] == b"\xff" * 0x80
    with pytest.raises(fm.FormatError, match="overlappen"):
        fm.check_regions([{"name": "a", "start": 0, "size": 10}, {"name": "b", "start": 5, "size": 10}])
    with pytest.raises(fm.FormatError, match="voorbij"):
        fm.split_regions(b"\x00" * 4, [{"name": "a", "start": 0, "size": 10}])
    with pytest.raises(fm.FormatError):
        fm.check_regions([{"name": "a", "start": 0, "size": 1}, {"name": "a", "start": 5, "size": 1}])


BASE = b"""<roms>
<scalingbase name="Plain" units="Nm" expression="x*0.1" to_byte="x/0.1" format="0.0" min="0" max="500" inc="1" storagetype="uint16" endian="big"/>
<rom><romid><xmlid>BASE1</xmlid><make>Test</make></romid>
<table name="Torque" type="3D" scaling="Plain" sizex="2" sizey="2"/>
</rom></roms>"""
CAR = b"""<roms><rom base="BASE1"><romid><xmlid>CAR1</xmlid><filesize>64kb</filesize></romid>
<table name="Torque" storageaddress="100"><table name="X Axis" type="Static X Axis"><data>1000</data><data>2000</data></table>
<table name="Y Axis" type="Static Y Axis"><data>20</data><data>40</data></table></table></rom></roms>"""


def test_multi_file_include_resolves_across_files():
    d1 = load_def(CAR, "car.xml", rom_id="CAR1")
    assert not d1.tables                                    # alone: base missing -> table skipped (fail closed)
    d, notes = fm.merge_romraider_defs([("car.xml", CAR), ("base.xml", BASE)], rom_id="CAR1")
    assert [t.name for t in d.tables] == ["Torque"]
    t = d.tables[0]
    assert t.address == 0x100 and t.rows == 2 and t.cols == 2 and t.scale == "x*0.1"
    blob, d2, _ = fm.merged_def_json([("base.xml", BASE), ("car.xml", CAR)], "CAR1")
    d3 = load_def(blob, "m.json")
    assert d3.tables[0].address == 0x100 and d3.tables[0].x_axis.values == [1000.0, 2000.0]
    data = bytearray(0x200)
    data[0x100:0x108] = struct.pack(">4H", 100, 200, 300, 400)
    tv = read_table(CalImage(id="a" * 64, size=len(data), source="import", data=bytes(data)), d3.tables[0])
    assert tv.values == [[10.0, 20.0], [30.0, 40.0]]


def test_multi_file_errors():
    with pytest.raises(fm.FormatError, match="geen RomRaider"):
        fm.merge_romraider_defs([("x.xml", b"<foo/>")])
    with pytest.raises(fm.FormatError):
        fm.merge_romraider_defs([("x.xml", b"<!DOCTYPE x [<!ENTITY a SYSTEM 'file:///etc/passwd'>]><roms/>")])
    with pytest.raises(fm.FormatError):
        fm.merge_romraider_defs([])
