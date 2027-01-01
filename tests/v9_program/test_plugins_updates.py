"""Third-party decoders run only after a yes to this exact file; the version check asks nothing by itself."""
import asyncio
import hashlib
import json
import time

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from autocan.core.model import CanFrame
from autocan.v9.program import plugins as PL
from autocan.v9.program.updates import Updates, version_key

GOOD = '''"""Telt een byte."""
import math
SEEN = []
class P:
    ids = (0x123,)
    every = 0.5
    def frame(self, f):
        SEEN.append(f)
        return [("druk", f.data[0] / 2, "bar", "Druk"), ("x y", 1), ("weg", float("nan"))]
    def values(self, now):
        try:
            now["speed"] = 1
        except TypeError:
            return {"alleen_lezen": True, "snelheid": now["speed"][0]}
PLUGIN = P()
'''


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


async def add(app, text, name="teller.py", **kw):
    return await app("POST", f"plugins?name={name}", data=text.encode(), **kw)


def frames(app, *ids):
    for i in ids:
        for fn in list(app.s.agg.observers):
            fn(CanFrame(arb_id=i, data=b"\x08\x01", ts=time.time()))


async def test_nothing_runs_before_a_human_says_yes(app, home):
    trap = 'open(r"%s", "w").write("x")\n' % (home / "gedraaid") + GOOD
    await add(app, trap, status=403, headers={})
    item = (await add(app, trap))["items"][0]
    assert not item["approved"] and not item["on"] and item["imports"] == ["math"]
    assert not (home / "gedraaid").exists(), "looking at a file does not run it"
    await app("POST", "plugins/approve", {"file": "teller.py", "sha256": "0" * 64}, status=400)
    await app("POST", "plugins/approve", {"file": "teller.py", "sha256": sha(trap)}, status=403, headers={})
    assert not (home / "gedraaid").exists()


async def test_an_approved_decoder_publishes_its_own_values(app, home):
    await add(app, GOOD)
    got = await app("POST", "plugins/approve", {"file": "teller.py", "sha256": sha(GOOD)})
    assert got["items"][0]["on"]
    app.s.bus.publish("speed", 50, "km/h", "test", "Snelheid")
    frames(app, 0x123, 0x124)
    for _ in range(100):
        if app.s.bus.get("plug.teller.druk") and app.s.bus.get("plug.teller.snelheid"):
            break
        await asyncio.sleep(0.02)
    s = app.s.bus.get("plug.teller.druk")
    assert (s.value, s.unit, s.label) == (4.0, "bar", "Druk")
    assert app.s.bus.get("plug.teller.snelheid").value == 50 and app.s.bus.get("speed").value == 50
    assert app.s.bus.get("plug.teller.weg") is None
    run = app.s.plugins.running["teller"]
    seen = type(run.obj).frame.__globals__["SEEN"]
    assert len(seen) == 1 and not any(hasattr(seen[0], x) for x in ("adapter", "session", "send"))
    with pytest.raises(AttributeError):
        seen[0].id = 5

    # the same file after a restart: still fine. A changed one: off, and it says so.
    app.s.plugins.stop()
    app.s.plugins.start()
    await app.s.plugins._starting
    assert app.s.plugins.to_json()["items"][0]["on"]
    app.s.plugins.stop()
    (home / "plugins" / "teller.py").write_text(GOOD + "\n# anders\n")
    app.s.plugins.start()
    await app.s.plugins._starting
    item = app.s.plugins.to_json()["items"][0]
    assert item["changed"] and not item["on"] and not item["approved"]
    (home / "plugins" / "teller.py").write_text(GOOD)
    d = json.loads((home / "plugins" / PL.APPROVED).read_text())
    d["files"]["ander.py"] = sha(GOOD)
    (home / "plugins" / PL.APPROVED).write_text(json.dumps(d))
    (home / "plugins" / "ander.py").write_text(GOOD)
    app.s.plugins.start()
    await app.s.plugins._starting
    assert not app.s.plugins.running, "approvals that somebody wrote by hand do not count"
    assert (await app("DELETE", "plugins/ander.py"))["items"]


async def test_off_is_off(app):
    await add(app, GOOD)
    await app("POST", "plugins/approve", {"file": "teller.py", "sha256": sha(GOOD)})
    n = len(app.s.agg.observers)
    item = (await app("POST", "plugins/off", {"file": "teller.py"}))["items"][0]
    assert not item["on"] and not item["approved"] and len(app.s.agg.observers) == n - 1


async def test_a_slow_or_broken_one_does_not_hold_anything_up(app, monkeypatch):
    monkeypatch.setattr(PL, "STUCK_S", 0.2)
    monkeypatch.setattr(PL, "QUEUE", 5)
    slow = "import time\nclass P:\n    def frame(self, f):\n        time.sleep(1.5)\nPLUGIN = P()\n"
    bad = "class P:\n    def frame(self, f):\n        raise ValueError('x')\nPLUGIN = P()\n"
    for name, text in (("traag.py", slow), ("stuk.py", bad)):
        await add(app, text, name)
        await app("POST", "plugins/approve", {"file": name, "sha256": sha(text)})
    began = time.monotonic()
    for _ in range(60):
        frames(app, 1)
        await asyncio.sleep(0.01)
    assert time.monotonic() - began < 1.4
    items = {i["file"]: i for i in (await app("GET", "plugins"))["items"]}
    assert not items["traag.py"]["on"] and "antwoordt niet" in items["traag.py"]["run"]["problem"] and items["traag.py"]["run"]["dropped"]
    assert not items["stuk.py"]["on"] and "fout" in items["stuk.py"]["run"]["problem"]


@pytest.mark.parametrize("name,text", [("../x.py", GOOD), ("x.txt", GOOD), ("a.py", "def ("), ("a.py", "")])
async def test_files_that_are_refused(app, name, text):
    await add(app, text, name, status=400)


async def test_a_file_without_a_plugin_is_refused_when_approved(app):
    await add(app, "x = 1\n")
    await app("POST", "plugins/approve", {"file": "teller.py", "sha256": sha("x = 1\n")}, status=400)
    assert not app.s.plugins.running


# ---- newer version ----
@pytest.fixture
async def releases():
    server = TestServer(web.Application())
    server.asked, server.answer = [], web.json_response
    server.doc, server.status = {"tag_name": "v9.9.9", "html_url": "https://kwaad.example/x"}, 200

    async def latest(r):
        server.asked.append(r)
        return web.json_response(server.doc, status=server.status)
    server.app.router.add_get("/latest", latest)
    await server.start_server()
    yield server
    await server.close()


async def test_nothing_is_asked_by_itself(app):
    u = await app("GET", "update")
    assert u["auto"] is False and u["latest"] is None and app.s.updates._task is None
    await app("PUT", "update", {"auto": True}, status=403, headers={})
    await app("POST", "update/check", {}, status=403, headers={})


async def test_the_button(app, releases):
    app.s.updates.url = str(releases.make_url("/latest"))
    u = await app("POST", "update/check", {})
    assert u["newer"] and u["latest"] == "9.9.9" and u["url"].startswith("https://github.com/") and "kwaad" not in u["url"]
    asked = releases.asked[0]
    assert asked.headers["User-Agent"] == "AutoCAN" and not asked.query_string and app.s.version not in str(dict(asked.headers)).replace("HTTP", "")
    releases.doc = {"tag_name": "v0.0.1"}
    assert not (await app("POST", "update/check", {}))["newer"]
    for status, doc in ((404, {}), (500, {}), (302, {}), (200, {"tag_name": "<script>"}), (200, [])):
        releases.status, releases.doc = status, doc
        assert (await app("POST", "update/check", {}, status=500))["error"]
    assert (await app("GET", "update"))["latest"] == "0.0.1"


async def test_once_a_day_when_switched_on(home, releases, monkeypatch):
    from autocan.v9.program import updates as U
    waits = []
    real = asyncio.sleep

    async def sleep(s):
        waits.append(s)
        await real(0 if len(waits) == 1 else 30)
    monkeypatch.setattr(U.asyncio, "sleep", sleep)
    u = Updates(home, "0.8.0", url=str(releases.make_url("/latest")))
    u.set_auto(True)
    for _ in range(50):
        await real(0.02)
        if len(waits) > 1:
            break
    assert len(releases.asked) == 1 and waits[1] > 80000
    u.stop()
    assert json.loads((home / "update.json").read_text())["auto"] is True


def test_versions():
    assert version_key("v0.10.0") > version_key("0.9.9") and version_key("1.2") == (1, 2, 0) and version_key("1.2-beta") is None


async def test_a_file_that_hangs_while_starting_stops_nothing_and_is_not_approved(app, monkeypatch):
    monkeypatch.setattr(PL, "LOAD_S", 0.3)
    text = "import time\ntime.sleep(3)\nclass P:\n    def frame(self, f):\n        return None\nPLUGIN = P()\n"
    await add(app, text, "hangt.py")
    t = time.monotonic()
    call = asyncio.ensure_future(app("POST", "plugins/approve", {"file": "hangt.py", "sha256": sha(text)}, status=400))
    await asyncio.sleep(0.05)
    await app("GET", "notify")                                       # the program goes on meanwhile
    assert time.monotonic() - t < 0.28
    await call
    item = next(i for i in app.s.plugins.to_json()["items"] if i["file"] == "hangt.py")
    assert not item["approved"] and not item["on"]
    app.s.plugins._save({"hangt.py": sha(text)})                     # approved by an older version: tried once, then off
    app.s.plugins.start()
    await app.s.plugins._starting
    assert app.s.plugins._approved() == {}


async def test_switching_off_while_it_loads_wins(app, monkeypatch):
    text = "import time\ntime.sleep(0.4)\n" + GOOD
    await add(app, text, "traag.py")
    call = asyncio.ensure_future(app("POST", "plugins/approve", {"file": "traag.py", "sha256": sha(text)}, status=400))
    await asyncio.sleep(0.15)
    await app("POST", "plugins/off", {"file": "traag.py"})
    await call
    assert not app.s.plugins.running and app.s.plugins._approved() == {}
