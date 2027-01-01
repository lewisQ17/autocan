import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app

P = "/api/v9/program"


class App:
    def __init__(self, client):
        self.c, self.s = client, client.server.app[SESSION_KEY]
        self.h = {"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY], "Origin": str(client.make_url("")).rstrip("/")}

    async def __call__(self, method, path, body=None, status=200, raw=False, headers=None, data=None):
        r = await self.c.request(method, path if path.startswith("/") else f"{P}/{path}", json=body, data=data, headers=self.h if headers is None else headers)
        assert r.status == status, f"{method} {path}: {r.status} {await r.text()}"
        return await r.read() if raw else await r.json()

    async def job(self, job):
        for _ in range(400):
            j = self.s.jobs.get(job["id"])
            if j.state != "running":
                assert j.state == "done", j.error
                return j.result
            await asyncio.sleep(0.02)
        raise AssertionError("taak duurt te lang")


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    monkeypatch.setenv("AUTOCAN_HOME", str(home))
    monkeypatch.setenv("AUTOCAN_DEV", "1")
    return home


@pytest.fixture
async def app(home):
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        yield App(c)
