import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app

G = "/api/v9/garage"


class App:
    def __init__(self, client):
        self.c, self.s = client, client.server.app[SESSION_KEY]
        self.h = {"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY], "Origin": str(client.make_url("")).rstrip("/")}

    async def __call__(self, method, path, body=None, status=200, raw=False, headers=None):
        r = await self.c.request(method, path if path.startswith("/") else f"{G}/{path}", json=body, headers=self.h if headers is None else headers)
        assert r.status == status, f"{method} {path}: {r.status} {await r.text()}"
        return await r.read() if raw else await r.json()

    async def scan(self):
        job = self.s.start_scan(False)
        for _ in range(300):
            await asyncio.sleep(0.05)
            if self.s.jobs.get(job["id"]).state != "running":
                break
        assert self.s.vehicle


@pytest.fixture
async def app(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    monkeypatch.setenv("AUTOCAN_HOME", str(home))
    monkeypatch.setenv("AUTOCAN_DEV", "1")
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        yield App(c)
