"""Decoded signals of a recording: CSV, log of Tunen, formulas, two signals against each other, and the checksum of a message."""
import json
import random

import pytest
from aiohttp import FormData

from autocan.v9.files import align, crcfind

from .conftest import KMH, RPM, TABLE, TEMP

R = "/api/v8/analyse/rec/rit.jsonl/"
F = "/api/v9/files/"


async def view(c, what, body, status=200):
    r = await c.post(R + what, json=body, headers=c.ui)
    assert r.status == status, await r.text()
    return await r.json()


# ---- f1 ------------------------------------------------------------------------------------------------------------------------
async def test_csv_side_by_side_and_one_row_per_measurement(opened):
    q = {"specs": json.dumps([RPM, TEMP]), "step": "0.5", "t0": "0", "t1": "10"}
    r = await opened.get(F + "rec/rit.jsonl/signals.csv", params=q)
    lines = (await r.text()).splitlines()
    assert r.status == 200 and "attachment" in r.headers["Content-Disposition"]
    assert lines[0] == "time (s),101 7|16,200 0|8" and len(lines) == 22
    at5 = lines[11].split(",")
    assert float(at5[0]) == 5 and float(at5[1]) == pytest.approx(2500 + 1500 * 0.9957, abs=6) and float(at5[2]) == 22
    r = await opened.get(F + "rec/rit.jsonl/signals.csv", params={**q, "layout": "long", "sheet": "1"})
    text = await r.text()
    body = text.lstrip("\ufeff").splitlines()
    assert int(r.headers["X-Rows"]) == len(body) - 1 == 1001 + 100 and ";" in body[0] and "," in body[5].split(";")[0]


async def test_csv_has_the_formula_lines_too(opened):
    total = {"formula": "A / 10 + B", "label": "som", "unit": "x"}
    r = await opened.get(F + "rec/rit.jsonl/signals.csv", params={"specs": json.dumps([RPM, KMH, total]), "step": "1"})
    rows = [x.split(",") for x in (await r.text()).splitlines()]
    assert rows[0][3] == "som (x)" and float(rows[9][3]) == pytest.approx(float(rows[9][1]) / 10 + float(rows[9][2]), abs=0.001)


async def test_everything_the_loaded_descriptions_know(opened):
    dbc = 'VERSION ""\nBU_: X\nBO_ 257 MOTOR: 8 X\n SG_ TOEREN : 7|16@0+ (0.25,0) [0|8000] "rpm" X\n'
    r = await opened.get(F + "rec/rit.jsonl/signals.csv?specs=all")
    assert r.status == 400                                       # nothing loaded knows these messages
    form = FormData()
    form.add_field("file", dbc.encode(), filename="motor.dbc")
    r = await opened.post("/api/dbc/load", data=form, headers=opened.ui)
    assert r.status == 200, await r.text()
    r = await opened.get(F + "rec/rit.jsonl/signals.csv?specs=all&step=1")
    assert r.status == 200 and "TOEREN" in (await r.text()).splitlines()[0]


async def test_signals_become_a_log(opened):
    r = await opened.post(F + "rec/rit.jsonl/log", json={"specs": [RPM, KMH], "step": 0.1}, headers=opened.ui)
    assert r.status == 200, await r.text()
    got = await r.json()
    item = next(x for x in (await (await opened.get("/api/tune/logs")).json())["items"] if x["id"] == got["id"])
    assert item["duration_s"] == pytest.approx(29.9, abs=0.1) and item["name"] == "rit"
    r = await opened.post(F + "rec/rit.jsonl/log", json={"specs": [RPM]})
    assert r.status == 403                                       # a log is made by the person, not by a page from elsewhere


# ---- f2 ------------------------------------------------------------------------------------------------------------------------
async def test_formula_line(opened):
    got = await view(opened, "series", {"specs": [RPM, KMH, {"formula": "A * B / 1000", "label": "product", "unit": "k"}], "points": 2000})
    a, b, c = got["series"]
    assert c["label"] == "product" and c["unit"] == "k" and c["id"] is None
    i = c["t"].index(a["t"][40]) if a["t"][40] in c["t"] else None
    assert i is None or c["v"][i] == pytest.approx(a["v"][40] * b["v"][b["t"].index(a["t"][40])] / 1000, rel=0.01)
    assert max(c["v"]) == pytest.approx(4000 * 120 / 1000, rel=0.01)


@pytest.mark.parametrize("formula", ["__import__('os')", "A.__class__", "D * 2", "5", "A +", "A" * 5000])
async def test_formula_is_no_code(opened, formula):
    err = await view(opened, "series", {"specs": [RPM, {"formula": formula}]}, 400)
    assert err["error"]


async def test_two_lines_against_each_other(opened):
    got = await view(opened, "xy", {"specs": [RPM, KMH], "a": 0, "b": 1})
    assert got["x"]["label"] == "7|16" and got["total"] == 3000 and len(got["points"]) <= 4000
    for x, y in got["points"][::100]:
        assert (x - 2500) / 1500 == pytest.approx((y - 80) / 40, abs=0.002)
    assert len(got["rows"]) == 12 and sum(r["n"] for r in got["rows"]) == 3000
    means = [r["mean"] for r in got["rows"]]
    assert means == sorted(means)
    gear = {"id": 0x101, "start": 40, "length": 8, "order": "little", "key": "A"}
    rows = (await view(opened, "xy", {"specs": [gear, KMH], "a": 0, "b": 1}))["rows"]
    assert [r["from"] for r in rows] == [0, 1, 2, 3, 4, 5]       # a switch gives one row per position
    await view(opened, "xy", {"specs": [RPM], "a": 0, "b": 4}, 400)


def test_a_slow_signal_holds_its_value_but_not_for_ever():
    t = [0.0, 1.0, 2.0, 10.0]
    assert align.onto([0.5, 2.5, 9.0, 10.0], t, [1, 2, 3, 4]) == [1, 3, None, 4]


# ---- f9 ------------------------------------------------------------------------------------------------------------------------
async def test_checksum_of_a_message_in_a_recording(opened):
    got = await view(opened, "crc", {"id": 0x101, "x": False, "bus": 0})
    hit = got["found"][0]
    assert (hit["byte"], hit["poly"], hit["covers"], hit["extra"], hit["sure"]) == (7, 0x2F, "all", [0x5A], True) and len(got["found"]) == 1


def payloads(make, n=600, size=8):
    rnd = random.Random(2)
    return [make(i, bytearray(rnd.randbytes(size))) for i in range(n)]


def slow_crc8(poly, data, init=0):
    """Bit by bit, apart from the code under test."""
    c = init
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c << 1 ^ poly) & 0xFF if c & 0x80 else c << 1 & 0xFF
    return c


def test_any_polynomial_and_a_start_value():
    def make(_i, p):
        p[0] = slow_crc8(0xD5, p[1:], init=0xFF)
        return bytes(p)
    hit = crcfind.find(payloads(make))["found"][0]
    assert hit["byte"] == 0 and hit["poly"] == 0xD5 and hit["sure"] and not hit["mirrored"]


def test_a_secret_number_per_counter_value():
    """AUTOSAR profile 2 and VW: a data id that depends on the counter goes into the CRC after the message."""
    ids = [17 * k % 251 for k in range(16)]

    def make(i, p):
        p[1] = p[1] & 0xF0 | i % 16
        p[0] = slow_crc8(0x2F, bytes(p[1:]) + bytes([ids[i % 16]]), init=0xFF) ^ 0xFF
        return bytes(p)
    hit = crcfind.find(payloads(make))["found"][0]
    assert hit["byte"] == 0 and hit["poly"] == 0x2F and hit["per_counter"] and len(hit["extra"]) == 16 and hit["tail"] == 1


def test_crc16_and_plain_xor():
    def sixteen(_i, p):
        c = 0xFFFF
        for b in p[:6]:
            c ^= b << 8
            for _ in range(8):
                c = (c << 1 ^ 0x1021) & 0xFFFF if c & 0x8000 else c << 1 & 0xFFFF
        p[6:8] = c.to_bytes(2, "little")
        return bytes(p)
    hit = crcfind.find(payloads(sixteen))["found"][0]
    assert (hit["byte"], hit["size"], hit["poly"], hit["order"]) == (6, 2, 0x1021, "little")

    def xor(_i, p):
        p[7] = 0
        for b in p[:7]:
            p[7] ^= b
        return bytes(p)
    hit = crcfind.find(payloads(xor))["found"][0]
    assert hit["name"] == "XOR" and hit["byte"] == 7 and hit["any_byte"]


def test_nothing_is_invented():
    assert crcfind.find(payloads(lambda _i, p: bytes(p)))["found"] == []
    assert crcfind.find([bytes(8)] * 500) == {"found": [], "reason": crcfind.find([bytes(8)] * 500)["reason"]}
    assert "weinig" in crcfind.find([bytes(8)] * 3)["reason"]
    rnd = random.Random(8)
    import hashlib
    key = rnd.randbytes(16)
    mac = payloads(lambda _i, p: bytes(p[:7]) + hashlib.sha256(key + bytes(p[:7])).digest()[:1])
    assert crcfind.find(mac)["found"] == [] and TABLE
