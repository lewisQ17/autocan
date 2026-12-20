"""LAN mode: pairing, device cookie, Host/Origin guard. Another device on the network is simulated by rewriting the request's peer."""
from __future__ import annotations

import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.__main__ import listen_plan, parse_args
from autocan.server import lan as lan_mod
from autocan.server.app import LAN_KEY, SESSION_KEY, UI_TOKEN_KEY, make_app
from autocan.server.lan import COOKIE_NAME, LanAccess, PairDenied


@web.middleware
async def fake_peer(request, handler):
    peer = request.headers.get("X-Test-Peer")
    return await handler(request.clone(remote=peer) if peer else request)


class Phone:
    """A device on the network, talking to the app through its LAN address."""

    def __init__(self, client: TestClient, ip: str = "192.168.1.50"):
        self.c = client
        self.ip = ip
        self.host = f"192.168.1.10:{client.port}"
        self.cookie: str | None = None

    def headers(self, **extra) -> dict:
        h = {"X-Test-Peer": self.ip, "Host": self.host, **extra}
        if self.cookie:
            h["Cookie"] = f"{COOKIE_NAME}={self.cookie}"
        return h

    async def get(self, path, **kw):
        kw.setdefault("allow_redirects", False)
        return await self.c.get(path, headers=self.headers(**kw.pop("headers", {})), **kw)

    async def post_form(self, path, data):
        return await self.c.post(path, data=data, headers=self.headers(), allow_redirects=False)

    async def pair(self, code) -> web.Response:
        r = await self.post_form("/pair", {"code": code})
        if r.status == 303:
            self.cookie = r.cookies[COOKIE_NAME].value
        return r


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    (tmp_path / "home" / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    return tmp_path / "home"


@pytest.fixture
async def client(home):
    shown: list[str] = []
    app = make_app(lan=True, port=None, announce_code=shown.append)
    app.middlewares.insert(0, fake_peer)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        c.shown = shown
        yield c


def access(c) -> LanAccess:
    return c.server.app[LAN_KEY]


async def test_a_device_that_is_not_paired_reaches_nothing_but_the_pairing_page(client):
    phone = Phone(client)
    r = await phone.get("/api/state")
    assert r.status == 401 and (await r.json())["code"] == "pair_required"
    for path in ("/", "/index.html", "/js/app.js", "/manifest.webmanifest"):
        r = await phone.get(path)
        assert r.status == 303 and r.headers["Location"] == "/pair", path
    r = await phone.get("/api/agent/guide", headers={"Authorization": "Bearer acan_x_y"})
    assert r.status == 401                                            # an agent token is no way in from the network
    r = await phone.get("/pair")
    assert r.status == 200 and "Koppel dit toestel" in await r.text()
    ws = await client.get("/api/ws", headers=phone.headers())
    assert ws.status == 401


async def test_pairing_sets_a_strict_cookie_and_the_code_works_once(client):
    phone = Phone(client)
    code = access(client).code_shown
    r = await phone.pair("0000 0000" if code != "0000 0000" else "1111 1111")
    assert r.status == 403 and "klopt niet" in await r.text()
    r = await phone.pair(code.replace(" ", ""))                     # with or without the space
    assert r.status == 303 and r.headers["Location"] == "/"
    morsel = r.cookies[COOKIE_NAME]
    assert morsel["httponly"] and morsel["samesite"] == "Strict" and morsel["path"] == "/" and int(morsel["max-age"]) > 0

    st = await (await phone.get("/api/state")).json()
    assert st["lan"]["enabled"] is True and "code" not in st["lan"]  # a phone never sees the code
    index = await (await phone.get("/")).text()
    token = client.server.app[UI_TOKEN_KEY]
    assert f'content="{token}"' in index                             # the phone is the human's UI

    other = Phone(client, "192.168.1.51")
    assert (await other.pair(code)).status == 403                    # used once, gone
    fresh = access(client).code_shown
    assert fresh != code and client.shown[-1] == fresh
    assert (await other.pair(fresh)).status == 303


async def test_this_computer_stays_as_it_was_and_only_it_sees_the_code(client):
    r = await client.get("/api/state")
    assert r.status == 200 and "code" not in (await r.json())["lan"]  # no UI header: no code
    token = client.server.app[UI_TOKEN_KEY]
    st = await (await client.get("/api/state", headers={"X-AutoCAN-UI": token})).json()
    assert st["lan"]["code"] == access(client).code_shown
    assert (await client.get("/")).status == 200
    assert (await client.get("/api/lan", headers={"X-AutoCAN-UI": token})).status == 200
    assert "code" not in client.server.app[SESSION_KEY].state_json()["lan"]
    lines = await (await client.get("/api/log?n=200")).json()
    assert access(client).code_shown not in json.dumps(lines)


async def test_websocket_state_carries_the_code_only_for_the_page_on_this_computer(client):
    token_origin = {"Origin": f"http://127.0.0.1:{client.port}"}
    ws = await client.ws_connect("/api/ws", headers=token_origin)
    first = await ws.receive_json(timeout=5)
    assert first["type"] == "state" and first["data"]["lan"]["code"] == access(client).code_shown
    await ws.close()
    ws = await client.ws_connect("/api/ws")                           # no Origin: a local script
    first = await ws.receive_json(timeout=5)
    assert "code" not in first["data"]["lan"]
    await ws.close()


async def test_host_and_origin_are_checked_on_the_lan_too(client):
    phone = Phone(client)
    await phone.pair(access(client).code_shown)
    assert (await phone.get("/api/state")).status == 200
    evil = await client.get("/api/state", headers=phone.headers(Host=f"evil.example:{client.port}"))
    assert evil.status == 403                                         # DNS rebinding: a name that is not ours
    wrong_port = await client.get("/api/state", headers=phone.headers(Host="192.168.1.10:1"))
    assert wrong_port.status == 403
    public = await client.get("/api/state", headers=phone.headers(Host=f"8.8.8.8:{client.port}"))
    assert public.status == 403
    r = await client.post("/api/monitor/clear", headers=phone.headers(Origin="http://evil.example"), json={})
    assert r.status == 403
    r = await client.post("/api/monitor/clear", headers=phone.headers(Origin=f"http://{phone.host}"), json={})
    assert r.status == 200


async def test_paired_phone_counts_as_the_human_only_with_the_token_from_the_page(client):
    phone = Phone(client)
    await phone.pair(access(client).code_shown)
    r = await client.put("/api/settings", json={"theme": "light"}, headers=phone.headers())
    assert r.status == 403                                            # the cookie alone is not the app's UI token
    token = client.server.app[UI_TOKEN_KEY]
    r = await client.put("/api/settings", json={"theme": "light"}, headers=phone.headers(**{"X-AutoCAN-UI": token}))
    assert r.status == 200


async def test_forgetting_devices_needs_the_human_and_locks_every_phone_out(client):
    phone = Phone(client)
    await phone.pair(access(client).code_shown)
    assert (await client.delete("/api/lan/devices", headers=phone.headers())).status == 403
    token = client.server.app[UI_TOKEN_KEY]
    assert (await client.delete("/api/lan/devices", headers={"X-AutoCAN-UI": token})).status == 200
    assert (await phone.get("/api/state")).status == 401


# ---- the access object on its own --------------------------------------------------------------------------------
class Clock:
    t = 1_000_000.0

    def __call__(self):
        return self.t


def wrong(a: LanAccess) -> str:
    return "00000000" if a.code_shown != "0000 0000" else "11111111"


def test_guessing_is_limited_per_device_then_overall_and_replaces_the_code(tmp_path):
    clock = Clock()
    a = LanAccess(tmp_path / "d.json", 8742, clock=clock)
    first = a.code_shown
    bad = wrong(a)
    for _ in range(5):
        with pytest.raises(PairDenied) as e:
            a.pair(bad, "10.0.0.1")
        assert e.value.status == 403
    with pytest.raises(PairDenied) as e:
        a.pair(a.code_shown, "10.0.0.1")
    assert e.value.status == 429                                     # locked out, even with the right code
    assert a.code_shown == first
    clock.t += 61
    for n in range(4):
        with pytest.raises(PairDenied):
            a.pair(bad, f"10.0.0.{n + 2}")
    assert a.code_shown == first                                     # 9 wrong tries so far
    with pytest.raises(PairDenied):
        a.pair(bad, "10.0.1.200")                                    # the 10th wrong try overall
    assert a.code_shown != first                                     # code replaced
    with pytest.raises(PairDenied) as e:
        a.pair(a.code_shown, "10.0.2.1")
    assert e.value.status == 429                                     # everybody waits
    clock.t += 61
    assert a.pair(a.code_shown, "10.0.2.1")


def test_cookie_only_stored_as_hash_survives_restart_and_expires(tmp_path):
    clock = Clock()
    a = LanAccess(tmp_path / "d.json", 8742, clock=clock)
    cookie = a.pair(a.code_shown, "10.0.0.1")
    text = (tmp_path / "d.json").read_text()
    assert cookie not in text
    assert oct((tmp_path / "d.json").stat().st_mode)[-3:] == "600"
    again = LanAccess(tmp_path / "d.json", 8742, clock=clock)
    assert again.authorized(cookie) and not again.authorized("nope") and not again.authorized(None) and not again.authorized("x" * 999)
    clock.t += lan_mod.COOKIE_MAX_AGE + 1
    assert not again.authorized(cookie)


def test_damaged_device_file_means_pair_again_not_a_crash(tmp_path):
    p = tmp_path / "d.json"
    p.write_text("{niet json", encoding="utf-8")
    a = LanAccess(p, 8742)
    assert a.status()["devices"] == 0 and not a.authorized("iets")


def test_at_most_twenty_devices_oldest_goes(tmp_path):
    clock = Clock()
    a = LanAccess(tmp_path / "d.json", 8742, clock=clock)
    first = a.pair(a.code_shown, "10.0.0.1")
    for n in range(lan_mod.MAX_DEVICES):
        clock.t += 1
        a.pair(a.code_shown, f"10.0.0.{n + 2}")
    assert a.status()["devices"] == lan_mod.MAX_DEVICES and not a.authorized(first)


def test_host_rules(tmp_path):
    a = LanAccess(tmp_path / "d.json", 8742, names=("autocan.lan",))
    assert a.host_allowed("autocan.lan") and a.host_allowed("192.168.1.5") and a.host_allowed("[fe80::1]") and a.host_allowed("100.64.0.9")
    assert not a.host_allowed("evil.example") and not a.host_allowed("8.8.8.8")


@pytest.mark.parametrize("argv,expected", [([], ("127.0.0.1", False)), (["--lan"], ("0.0.0.0", True)),
                                           (["--host", "192.168.1.5"], ("192.168.1.5", True)), (["--host", "0.0.0.0"], ("0.0.0.0", True)),
                                           (["--lan", "--host", "10.0.0.5"], ("10.0.0.5", True))])
def test_every_non_loopback_address_goes_behind_pairing(argv, expected):
    assert listen_plan(parse_args(argv)) == expected
