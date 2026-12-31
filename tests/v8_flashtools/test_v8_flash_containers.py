"""Item 8: HEX and S-record completeness, VBF, ODX/PDX. The files are built here from the public layouts; none came from a maker."""
import binascii
import io
import zipfile
import zlib

import pytest

from autocan.flashtools import odx
from autocan.tune.pro import formats as fm

A, B = bytes(range(64)), bytes(range(200, 232))


# ---- HEX / S-record ----
def test_a_cut_off_record_file_is_shown_but_not_imported():
    whole = fm.export_ihex(A, 0x100)
    cut = whole.replace(b":00000001FF\r\n", b"")
    assert fm.incomplete(fm.parse_records(whole)) == "" and "afgekapt" in fm.incomplete(fm.parse_records(cut))
    with pytest.raises(fm.FormatError, match="afgekapt"):
        fm.import_image_file(cut)
    srec = fm.export_srec(A, 0x100).decode().split("\r\n")
    without_end = "\r\n".join(x for x in srec if not x.startswith("S9")).encode()
    assert fm.incomplete(fm.parse_records(without_end)) == ""                       # the record count proves nothing is missing
    neither = "\r\n".join(x for x in srec if x[:2] not in ("S9", "S5")).encode()
    with pytest.raises(fm.FormatError, match="afgekapt"):
        fm.import_image_file(neither)
    lost = "\r\n".join(x for i, x in enumerate(srec) if i != 1).encode()              # one data record gone
    with pytest.raises(fm.FormatError, match="telling"):
        fm.parse_records(lost)


def test_gaps_and_overlaps_are_still_found():
    seg = fm.Segments("ihex", runs=[(0, b"\x01\x02"), (6, b"\x03"), (1, b"\x02")])
    img, info = fm.to_image(seg)
    assert img == b"\x01\x02\xff\xff\xff\xff\x03" and info["all_gaps"] == [(2, 4)] and info["overlaps_equal"] == 1
    with pytest.raises(fm.FormatError, match="overlappen"):
        fm.to_image(fm.Segments("ihex", runs=[(0, b"\x01\x02"), (1, b"\x09")]))


# ---- VBF ----
def vbf(blocks, extra="", checksum=None, dfi="0x00", tail=b""):
    body = b"".join(a.to_bytes(4, "big") + len(d).to_bytes(4, "big") + d + binascii.crc_hqx(d, 0xFFFF).to_bytes(2, "big")
                    for a, d in blocks) + tail
    crc = zlib.crc32(body) & 0xFFFFFFFF if checksum is None else checksum
    head = (f'vbf_version = 2.5;\nheader {{ // kop; met {{ teken\n  description = {{"Test; }}", "x"}};\n  sw_part_number = "AB12-34";\n'
            f'  sw_part_type = DATA;\n  data_format_identifier = {dfi};\n  erase = {{ {{ 0x1000, 0x40 }} }};\n{extra}'
            f'  file_checksum = 0x{crc:08X};\n}}')
    return head.encode() + body


def test_vbf_blocks_and_checksums():
    assert binascii.crc_hqx(b"123456789", 0xFFFF) == 0x29B1                          # the published check value of CRC16-CCITT-FALSE
    raw = vbf([(0x1000, A), (0x2000, B)])
    assert fm.sniff_image_format(raw, "x.vbf") == "vbf"
    seg = fm.parse_records(raw, "x.vbf")
    assert seg.runs == [(0x1000, A), (0x2000, B)] and seg.header == "AB12-34 DATA"


@pytest.mark.parametrize("raw,needle", [
    (vbf([(0x1000, A)], checksum=1), "controlesom"),
    (vbf([(0x1000, A)])[:-1], "controlesom"),
    (vbf([(0x1000, A)], tail=b"\0\0\0"), "afgekapt"),
    (vbf([(0x1000, A)], tail=b"\0\0\x20\0\xff\xff\xff\xffx"), "afgekapt"),
    (vbf([(0x1000, A)], tail=(0x2000).to_bytes(4, "big") + (1).to_bytes(4, "big") + b"\x01\0\0"), "blok op adres 0x2000"),
    (vbf([(0x1000, A)], dfi="0x01"), "versleuteld"),
    (vbf([(0x1000, A)], dfi="0x10"), "ingepakt"),
    (vbf([(0x1000, A)], extra="  sw_signature = 0xABCD;\n"), "ondertekend"),
    (vbf([]), "geen gegevens"),
    (b"vbf_version = 2.5;\nheader { a = 1;", "niet volledig"),
    (vbf([(0x1000, A)]).replace(b"= DATA", b"= SBL"), "hulpprogramma"),
])
def test_vbf_refusals(raw, needle):
    with pytest.raises(fm.FormatError, match=needle):
        fm.import_image_file(raw, "x.vbf")


def test_a_damaged_container_never_becomes_a_raw_image():
    for name in ("x.vbf", "x.odx", "x.pdx", "x.odx-f"):
        with pytest.raises(fm.FormatError, match="geen geldig"):
            fm.import_image_file(b"\x01\x02\x03" * 40, name)
    assert fm.import_image_file(b"\x01\x02\x03" * 40, "x.bin")[1]["format"] == "bin"


# ---- ODX / PDX ----
def odx_doc(data="", fmt="HEX", method="00", segs=((0x1000, 64),), inner="", ref="FD1", datafile=None, end=None, sig="", mems=1):
    payload = f"<DATAFILE LATEBOUND-DATAFILE='false'>{datafile}</DATAFILE>" if datafile else f"<DATA>{data}</DATA>"
    seg = "".join(f"<SEGMENT ID='S{i}'><SHORT-NAME>S{i}</SHORT-NAME><SOURCE-START-ADDRESS>{a:08X}</SOURCE-START-ADDRESS>"
                  + (f"<SOURCE-END-ADDRESS>{a + n - end:08X}</SOURCE-END-ADDRESS>" if end is not None else f"<UNCOMPRESSED-SIZE>{n}</UNCOMPRESSED-SIZE>")
                  + "</SEGMENT>" for i, (a, n) in enumerate(segs))
    mem = (f"<ECU-MEM ID='M'><SHORT-NAME>MOTOR</SHORT-NAME><MEM><SESSIONS><SESSION><SECURITYS><SECURITY>"
           f"<FW-SIGNATURE TYPE='A_BYTEFIELD'>{sig}</FW-SIGNATURE></SECURITY></SECURITYS></SESSION></SESSIONS><DATABLOCKS>"
           f"<DATABLOCK ID='DB' TYPE='DATA'><SHORT-NAME>CAL</SHORT-NAME><SEGMENTS>{seg}</SEGMENTS><FLASHDATA-REF ID-REF='{ref}'/>{inner}"
           f"</DATABLOCK></DATABLOCKS><FLASHDATAS><FLASHDATA ID='FD1' xsi:type='INTERN-FLASHDATA'><SHORT-NAME>FD</SHORT-NAME>"
           f"<DATAFORMAT SELECTION='{fmt}'/><ENCRYPT-COMPRESS-METHOD TYPE='A_BYTEFIELD'>{method}</ENCRYPT-COMPRESS-METHOD>{payload}"
           f"</FLASHDATA></FLASHDATAS></MEM></ECU-MEM>")
    return (f"<?xml version='1.0' encoding='UTF-8'?><ODX MODEL-VERSION='2.2.0' xmlns:xsi='http://www.w3.org/2001/XMLSchema-instance'>"
            f"<FLASH ID='F'><ECU-MEMS>{mem * mems}</ECU-MEMS></FLASH></ODX>").encode()


def pdx(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in files.items():
            z.writestr(k, v)
    return buf.getvalue()


def test_odx_segments_get_their_own_address():
    raw = odx_doc((A + B).hex(), segs=((0x1000, 64), (0x8000, 32)))
    assert fm.sniff_image_format(raw, "x.odx-f") == "odx"
    assert fm.parse_records(raw).runs == [(0x1000, A), (0x8000, B)]
    big = bytes(range(256)) * 1200                                                   # more text than one XML text chunk
    assert fm.parse_records(odx_doc(big.hex(), segs=((0, len(big)),))).runs == [(0, big)]


@pytest.mark.parametrize("end", [0, 1])
def test_odx_end_address_with_and_without_the_last_byte(end):
    assert fm.parse_records(odx_doc(A.hex(), end=end)).runs == [(0x1000, A)]


def test_odx_with_records_inside():
    raw = odx_doc(fm.export_ihex(A, 0x4000).decode(), fmt="INTEL-HEX")
    assert b"".join(d for _a, d in fm.parse_records(raw).runs) == A
    with pytest.raises(fm.FormatError, match="afgekapt"):
        fm.parse_records(odx_doc(fm.export_ihex(A, 0x4000).decode().replace(":00000001FF", ""), fmt="INTEL-HEX"))


@pytest.mark.parametrize("kw,needle", [
    (dict(method="01"), "versleuteld"), (dict(method="11"), "versleuteld"), (dict(method="AES"), "versleuteld"),
    (dict(method="10"), "ingepakt"), (dict(sig="AABB"), "ondertekend"), (dict(fmt="USER-DEFINED"), "vorm"),
    (dict(segs=((0x1000, 63),)), "lengte"), (dict(segs=()), "adres"), (dict(ref="NIETS"), "verwijst"),
    (dict(inner="<FILTERS><FILTER/></FILTERS>"), "past gegevens"), (dict(inner="<TARGET-ADDR-OFFSET/>"), "past gegevens"),
    (dict(datafile="d.bin"), "PDX-pakket"), (dict(mems=2), "meer dan één"),
])
def test_odx_refusals(kw, needle):
    with pytest.raises(fm.FormatError, match=needle):
        fm.parse_records(odx_doc(A.hex(), **kw))


def test_odx_without_flash_data_and_hostile_xml():
    with pytest.raises(fm.FormatError, match="beschrijving"):
        fm.parse_records(b"<ODX><DIAG-LAYER-CONTAINER/></ODX>")
    for bad in (b'<!DOCTYPE a [<!ENTITY x "y">]><ODX>&x;</ODX>', b'<!DOCTYPE a SYSTEM "file:///etc/passwd"><ODX/>'):
        with pytest.raises(fm.FormatError, match="DOCTYPE"):
            fm.parse_records(b"<?xml version='1.0'?>" + bad)
    with pytest.raises(fm.FormatError, match="genest"):
        fm.parse_records(b"<ODX>" + b"<a>" * 200)
    with pytest.raises(fm.FormatError, match="ongeldig"):
        fm.parse_records(b"<ODX><a></ODX>")


def test_pdx_finds_the_data_next_to_the_description():
    raw = pdx({"index.xml": "<x/>", "a.odx-d": "<ODX/>", "map/f.odx-f": odx_doc(fmt="BINARY", datafile="d.bin"), "map/d.bin": A})
    assert fm.sniff_image_format(raw, "x.pdx") == "pdx"
    img, info = fm.import_image_file(raw, "x.pdx")
    assert img == A and info["base"] == 0x1000 and info["format"] == "pdx"


def test_hostile_or_unusable_packages(monkeypatch):
    doc = odx_doc(fmt="BINARY", datafile="../../etc/passwd")
    with pytest.raises(fm.FormatError, match="zit niet"):
        fm.parse_records(pdx({"f.odx-f": doc}))
    for name in ("../x.odx-f", "/etc/x.odx-f", "a/../../x.odx-f"):
        with pytest.raises(fm.FormatError, match="verdachte"):
            fm.parse_records(pdx({name: doc}))
    with pytest.raises(fm.FormatError, match="alleen beschrijvingen"):
        fm.parse_records(pdx({"a.txt": "x"}))
    with pytest.raises(fm.FormatError, match="beschadigd"):
        fm.parse_records(b"PK\x03\x04" + b"\0" * 60)
    good = bytearray(pdx({"f.odx-f": odx_doc(A.hex())}))
    good[60:70] = b"\xff" * 10
    with pytest.raises(fm.FormatError):
        fm.parse_records(bytes(good))
    locked = bytearray(pdx({"f.odx-f": odx_doc(A.hex())}))
    at = locked.find(b"PK\x01\x02")
    locked[at + 8] |= 1
    with pytest.raises(fm.FormatError, match="versleuteld"):
        fm.parse_records(bytes(locked))
    monkeypatch.setattr(odx, "MAX_ZIP_TOTAL", 5000)                                  # a small file that unpacks to a huge one
    with pytest.raises(fm.FormatError, match="te groot"):
        fm.parse_records(pdx({"f.odx-f": odx_doc(datafile="d.bin", fmt="BINARY"), "d.bin": b"\0" * 1_000_000}))
    monkeypatch.setattr(odx, "MAX_ZIP_ENTRIES", 3)
    with pytest.raises(fm.FormatError, match="te veel bestanden"):
        fm.parse_records(pdx({f"{i}.txt": "" for i in range(5)}))
