"""v8 scripttools routes on the real app: human only for changes, the whole round per route."""
from __future__ import annotations

import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app

BASE = "/api/v8/scripttools"
TEXT = '''script "Route"
onthoud n = 3
bij knop "Druk"
  zet n = n + 1
  schrijf "rit" n
  publiceer teller = n

bij toets "x"
  stuur bericht 0x123 [1]

test "kort"
  verwacht 1 == 1 binnen 1s
'''


@pytest.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    (tmp_path / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        c.ui = {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": str(c.make_url("")).rstrip("/")}
        yield c


async def call(c, method, path, body=None, human=True, status=200):
    r = await c.request(method, path, json=body, headers=c.ui if human else {})
    text = await r.text()
    assert r.status == status, f"{method} {path}: {r.status} {text}"
    return (await r.json()) if r.content_type == "application/json" else text


async def test_round(client):
    sid = (await call(client, "POST", "/api/scripts", {"text": TEXT}))["id"]
    await call(client, "POST", f"/api/scripts/{sid}/enable", {})
    s = f"{BASE}/scripts/{sid}"
    await call(client, "POST", f"{s}/approve", {"hash": "x"}, human=False, status=403)
    await call(client, "POST", f"{BASE}/controls", {"id": sid, "kind": "knop", "name": "Druk"}, human=False, status=403)
    await call(client, "POST", f"{BASE}/console", {"line": "1"}, human=False, status=403)

    info = await call(client, "GET", f"/api/scripts/{sid}")
    assert info["sends"] and not info["approved"] and info["tests"] == ["kort"]
    await call(client, "POST", f"{s}/approve", {"hash": "0" * 64}, status=400)
    assert (await call(client, "POST", f"{s}/approve", {"hash": info["hash"]}))["approved"]
    assert not (await call(client, "DELETE", f"{s}/approve"))["approved"]

    assert [c["name"] for c in (await call(client, "GET", f"{BASE}/controls"))["items"]] == ["Druk"]
    await call(client, "POST", f"{BASE}/controls", {"id": sid, "kind": "knop", "name": "Druk"})
    await asyncio.sleep(0.4)
    assert (await call(client, "GET", f"{s}/values"))["kept"] == {"n": "4"}
    assert client.server.app[SESSION_KEY].bus.get("script.teller").value == 4
    assert [f["name"] for f in (await call(client, "GET", f"{s}/files"))["items"]] == ["rit.csv"]
    assert (await call(client, "GET", f"{s}/files/rit.csv")).strip().endswith(",4")
    await call(client, "GET", f"{s}/files/..%2F_state.json", status=404)
    await call(client, "DELETE", f"{s}/files")
    assert (await call(client, "POST", f"{s}/values/reset", {}))["kept"] == {"n": "3"}
    assert (await call(client, "POST", f"{s}/pause", {"on": True}))["paused"]

    await call(client, "POST", f"{s}/test", {"name": "kort"})
    await asyncio.sleep(0.5)
    report = await call(client, "GET", f"{s}/test")
    assert report["passed"] is True and report["results"][0]["ok"]

    assert await call(client, "POST", f"{BASE}/key", {"key": "x"}) == {"scripts": 1}
    client.server.app[SESSION_KEY].bus.publish("speed", 12.0, "km/h", "obd")
    assert (await call(client, "POST", f"{BASE}/console", {"line": "snelheid * 2"}))["value"] == "24"
    await call(client, "POST", f"{BASE}/console", {"line": 'melding "x"'}, status=400)
    await call(client, "POST", f"{BASE}/console", {"line": "onzin + 1"}, status=400)


async def test_debug(client):
    sess = client.server.app[SESSION_KEY]
    sid = (await call(client, "POST", "/api/scripts", {"text": 'elke 1s\n  zet a = 1\n  zet b = a + 1\n'}))["id"]
    for i in range(6):
        sess.bus.publish("speed", float(i), "km/h", "obd", t=1000.0 + i)
    first = await call(client, "POST", f"{BASE}/debug", {"id": sid, "breakpoints": []})
    assert first["line"] == 2 and not first["done"]
    step = await call(client, "POST", f"{BASE}/debug/step", {"action": "step"})
    assert step["line"] == 3 and step["variables"]["a"] == "1"
    end = await call(client, "POST", f"{BASE}/debug/step", {"action": "continue", "breakpoints": []})
    assert end["done"] and end["variables"]["b"] == "2"
    await call(client, "POST", f"{BASE}/debug/step", {"action": "step"}, status=400)
