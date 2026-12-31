from __future__ import annotations

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import make_app


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    (tmp_path / "home" / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    return tmp_path / "home"


@pytest.fixture
async def client(home):
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        yield c
