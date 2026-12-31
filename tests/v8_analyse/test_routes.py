"""The /api/v8/analyse routes end to end: import, open, views, DBC save, and that agents cannot change anything."""
import asyncio

import pytest
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_TOKEN_KEY, make_app

P = "/api/v8/analyse/"


@pytest.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        c.ui = {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": f"http://127.0.0.1:{c.port}"}
        yield c


async def post(c, path, body):
    res = await c.post(P + path, json=body, headers=c.ui)
    return res.status, await res.json()


async def test_import_open_view_and_compare(client):
    form = FormData()
    form.add_field("file", b"ID,D0,D1\n100,01,02\n100,03,02\n7E0,02,3E\n", filename="rit van jan.csv")
    res = await client.post(P + "import", data=form, headers=client.ui)
    assert res.status == 200
    name = (await res.json())["name"]
    assert name == "import-rit_van_jan.jsonl"
    items = (await (await client.get("/api/recordings")).json())["items"]
    assert items[0]["name"] == name and items[0]["frames"] == 3
    res = await client.get(P + f"rec/{name}/table")
    assert res.status == 400, "not opened yet"
    status, job = await post(client, "open", {"name": name})
    assert status == 200
    for _ in range(100):
        job = await (await client.get(P + "open", params={"name": name})).json()
        if job["state"] == "ready":
            break
        await asyncio.sleep(0.02)
    table = await (await client.get(P + f"rec/{name}/table")).json()
    assert table["total"] == 2 and table["frames"] == 3
    assert (await (await client.get(P + f"rec/{name}/at?t=1")).json())["rows"][0]["d"] == "0302"
    status, series = await post(client, f"rec/{name}/series", {"specs": [{"id": 0x100, "start": 0, "length": 8, "order": "little"}]})
    assert series["series"][0]["v"] == [1, 3]
    status, found = await post(client, f"rec/{name}/search", {"widths": [8], "orders": ["little"], "criterion": "equals", "value": 3})
    assert status == 200 and found["hits"][0]["id"] == 0x100
    status, cmp = await post(client, "compare", {"a": {"name": name}, "b": {"name": name}})
    assert status == 200 and cmp["rows"] == [] and cmp["same"] == 2
    talk = await (await client.get(P + f"rec/{name}/talks")).json()
    assert talk["total"] == 0 or talk["messages"][0]["sid"] == 0x3E
    for bad in ({"specs": "x"}, {"specs": [{"id": 0x100, "start": 900, "length": 8}]}):
        assert (await post(client, f"rec/{name}/series", bad))[0] == 400
    assert (await client.get(P + "rec/..%2Fx.jsonl/table")).status in (400, 404)


async def test_dbc_save_loads_it_and_never_overwrites_a_shipped_file(client):
    model = {"name": "obd2_responses", "messages": [{"id": 0x123, "x": False, "name": "MINE", "length": 8, "signals": [
        {"name": "A", "start": 0, "length": 8, "order": "little", "signed": False, "factor": 1, "offset": 0}]}]}
    status, checked = await post(client, "dbc/check", {"model": model})
    assert status == 200 and not checked["errors"] and "BO_ 291 MINE" in checked["text"]
    status, saved = await post(client, "dbc/save", {"model": model})
    assert status == 200 and saved["file"] == "obd2_responses_eigen"
    loaded = (await (await client.get("/api/dbc")).json())["loaded"]
    assert loaded[0]["name"] == "obd2_responses_eigen"
    got = await (await client.get(P + "dbc", params={"name": "obd2_responses_eigen"})).json()
    assert got["model"]["messages"][0]["signals"][0]["name"] == "A"
    model["messages"][0]["signals"][0]["factor"] = 0
    assert (await post(client, "dbc/save", {"model": model}))[0] == 400


async def test_changing_requests_need_the_app_itself(client):
    for path in ("replay", "open", "compare", "talks", "dbc/check", "dbc/save", "rec/x.jsonl/series"):
        res = await client.post(P + path, json={})
        assert res.status == 403, path
        res = await client.post(P + path, json={}, headers={**client.ui, "Authorization": "Bearer x"})
        assert res.status in (401, 403), path
    assert (await client.delete(P + "talks")).status == 403
    assert (await client.post(P + "import", data=b"x")).status == 403
    assert (await (await client.get(P + "replay")).json()) == {"active": False}
    assert (await post(client, "replay", {"action": "pause"}))[0] == 400


async def test_live_talks(client):
    from autocan.core.model import CanFrame
    from autocan.server.app import SESSION_KEY
    agg = client.server.app[SESSION_KEY].agg
    agg.on_frame(CanFrame(0x7E0, bytes.fromhex("023E00"), 1.0))
    agg.on_frame(CanFrame(0x123, bytes.fromhex("023E00"), 1.0))
    res = await (await client.get(P + "talks")).json()
    assert [m["id"] for m in res["messages"]] == [0x7E0]
    assert (await client.delete(P + "talks", headers=client.ui)).status == 200
    assert (await (await client.get(P + "talks")).json())["messages"] == []
