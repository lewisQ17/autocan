"""MQTT client (against a fake broker written from the OASIS 3.1.1 standard), Home Assistant discovery, HTTP push, InfluxDB lines.
No real broker/Home Assistant/InfluxDB was available: see the limits in autocan/extras/mqtt.py. All values are fabricated."""
import asyncio
import json
import os
import stat

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from autocan.core.model import Blocked
from autocan.extras import integrations as ig
from autocan.extras import mqtt
from autocan.session.errors import BadRequest
from autocan.session.signals import SignalBus


# ---- wire format ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("n,enc", [(0, "00"), (127, "7f"), (128, "8001"), (16383, "ff7f"), (16384, "808001"), (2097151, "ffff7f"),
                                   (2097152, "80808001"), (268435455, "ffffff7f")])
def test_remaining_length_vectors_from_the_standard(n, enc):
    assert mqtt.encode_len(n).hex() == enc


def test_remaining_length_limits():
    with pytest.raises(mqtt.MqttError):
        mqtt.encode_len(268435456)


def test_connect_packet_bytes():
    assert mqtt.connect_packet("ab", 30).hex() == "100e00044d5154540402001e000261" + "62"
    full = mqtt.connect_packet("c", 60, "u", "pw", ("t/s", b"offline", True))
    # flags: user b7 + pass b6 + will retain b5 + will flag b2 + clean b1
    assert full[1 + 1 + 6 + 1] == 0x80 | 0x40 | 0x20 | 0x04 | 0x02
    assert b"offline" in full and full.endswith(b"\x00\x02pw")


def test_publish_packet_and_topic_rules():
    assert mqtt.publish_packet("a/b", b"hi").hex() == "3007000361 2f62".replace(" ", "") + "6869"
    assert mqtt.publish_packet("a/b", b"hi", retain=True)[0] == 0x31
    for bad in ("", "a/+", "a/#", "a\x00b"):
        with pytest.raises(mqtt.MqttError):
            mqtt.publish_packet(bad, b"x")


# ---- fake broker --------------------------------------------------------------------------------------------------------------
class Broker:
    def __init__(self, rc=0, silent=False, pingresp=True, drop_after=None):
        self.rc, self.silent, self.pingresp, self.drop_after = rc, silent, pingresp, drop_after
        self.connects, self.publishes, self.pings, self.disconnects = [], [], 0, 0
        self.server = None
        self.port = None
        self._writers = []

    async def start(self):
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def stop(self):
        for w in self._writers:
            w.close()
        self.server.close()
        await self.server.wait_closed()

    async def _handle(self, r, w):
        self._writers.append(w)
        try:
            while True:
                b0 = (await r.readexactly(1))[0]
                n, shift = 0, 0
                while True:
                    b = (await r.readexactly(1))[0]
                    n |= (b & 0x7F) << shift
                    shift += 7
                    if not b & 0x80:
                        break
                body = await r.readexactly(n) if n else b""
                t = b0 >> 4
                if t == 1:
                    assert body[:6] == b"\x00\x04MQTT" and body[6] == 4, "protocol name/level"
                    flags, ka = body[7], int.from_bytes(body[8:10], "big")
                    i, fields = 10, []
                    for _ in range(1 + (1 if flags & 4 else 0) * 2 + (1 if flags & 0x80 else 0) + (1 if flags & 0x40 else 0)):
                        ln = int.from_bytes(body[i:i + 2], "big")
                        fields.append(body[i + 2:i + 2 + ln])
                        i += 2 + ln
                    self.connects.append({"flags": flags, "keepalive": ka, "fields": fields})
                    if self.silent:
                        continue
                    w.write(bytes([0x20, 2, 0, self.rc]))
                    await w.drain()
                    if self.rc:
                        return
                elif t == 3:
                    ln = int.from_bytes(body[:2], "big")
                    self.publishes.append({"topic": body[2:2 + ln].decode(), "payload": body[2 + ln:], "retain": bool(b0 & 1), "qos": (b0 >> 1) & 3})
                    if self.drop_after and len(self.publishes) >= self.drop_after:
                        w.close()
                        return
                elif t == 12:
                    self.pings += 1
                    if self.pingresp:
                        w.write(b"\xd0\x00")
                        await w.drain()
                elif t == 14:
                    self.disconnects += 1
                    return
        except (asyncio.IncompleteReadError, ConnectionError):
            return


async def test_publish_ping_and_clean_disconnect():
    b = await Broker().start()
    c = mqtt.MqttClient("127.0.0.1", b.port, "cid", "user", "pw", will=("autocan/x/status", b"offline", True), ping_every=0.1)
    await c.connect()
    await c.publish("autocan/x/state/speed", "42.5")
    await c.publish("autocan/x/status", b"online", True)
    await asyncio.sleep(0.45)
    await c.close()
    await asyncio.sleep(0.05)
    assert [(p["topic"], p["payload"], p["retain"], p["qos"]) for p in b.publishes] == [("autocan/x/state/speed", b"42.5", False, 0),
                                                                                       ("autocan/x/status", b"online", True, 0),
                                                                                       # a clean DISCONNECT drops the will, so the client says offline itself
                                                                                       ("autocan/x/status", b"offline", True, 0)]
    assert b.pings >= 1 and b.disconnects == 1 and not c.connected
    flags = b.connects[0]["flags"]
    assert flags & 0x80 and flags & 0x40 and flags & 0x04 and flags & 0x20 and flags & 0x02
    assert b.connects[0]["fields"] == [b"cid", b"autocan/x/status", b"offline", b"user", b"pw"]
    await b.stop()


@pytest.mark.parametrize("rc,word", [(4, "wachtwoord"), (5, "rechten"), (3, "niet beschikbaar")])
async def test_connack_errors_are_plain_dutch(rc, word):
    b = await Broker(rc=rc).start()
    with pytest.raises(mqtt.MqttError, match=word):
        await mqtt.MqttClient("127.0.0.1", b.port).connect()
    await b.stop()


async def test_silent_broker_times_out_instead_of_hanging(monkeypatch):
    monkeypatch.setattr(mqtt, "CONNECT_TIMEOUT", 0.3)
    b = await Broker(silent=True).start()
    with pytest.raises(mqtt.MqttError, match="antwoordt niet"):
        await asyncio.wait_for(mqtt.MqttClient("127.0.0.1", b.port).connect(), 3)
    await b.stop()


async def test_refused_connection_and_not_mqtt():
    with pytest.raises(mqtt.MqttError, match="Geen verbinding"):
        await mqtt.MqttClient("127.0.0.1", 1).connect()

    async def junk(r, w):
        w.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
        await w.drain()
        w.close()
    srv = await asyncio.start_server(junk, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    with pytest.raises(mqtt.MqttError, match="geen MQTT|niet als een MQTT"):
        await mqtt.MqttClient("127.0.0.1", port).connect()
    srv.close()


async def test_dropped_connection_is_noticed_and_publish_fails_cleanly():
    b = await Broker(drop_after=1).start()
    lost = []
    c = mqtt.MqttClient("127.0.0.1", b.port)
    c.on_lost = lost.append
    await c.connect()
    await c.publish("a/b", "1")
    await asyncio.sleep(0.2)
    assert not c.connected and lost
    with pytest.raises(mqtt.MqttError):
        await c.publish("a/b", "2")
    await c.close()
    await b.stop()


async def test_dead_broker_without_pingresp_is_detected():
    b = await Broker(pingresp=False).start()
    c = mqtt.MqttClient("127.0.0.1", b.port, ping_every=0.1, dead_after=0.3)
    await c.connect()
    await asyncio.sleep(0.8)
    assert not c.connected and "keep-alive" in (c.error or "")
    await c.close()
    await b.stop()


# ---- pure formats -------------------------------------------------------------------------------------------------------------
def test_line_protocol_escaping_types_and_timestamp():
    line = ig.line_protocol({"speed": 50, "rpm": 2100.5, "ok": True, "naam": 'a "b" \\c', "x y,z=1": 1, "bad": float("nan")},
                            {"auto": "Mijn auto, 2e", "leeg": None}, "meet ing", 1556813561.098)
    assert line == ('meet\\ ing,auto=Mijn\\ auto\\,\\ 2e naam="a \\"b\\" \\\\c",ok=true,rpm=2100.5,speed=50.0,x\\ y\\,z\\=1=1.0 1556813561098000000')
    assert ig.line_protocol({"nan": float("nan")}, None) is None
    assert "1556813561" not in ig.line_protocol({"a": 1}, None)


def test_home_assistant_discovery_payload():
    topic, p = ig.ha_discovery("autocan", "abc", {"name": "Giulia", "make": "Alfa Romeo"}, "coolant_temp", "Koelvloeistof", "°C", "homeassistant", True)
    assert topic == "homeassistant/sensor/autocan_abc_coolant_temp/config"
    assert p["state_topic"] == "autocan/abc/state/coolant_temp" and p["availability_topic"] == "autocan/abc/status"
    assert p["device_class"] == "temperature" and p["unit_of_measurement"] == "°C" and p["state_class"] == "measurement"
    assert p["device"] == {"identifiers": ["autocan_abc"], "name": "Giulia", "manufacturer": "Alfa Romeo", "model": "OBD/CAN-gegevens"}
    _, sp = ig.ha_discovery("autocan", "abc", {}, "speed", "Snelheid", "km/u", "homeassistant", True)
    assert sp["unit_of_measurement"] == "km/h" and sp["device_class"] == "speed"          # HA wants km/h
    _, tp = ig.ha_discovery("autocan", "abc", {}, "afgeleid.versnelling", "Versnelling", "", "homeassistant", False)
    assert "unit_of_measurement" not in tp and "state_class" not in tp and "afgeleid_versnelling" in tp["unique_id"]


# ---- manager ------------------------------------------------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(ig, "MIN_INTERVAL", 0.05)
    monkeypatch.setattr(ig, "BACKOFF_START", 0.1)


def make(tmp_path):
    bus = SignalBus()
    car = {"id": "abc", "name": "Giulia", "make": "Alfa Romeo"}
    return bus, ig.Integrations(tmp_path, bus, lambda: car, lambda: "ZARFAEBN7J7000000")


def feed(bus):
    bus.publish("speed", 50.0, "km/u", "obd", "Snelheid")
    bus.publish("rpm", 2100, "tpm", "obd", "Motortoerental")


async def test_everything_is_off_by_default_and_nothing_starts(tmp_path):
    bus, m = make(tmp_path)
    g = m.get()
    assert all(not g["config"][k]["enabled"] for k in ("mqtt", "http", "influx"))
    assert all(s["state"] == "uit" for s in g["state"].values())
    await m.start()
    assert m._tasks == {}
    assert "blijven op deze computer" in g["privacy_nl"]


async def test_enabling_needs_a_human_and_validates(tmp_path):
    bus, m = make(tmp_path)
    with pytest.raises(Blocked):
        await m.put({"mqtt": {"enabled": True, "host": "x"}}, human=False)
    with pytest.raises(Blocked):
        await m.test("mqtt", human=False)
    for bad in ({"mqtt": {"enabled": True}}, {"mqtt": {"host": "a b"}}, {"mqtt": {"port": 70000}}, {"mqtt": {"base_topic": "a/#"}},
                {"mqtt": {"signals": ["gps.lat"]}}, {"mqtt": {"signals": "speed"}}, {"http": {"enabled": True}}, {"http": {"url": "ftp://x"}},
                {"http": {"url": "http://u:p@x"}}, {"influx": {"enabled": True, "url": "http://x", "version": 2}},
                {"influx": {"enabled": True, "url": "http://x", "version": 1}}, {"mqtt": {"interval_s": 0.001}},
                {"include_vin": "ja"}, {"mqtt": "x"}):
        with pytest.raises(BadRequest):
            await m.put(bad, human=True)
    assert not m.get()["config"]["mqtt"]["enabled"]               # nothing half-applied


async def test_secrets_are_private_and_never_returned(tmp_path):
    bus, m = make(tmp_path)
    out = await m.put({"mqtt": {"host": "broker.lan", "username": "u", "password": "geheim"}}, human=True)
    assert out["config"]["mqtt"]["has_password"] is True and "geheim" not in json.dumps(out)
    assert "geheim" not in (tmp_path / "integrations.json").read_text()
    p = tmp_path / "integrations.secret.json"
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600 and "geheim" in p.read_text()
    assert ig.Integrations(tmp_path, bus).get()["config"]["mqtt"]["has_password"] is True
    out = await m.put({"mqtt": {"password": ""}}, human=True)
    assert out["config"]["mqtt"]["has_password"] is False


async def test_mqtt_end_to_end_with_ha_discovery_and_lwt(tmp_path):
    b = await Broker().start()
    bus, m = make(tmp_path)
    feed(bus)
    await m.put({"mqtt": {"enabled": True, "host": "127.0.0.1", "port": b.port, "interval_s": 0.05, "signals": ["speed", "rpm", "coolant_temp"]}}, human=True)
    await asyncio.sleep(0.5)
    topics = {p["topic"]: p for p in b.publishes}
    assert topics["autocan/abc/status"]["payload"] == b"online" and topics["autocan/abc/status"]["retain"]
    assert topics["autocan/abc/state/speed"]["payload"] == b"50.0" and topics["autocan/abc/state/rpm"]["payload"] == b"2100"
    assert "autocan/abc/state/coolant_temp" not in topics                       # never seen: not sent, not invented
    disc = json.loads(topics["homeassistant/sensor/autocan_abc_speed/config"]["payload"])
    assert topics["homeassistant/sensor/autocan_abc_speed/config"]["retain"] and disc["unit_of_measurement"] == "km/h"
    assert b.connects[0]["fields"][1:3] == [b"autocan/abc/status", b"offline"]    # last will
    assert m.state["mqtt"]["state"] == "verbonden" and m.state["mqtt"]["sent"] >= 2
    before = len(b.publishes)
    bus.publish("speed", 55.0, "km/u", "obd", "Snelheid")
    await asyncio.sleep(0.3)
    new = [p for p in b.publishes[before:] if p["topic"].endswith("state/speed")]
    assert new and new[-1]["payload"] == b"55.0"
    assert len([p for p in b.publishes if p["topic"].endswith("state/rpm")]) == 1   # unchanged value: not resent each interval
    await m.put({"mqtt": {"enabled": False}}, human=True)
    await asyncio.sleep(0.1)
    assert b.disconnects == 1 and m.state["mqtt"]["state"] == "uit"
    await b.stop()


async def test_mqtt_retries_after_failure_and_reports_plainly(tmp_path):
    bus, m = make(tmp_path)
    feed(bus)
    await m.put({"mqtt": {"enabled": True, "host": "127.0.0.1", "port": 1, "interval_s": 0.05}}, human=True)
    await asyncio.sleep(0.25)
    assert m.state["mqtt"]["state"] == "fout" and "Geen verbinding" in m.state["mqtt"]["last_error_nl"]
    b = await Broker().start()
    await m.put({"mqtt": {"port": b.port}}, human=True)
    await asyncio.sleep(0.4)
    assert m.state["mqtt"]["state"] == "verbonden"
    await m.stop()
    await b.stop()


async def test_stale_values_are_not_sent(tmp_path):
    bus, m = make(tmp_path)
    bus.publish("speed", 50.0, "km/u", "obd", "Snelheid", t=m._clock() - 60)
    assert m.snapshot(["speed"]) == {}
    bus.publish("speed", float("inf"), "km/u", "obd", "Snelheid")
    assert m.snapshot(["speed"]) == {}


# ---- http + influx ------------------------------------------------------------------------------------------------------------
class Sink:
    def __init__(self, status=200):
        self.hits, self.status = [], status
        app = web.Application()
        app.router.add_post("/hook", self.h)
        app.router.add_post("/api/v2/write", self.h)
        app.router.add_post("/write", self.h)
        app.router.add_post("/redir", self.redir)
        self.server = TestServer(app)

    async def h(self, r):
        self.hits.append({"path": r.path, "query": dict(r.query), "headers": dict(r.headers), "body": await r.text()})
        return web.Response(status=self.status, text="nee" if self.status >= 400 else "ok")

    async def redir(self, r):
        raise web.HTTPFound("http://169.254.169.254/")


async def test_http_push_with_token_and_backoff(tmp_path):
    sink = Sink(status=500)
    await sink.server.start_server()
    bus, m = make(tmp_path)
    feed(bus)
    await m.put({"http": {"enabled": True, "url": str(sink.server.make_url("/hook")), "interval_s": 0.05, "token": "tok123"}}, human=True)
    await asyncio.sleep(0.3)
    assert m.state["http"]["state"] == "fout" and "500" in m.state["http"]["last_error_nl"]
    sink.status = 200
    await asyncio.sleep(0.6)
    assert m.state["http"]["state"] == "verbonden" and m.state["http"]["sent"] >= 1
    hit = sink.hits[-1]
    body = json.loads(hit["body"])
    assert hit["headers"]["Authorization"] == "Bearer tok123"
    assert body["values"]["speed"]["v"] == 50.0 and body["car"] == "Giulia" and "vin" not in body
    await m.stop()
    await sink.server.close()


async def test_http_does_not_follow_redirects(tmp_path):
    sink = Sink()
    await sink.server.start_server()
    bus, m = make(tmp_path)
    feed(bus)
    await m.put({"http": {"enabled": True, "url": str(sink.server.make_url("/redir")), "interval_s": 0.05}}, human=True)
    await asyncio.sleep(0.3)
    assert m.state["http"]["state"] == "fout" and "302" in m.state["http"]["last_error_nl"]
    await m.stop()
    await sink.server.close()


async def test_vin_only_when_asked(tmp_path):
    sink = Sink()
    await sink.server.start_server()
    bus, m = make(tmp_path)
    feed(bus)
    await m.put({"include_vin": True, "http": {"url": str(sink.server.make_url("/hook"))}}, human=True)
    assert (await m.test("http", human=True))["ok"] is True
    assert json.loads(sink.hits[-1]["body"])["vin"] == "ZARFAEBN7J7000000"
    await sink.server.close()


async def test_influx_v2_and_v1_requests(tmp_path):
    sink = Sink()
    await sink.server.start_server()
    bus, m = make(tmp_path)
    feed(bus)
    base = str(sink.server.make_url("")).rstrip("/")
    await m.put({"influx": {"enabled": False, "url": base, "version": 2, "org": "thuis", "bucket": "auto", "token": "T0k"}}, human=True)
    assert (await m.test("influx", human=True))["ok"] is True
    h = sink.hits[-1]
    assert h["path"] == "/api/v2/write" and h["query"] == {"org": "thuis", "bucket": "auto", "precision": "ns"}
    assert h["headers"]["Authorization"] == "Token T0k"
    assert h["body"].startswith("autocan,auto=Giulia ") and "speed=50.0" in h["body"] and "rpm=2100.0" in h["body"]
    await m.put({"influx": {"version": 1, "db": "obd"}}, human=True)
    assert (await m.test("influx", human=True))["ok"] is True
    assert sink.hits[-1]["path"] == "/write" and sink.hits[-1]["query"]["db"] == "obd"
    await sink.server.close()


async def test_test_button_reports_failures_in_plain_dutch(tmp_path):
    bus, m = make(tmp_path)
    r = await m.test("mqtt", human=True)
    assert r["ok"] is False and "broker" in r["message_nl"]
    await m.put({"http": {"url": "http://127.0.0.1:1/x"}}, human=True)
    r = await m.test("http", human=True)
    assert r["ok"] is False and "Geen verbinding" in r["message_nl"]
    with pytest.raises(BadRequest):
        await m.test("pigeon", human=True)


def test_preview_shows_exactly_what_would_leave(tmp_path):
    bus, m = make(tmp_path)
    feed(bus)
    p = m.preview()
    assert {x["topic"]: x["payload"] for x in p["mqtt"]["messages"]}["autocan/abc/state/speed"] == "50.0"
    assert p["http"]["values"]["rpm"]["v"] == 2100 and p["influx"]["line"].startswith("autocan,auto=Giulia")
    assert "vin" not in p["http"]


async def test_clean_close_leaves_the_retained_status_offline_and_a_client_without_will_sends_nothing_extra():
    b = await Broker().start()
    c = mqtt.MqttClient("127.0.0.1", b.port, "cid", will=("autocan/y/status", b"offline", True))
    await c.connect()
    await c.publish("autocan/y/status", b"online", True)
    await c.close()
    await asyncio.sleep(0.05)
    status = [p for p in b.publishes if p["topic"] == "autocan/y/status"]
    assert [p["payload"] for p in status] == [b"online", b"offline"] and status[-1]["retain"] is True
    b2 = await Broker().start()
    c2 = mqtt.MqttClient("127.0.0.1", b2.port, "cid2")
    await c2.connect()
    await c2.close()
    await asyncio.sleep(0.05)
    assert b2.publishes == [] and b2.disconnects == 1
    await b.stop()
    await b2.stop()
