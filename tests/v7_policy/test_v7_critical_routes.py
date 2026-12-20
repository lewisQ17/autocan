"""v7 fix: the HTTP doors for coding a drive-critical module exist, and only the human in the app (UI token, Origin) gets
through them. An agent (Authorization header), MCP (client marker) or a plain script gets 403 from the server fence."""
import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import CLIENT_HEADER, UI_TOKEN_KEY, critical_changes, make_app
from autocan.session.errors import BadRequest

PATHS = ("/api/coding/critical/plan", "/api/coding/critical/apply", "/api/coding/critical/restore")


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


def _origin(c):
    return f"http://{c.server.host}:{c.server.port}"


@pytest.mark.parametrize("path", PATHS)
async def test_agent_mcp_and_script_get_403(client, path):
    tok = client.server.app[UI_TOKEN_KEY]
    for h in ({}, {"Authorization": "Bearer x"}, {"X-AutoCAN-UI": tok, "Authorization": "Bearer x", "Origin": _origin(client)},
              {CLIENT_HEADER: "mcp"}, {"X-AutoCAN-UI": tok}):          # last: token but no Origin (not a browser)
        r = await client.post(path, json={"confirm": True, "critical_confirm": "Motor"}, headers=h)
        assert r.status == 403, (path, h, await r.text())


@pytest.mark.parametrize("path", PATHS)
async def test_human_passes_the_fence(client, path):
    h = {"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY], "Origin": _origin(client)}
    r = await client.post(path, json={"ecu": "x", "did": 0x0510, "changes": [{"index": 0, "value": 1}], "plan_id": "x",
                                      "backup_id": "x", "confirm": True, "critical_confirm": "Motor"}, headers=h)
    assert r.status not in (403, 404, 405) or "mens" not in (await r.text()), await r.text()
    assert r.status != 405


def test_value_hex_becomes_changes_from_position_zero():
    assert critical_changes({"value_hex": "01 0a"}) == [{"index": 0, "value": 1}, {"index": 1, "value": 10}]
    assert critical_changes({"changes": [{"index": 3, "value": 2}]}) == [{"index": 3, "value": 2}]
    for bad in ({"value_hex": "0"}, {"value_hex": "zz"}, {}):
        with pytest.raises(BadRequest):
            critical_changes(bad)
