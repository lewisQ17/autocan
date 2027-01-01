"""Map packs and tuning projects (tune/defs/project.py). The files are made here, record by record; the reader itself was checked against
public files that may not be shipped (docs/research/projectbestanden.md)."""
import io
import json
import struct
import time
import zipfile

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.tune.defs import DefError, load_def
from autocan.tune.defs import project as pr
from autocan.tune.defs.json_def import parse_json_def
from autocan.tune.tables import read_table
from autocan.tune.model import CalImage
from autocan.tune.policy import classify, is_forbidden

I, D = (lambda *v: struct.pack(f"<{len(v)}i", *v)), (lambda *v: struct.pack(f"<{len(v)}d", *v))


def text(s, v):
    raw = s.encode("iso-8859-15")
    return I(len(raw)) + raw + (b"\0" if raw and v < 439 else b"")


def titled(s, v):
    return text(s, v) + (I(0, 0) if v >= 345 else b"") + (I(0) if v >= 330 else b"")


def axis(v, name="-", unit="-", factor=1.0, offset=0.0, source=0, address=0, org=1, width=1, signed=0, reciprocal=0):
    out = titled(name, v) + text(unit, v) + D(factor, offset) + I(source, address, org, width, 10) + bytes([0, reciprocal])
    out += (b"\0" * 8 if v >= 264 else b"") + (b"\0" * 4 if v >= 241 else b"") + I(3) + bytes([signed]) + I(0) + I(0) + I(-1)
    return out + (text("", v) if v >= 354 else b"") + (I(0) if v >= 372 else b"") + (b"\0" * 4 if v >= 440 else b"")


def record(v, name, idn, kind, cols, rows, start, *, org=1, width=1, signed=0, factor=1.0, offset=0.0, unit="-", note="-", size=0x4000,
           x=None, y=None, flags=(0, 0, 0)):
    out = titled(name, v) + I(kind, 2, org, width, 10) + I(7) + text(idn, v)
    out += b"\0" * (4 * (v >= 298) + 4 * (v >= 299) + 4 + 1 + 4 * (v >= 123)) + b"\0" * (96 if v >= 300 else 48)
    out += bytes([flags[0], signed, flags[1], flags[2]]) + I(cols, rows, 0, 0, 3) + text(note, v) + text(unit, v) + D(factor, offset)
    out += I(start, start + cols * rows * width, size) + (b"\0" * 8 if v >= 264 else b"") + b"\0" * (4 + 16)
    out += axis(v, **(x or {})) + axis(v, **(y or {}))
    # what follows a record is the state of the view: a byte that is 1 three times and a few numbers
    return out + I(0) + b"\0\0" + I(cols, rows, 2) + b"\1\1" + D(1.0, 1.0) + I(-1) + b"\1" + D(300.0, 1.0, 0.0) + I(-1) + D(0.0) + b"\1\1"


def maps(v, size=0x4000):
    x = {"name": "Toerental", "unit": "1/min", "factor": 0.25, "source": 1, "address": 0x200, "org": 3, "width": 2}
    y = {"name": "Last", "unit": "%", "factor": 0.5, "source": 1, "address": 0x220, "org": 1, "width": 1}
    return [record(v, "Basistabel ontsteking", "KFZW", 5, 4, 3, 0x100, org=1, width=1, signed=1, factor=0.75, unit="°KW", x=x, y=y, size=size),
            record(v, "Laaddruk grens", "LDRXN", 3, 4, 1, 0x140, org=2, width=2, factor=0.01, offset=-1.0, x={**x, "source": 3}, size=size),
            record(v, "Vaste waarde", "K_A", 2, 1, 1, 0x150, org=7, width=4, size=size)]


def head(v):
    return struct.pack("<I", 11) + b"WinOLS File\0" + I(v, 0) + b"\0" * 0x60


def pack(v, records, stated=None):
    n = len(records) if stated is None else stated
    if v < 200:
        return head(v) + b"\0" * 400 + I(n) + b"\0" + b"".join(b"\0" + r if i else r for i, r in enumerate(records)) + b"\0" * 80
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("intern", b"\0" + I(n) + b"".join(b"\0" + I(-1) + b"\0" * 5 + r for r in records) + b"\0" * 80)
    return head(v) + b"\0" * 60 + out.getvalue() + b"\0" * 40


def image(seed=0, size=0x4000):
    im = bytearray((i * 7 + seed) & 0xFF for i in range(size))
    im[0x100:0x10C] = struct.pack("12b", *range(-6, 6))
    im[0x200:0x208] = struct.pack("<4H", 4000, 8000, 12000, 16000)
    im[0x220:0x223] = bytes([20, 100, 200])
    im[0x140:0x148] = struct.pack(">4H", 100, 200, 300, 400)
    im[0x150:0x154] = struct.pack("<f", 1.5)
    return bytes(im)


def project(v, records, images):
    start_at = 0x40 + 60
    body = b"".join(b"\0" * 27 + r for r in records)
    front = head(v)[:0x40] + b"\0" * 48
    front += I(len(images) - 1) + b"SSSS" + I(len(images[0])) + pr._IMAGE_DIR
    front += body + b"\0" * 60 + pr._MAPS_END + b"\0" * 90
    assert start_at < len(front)
    front = front.replace(b"SSSS", I(len(front)))
    return front + pr._IMAGE_MARK + b"".join(images) + b"\0" * 12


@pytest.mark.parametrize("v", [113, 116, 292, 329, 503, 597])
def test_a_pack_becomes_tables_that_read_the_right_numbers(v):
    p = pr.open_project(pack(v, maps(v)))
    assert p.kind == "pack" and len(p.maps) == 3 and p.images == []
    doc, warnings = pr.to_definition(p, "Pakket")
    d = load_def(doc, "x.json")
    img = CalImage("x", 0x4000, "import", data=image())
    a, b, c = d.tables
    t = read_table(img, a)
    assert (a.name, a.unit, a.rows, a.cols, a.source_id, d.image_size) == ("Basistabel ontsteking", "°KW", 3, 4, "KFZW", 0x4000)
    assert t.values[0] == [-4.5, -3.75, -3.0, -2.25] and t.values[2][3] == 3.75        # "inverse" is only how it is shown: row by row
    assert t.x == [1000, 2000, 3000, 4000] and t.y == [10, 50, 100]
    assert read_table(img, b).values == [[0.0, 1.0, 2.0, 3.0]] and b.x_axis is None
    assert read_table(img, c).values == [[1.5]]
    assert len(warnings) == 1 and "as X van 'Laaddruk grens'" in warnings[0]


def test_a_project_brings_every_version_of_the_image():
    one, two = image(), image(3)
    p = pr.open_project(project(597, maps(597), [one, two]))
    assert p.kind == "project" and p.images == [one, two] and [m["id"] for m in p.maps] == ["KFZW", "LDRXN", "K_A"]


def test_nothing_is_taken_over_when_the_file_does_not_prove_itself():
    v = 292
    for bad in (pack(v, maps(v), stated=4), pack(v, maps(v), stated=0), pack(116, maps(116), stated=2), pack(v, maps(v))[:-200],
                head(597), head(859) + b"\0" * 200, head(40) + b"\0" * 200, head(v) + b"PK\3\4" + b"x" * 90,
                head(v) + struct.pack("<II", 0xFADECAFE, 0xCAFEAFFE) + b"\0" * 90, project(597, maps(597, size=0x5000), [image()])):
        with pytest.raises(DefError):
            pr.open_project(bad)
    whole = project(597, maps(597), [image()])
    at = whole.find(pr._IMAGE_MARK)
    with pytest.raises(DefError):                                          # the marker before the first image is gone
        pr.open_project(whole[:at] + b"\0\0\0\0" + whole[at + 4:])
    broken = bytearray(pack(597, maps(597)))
    for i in range(0x60, len(broken), 37):                                 # damaged input ends in a sentence, never in a crash
        broken[i] ^= 0x5A
        try:
            pr.open_project(bytes(broken))
        except DefError:
            pass


def test_tables_that_cannot_be_read_safely_are_named_and_left_out():
    v = 503
    recs = [record(v, "Omgekeerd", "A", 2, 1, 1, 0x10, flags=(1, 0, 0)), record(v, "Verschil", "B", 2, 1, 1, 0x10, flags=(0, 1, 0)),
            record(v, "Buiten", "C", 3, 8, 1, 0x3FFC), record(v, "Goed", "D", 2, 1, 1, 0x10)]
    doc, warnings = pr.to_definition(pr.open_project(pack(v, recs)), "x")
    assert [t.name for t in parse_json_def(doc).tables] == ["Goed"]
    assert [w.split(":")[0] for w in warnings] == [f"Kaart '{n}' is weggelaten" for n in ("Omgekeerd", "Verschil", "Buiten")]


XDF = """<XDFFORMAT version="1.60"><XDFHEADER><deftitle>Ü</deftitle></XDFHEADER><XDFTABLE uniqueid="0x1" flags="0x0"><title>Ü-druk</title>
<XDFAXIS id="z"><EMBEDDEDDATA mmedtypeflags="0x1" mmedtypeflags="%s" mmedaddress="0x10" mmedelementsizebits="8" mmedrowcount="1" mmedcolcount="1"/>
<units>°C</units><MATH equation="X"><VAR id="X"/></MATH></XDFAXIS></XDFTABLE></XDFFORMAT>"""


def test_a_real_exporter_writes_an_attribute_twice_and_latin_text():
    t = load_def((XDF % "0x01").encode("latin-1"), "a.xdf").tables[0]
    assert (t.name, t.unit, t.address, t.dtype.value) == ("Ü-druk", "°C", 0x10, "s8")
    with pytest.raises(DefError):                                          # two different values: which one is meant is not known
        load_def((XDF % "0x02").encode("latin-1"), "a.xdf")


def test_a_forbidden_table_that_cannot_be_read_still_keeps_its_bytes_closed():
    """Left out with only a warning, another table over the same bytes would be a way round rule T2."""
    v = 503
    x = {"name": "Toerental", "source": 1, "address": 0x300, "org": 3, "width": 2, "reciprocal": 1}
    recs = [record(v, "EGR doel", "A", 5, 4, 2, 0x100, flags=(1, 0, 0), x=x), record(v, "Kaart zonder betekenis", "B", 2, 1, 1, 0x200, note="odometer"),
            record(v, "Over de EGR heen", "C", 3, 8, 1, 0x100)]
    d = parse_json_def(pr.to_definition(pr.open_project(pack(v, recs)), "x")[0])
    closed = {(t.address, t.cols * t.rows) for t in d.tables if is_forbidden(t)}
    assert {(0x100, 8), (0x300, 8), (0x200, 1)} <= closed
    assert classify(next(t for t in d.tables if t.address == 0x200))[0] == "verboden_kilometer"      # said only in the note
    with pytest.raises(DefError):                                          # its place cannot be named: then nothing of the file
        pr.to_definition(pr.open_project(pack(v, [record(v, "EGR doel", "A", 5, 40000, 40000, 0x100, size=0)])), "x")
    flat = {"Name": "EGR doel", "DataOrg": "eByte", "Rows": 1, "Columns": 4, "Fieldvalues.StartAddr": "$100", "bReciprocal": "1"}
    ok = {"Name": "Ventilator", "DataOrg": "eByte", "Rows": 1, "Columns": 4, "Fieldvalues.StartAddr": "$100"}
    d = load_def(json.dumps({"maps": [flat, ok]}).encode(), "x.json")
    assert [(t.name, t.address, t.cols, is_forbidden(t)) for t in d.tables] == [("EGR doel", 0x100, 4, True), ("Ventilator", 0x100, 4, False)]
    with pytest.raises(DefError):
        load_def(json.dumps({"maps": [{**flat, "Fieldvalues.StartAddr": ""}, ok]}).encode(), "x.json")
    with pytest.raises(DefError):                                          # an axis in the image whose place makes no sense
        load_def(json.dumps({"maps": [{**flat, "AxisX.DataAddr": "ergens", "AxisX.DataOrg": "eByte"}, ok]}).encode(), "x.json")
    odd = {**{k: v for k, v in flat.items() if k != "bReciprocal"}, "AxisX.DataAddr": "$0", "AxisX.DataAddr.Cpu": "$300", "AxisX.DataSrc": "eOther",
           "AxisX.DataOrg": "eByte"}                                       # an axis that is not taken over, but whose place is named
    assert (0x300, 4) in {(t.address, t.cols) for t in load_def(json.dumps({"maps": [odd]}).encode(), "x.json").tables if is_forbidden(t)}
    long = {**ok, "Name": "x" * 130 + " odometer"}                         # the word that closes it stands behind what is shown
    assert is_forbidden(load_def(json.dumps({"maps": [long]}).encode(), "x.json").tables[0])


def test_a_large_forbidden_table_costs_few_entries_and_the_limit_counts_them(monkeypatch):
    v = 503
    big = record(v, "EGR doel", "A", 5, 1000, 1000, 0x100, size=0, flags=(1, 0, 0))
    d = parse_json_def(pr.to_definition(pr.open_project(pack(v, [big])), "x")[0])
    assert len(d.tables) <= 6 and sum(t.rows * t.cols for t in d.tables) == 1_000_000
    monkeypatch.setattr(pr, "MAX_TABLES", 3)
    with pytest.raises(DefError):
        pr.to_definition(pr.Project(v, pr.open_project(pack(v, [big])).maps), "x")


def test_a_hostile_file_ends_quickly(monkeypatch):
    """Nearly valid records on every byte would keep the reader busy for hours; the work per file is limited."""
    monkeypatch.setattr(pr, "_MAX_WORK", 50_000)
    began = time.perf_counter()
    with pytest.raises(DefError):
        pr.open_project(pack(330, [b"\0" * 400_000], stated=5))
    assert time.perf_counter() - began < 5


async def test_the_app_takes_a_whole_project_by_either_door(tmp_path, monkeypatch):
    from autocan.server.app import UI_TOKEN_KEY, make_app
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))

    async def send(c, door, data, name):
        f = aiohttp.FormData()
        f.add_field("file", data, filename=name, content_type="application/octet-stream")
        r = await c.post(f"/api/tune/{door}", data=f, headers={"X-AutoCAN-UI": c.app[UI_TOKEN_KEY], "Origin": str(c.make_url("/")).rstrip("/")})
        return r.status, await r.json() if "json" in r.content_type else None

    app = make_app()
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        whole = project(597, maps(597), [image(), image(3)])
        status, j = await send(c, "images", whole, "wagen.ols")
        assert status == 200 and len(j["images"]) == 2 and j["definition"]["name"] and j["images"][0]["label"] == "wagen · versie 1"
        status, j = await send(c, "defs", pack(292, maps(292)), "pakket.kp")
        assert status == 200 and j["images"] == [] and j["definition"]["tables"]
        status, _ = await send(c, "defs", head(597), "stuk.ols")
        assert status == 400
        status, _ = await send(c, "images", b"\xff" * (16 * 1024 * 1024 + 1), "groot.bin")
        assert status == 413                                               # the larger limit is only for a file that is a project
