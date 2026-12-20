"""Fixtures for the SERVER tests: isolated AUTOCAN_HOME and an aiohttp test client on the real app."""
from __future__ import annotations

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import make_app


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    # idle trip detection polls the car from connect on; these tests look at exactly what they asked for
    (tmp_path / "home" / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    return tmp_path / "home"


def ui_settings_put(c) -> None:
    """The browser UI sends its token with PUT /api/settings; these tests act as that UI."""
    from autocan.server.app import UI_TOKEN_KEY
    orig = c.put

    async def put(path, **kw):
        if str(path) == "/api/settings":
            kw["headers"] = {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], **(kw.get("headers") or {})}
        return await orig(path, **kw)
    c.put = put


@pytest.fixture
async def client(home):
    app = make_app()
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        ui_settings_put(c)
        yield c


