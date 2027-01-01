"""The real app with the built-in simulated Giulia; requests made the way the browser makes them."""
import asyncio
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app


class App:
    def __init__(self, client):
        self.c = client
        self.session = client.server.app[SESSION_KEY]
        self.ui = {"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY], "Origin": str(client.make_url("/")).rstrip("/")}

    async def call(self, method, path, body=None, status=200, headers=None):
        r = await self.c.request(method, path, json=body if method != "GET" else None, headers=self.ui if headers is None else headers)
        out = await r.json()
        assert r.status == status, (r.status, out)
        return out

    async def connect(self, **options):
        await self.call("POST", "/api/connect", {"kind": "simulator", "transport": "virtual", "address": "giulia", "options": options})
        return self.session.conn.adapter

    async def job(self, job, seconds=60):
        end = time.monotonic() + seconds
        while (j := self.session.job(job["id"]))["state"] == "running":
            assert time.monotonic() < end, j
            await asyncio.sleep(0.05)
        assert j["state"] == "done", j
        return j


@pytest.fixture
async def app(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("AUTOCAN_HOME", str(home))
    (home / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        yield App(c)
