"""Hex view, definition editor, writers/CSV reader, identification, names and versions."""
import json
import struct

import pytest

from autocan.tabletools import hexview, identify
from autocan.tune.defs import load_def
from autocan.tune.defs.export import export_def
from autocan.tune.policy import classify
from autocan.tune.tables import read_table
from autocan.tune.model import CalImage

from .conftest import B, DEF, SIZE, image


def test_views_and_byte_orders():
    data = bytes([0x01, 0x02, 0xFF, 0xFE]) + struct.pack(">f", 1.5)
    assert hexview.values_at(data, 0, 2, "u8", True) == [1, 2]
    assert hexview.values_at(data, 2, 1, "i8", True) == [-1]
    assert hexview.values_at(data, 0, 1, "u16", True) == [0x0102]
    assert hexview.values_at(data, 0, 1, "u16", False) == [0x0201]
    assert hexview.values_at(data, 0, 1, "u32", True) == [0x0102FFFE]
    assert hexview.values_at(data, 4, 1, "float", True) == [1.5]
    assert hexview.values_at(struct.pack(">f", float("nan")), 0, 1, "f32", True) == [None]


def test_next_difference_wraps():
    a, b = bytes(10000), bytearray(10000)
    b[9000] = 1
    assert hexview.next_difference(a, bytes(b), 0) == 9000
    assert hexview.next_difference(a, bytes(b), 9001) == 9000
    assert hexview.next_difference(a, a, 0) is None


async def test_hex_routes(env):
    one, two = env.add_image(), env.add_image(image(delta=1), "ander")
    p = await env.ok("GET", f"/hex?image={one}&offset=0x100&length=4&view=u16&other={two}")
    assert p["values"] == [500, 520] and p["diff"] == [1, 3] and p["size"] == SIZE
    o = await env.ok("GET", f"/hex/overview?image={one}&view=u8&buckets=16&other={two}")
    assert len(o["min"]) == 16 and o["changed"][1] is True and o["changed"][8] is False
    assert (await env.ok("GET", f"/hex/next?image={one}&other={two}&after=0"))["offset"] == 0x101
    await env.refused("GET", f"/hex?image={one}&offset=999999")


def _same_tables(a, b, base_a=0, base_b=0):
    assert [t.name for t in a.tables] == [t.name for t in b.tables]
    img = CalImage(id="x", size=SIZE, source="import", data=image())
    for x, y in zip(a.tables, b.tables):
        assert (x.address + base_a, x.rows, x.cols, x.dtype, x.big_endian, x.scale, x.unit) == \
               (y.address + base_b, y.rows, y.cols, y.dtype, y.big_endian, y.scale, y.unit), x.name
        va, vb = read_table(img, x), read_table(img, y)
        assert (va.values, va.x, va.y) == (vb.values, vb.x, vb.y), x.name


@pytest.mark.parametrize("fmt,ext", [("xdf", "xdf"), ("romraider", "xml"), ("csv", "csv")])
def test_export_round_trip(fmt, ext):
    src = load_def(json.dumps(DEF).encode(), "t.json")
    data, skipped = export_def(src, fmt)
    assert skipped == []
    back = load_def(data, f"t.{ext}")
    assert back.fmt == fmt
    _same_tables(src, back)
    assert classify(back.tables[1])[1]          # EGR stays recognised after the trip


def test_csv_list_from_a_spreadsheet():
    d = load_def(b"name;address;rows;cols;type\nKaart A;0x100;3;4;u16\n", "lijst.csv")
    assert d.fmt == "csv" and d.tables[0].cols == 4 and d.tables[0].address == 0x100
    with pytest.raises(ValueError, match="Regel 2"):
        load_def(b"name,address\n,0x10\n", "x.csv")


def test_csv_export_does_not_start_a_spreadsheet_formula():
    doc = {**DEF, "tables": [{"name": "=cmd", "address": 0, "description": "+1"}]}
    data, _ = export_def(load_def(json.dumps(doc).encode()), "csv")
    assert b"'=cmd" in data and load_def(data).tables[0].name == "=cmd"


async def test_definition_editor(env):
    img = env.add_image()
    raw = {"name": "Nieuw", "address": "0x100", "rows": 3, "cols": 4, "dtype": "u16", "scale": "X*0.1", "unit": "mg"}
    pv = await env.ok("POST", "/defs/preview", json={"image": img, "table": raw})
    assert pv["values"][0][:2] == [50.0, 52.0]
    assert "buiten" in await env.refused("POST", "/defs/preview", json={"image": img, "table": {**raw, "address": SIZE - 4}})
    made = await env.ok("POST", "/defs/table", json={"image": img, "table": raw, "name": "Mijn"})
    assert made["id"] in (await env.ok("GET", "/defs"))["own"]
    changed = await env.ok("POST", "/defs/table", json={"image": img, "def": made["id"], "replace": "Nieuw",
                                                       "table": {**raw, "scale": "X"}})
    got = await env.ok("GET", f"/defs/{changed['id']}")
    assert got["own"] and got["tables"][0]["scale"] == "X"
    assert changed["id"] != made["id"] and made["id"] not in [d["id"] for d in env.mgr.list_defs()["items"]]
    await env.ok("DELETE", f"/defs/{changed['id']}")
    assert env.mgr.list_defs()["items"] == []


async def test_imported_definition_is_copied_not_changed_and_forbidden_stays_locked(env):
    img, d = env.add_image(), env.add_def()
    assert "kopie" in await env.refused("DELETE", f"/defs/{d}/table", json={"table": "EGR doel"})
    await env.refused("DELETE", f"/defs/{d}")
    assert d in [x["id"] for x in env.mgr.list_defs()["items"]]
    cp = await env.ok("POST", f"/defs/{d}/copy", json={})
    # renaming the forbidden table (or drawing a new one over its bytes) does not unlock it
    ren = await env.ok("POST", "/defs/table", json={"image": img, "def": cp["id"], "replace": "EGR doel",
                                                   "table": {"name": "Vulling", "address": "0x300", "cols": 4, "dtype": "u8"}})
    over = await env.ok("POST", "/defs/table", json={"image": img, "def": ren["id"],
                                                    "table": {"name": "Los", "address": "0x302", "dtype": "u8"}})
    tables = {t["name"]: t for t in (await env.ok("GET", f"/defs/{over['id']}"))["tables"]}
    assert tables["Vulling"]["forbidden"] and tables["Los"]["forbidden"]
    assert not tables["Brandstof hoofd"]["forbidden"]


async def test_agents_cannot_change_definitions(env):
    d = env.add_def()
    r = await env.c.post(f"{B}/defs/{d}/copy", json={}, headers={"Authorization": "Bearer x"})
    assert r.status == 403
    assert len(env.mgr.list_defs()["items"]) == 1


async def test_export_route_and_csv_import_through_the_store(env):
    d = env.add_def()
    r = await env.c.get(f"{B}/defs/{d}/export?fmt=csv")
    assert r.status == 200 and "attachment" in r.headers["Content-Disposition"]
    assert env.mgr.import_def(await r.read(), "weer.csv")["tables"] == 2


async def test_match_by_internal_id(env):
    data = bytearray(image())
    data[0x200:0x208] = b"CAL12345"
    img = env.add_image(bytes(data))
    env.add_def()
    hit = env.add_def({**DEF, "name": "juist", "ecu_match": {"internalidaddress": "200", "internalidstring": "CAL12345"}})
    env.add_def({**DEF, "name": "fout", "ecu_match": {"internalidaddress": "200", "internalidstring": "CAL99999"}})
    items = (await env.ok("GET", f"/match?image={img}"))["items"]
    assert [(i["def"], i["how"]) for i in items] == [(hit, "id")]
    assert identify.match_one(bytes(data), {"software": "CAL12345"}, None) == ("versie", "CAL12345")
    assert identify.match_one(bytes(data), {"software": "CAL12345"}, 8) is None


async def test_names_notes_and_version_tree(env):
    stock = env.add_image()
    from autocan.tune.model import EditSet
    child = env.mgr.store.save_edited(stock, EditSet(note="stap 1"), image(delta=1)).id
    d = env.add_def()
    await env.ok("PUT", f"/library/image/{child}", json={"name": "Stap 1", "note": "getest op de bank"})
    await env.ok("PUT", "/library/table", json={"def": d, "table": "Brandstof hoofd", "note": "opletten"})
    lib = await env.ok("GET", "/library")
    assert [(x["id"], x["depth"]) for x in lib["tree"]] == [(stock, 0), (child, 1)]
    assert lib["tree"][1]["name"] == "Stap 1" and lib["tables"][d]["Brandstof hoofd"] == "opletten"
    await env.refused("PUT", "/library/table", json={"def": d, "table": "bestaat niet", "note": "x"})
