"""Logs (channels, CSV, delete, .msl/.mlg), histogram, active cell and the lambda correction."""
import struct

import pytest

from autocan.tabletools import logtools, mapdata
from autocan.tune.logimport import parse_csv, save_import
from autocan.tune.scaling import ScaleError, compile_formula

from .conftest import B


def add_log(env, rows=60, name="rit", extra=None):
    cols = {"rpm": 2000, "load": 40, "coolant": 90, "lambda_meas": 1.1, "lambda_cmd": 1.0, "speed": 50}
    cols.update(extra or {})
    head = "time,rpm,load %,coolant (C),lambda_meas,lambda_cmd,speed (km/h)\n"
    body = "".join(f"{i / 10},{cols['rpm']},{cols['load']},{cols['coolant']},{cols['lambda_meas']},{cols['lambda_cmd']},"
                   f"{cols['speed']}\n" for i in range(rows))
    res = parse_csv(head + body, mapping={"load %": "load", "lambda_meas": "lambda_meas", "lambda_cmd": "lambda_cmd"})
    return save_import(res, name=name, home=env.mgr.home)["id"]


def test_formula_is_parsed_never_executed():
    f = compile_formula("max(rpm, 1000) * load / 100 + abs(-1)", ["rpm", "load"])
    assert f({"rpm": 2000, "load": 50}) == 1001 and f({"rpm": None, "load": 50}) is None
    assert compile_formula("1 / (load - 50)", ["load"])({"load": 50}) is None
    for bad in ("__import__('os')", "rpm.real", "open(1)", "unknown + 1", "rpm; 1"):
        with pytest.raises(ScaleError):
            compile_formula(bad, ["rpm"])


async def test_channels_data_csv_and_delete(env):
    log = add_log(env)
    await env.ok("POST", "/channels", json={"name": "kmh2", "expr": "speed * 2", "unit": "km/u"})
    await env.ok("POST", "/channels", json={"name": "kmh4", "expr": "kmh2 * 2"})
    await env.ok("POST", "/channels", json={"name": "weg", "expr": "ontbreekt + 1"})
    await env.refused("POST", "/channels", json={"name": "x", "expr": "rpm +"})
    d = await env.ok("GET", f"/logs/{log}/data?columns=rpm,kmh4&where=rpm>100&from=1&to=2")
    assert d["rows"][0] == [1.0, 2000, 200] and d["matched"] == 11 and d["uncalculated"][0]["name"] == "weg"
    csv = (await env.ok("GET", f"/logs/{log}/csv")).decode()
    assert csv.splitlines()[0].startswith("t (s),rpm") and "kmh2 (km/u)" in csv
    await env.ok("POST", "/channels", json={"name": "weg", "expr": ""})
    assert [c["name"] for c in (await env.ok("GET", "/channels"))["items"]] == ["kmh2", "kmh4"]
    await env.ok("DELETE", f"/logs/{log}")
    await env.refused("GET", f"/logs/{log}/data")
    r = await env.c.delete(f"{B}/logs/{log}")
    assert r.status == 404


def test_msl_text_log():
    got = logtools.parse_msl(b'"MS3 Format"\n"Capture Date: x"\nTime\tRPM\tCLT\ns\t\t\xb0F\n0.0\t900\t194\n0.1\t950\t194\n'
                             b"MARK 001\n0.2\t1000\t194\n")
    assert got["names"] == ["Time", "RPM", "CLT"] and len(got["rows"]) == 3 and got["notes"][0][0] == pytest.approx(0.2)
    assert got["notes"][0][1] == "001"


def mlg(records, version=2, mark_after=1, corrupt=None):
    """A file following the public MLVLG version 2 layout, built here."""
    def field(kind, name, unit, scale=1.0, shift=0.0):
        return (struct.pack(">B34s10sB", kind, name.encode(), unit.encode(), 0) + struct.pack(">ff", scale, shift)
                + struct.pack(">b34s", 0, b""))
    fields = field(2, "RPM", "rpm") + field(2, "CLT", "F", 0.1) + field(1, "Adv", "deg", 0.5, 2.0)
    begin = 24 + len(fields)
    out = bytearray(b"MLVLG\0" + struct.pack(">HIIIHH", version, 0, 0, begin, 5, 3) + fields)
    for i, (rpm, clt, adv) in enumerate(records):
        rec = struct.pack(">HHb", rpm, clt, adv)
        crc = sum(rec) & 0xFF
        if corrupt == i:
            crc ^= 0xFF
        out += struct.pack(">BBH", 0, i & 255, (65000 + i * 1000) & 0xFFFF) + rec + bytes([crc])
        if i == mark_after:
            out += struct.pack(">BBH50s", 1, i, (65000 + i * 1000) & 0xFFFF, b"schakelen")
    return bytes(out)


RECS = [(900, 1940, 10), (1000, 1940, 12), (1100, 1940, 14), (1200, 1940, 16)]


def test_mlg_binary_log():
    got = logtools.parse_mlg(mlg(RECS, corrupt=2))
    assert got["broken"] == 1 and [r[1] for r in got["rows"]] == ["900.00", "1000.00", "1200.00"]
    assert got["rows"][0][2] == "194.00" and got["rows"][0][3] == "6.00"           # (raw + transform) * scale
    assert float(got["rows"][1][0]) == pytest.approx(0.01)                        # 10 us steps, past the 16 bit wrap
    assert got["notes"] == [(pytest.approx(0.01), "schakelen")]
    with pytest.raises(Exception, match="versie 1"):
        logtools.parse_mlg(mlg(RECS, version=1))
    with pytest.raises(Exception, match="beschadigd"):
        logtools.parse_mlg(mlg(RECS)[:100])


async def test_import_route(env):
    from aiohttp import FormData
    form = FormData()
    form.add_field("file", mlg(RECS), filename="rit.mlg")
    res = await env.ok("POST", "/logs/import", data=form)
    d = await env.ok("GET", f"/logs/{res['id']}/data")
    assert res["rows"] == 4 and "rpm" in d["columns"] and d["annotations"][0]["text"] == "schakelen"


def test_nearest_cell():
    axis = [1000, 2000, 3000]
    assert [mapdata.nearest(axis, v) for v in (400, 500, 1499, 1501, 3499, 3600)] == [None, 0, 0, 1, 2, None]
    assert mapdata.nearest(axis[::-1], 1000) == 2 and mapdata.nearest([5], 99) == 0


async def test_histogram_in_table_axes(env):
    img, d, log = env.add_image(), env.add_def(), add_log(env)
    h = await env.ok("POST", "/histogram", json={"log": log, "image": img, "def": d, "table": "Brandstof hoofd",
                                                "x": "rpm", "y": "load", "z": "lambda_meas"})
    assert h["x"] == [1000, 2000, 3000, 4000] and h["count"][1][1] == 60 and h["mean"][1][1] == 1.1 and h["used"] == 60
    none = await env.ok("POST", "/histogram", json={"log": log, "xs": [1000, 2000], "x": "rpm", "z": "speed",
                                                   "where": "speed>60"})
    assert none["used"] == 0 and none["mean"] == [[None, None]]


async def test_lambda_correction_proposal(env):
    img, d, log = env.add_image(), env.add_def(), add_log(env)
    body = {"log": log, "image": img, "def": d, "table": "Brandstof hoofd", "x": "rpm", "y": "load",
            "measured": "lambda_meas", "target": "lambda_cmd", "max_pct": 8}
    before = len(env.mgr.store.list())
    res = await env.ok("POST", "/correction", json=body)
    # 10 % lean, limited to 8 %; value of cell (1,1) is 60.0
    assert res["edits"] == [{"table": "Brandstof hoofd", "row": 1, "col": 1, "value": pytest.approx(64.8),
                             "reason": res["edits"][0]["reason"]}]
    assert res["limited"] == 1 and res["count"][1][1] == 59 and len(env.mgr.store.list()) == before
    assert (await env.ok("POST", "/correction", json={**body, "min_hits": 100}))["edits"] == []
    cold = await env.ok("POST", "/correction", json={**body, "warm_c": 95})
    assert cold["edits"] == [] and cold["rejected"]["cold"] == 60
    moving = add_log(env, name="trap", extra={"rpm": 2000})
    assert "verboden" in await env.refused("POST", "/correction", json={**body, "table": "EGR doel", "log": moving})
    await env.refused("POST", "/correction", json={**body, "max_pct": 60})
