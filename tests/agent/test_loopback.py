import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from autocan.agent.loopback import Loopback, error_from, expand
from autocan.core.model import AdapterError, AdapterTimeout, Blocked, Busy, NoData, NotConnected, Unsupported
from autocan.session.errors import BadRequest, NotFound


@pytest.mark.parametrize("status,payload,cls", [
    (403, {"error": "Nee.", "code": "blocked"}, Blocked), (400, {"error": "Fout.", "code": "bad_request"}, BadRequest),
    (409, {"error": "Geen.", "code": "not_connected"}, NotConnected), (409, {"error": "Druk.", "code": "busy"}, Busy),
    (422, {"error": "Kan niet.", "code": "unsupported"}, Unsupported), (504, {"error": "Traag.", "code": "timeout"}, AdapterTimeout),
    (504, {"error": "Stil.", "code": "no_data"}, NoData), (500, {"error": "Stuk.", "code": "internal"}, AdapterError),
    (404, {"error": "Niet gevonden.", "code": "bad_request"}, NotFound), (502, "geen json", AdapterError),
])
def test_error_mapping(status, payload, cls):
    e = error_from(status, payload)
    assert type(e) is cls and str(e)


def test_expand_quotes_values():
    assert expand("/api/x/{id}/y", {"id": "a b/c"}, ("id",)) == "/api/x/a%20b%2Fc/y"


@pytest.fixture
async def server():
    app = web.Application()
    seen = {}

    async def echo(r):
        seen["headers"] = dict(r.headers)
        seen["query"] = dict(r.query)
        seen["body"] = await r.text()
        return web.json_response({"ok": True})

    async def big(_r):
        return web.Response(text="x" * 300_000, content_type="text/plain")

    async def bad(_r):
        return web.json_response({"error": "Geweigerd.", "code": "blocked"}, status=403)

    async def redirect(_r):
        raise web.HTTPFound("/api/other")

    async def slow(_r):
        import asyncio
        await asyncio.sleep(5)

    app.router.add_route("*", "/api/echo", echo)
    app.router.add_get("/api/big", big)
    app.router.add_get("/api/bad", bad)
    app.router.add_get("/api/redir", redirect)
    app.router.add_get("/api/slow", slow)
    s = TestServer(app, host="127.0.0.1")
    await s.start_server()
    yield s, seen
    await s.close()


async def test_get_post_and_no_ui_token_is_ever_sent(server):
    s, seen = server
    lb = Loopback(s.port)
    assert await lb("GET", "/api/echo", {"since": 5, "x": None}) == {"ok": True}
    assert seen["query"] == {"since": "5"}
    await lb("POST", "/api/echo", None, {"a": 1})
    assert seen["body"] == '{"a": 1}'
    assert not any(h.lower().startswith("x-autocan") or h.lower() in ("authorization", "origin", "cookie") for h in seen["headers"])
    await lb.close()


async def test_errors_big_text_redirect_and_timeout(server):
    s, _ = server
    lb = Loopback(s.port, timeout=0.3)
    with pytest.raises(Blocked, match="Geweigerd"):
        await lb("GET", "/api/bad")
    big = await lb("GET", "/api/big")
    assert len(big["text"]) == 200_000 and big["afgekapt"] is True
    with pytest.raises(AdapterError):                                   # a redirect is an error, never followed
        await lb("GET", "/api/redir")
    with pytest.raises(AdapterTimeout):
        await lb("GET", "/api/slow")
    await lb.close()


@pytest.mark.parametrize("method,path", [("GET", "/etc/passwd"), ("GET", "/api/../x"), ("TRACE", "/api/echo"), ("GET", "http://evil/api/x"),
                                         ("GET", "api/echo")])
async def test_only_api_paths_and_known_methods(server, method, path):
    lb = Loopback(server[0].port)
    with pytest.raises(Blocked):
        await lb(method, path)


async def test_no_port_and_dead_port_are_clear_errors():
    with pytest.raises(Unsupported, match="poort"):
        await Loopback()("GET", "/api/x")
    with pytest.raises(Unsupported, match="niet bereikbaar"):
        await Loopback(1)("GET", "/api/x")


def test_remember_port_ignores_junk():
    lb = Loopback()
    for bad in (None, 0, -1, 70000, "80", True):
        lb.remember_port(bad)
    assert lb.port is None
    lb.remember_port(8742)
    assert lb.port == 8742
