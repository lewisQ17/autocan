"""Scripts: shared functions, messages to a receiver the human chose, and signals from outside that can never reach the car."""
import asyncio
import json
import os

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from autocan.script.errors import ScriptError
from autocan.script.fmt import format_script
from autocan.script.parser import parse
from autocan.session.errors import BadRequest

LIB = 'script "Rekenhulp"\nfunctie naar_mijl(km)\n  geef km / 1.609\n\nfunctie meld(x)\n  melding "waarde {x}"\n'
USER = 'script "Gebruiker"\ngebruik "Rekenhulp"\nelke 1s\n  roep meld(afgerond(naar_mijl(100), 1))\n'


@pytest.fixture
def scripts(app):
    return app.s.scripts


async def run(app, seconds=0.4):
    await asyncio.sleep(seconds)


# ---- shared functions ----
async def test_functions_of_another_script(app, scripts):
    with pytest.raises(ScriptError, match="Rekenhulp"):
        scripts.create(USER)
    lib = scripts.create(LIB)
    assert lib["valid"] and any("alleen functies" in w["msg"] for w in lib["warnings"])
    u = scripts.create(USER)
    assert u["valid"] and u["uses"] == [{"id": lib["id"], "text": LIB}]
    assert not [w for w in u["warnings"] if "nergens gebruikt" in w["msg"]]
    scripts.enable(u["id"])
    await run(app, 1.3)
    assert any(x["text"] == "waarde 62.2" and x["line"] == 2 for x in scripts.log_entries()), scripts.log_entries()
    assert 'gebruik "Rekenhulp"' in format_script(USER, scripts.store.library)
    scripts.update(lib["id"], LIB.replace("waarde {x}", "nieuw {x}"))
    await run(app, 1.3)
    assert any(x["text"] == "nieuw 62.2" for x in scripts.log_entries()), "a running script takes the new text"
    scripts.delete(lib["id"])
    assert not scripts.get(u["id"])["running"] and scripts.get(u["id"])["fault"]


async def test_the_fit_check_knows_shared_functions(app, scripts):
    scripts.create(LIB)
    r = await app("POST", "/api/scripts/check", {"text": USER})
    assert r["valid"] is True, r


@pytest.mark.parametrize("lib,why", [
    ('onthoud stand = 1\nfunctie f(x)\n  geef x + stand\n', "stand"),
    ('gebruik "nog een"\nfunctie f(x)\n  geef x\n', "gebruikt wordt"),
    ('elke 5s\n  log "x"\n', "geen functies"),
    ('functie dubbel(x)\n  geef x\n', "bestaat hier al"),
    ('functie f(x)\n  geef y +\n', "regel 2"),
])
def test_what_cannot_be_shared(lib, why):
    with pytest.raises(ScriptError, match=why):
        parse('gebruik "a"\nfunctie dubbel(x)\n  geef x\nelke 5s\n  log "{dubbel(1)}"\n', libs=lambda _n: ("a", lib), strict=False)


async def test_a_shared_function_that_sends_needs_a_new_approval(app, scripts):
    lib = scripts.create('script "Zender"\nfunctie knipper(n)\n  stuur bericht 0x123 [n, 0]\n')
    u = scripts.create('gebruik "Zender"\nelke 5s\n  roep knipper(1)\n')
    assert u["sends"] and not u["approved"]
    from autocan.script.state import text_hash
    with pytest.raises(BadRequest):
        scripts.approve(u["id"], text_hash(u["text"]))                 # the hash of only this text is not enough
    assert scripts.approve(u["id"], u["hash"])["approved"] and scripts.approved(u["id"], u["hash"])
    scripts.update(lib["id"], lib["text"].replace("[n, 0]", "[n, 255]"))
    assert not scripts.approved(u["id"], u["hash"]) and not scripts.get(u["id"])["approved"]


# ---- from outside ----
@pytest.mark.parametrize("step", ["doe lampen_aan", "stuur bericht 0x123 [1]", 'lees uds 0x7E0 "22 F1 90" als x', "lees toerental", "lees foutcodes als x"])
def test_a_script_that_listens_outside_cannot_touch_the_car(step):
    with pytest.raises(ScriptError, match="van buiten"):
        parse(f'bij signaal van buiten "a"\n  log "x"\nelke 5s\n  {step}\n', strict=False)
    with pytest.raises(ScriptError, match="van buiten"):
        parse('gebruik "l"\nbij signaal van buiten "a"\n  roep f(1)\n', strict=False, libs=lambda _n: ("l", f"functie f(n)\n  {step}\n"))
    parse(f"elke 5s\n  {step}\n", strict=False)


async def test_a_signal_from_outside_sets_a_value_and_reports(app, scripts):
    s = scripts.create('bij signaal van buiten "stand"\n  publiceer huis = waarde\n  melding "huis zegt {waarde}"\n')
    assert s["outside"] == ["stand"]
    scripts.enable(s["id"])
    assert scripts.outside("stand", "21.5") == 1 and scripts.outside("iets", "1") == 0
    await run(app)
    assert app.s.bus.get("script.huis").value == 21.5
    assert any(x["text"] == "huis zegt 21.5" for x in scripts.log_entries())
    scripts.outside("stand", "aan")
    await run(app)
    assert app.s.bus.get("script.huis").value is True
    assert sum(scripts.outside("stand", "1") for _ in range(300)) < 130, "a flood from outside stops"


async def test_a_value_from_outside_never_reaches_the_car_through_another_script(app, scripts):
    """Outside value -> script A publishes -> script B passes it on -> script C wants to act on it."""
    sent = []

    async def send(action):
        sent.append(action)
    scripts.actions.lookup = lambda name: {"name": name, "frames": []}
    scripts.actions.send = send
    scripts.guard.check_action_send = lambda _a: None
    for text in ('bij signaal van buiten "knop"\n  publiceer een = waarde\n', "elke 1s\n  publiceer twee = script.een + 1\n",
                 "elke 1s\n  als script.twee > 1\n    doe lampen_aan\n"):
        scripts.enable(scripts.create(text)["id"])
    scripts.outside("knop", "5")
    await run(app, 2.6)
    assert app.s.bus.get("script.twee").value == 6
    assert not sent and any(x["kind"] == "geweigerd" and "van buiten" in x["text"] for x in scripts.log_entries()), scripts.log_entries()
    scripts.enable(scripts.create("elke 1s\n  doe lampen_uit\n")["id"])                  # one that has nothing to do with it still works
    await run(app, 1.4)
    assert [a["name"] for a in sent] and {a["name"] for a in sent} == {"lampen_uit"}


# ---- MQTT ----
class Broker:
    """Accepts one client, hands out the filters it asked for and can push messages."""

    async def start(self):
        self.filters, self.got, self.w, self.ready = [], [], None, asyncio.Event()
        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def _client(self, r, w):
        self.w = w
        try:
            while True:
                b0 = (await r.readexactly(1))[0]
                n = shift = 0
                while True:
                    b = (await r.readexactly(1))[0]
                    n |= (b & 0x7F) << shift
                    shift += 7
                    if not b & 0x80:
                        break
                body = await r.readexactly(n)
                if b0 >> 4 == 1:
                    w.write(b"\x20\x02\x00\x00")
                elif b0 == 0x82:
                    size = int.from_bytes(body[2:4], "big")
                    self.filters.append(body[4:4 + size].decode())
                    w.write(b"\x90\x03" + body[:2] + b"\x00")
                    self.ready.set()
                elif b0 >> 4 == 3:
                    size = int.from_bytes(body[:2], "big")
                    self.got.append((body[2:2 + size].decode(), body[2 + size:]))
        except (asyncio.IncompleteReadError, OSError):
            pass

    def push(self, topic, payload, kept=False):
        t = topic.encode()
        body = len(t).to_bytes(2, "big") + t + payload
        self.w.write(bytes([0x31 if kept else 0x30, len(body)]) + body)


async def test_mqtt_in_and_out(app, scripts):
    broker = Broker()
    port = await broker.start()
    try:
        s = scripts.create('bij signaal van buiten "starten"\n  melding waarschuwing "kreeg {waarde}" naar "huis"\n')
        assert any("ontvanger" in w["msg"] for w in s["warnings"])
        await app("PUT", "notify", {"name": "huis", "kind": "mqtt"})
        assert not any("ontvanger" in w["msg"] for w in scripts.get(s["id"])["warnings"])
        scripts.enable(s["id"])
        put = app.s.extras.integrations.put
        await put({"mqtt": {"enabled": True, "host": "127.0.0.1", "port": port, "listen": True}}, human=True)
        await asyncio.wait_for(broker.ready.wait(), 5)
        out = (await app("GET", "notify"))["outside"]
        assert out["on"] and broker.filters == [out["topic"] + "+"] and out["names"] == ["starten"]
        broker.push(out["topic"] + "starten", b"oud", kept=True)
        broker.push(out["topic"] + "starten", b"42")
        await run(app, 0.6)
        mine = [json.loads(p) for t, p in broker.got if t.endswith("/melding")]
        assert [m["text"] for m in mine] == ["kreeg 42"] and mine[0]["level"] == "warn", "a kept message starts nothing"
        broker.ready.clear()
        await put({"mqtt": {"listen": False}}, human=True)
        await run(app, 0.3)
        assert not broker.ready.is_set(), "off means: not even asked for"
    finally:
        await app.s.extras.integrations.stop()
        broker.server.close()


# ---- messages out ----
@pytest.fixture
async def phone():
    got = []

    async def take(r):
        got.append((r.path, dict(r.headers), await r.text()))
        return web.Response(status=302, headers={"Location": "/weg"}) if r.path == "/door" else web.Response(text="ok")
    server = TestServer(web.Application())
    server.app.router.add_route("*", "/{p:.*}", take)
    await server.start_server()
    server.got = got
    yield server
    await server.close()


async def test_only_the_human_adds_a_receiver_and_the_token_stays_here(app, home, phone):
    url = str(phone.make_url("/lijst"))
    await app("PUT", "notify", {"name": "telefoon", "kind": "tekst", "url": url}, status=403, headers={})
    got = await app("PUT", "notify", {"name": "telefoon", "kind": "tekst", "url": url, "token": "geheim-token"})
    assert got["targets"][0]["has_token"] and "geheim-token" not in json.dumps(got)
    assert "geheim-token" not in (home / "meldingen.json").read_text()
    assert got["targets"][0]["url"] == url and "lijst" not in (home / "meldingen.json").read_text(), "an address is often the secret itself"
    assert "lijst" not in json.dumps(await app("GET", "notify", headers={}))
    assert os.name == "nt" or (home / "meldingen.secret.json").stat().st_mode & 0o077 == 0
    assert (await app("POST", "notify/test", {"name": "telefoon"}))["ok"]
    path, headers, text = phone.got[0]
    assert path == "/lijst" and headers["Authorization"] == "Bearer geheim-token" and headers["Title"].startswith("AutoCAN") and text
    for bad in ({"name": "x", "kind": "tekst", "url": "ftp://a"}, {"name": "x", "kind": "anders"}, {"name": "", "kind": "mqtt"}, {"name": "x", "kind": "json", "url": "http://a:b@c/"}):
        await app("PUT", "notify", bad, status=400)
    other = await app("PUT", "notify", {"name": "telefoon", "kind": "tekst", "url": str(phone.make_url("/anders"))})
    assert not other["targets"][0]["has_token"], "a token never goes along to another address"
    assert (await app("DELETE", "notify/telefoon"))["targets"] == []
    await app("DELETE", "notify/telefoon", status=404)


async def test_a_script_reports_to_the_phone(app, scripts, phone):
    await app("PUT", "notify", {"name": "telefoon", "kind": "json", "url": str(phone.make_url("/a"))})
    await app("PUT", "notify", {"name": "uit", "kind": "json", "url": str(phone.make_url("/uit")), "enabled": False})
    await app("PUT", "notify", {"name": "door", "kind": "json", "url": str(phone.make_url("/door"))})
    s = scripts.create('script "Warm"\nbij knop "a"\n  melding alarm "Te heet, auto ZARFAEBN7L7612345" naar "telefoon"\n'
                       '  melding "x" naar "uit"\n  melding "y" naar "door"\n  log "verder"\n')
    scripts.enable(s["id"])
    scripts.control(s["id"], "knop", "a")
    await run(app, 1.0)
    assert [p for p, *_ in phone.got] == ["/a", "/door"], "off is off, and a redirect is not followed"
    doc = json.loads(phone.got[0][2])
    assert doc["level"] == "error" and doc["title"] == "AutoCAN: Warm" and "7612345" not in phone.got[0][2]
    log = scripts.log_entries()
    assert any("geen ontvanger" in x["text"] for x in log) and any("302" in x["text"] for x in log) and any(x["text"] == "verder" for x in log)


async def test_not_more_than_a_few_per_minute(app, phone):
    await app("PUT", "notify", {"name": "telefoon", "kind": "json", "url": str(phone.make_url("/a"))})
    ok = [(await app("POST", "notify/test", {"name": "telefoon"}))["ok"] for _ in range(15)]
    assert ok == [True] * 12 + [False] * 3


def test_a_dry_run_sends_nothing():
    from autocan.script.dryrun import dry_run
    script = parse('bij signaal van buiten "a"\n  melding "kreeg {waarde}" naar "telefoon"\n')
    rep = dry_run(script, [{"t": 1.0, "event": "buiten", "name": "a", "value": 3}, {"t": 2.0, "key": "speed", "value": 1}])
    assert any(e["text"] == "kreeg 3" and "niet verstuurd" in e["note"] for e in rep["entries"])
