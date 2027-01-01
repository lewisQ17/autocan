import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app

V = "/api/v9/knowledge"


class App:
    def __init__(self, c):
        self.c, self.s = c, c.server.app[SESSION_KEY]
        self.h = {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": str(c.make_url("")).rstrip("/")}

    async def call(self, method, path, body=None, status=200, human=True, base=V, data=None):
        kw = {"data": data} if data is not None else {"json": body} if body is not None else {}
        r = await self.c.request(method, base + path, headers=self.h if human else {}, **kw)
        assert r.status == status, f"{method} {path}: {r.status} {await r.text()}"
        return await r.json()

    async def connect(self, **options):
        await self.s.connect({"kind": "simulator", "options": {"parked": True, **options}})


@pytest.fixture
async def app(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    monkeypatch.setenv("AUTOCAN_HOME", str(home))
    monkeypatch.setenv("AUTOCAN_DEV", "1")
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        yield App(c)
