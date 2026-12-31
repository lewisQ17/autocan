"""The browser side: the pure logic in node, and the real screens in node against the running app with the simulator (no browser)."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from autocan.server.app import UI_TOKEN_KEY
from can_helpers import MIRROR, connect
from test_can_buffer_stats import CASES

HERE = Path(__file__).resolve().parent
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")


@pytest.fixture(scope="module")
def res() -> dict:
    r = subprocess.run([NODE, "--no-warnings", str(HERE / "can_units.mjs"), json.dumps(CASES)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_browser_and_server_read_a_filter_the_same_way(res):
    assert res["filter"] == [c[4] for c in CASES]
    assert res["bad"] == ["zz", "100-", None]


def test_hide_and_only_this(res):
    assert res["terms"] == ["3C0", "1:3C0", "100x"]
    assert res["hide"] == ["!3C0", "100-1FF, !180", "!3C0", "3C1", "!3C0"]


def test_notch_ignores_what_moves_by_itself_and_can_be_undone(res):
    first, moved, after, press, later = res["notch"]
    assert first["quiet"] and moved["chg"] == [1, 0] and not moved["quiet"]
    assert after["quiet"] and after["changed"] == "0000" and res["ignored"] == 3
    assert press["chg"][1] == 1 and not press["quiet"] and press["changed"] == "0001"
    assert later["quiet"] and later["chg"][1] == 1
    ignored, again = res["undone"]
    assert ignored == 0 and not again["quiet"]
    assert res["cancelled"] == [None, 0]


def test_silent_ids(res):
    assert res["silent"] == [False, True, False]                 # a message of every 10 s is not silent after 20 s


def test_pages_stay_bounded(res):
    assert res["join"] == [[1, 2, 3, 4], [2, 3, 4, 5], True, False, True]


def test_send_model(res):
    ok, big, odd, every, no_time, on, no_on, mod, bad_mod = res["api"]
    assert ok["row"]["can_id"] == MIRROR and ok["row"]["data"] == "0102" and ok["row"]["mode"] == "once"
    assert all("error" in x for x in (big, odd, no_time, no_on, bad_mod))
    assert every["row"]["every_ms"] == 20
    assert on["row"]["on"] == {"bus": 0, "id": 0x18DAF110, "extended": True} and on["row"]["delay_ms"] == 5
    assert mod["row"]["mods"] == [{"kind": "counter", "byte": 1, "low": 0, "bits": 4, "step": 1}]
    assert res["back"]["can_id"] == MIRROR and res["back"]["on"]["id"] == 0x3C1
    assert res["mux"] == [["M", "A", "C"], ["M", "B", "C"]]
    from autocan.can.sendlist import parse_row
    for x in (ok, every, on, mod):
        parse_row(x["row"])                                      # the server accepts what the screen makes
    assert res["play"] == [{"name": "x.jsonl", "ids": "3C0", "from_s": 1.5, "to_s": None, "bus": 1, "speed": 2}, True, True, True]


async def test_the_screens_work_against_the_real_app(client):
    await connect(client)
    base = str(client.make_url("/")).rstrip("/")
    p = await asyncio.create_subprocess_exec(NODE, "--no-warnings", str(HERE / "can_screen.mjs"), base, client.server.app[UI_TOKEN_KEY],
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), 90)
    except asyncio.TimeoutError:
        p.kill()
        raise
    assert p.returncode == 0, err.decode()[-3000:]
    got = json.loads(out.decode().strip().splitlines()[-1])
    assert not [s for s in got["steps"] if not s[1]], json.dumps([s for s in got["steps"] if not s[1]][:2], ensure_ascii=False)[:3000]
    assert not got["errors"], got["errors"][:3]
    assert len(got["steps"]) > 30
