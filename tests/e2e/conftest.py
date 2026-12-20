"""E2E fixtures: isolated AUTOCAN_HOME, the real app behind an aiohttp test client, in-process emulators."""
from __future__ import annotations

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import make_app
from autocan.sim import VirtualCar
from autocan.sim.bus import SimBus
from autocan.sim.elm_emulator import ElmEmulator
from autocan.sim.gvret_emulator import GvretEmulator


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


class Emulators:
    def __init__(self, extended: bool = False):
        self.car = VirtualCar(seed=1, extended=extended)
        self.bus = SimBus(self.car)
        self.elm = ElmEmulator(self.bus, port=0)
        self.gvret = GvretEmulator(self.bus, port=0)
        self.elm_port = self.gvret_port = 0

    async def start(self) -> None:
        await self.car.start()
        self.elm_port = await self.elm.start()
        self.gvret_port = await self.gvret.start()

    async def stop(self) -> None:
        await self.elm.stop()
        await self.gvret.stop()
        await self.car.stop()


@pytest.fixture
async def emu():
    e = Emulators()
    await e.start()
    try:
        yield e
    finally:
        await e.stop()
