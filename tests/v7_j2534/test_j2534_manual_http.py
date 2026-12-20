"""v7 fix: a manual J2534 library path runs native code when loaded, so /api/connect accepts it only from the human in the
app (UI token), never from an agent, MCP or a script."""
import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_TOKEN_KEY, make_app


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


BODY = {"kind": "j2534", "address": "", "options": {"library": "/tmp/x.dylib", "manual_library": True}}


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer abc"}])
async def test_manual_library_refused_without_ui_token(client, headers):
    r = await client.post("/api/connect", json=BODY, headers=headers)
    assert r.status == 403, await r.text()


async def test_manual_library_refused_for_agent_even_with_ui_token(client):
    h = {"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY], "Authorization": "Bearer abc"}
    r = await client.post("/api/connect", json=BODY, headers=h)
    assert r.status == 403


async def test_human_gets_past_the_fence(client):
    h = {"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY]}
    r = await client.post("/api/connect", json=BODY, headers=h)
    assert r.status != 403, await r.text()      # the file does not exist: a normal Dutch error, not the human fence
