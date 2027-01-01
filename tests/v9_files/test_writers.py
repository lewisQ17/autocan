"""A2L and JSON map lists, and a loaded CAN description as KCD or SYM: written, read back, and nothing silently wrong."""
import json

import cantools
import pytest

from autocan.session.errors import BadRequest
from autocan.tabletools.routes import _EXT
from autocan.tune.defs import load_def
from autocan.tune.defs.export import EXPORT_FORMATS, export_def
from autocan.tune.defs._common import DefError
from autocan.v9.files import dbcwrite

AX = {"name": "Toerental", "unit": "rpm", "address": "0x80", "count": 4, "dtype": "u16", "scale": "X*0.25"}
AY = {"name": "Last", "unit": "%", "address": "0x90", "count": 3, "dtype": "u8", "scale": "X*0.5-10"}
DOC = {"format": "autocan-caldef", "version": 1, "name": "9 test", "image_size": 4096, "tables": [
    {"name": "Brandstof hoofd", "address": "0x100", "rows": 3, "cols": 4, "dtype": "u16", "scale": "X*0.1", "unit": "mg", "x_axis": AX, "y_axis": AY},
    {"name": "Kleine eindiaan", "address": "0x140", "rows": 3, "cols": 4, "dtype": "s16", "endian": "little", "scale": "X*0.01+5", "x_axis": AX, "y_axis": AY},
    {"name": "Lijn", "address": "0x200", "rows": 1, "cols": 4, "dtype": "s8", "scale": "X", "unit": "graden", "x_axis": AX},
    {"name": "Getal", "address": "0x220", "rows": 1, "cols": 1, "dtype": "f32", "scale": "X", "unit": "bar"}]}


def same(a, b):
    assert len(a.tables) == len(b.tables)
    for x in a.tables:
        y = next(t for t in b.tables if t.address + b.base_address == x.address + a.base_address)
        assert (x.rows, x.cols, x.dtype, x.big_endian, x.unit) == (y.rows, y.cols, y.dtype, y.big_endian, y.unit), x.name
        for s, t in [(x.scale, y.scale)] + [(p.scale, q.scale) for p, q in ((x.x_axis, y.x_axis), (x.y_axis, y.y_axis)) if p]:
            from autocan.tune.scaling import compile_scale
            for raw in (1, 7, 200):
                assert compile_scale(s).to_phys(raw) == pytest.approx(compile_scale(t).to_phys(raw)), (x.name, s, t)
        for p, q in ((x.x_axis, y.x_axis), (x.y_axis, y.y_axis)):
            assert (p is None) == (q is None)
            if p:
                assert (p.address + a.base_address, p.count, p.dtype, p.unit) == (q.address + b.base_address, q.count, q.dtype, q.unit)


@pytest.mark.parametrize("fmt", ["a2l", "mappack"])
def test_round_trip(fmt):
    src = load_def(json.dumps(DOC).encode(), "t.json")
    raw, skipped = export_def(src, fmt)
    assert skipped == [] and fmt in EXPORT_FORMATS and fmt in _EXT
    back = load_def(raw, f"t.{_EXT[fmt][0]}")
    same(src, back)
    names = {t.name for t in back.tables} | {t.description for t in back.tables}
    assert any("Brandstof hoofd" in n for n in names)


def test_names_stay_unique_and_a_curved_scale_survives_in_a2l():
    doc = {**DOC, "tables": [{"name": "Kaart (1)", "address": "0x100", "scale": "X", "dtype": "u8"}, {"name": "Kaart [1]", "address": "0x101", "scale": "X*X/10", "dtype": "u8"},
                             {"name": "2 \" ; /* x", "address": "0x102", "scale": "X", "dtype": "u8"}]}
    src = load_def(json.dumps(doc).encode(), "t.json")
    raw, skipped = export_def(src, "a2l")
    back = load_def(raw, "t.a2l")
    assert skipped == [] and len({t.name for t in back.tables}) == 3
    same(src, back)


def test_what_does_not_fit_is_named():
    doc = {**DOC, "tables": DOC["tables"][:1] + [{"name": "Krom", "address": "0x300", "cols": 4, "scale": "X*X", "dtype": "u8"},
                                                   {"name": "Vaste as", "address": "0x310", "rows": 1, "cols": 3, "dtype": "u8", "scale": "X",
                                                    "x_axis": {"name": "gang", "values": [1, 2, 3]}}]}
    src = load_def(json.dumps(doc).encode(), "t.json")
    raw, skipped = export_def(src, "mappack")
    assert skipped == ["Krom", "Vaste as"] and len(json.loads(raw)["maps"]) == 1
    assert export_def(src, "a2l")[1] == []
    only = load_def(json.dumps({**DOC, "tables": [doc["tables"][1]]}).encode(), "t.json")
    with pytest.raises(DefError):
        export_def(only, "mappack")


DBC = '''VERSION ""
BU_: X
BO_ 257 MOTOR: 8 X
 SG_ TOEREN : 7|16@0+ (0.25,0) [0|8000] "rpm" X
 SG_ TEMP : 16|8@1- (1,-40) [-40|215] "C" X
BO_ 2566834709 LANG: 8 X
 SG_ KEUZE M : 0|4@1+ (1,0) [0|15] "" X
 SG_ EEN m1 : 8|8@1+ (1,0) [0|255] "" X
 SG_ TWEE m2 : 8|16@1+ (0.5,0) [0|100] "V" X
VAL_ 257 TEMP 0 "koud" 1 "warm" ;
'''


@pytest.mark.parametrize("fmt", ["dbc", "kcd", "sym"])
def test_can_description_in_another_format(fmt):
    db = cantools.database.load_string(DBC, "dbc")
    raw, left = dbcwrite.write(db, fmt)
    back = cantools.database.load_string(raw.decode("utf-8" if fmt == "kcd" else "cp1252"), fmt)
    assert len(back.messages) + len(left) == 2 and "MOTOR" not in left
    data = bytes.fromhex("2ee0300000000000")
    assert back.get_message_by_frame_id(257).decode(data, decode_choices=False) == db.get_message_by_frame_id(257).decode(data, decode_choices=False)
    if not left:
        m = bytes.fromhex("0264000000000000")
        a, b = (next(x for x in d.messages if x.is_extended_frame).decode(m) for d in (db, back))
        assert a == b


async def test_can_description_route(client):
    from aiohttp import FormData
    form = FormData()
    form.add_field("file", DBC.encode(), filename="motor.dbc")
    assert (await client.post("/api/dbc/load", data=form, headers=client.ui)).status == 200
    r = await client.get("/api/v9/files/dbc?name=motor&fmt=kcd")
    assert r.status == 200 and b"NetworkDefinition" in await r.read() and r.headers["X-Left-Out"].isdigit()
    assert (await client.get("/api/v9/files/dbc?name=motor&fmt=exe")).status == 400
    assert (await client.get("/api/v9/files/dbc?name=niets&fmt=kcd")).status == 404
    with pytest.raises(BadRequest):
        dbcwrite.write(cantools.database.load_string(DBC, "dbc"), "x")
