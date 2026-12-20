"""Map finder (autocan/tune/pro/mapfind.py) on a synthetic image. Nothing here touches a real car or a real ECU file."""
from __future__ import annotations

import random
import struct
import time

import pytest

from autocan.tune.defs.json_def import parse_json_def
from autocan.tune.model import CalImage
from autocan.tune.pro import mapfind as mf
from autocan.tune.tables import read_table
from mapfind_fixture import (CURVE_AXIS, CURVE_S16_LE, LOAD, MAP_COUNTED, MAP_U8, MAP_U16, MIRROR, RPM, SIZE, build,
                             u16_map)


@pytest.fixture(scope="module")
def img() -> bytes:
    return build()


@pytest.fixture(scope="module")
def res(img):
    return mf.scan(img)


def at(res, x_addr):
    hits = [c for c in res.candidates if c.x_axis and c.x_axis.address == x_addr]
    assert hits, [(hex(c.address), c.kind) for c in res.candidates][:40]
    return hits[0]


def test_finds_2d_u16_big_endian(res):
    c = at(res, MAP_U16)
    assert (c.kind, c.rows, c.cols, c.dtype, c.big_endian) == ("2d", 6, 8, "u16", True)
    assert c.address == MAP_U16 + 28
    assert c.y_axis.address == MAP_U16 + 16
    assert c.x_axis.values == RPM and c.y_axis.values == LOAD
    assert c.confidence in ("hoog", "middel")


def test_finds_s16_little_endian_curve_at_odd_address(res):
    c = at(res, CURVE_S16_LE)
    assert (c.kind, c.rows, c.cols, c.dtype, c.big_endian) == ("1d", 1, 10, "s16", False)
    assert c.x_axis.values == CURVE_AXIS and c.address == CURVE_S16_LE + 20


def test_finds_u8_map(res):
    c = at(res, MAP_U8)
    assert (c.kind, c.rows, c.cols, c.dtype) == ("2d", 6, 8, "u8")
    assert c.address == MAP_U8 + 14


def test_count_word_before_axis_is_split_off(res):
    c = at(res, MAP_COUNTED + 2)
    assert c.x_axis.count_word and c.y_axis.count_word
    assert c.y_axis.address == MAP_COUNTED + 20 and (c.rows, c.cols) == (4, 8)
    assert c.address == MAP_COUNTED + 28


def test_mirror_is_grouped(res):
    a, b = at(res, MAP_U16), at(res, MIRROR)
    assert a.group and a.group == b.group


def test_found_maps_never_get_meaning(res):
    for c in res.candidates:
        assert c.category == "overig" and c.role is None and c.name == ""


def test_summary_reports_dominant_type(res):
    assert res.summary["count"] == len(res.candidates)
    assert res.summary["dtypes"]


def test_random_data_gives_no_high_confidence(img):
    noise = random.Random(7).randbytes(1 << 20)
    r = mf.scan(noise)
    assert not [c for c in r.candidates if c.confidence == "hoog"]
    assert len(r.candidates) < 60


def test_four_megabytes_without_blowup():
    data = bytearray(random.Random(3).randbytes(4 << 20))
    data[:SIZE] = build()
    t = time.process_time()                      # CPU time: the test machine may be busy with other work
    r = mf.scan(bytes(data))
    # guards against quadratic blow-ups (~3.7 s on a dev Mac); CI containers measured ~10 s CPU under load
    assert time.process_time() - t < 20.0
    assert any(c.x_axis and c.x_axis.address == MAP_U16 for c in r.candidates)


def test_preview_returns_raw_values(img, res):
    c = at(res, MAP_U16)
    p = mf.preview(img, c)
    assert p["raw"][2][3] == u16_map(2, 3) and p["x"] == RPM and p["y"] == LOAD


def test_export_round_trips_and_reads_like_a_definition(img, res):
    c = at(res, MAP_U16)
    image = CalImage(id="a" * 64, size=len(img), source="import", data=img)
    maps = [{"id": c.id, "name": "Mijn kaart", "unit": "Nm", "scale": "X*0.1", "x_name": "Toerental", "x_unit": "rpm",
             "y_name": "Belasting", "y_unit": "%", "role": "torque_limit"}]
    raw, warnings = mf.export_def(image, res, maps, human=True, def_name="Gevonden")
    d = parse_json_def(raw)
    t = d.tables[0]
    assert t.name == "Mijn kaart" and t.category == "overig" and t.role == "torque_limit"
    assert d.image_size == len(img)
    tv = read_table(image, t)
    assert tv.raw[1][2] == u16_map(1, 2) and tv.x == RPM
    assert abs(tv.values[1][2] - u16_map(1, 2) * 0.1) < 1e-9


def test_export_from_agent_drops_role(img, res):
    c = at(res, MAP_U16)
    image = CalImage(id="a" * 64, size=len(img), source="import", data=img)
    raw, warnings = mf.export_def(image, res, [{"id": c.id, "name": "Kaart", "role": "torque_limit"}], human=False)
    assert parse_json_def(raw).tables[0].role is None
    assert any("rol" in w for w in warnings)


@pytest.mark.parametrize("name", ["Kilometerstand", "Immobilizer code", "EGR doel", "VIN"])
def test_export_refuses_forbidden_names(img, res, name):
    c = at(res, MAP_U16)
    image = CalImage(id="a" * 64, size=len(img), source="import", data=img)
    with pytest.raises(mf.MapFindError):
        mf.export_def(image, res, [{"id": c.id, "name": name}], human=True)


def test_export_needs_a_name_and_known_id(img, res):
    image = CalImage(id="a" * 64, size=len(img), source="import", data=img)
    with pytest.raises(mf.MapFindError):
        mf.export_def(image, res, [{"id": at(res, MAP_U16).id, "name": "  "}], human=True)
    with pytest.raises(mf.MapFindError):
        mf.export_def(image, res, [{"id": "nope", "name": "x"}], human=True)


def test_compare_finds_changed_map_and_single_value(img, res):
    b = bytearray(img)
    for r in range(6):
        for c in range(8):
            o = MAP_U16 + 28 + 2 * (r * 8 + c)
            b[o:o + 2] = struct.pack(">H", u16_map(r, c) + 50)
    b[0xC100:0xC102] = b"\x12\x34"
    out = mf.compare(img, bytes(b), res)
    regions = out["regions"]
    hit = [g for g in regions if g["start"] <= MAP_U16 + 28 < g["end"]]
    assert hit and at(res, MAP_U16).id in hit[0]["candidates"]
    single = [g for g in regions if g["start"] <= 0xC100 < g["end"]]
    assert single and single[0]["proposal"]["kind"] == "waarde"


def test_compare_refuses_different_sizes(img):
    with pytest.raises(mf.MapFindError):
        mf.compare(img, img[:-2])


def _edge_image() -> bytes:
    """Audit 2026-12-16 (edge.py): an all-negative s16 LE axis, and a smooth 6 x 8 u16 BE block without any axis."""
    img = bytearray(random.Random(3).randbytes(0x8000))
    img[0x4000:0x5000] = b"\xff" * 0x1000
    img[0x2000:0x2010] = struct.pack("<8h", -40, -35, -30, -25, -20, -15, -10, -5)
    img[0x2010:0x2020] = struct.pack("<8h", *[100 + 3 * i for i in range(8)])
    img[0x3000:0x3060] = b"".join(struct.pack(">H", 1000 + 20 * r + 7 * c) for r in range(6) for c in range(8))
    return bytes(img)


def test_all_negative_s16_axis_is_found_as_s16_at_its_own_address():
    r = mf.scan(_edge_image())
    hits = [c for c in r.candidates if c.x_axis and c.x_axis.address == 0x2000]
    assert hits, [(hex(c.address), c.kind) for c in r.candidates if 0x1F00 < c.address < 0x2100]
    c = hits[0]
    assert (c.kind, c.dtype, c.big_endian, c.address) == ("1d", "s16", False, 0x2010)
    assert c.x_axis.values == [-40, -35, -30, -25, -20, -15, -10, -5]
    assert not [x for x in r.candidates if 0x1FF0 <= x.address < 0x2020 and x.address % 2]      # no odd-address ghost


def test_table_without_axes_is_a_low_candidate_and_data_rows_are_not_axes():
    r = mf.scan(_edge_image())
    near = [c for c in r.candidates if c.span[0] < 0x3060 and 0x3000 < c.span[1]]
    assert len(near) == 1, [(hex(c.address), c.kind, c.confidence) for c in near]
    c = near[0]
    assert (c.kind, c.address, c.rows, c.cols, c.dtype, c.big_endian) == ("2d", 0x3000, 6, 8, "u16", True)
    assert c.x_axis is None and c.y_axis is None and c.confidence == "laag"
    assert any("Geen as" in t for t in c.reasons)


def test_data_row_taken_for_an_axis_and_odd_addresses_are_downgraded():
    data = _edge_image()
    xa = mf.FoundAxis(0x3000, 8, "u16", True, [1000 + 7 * i for i in range(8)])
    assert mf._axis_is_data(data, 0x3010, 1, 8, "u16", True, False, xa, None) is True
    rpm = mf.FoundAxis(0x3000, 8, "u16", True, [800, 1200, 1600, 2000, 2800, 3600, 4800, 6400])
    assert mf._axis_is_data(data, 0x3010, 1, 8, "u16", True, False, rpm, None) is False
    c = mf._make("1d", 0x3011, 1, 8, (1.0, "u16", False, 2), True, rpm, None, 1.0, 0, data)
    assert c.confidence == "laag" and any("Oneven adres" in t for t in c.reasons)
