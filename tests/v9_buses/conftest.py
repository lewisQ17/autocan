import asyncio

import pytest
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

from autocan.core.model import CanFrame
from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app

B = "/api/v9/buses/"


class Rig:
    """The running app; `s` = session. `car` is the simulated car once connected."""

    def __init__(self, client):
        self.c, self.s = client, client.server.app[SESSION_KEY]
        self.h = {"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY], "Origin": str(client.make_url("")).rstrip("/")}

    async def get(self, path, status=200):
        r = await self.c.get(path if path.startswith("/") else B + path)
        assert r.status == status, await r.text()
        return await r.json()

    async def post(self, path, body=None, status=200, human=True, method="POST"):
        r = await self.c.request(method, path if path.startswith("/") else B + path, json=body or {}, headers=self.h if human else {})
        assert r.status == status, await r.text()
        return await r.json()

    async def upload(self, path, name, data, status=200):
        form = FormData()
        form.add_field("file", data if isinstance(data, bytes) else data.encode(), filename=name)
        r = await self.c.post(path if path.startswith("/") else B + path, data=form, headers=self.h)
        assert r.status == status, await r.text()
        return await r.json()

    async def connect(self, monitor=True, **options):
        await self.s.connect({"kind": "simulator", "options": {"parked": True, "broadcast": False, **options}})
        if monitor:
            await self.s.monitor_start({})
        return self.car

    @property
    def car(self):
        return self.s.conn.adapter.car

    def attach(self, answer):
        """`answer(frame)` also hears everything AutoCAN sends, like a control unit on the bus."""
        car, first = self.car, self.car.receive

        def receive(f):
            first(f)
            answer(f)
        car.receive = receive

    def say(self, arb, data, *, ext=False, bus=0):
        self.car.transmit(CanFrame(arb_id=arb, data=bytes.fromhex(data) if isinstance(data, str) else data, bus=bus, extended=ext))


@pytest.fixture
async def rig(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    monkeypatch.setenv("AUTOCAN_HOME", str(home))
    monkeypatch.setenv("AUTOCAN_DEV", "1")
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        yield Rig(c)


@pytest.fixture
def until():
    async def wait(fn, timeout=6.0):
        for _ in range(int(timeout / 0.05)):
            v = fn()
            v = await v if asyncio.iscoroutine(v) else v
            if v:
                return v
            await asyncio.sleep(0.05)
        raise AssertionError("te lang gewacht")
    return wait
