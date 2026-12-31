import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_HEADER, UI_TOKEN_KEY, error_mw
from autocan.tabletools.routes import add_routes
from autocan.tune.manager import TuneManager
from autocan.tune.pro.editor_routes import add_routes as add_editor

SIZE = 4096
B = "/api/v8/tabletools"
AXIS = {"name": "Toerental", "unit": "rpm", "address": "0x80", "count": 4, "dtype": "u16", "scale": "X"}
DEF = {"format": "autocan-caldef", "version": 1, "name": "test", "image_size": SIZE, "tables": [
    {"name": "Brandstof hoofd", "address": "0x100", "rows": 3, "cols": 4, "dtype": "u16", "scale": "X*0.1", "unit": "mg",
     "category": "brandstof", "x_axis": AXIS,
     "y_axis": {"name": "Belasting", "unit": "%", "values": [20, 40, 60]}},
    {"name": "EGR doel", "address": "0x300", "rows": 1, "cols": 4, "dtype": "u8", "unit": "%"},
]}


def image(shift=0, delta=0) -> bytes:
    """A small calibration: rpm axis at 0x80, fuel table at 0x100; `shift` moves both (another software version)."""
    b = bytearray((i * 7 + 3) % 251 for i in range(SIZE))
    for i, v in enumerate((1000, 2000, 3000, 4000)):
        b[0x80 + shift + 2 * i:0x82 + shift + 2 * i] = v.to_bytes(2, "big")
    for i in range(12):
        b[0x100 + shift + 2 * i:0x102 + shift + 2 * i] = (500 + 20 * i + delta).to_bytes(2, "big")
    b[0x300:0x304] = bytes([10, 12, 14, 16])
    return bytes(b)


class Env:
    def __init__(self, client, mgr):
        self.c, self.mgr = client, mgr

    def add_def(self, doc=DEF, name="t.json"):
        data = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
        return self.mgr.defs.import_def(data, name)["id"]

    def add_image(self, data=None, label="stock", source="import"):
        return self.mgr.store.import_image(data if data is not None else image(), None, source, label).id

    async def ok(self, method, path, **kw):
        r = await self.c.request(method, B + path if not path.startswith("/api") else path, **kw)
        assert r.status == 200, f"{method} {path}: {r.status} {await r.text()}"
        return await r.json() if r.content_type == "application/json" else await r.read()

    async def refused(self, method, path, **kw):
        r = await self.c.request(method, B + path, **kw)
        assert r.status >= 400, f"{method} {path} should be refused, got {r.status}"
        return (await r.json())["error"]


@pytest.fixture
async def env(tmp_path):
    mgr = TuneManager(None, home=tmp_path)
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = "tok"
    add_routes(app, None, mgr)
    add_editor(app, None, mgr)
    async with TestClient(TestServer(app, host="127.0.0.1"), headers={UI_HEADER: "tok"}) as c:
        origin = str(c.make_url("")).rstrip("/")
        c.session.headers["Origin"] = origin
        yield Env(c, mgr)
