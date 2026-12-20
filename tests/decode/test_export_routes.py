from __future__ import annotations

import json
from pathlib import Path

import cantools
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.core.model import AdapterError, Blocked, CanFrame
from autocan.decode import export
from autocan.decode.fingerprint import DbcCatalog
from autocan.decode.manager import DecodeManager
from autocan.decode.routes import add_routes
from autocan.session.errors import BadRequest, NotFound
from autocan.session.learned import LearnedStore
from autocan.session.signals import SignalBus


class FakeGuard:
    def is_critical_id(self, arb_id, bus):
        return False


MSG = {"bus": 0, "id": 0xFC, "x": False, "hz": 50.0, "name": "ENGINE_1", "category": "bekend", "dlc": 8, "frames": 10, "fields": [
    {"start": 7, "len": 14, "order": "big", "signed": False, "kind": "waarde", "value": 900, "scale": 1.0, "offset": 0.0, "unit": "rev/min",
     "meaning_nl": 'Toerental "x"', "confidence": 0.85, "matched_signal": None, "source": "dbc:fca_giorgio", "name": "ENGINE_RPM"},
    {"start": 35, "len": 4, "order": "big", "signed": False, "kind": "teller", "value": 3, "scale": 1.0, "offset": 0.0, "unit": "",
     "meaning_nl": None, "confidence": 0.9, "matched_signal": None, "source": "automatisch", "name": None},
    {"start": 40, "len": 8, "order": "big", "signed": False, "kind": "constant", "value": 0, "scale": 1.0, "offset": 0.0, "unit": "",
     "meaning_nl": None, "confidence": 0.9, "matched_signal": None, "source": "automatisch", "name": None},
]}
FOUND = {"bus": 1, "id": 0x18FF0001, "x": True, "hz": 10.0, "name": None, "category": "gevonden", "dlc": 8, "frames": 10, "fields": [
    {"start": 8, "len": 16, "order": "little", "signed": True, "kind": "waarde", "value": -3.5, "scale": 0.5, "offset": -40.0, "unit": "°C",
     "meaning_nl": None, "confidence": 0.6, "matched_signal": "coolant_temp", "source": "automatisch", "name": None},
    {"start": 8, "len": 1, "order": "little", "signed": False, "kind": "vlag", "value": 1, "scale": 1.0, "offset": 0.0, "unit": "",
     "meaning_nl": None, "confidence": 0.6, "matched_signal": None, "source": "automatisch", "name": None},
]}


def test_dbc_export_loads_in_cantools():
    text = export.to_dbc([MSG, FOUND])
    db = cantools.database.load_string(text, database_format="dbc", strict=False)
    engine = db.get_message_by_frame_id(0xFC)
    assert engine.name == "ENGINE_1" and {s.name for s in engine.signals} == {"ENGINE_RPM", "F35_4"}
    assert engine.get_signal_by_name("ENGINE_RPM").byte_order == "big_endian"
    other = db.get_message_by_frame_id(0x18FF0001)
    assert other.is_extended_frame
    s = other.get_signal_by_name("coolant_temp_8")
    assert s.is_signed and s.byte_order == "little_endian" and s.scale == 0.5 and s.offset == -40.0
    assert "zekerheid" in s.comment


def test_dbc_export_decodes_back_to_the_same_value():
    text = export.to_dbc([MSG])
    db = cantools.database.load_string(text, database_format="dbc", strict=False)
    data = bytes([0x03, 0x84 << 0, 0, 0, 0, 0, 0, 0])
    assert db.get_message_by_frame_id(0xFC).decode(data, decode_choices=False)["ENGINE_RPM"] == 0x0384 >> 2


def test_constants_stay_out_and_empty_messages_vanish():
    empty = {**MSG, "id": 0x1, "name": None, "fields": [MSG["fields"][2]]}
    text = export.to_dbc([empty])
    assert "BO_ 1 " not in text


def test_multiplexed_fields_are_left_out_of_flat_exports():
    mux = {**MSG, "fields": [{**MSG["fields"][0], "mux": True}]}
    assert "ENGINE_RPM" not in export.to_dbc([mux])
    assert export.to_obdb([mux])["commands"] == []


def test_same_id_on_two_buses_appears_once():
    twin = {**MSG, "bus": 1}
    assert export.to_dbc([MSG, twin]).count("BO_ 252 ") == 1


def test_obdb_style_json():
    out = export.to_obdb([MSG, FOUND])
    assert "geen geldig OBDb-bestand" in out["note_nl"]
    cmds = {c["hdr"]: c for c in out["commands"]}
    engine = cmds["0FC"]
    assert engine["freq"] == 0.02 and engine["broadcast"] is True and "cmd" not in engine
    rpm = engine["signals"][0]
    assert rpm["fmt"] == {"bix": 0, "len": 14, "mul": 1.0, "add": 0.0, "min": 0.0, "max": 16383.0, "unit": "rev/min"}
    little = cmds["18FF0001"]["signals"][0]["fmt"]
    assert little["sign"] is True and little["blsb"] is True
    json.dumps(out)


# ---- routes ------------------------------------------------------------------------------------
async def _body(r: web.Request) -> dict:
    if not r.can_read_body:
        return {}
    return await r.json()


def _ok(data):
    return web.json_response(data)


@web.middleware
async def errors(request, handler):
    try:
        return await handler(request)
    except BadRequest as e:
        return web.json_response({"error": str(e)}, status=400)
    except NotFound as e:
        return web.json_response({"error": str(e)}, status=404)
    except Blocked as e:
        return web.json_response({"error": str(e)}, status=403)
    except AdapterError as e:
        return web.json_response({"error": str(e)}, status=500)


class FakeSession:
    pass


async def client(tmp_path: Path):
    bus = SignalBus()
    guard = FakeGuard()
    s = FakeSession()
    s.decode = DecodeManager(bus, LearnedStore(tmp_path / "g.json", bus, guard), guard, catalog=DbcCatalog([]))
    app = web.Application(middlewares=[errors])
    add_routes(app, s, ok=_ok, body_json=_body)
    c = TestClient(TestServer(app))
    await c.start_server()
    return c, s.decode


async def test_routes_walkthrough(tmp_path):
    c, m = await client(tmp_path)
    try:
        r = await c.get("/api/decode/status")
        assert r.status == 200 and (await r.json())["running"] is False
        r = await c.post("/api/decode/start", json={})
        assert (await r.json())["running"] is True
        for i in range(200):
            m.on_frame(CanFrame(arb_id=0x123, data=bytes([0, i & 0xFF, 0, 0]), ts=1000.0 + i * 0.02))
        frames, m._pending = m._pending, []
        m._apply(m._engine.process(frames, None, None))
        msgs = await (await c.get("/api/decode/messages")).json()
        assert msgs["items"][0]["id"] == 0x123 and "category" in msgs["items"][0] and msgs["items"][0]["fields"]
        summary = await (await c.get("/api/decode/summary")).json()
        assert "berichten herkend" in summary["text"]
        assert (await c.get("/api/decode/changed?since=0")).status == 200
        assert (await c.get("/api/decode/changed?since=gisteren")).status == 400
        r = await c.post("/api/decode/label", json={"bus": 0, "id": 0x123, "start": 15, "len": 8, "name": "waarde"})
        assert r.status == 200 and (await r.json())["key"] == "geleerd.waarde"
        assert (await c.post("/api/decode/label", json={"bus": 0, "id": 0x999, "start": 0, "len": 8, "name": "x"})).status == 404
        r = await c.get("/api/decode/export.dbc")
        assert r.status == 200 and "attachment" in r.headers["Content-Disposition"]
        assert "BO_ 291 " in await r.text()
        r = await c.get("/api/decode/export.json")
        assert r.status == 200 and (await r.json())["commands"]
        r = await c.post("/api/decode/action", json={"bus": 0, "id": 0x123, "name": "weg", "window_s": 0.5})
        assert r.status == 403 and "teller" in (await r.json())["error"]       # a rolling counter can never become an action
        r = await c.post("/api/decode/stop", json={})
        assert (await r.json())["running"] is False
        r = await c.post("/api/decode/start", json={"reset": True})
        assert (await r.json())["frames"] == 0
        await m.close()
    finally:
        await c.close()


# ---- v3 fixer: the OBDb-style bix is right for Intel (little-endian) fields too ---------------------------------------
import pytest as _pytest
from autocan.vehicles.fmtdecode import decode_fmt


def _field(start, ln, order):
    return {"start": start, "len": ln, "order": order, "signed": False, "kind": "waarde", "value": 0, "scale": 1.0, "offset": 0.0,
            "unit": "", "meaning_nl": None, "confidence": 0.9, "matched_signal": None, "source": "automatisch", "name": None}


def _raw_of(data: bytes, start: int, ln: int, order: str) -> int:
    """The DBC reading of the same bits, computed independently of the exporter."""
    if order == "little":
        v = int.from_bytes(data, "little")
        return (v >> start) & ((1 << ln) - 1)
    bits = "".join(f"{b:08b}"[::-1] for b in data)        # DBC bit i = byte i//8, bit i%8 (LSB 0)
    out, pos = 0, start
    for _ in range(ln):
        out = out << 1 | int(bits[pos])
        pos = pos + 15 if pos % 8 == 0 else pos - 1      # sawtooth: next lower bit, hop to bit 7 of the next byte
    return out


@_pytest.mark.parametrize("start,ln,order,data", [
    (16, 8, "little", bytes([0, 0, 0x56, 0, 0, 0, 0, 0])),                 # one Intel byte
    (0, 16, "little", bytes([0x34, 0x12, 0, 0, 0, 0, 0, 0])),              # Intel 16 bit, byte aligned (blsb)
    (4, 4, "little", bytes([0xA0, 0, 0, 0, 0, 0, 0, 0])),                  # Intel nibble
    (11, 3, "little", bytes([0, 0b00101000, 0, 0, 0, 0, 0, 0])),           # Intel 3 bits inside one byte
    (23, 8, "big", bytes([0, 0, 0x56, 0, 0, 0, 0, 0])),
    (7, 16, "big", bytes([0x34, 0x12, 0, 0, 0, 0, 0, 0])),
])
def test_obdb_export_round_trips_through_our_own_decoder(start, ln, order, data):
    msg = {**MSG, "fields": [_field(start, ln, order)]}
    fmt = export.to_obdb([msg])["commands"][0]["signals"][0]["fmt"]
    got = decode_fmt(fmt, data)
    assert got.ok, (fmt, got)
    assert int(got.value) == _raw_of(data, start, ln, order), fmt
