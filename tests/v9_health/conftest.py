import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app

G = "/api/v9/health"


class App:
    def __init__(self, client):
        self.c, self.s = client, client.server.app[SESSION_KEY]
        self.h = {"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY], "Origin": str(client.make_url("")).rstrip("/")}

    async def __call__(self, method, path, body=None, status=200, raw=False, headers=None, data=None):
        r = await self.c.request(method, path if path.startswith("/") else f"{G}/{path}".rstrip("/"), **({"data": data} if data is not None else {"json": body}), headers=self.h if headers is None else headers)
        assert r.status == status, f"{method} {path}: {r.status} {await r.text()}"
        return await r.read() if raw else await r.json()

    async def scan(self):
        job = self.s.start_scan(False)
        for _ in range(300):
            await asyncio.sleep(0.05)
            if self.s.jobs.get(job["id"]).state != "running":
                break
        assert self.s.vehicle


    async def connect(self, car, model=None, scan=True, **options):
        await self.s.connect({"kind": "simulator", "options": {"car": car, "broadcast": False, **options}})
        if scan:
            await self.scan()
        if model:
            self.s.vehicles.set_choice(model)

    @property
    def car(self):
        return self.s.conn.adapter.car

    async def job(self, path, body=None):
        """Start a measurement and wait for it: (the job, the view after it)."""
        j = await self("POST", path, body or {})
        for _ in range(900):
            await asyncio.sleep(0.05)
            if self.s.jobs.get(j["id"]).state != "running":
                break
        return self.s.jobs.get(j["id"]), await self("GET", "")


@pytest.fixture
async def app(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    monkeypatch.setenv("AUTOCAN_HOME", str(home))
    monkeypatch.setenv("AUTOCAN_DEV", "1")
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        yield App(c)
