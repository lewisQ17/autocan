"""What others learned, per car (service/knowledge.py): opt-in, checked again on arrival, information only."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_HEADER, UI_TOKEN_KEY, _UI_ONLY_V7, error_mw
from autocan.service import community as cm, knowledge as kn
from autocan.service.community import NotThere
from autocan.session.errors import BadRequest

UI = {UI_HEADER: "t-know", "Origin": "http://127.0.0.1"}
SCRIPT = b"when temp < 5\n"
CAR = {"make": "Alfa Romeo", "model": "Giulia", "years": ["2024"], "people": 2, "settings_did": "0x2F10",
       "modules": [{"name": "BCM", "address": "0x18DA40F1", "people": 2}], "functions": [{"what": "x", "ok": 1, "refused": 0, "failed": 0, "undone": 0}],
       "locks": [{"module": "", "address": "", "service": "0x27", "id": "", "level": "", "nrc": "33", "people": 1}]}
PART = {"what": "script", "name": "Stoelen", "about": "", "make": "", "model": "", "path": "script/algemeen-0011.script", "sha256": hashlib.sha256(SCRIPT).hexdigest()}


def cars(*c):
    return json.dumps({"schema": 1, "cars": list(c)}).encode()


@pytest.fixture
async def env(tmp_path):
    files = {"kennis/index.json": cars(CAR), "onderdelen/index.json": json.dumps({"schema": 1, "parts": [PART]}).encode(), "onderdelen/" + PART["path"]: SCRIPT}
    asked = []

    def get(url, limit):
        assert url.startswith(kn.ROOT_URL + "/")
        asked.append(url[len(kn.ROOT_URL) + 1:])
        if asked[-1] == "onderdelen/meer.json" and asked[-1] not in files:
            raise NotThere("weg")
        return files[asked[-1]]

    session = SimpleNamespace(home=tmp_path, vehicle={"ecus": [{"tx_id": 0x18DA10F1}]},
                              vehicles=SimpleNamespace(facts=lambda: SimpleNamespace(make="ALFA ROMEO", model="giulia")))
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = "t-know"
    kn.add_routes(app, session, get=get)
    async with TestClient(TestServer(app)) as c:
        yield SimpleNamespace(c=c, files=files, asked=asked, home=tmp_path, session=session)


P = "/api/v7/community/knowledge"


async def test_nothing_is_fetched_until_somebody_switches_it_on(env):
    assert _UI_ONLY_V7.match(P) and _UI_ONLY_V7.match(P + "/part")
    assert (await env.c.get(P)).status == 403 and (await env.c.post(f"{P}/fetch", json={})).status == 403
    assert (await env.c.post(f"{P}/fetch", json={}, headers=UI)).status == 403 and env.asked == []
    assert (await (await env.c.get(P, headers=UI)).json())["cars"] == []


async def test_fetch_finds_your_car_and_stays_after_a_restart(env):
    cm.Settings(env.home).set(True)
    d = (await (await env.c.post(f"{P}/fetch", json={}, headers=UI)).json())
    assert d["mine"] == 0 and d["cars"] == [CAR] and d["found"] == ["0x18DA10F1"] and d["parts"] == [PART]
    assert kn.Knowledge(env.session).view()["cars"] == [CAR]
    r = (await (await env.c.post(f"{P}/part", json={"path": PART["path"]}, headers=UI)).json())
    assert r["text"].encode() == SCRIPT and r["filename"] == "algemeen-0011.script"


async def test_a_part_with_another_checksum_or_outside_the_list_is_refused(env):
    cm.Settings(env.home).set(True)
    await env.c.post(f"{P}/fetch", json={}, headers=UI)
    env.files["onderdelen/" + PART["path"]] = b"iets anders"
    assert (await env.c.post(f"{P}/part", json={"path": PART["path"]}, headers=UI)).status == 400
    assert (await env.c.post(f"{P}/part", json={"path": "../recipes/index.json"}, headers=UI)).status == 404


async def test_a_bad_file_leaves_the_old_copy(env):
    cm.Settings(env.home).set(True)
    await env.c.post(f"{P}/fetch", json={}, headers=UI)
    env.files["kennis/index.json"] = b"{}"
    assert (await env.c.post(f"{P}/fetch", json={}, headers=UI)).status == 400
    assert kn.Knowledge(env.session).view()["cars"] == [CAR]


@pytest.mark.parametrize("change", [{"make": "<b>x</b>"}, {"model": ""}, {"people": -1}, {"people": True}, {"settings_did": "F190"}, {"years": ["x"]},
                                    {"modules": [{"name": "www.x.com", "address": "0x7E0", "people": 1}]}, {"modules": [{"name": "", "address": "7E0", "people": 1}]},
                                    {"functions": [{"what": "A B", "ok": 1, "refused": 0, "failed": 0, "undone": 0}]}, {"locks": [{"module": ""}]}, {"locks": ["x"]}])
def test_anything_out_of_form_is_refused(change):
    kn.parse_cars(cars(CAR))
    with pytest.raises(BadRequest):
        kn.parse_cars(cars({**CAR, **change}))


@pytest.mark.parametrize("change", [{"path": "script/../x.script"}, {"path": "method/x.py", "what": "method"}, {"what": "dbc"}, {"sha256": "x"}, {"name": 1}])
def test_a_part_list_out_of_form_is_refused(change):
    with pytest.raises(BadRequest):
        kn.parse_parts(json.dumps({"schema": 1, "parts": [{**PART, **change}]}).encode())


def test_what_is_published_now_is_readable():
    root = Path(__file__).resolve().parents[2] / "community"
    kn.parse_cars((root / kn.CARS_FILE).read_bytes())
    for p in kn.parse_parts((root / kn.PARTS_FILE).read_bytes()):
        assert hashlib.sha256((root / "onderdelen" / p["path"]).read_bytes()).hexdigest() == p["sha256"]
