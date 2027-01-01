"""A small asyncio MQTT 3.1.1 client: connect, publish and subscribe (QoS 0), keep alive, last will, clean close. Nothing else.

Why hand-rolled instead of paho-mqtt: AutoCAN PUBLISHES (sensor values and Home Assistant discovery) at QoS 0, which is a few
dozen lines of the wire protocol, and paho would be a new dependency with its own thread (pyproject.toml is not ours to change).
Wire format from the OASIS MQTT 3.1.1 standard (docs.oasis-open.org/mqtt/mqtt/v3.1.1/os/mqtt-v3.1.1-os.html, sections 2 and 3, read
2026-11): CONNECT 0x10 with protocol name "MQTT" and level 4, flags (user name b7, password b6, will retain b5, will QoS b4-3, will
flag b2, clean session b1), keep alive in seconds; CONNACK 0x20 with return codes 0-5; PUBLISH 0x30|retain, no packet id at QoS 0,
topic names without wildcards; SUBSCRIBE 0x82 with packet id and (filter, QoS) pairs, SUBACK 0x90 with a code per filter (0x80 = refused); PINGREQ C0 00, PINGRESP D0 00, DISCONNECT E0 00; Remaining Length = 1-4 bytes of 7 bits.

NOT tested against a real broker (none was available): tests use a fake broker written from the same standard. First use with a real
broker (Mosquitto, Home Assistant add-on) is therefore the real test; the UI's "test"-button exists for that.
Never hangs: every connect, write and read has a timeout; a dead connection is noticed by the keep-alive reader and reported.
"""
from __future__ import annotations

import asyncio
import logging
import ssl
import time
from typing import Callable

from ..core.model import AdapterError

log = logging.getLogger("autocan.extras.mqtt")

CONNECT_TIMEOUT = 10.0
WRITE_TIMEOUT = 5.0
MAX_PACKET = 256 * 1024
CONNACK_NL = {1: "De broker accepteert dit protocol niet (MQTT 3.1.1 nodig).", 2: "De broker weigert de client-naam.",
              3: "De broker is niet beschikbaar.", 4: "Verkeerde gebruikersnaam of wachtwoord.",
              5: "Niet toegestaan: controleer gebruikersnaam en rechten op de broker."}


class MqttError(AdapterError):
    """Connection or protocol problem (Dutch text)."""


def encode_len(n: int) -> bytes:
    if not 0 <= n <= 268_435_455:
        raise MqttError("Bericht te groot voor MQTT.")
    out = bytearray()
    while True:
        b, n = n % 128, n // 128
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def utf8(s: str) -> bytes:
    b = s.encode("utf-8")
    if len(b) > 65535 or b"\x00" in b:
        raise MqttError("Ongeldige tekst in een MQTT-veld.")
    return len(b).to_bytes(2, "big") + b


def check_topic(topic: str) -> None:
    if not topic or any(c in topic for c in "+#\x00") or len(topic.encode("utf-8")) > 65535:
        raise MqttError(f"Ongeldig MQTT-onderwerp: {topic!r} (geen leeg onderwerp, geen + of #).")


def connect_packet(client_id: str, keepalive: int, username: str | None = None, password: str | None = None,
                   will: tuple[str, bytes, bool] | None = None, clean: bool = True) -> bytes:
    flags = 0x02 if clean else 0
    payload = utf8(client_id)
    if will is not None:
        check_topic(will[0])
        flags |= 0x04 | (0x20 if will[2] else 0)
        payload += utf8(will[0]) + len(will[1]).to_bytes(2, "big") + will[1]
    if username is not None:
        flags |= 0x80
        payload += utf8(username)
        if password is not None:
            flags |= 0x40
            payload += len(password.encode()).to_bytes(2, "big") + password.encode()
    var = utf8("MQTT") + bytes([4, flags]) + keepalive.to_bytes(2, "big")
    body = var + payload
    return b"\x10" + encode_len(len(body)) + body


def publish_packet(topic: str, payload: bytes, retain: bool = False) -> bytes:
    check_topic(topic)
    if len(payload) > MAX_PACKET:
        raise MqttError("Bericht te groot.")
    body = utf8(topic) + payload
    return bytes([0x30 | (1 if retain else 0)]) + encode_len(len(body)) + body


def subscribe_packet(packet_id: int, topic_filter: str) -> bytes:
    body = packet_id.to_bytes(2, "big") + utf8(topic_filter) + b"\x00"
    return b"\x82" + encode_len(len(body)) + body


def parse_publish(flags: int, body: bytes) -> tuple[str, bytes] | None:
    """(topic, payload) of an incoming PUBLISH; None when it is not well formed."""
    n = int.from_bytes(body[:2], "big")
    start = 2 + n + (2 if flags >> 1 & 3 else 0)             # a packet id follows the topic only above QoS 0
    if len(body) < start:
        return None
    try:
        return body[2:2 + n].decode("utf-8"), body[start:]
    except UnicodeDecodeError:
        return None


class MqttClient:
    def __init__(self, host: str, port: int = 1883, client_id: str = "autocan", username: str | None = None, password: str | None = None,
                 tls: bool = False, keepalive: int = 30, will: tuple[str, bytes, bool] | None = None,
                 ssl_context: ssl.SSLContext | None = None, ping_every: float | None = None, dead_after: float | None = None):
        self.host, self.port, self.client_id = host, port, client_id
        self.username, self.password, self.tls = username, password, tls
        self.keepalive = max(5, min(600, int(keepalive)))
        self.will = will
        self._ctx = ssl_context
        self._ping_every = ping_every        # test hooks; normally keepalive / 2 and keepalive * 1.5 (the standard's 1.5 factor)
        self._dead_after = dead_after
        self._r: asyncio.StreamReader | None = None
        self._w: asyncio.StreamWriter | None = None
        self._reader_task: asyncio.Task | None = None
        self._ping_task: asyncio.Task | None = None
        self.connected = False
        self.error: str | None = None
        self.last_rx = 0.0
        self.on_lost: Callable[[str], None] | None = None
        self.on_message: Callable[[str, bytes, bool], None] | None = None      # (topic, payload, was kept by the broker)
        self.refused = False                                                   # the broker refused a subscription
        self._write_lock = asyncio.Lock()

    async def connect(self) -> None:
        await self.close()
        try:
            ctx = (self._ctx or ssl.create_default_context()) if self.tls else None
            self._r, self._w = await asyncio.wait_for(asyncio.open_connection(self.host, self.port, ssl=ctx), CONNECT_TIMEOUT)
        except asyncio.TimeoutError:
            raise MqttError(f"Geen verbinding met {self.host}:{self.port} binnen {CONNECT_TIMEOUT:.0f} s.") from None
        except ssl.SSLError as e:
            raise MqttError(f"Beveiligde verbinding mislukt: {e.reason or e}.") from None
        except OSError as e:
            raise MqttError(f"Geen verbinding met {self.host}:{self.port}: {e.strerror or e}.") from None
        try:
            self._w.write(connect_packet(self.client_id, self.keepalive, self.username, self.password, self.will))
            await asyncio.wait_for(self._w.drain(), WRITE_TIMEOUT)
            head = await asyncio.wait_for(self._r.readexactly(4), CONNECT_TIMEOUT)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, OSError):
            await self.close()
            raise MqttError("De broker antwoordt niet op de aanmelding. Is dit wel een MQTT-poort?") from None
        if head[0] != 0x20 or head[1] != 2:
            await self.close()
            raise MqttError("De server antwoordt niet als een MQTT-broker.")
        if head[3] != 0:
            await self.close()
            raise MqttError(CONNACK_NL.get(head[3], f"De broker weigert de verbinding (code {head[3]})."))
        self.connected, self.error, self.last_rx = True, None, time.monotonic()
        self._reader_task = asyncio.create_task(self._read_loop(), name="mqtt-read")
        self._ping_task = asyncio.create_task(self._ping_loop(), name="mqtt-ping")

    async def _read_loop(self) -> None:
        r = self._r
        try:
            while True:
                b0 = (await r.readexactly(1))[0]
                n, shift = 0, 0
                for _ in range(4):
                    b = (await r.readexactly(1))[0]
                    n |= (b & 0x7F) << shift
                    shift += 7
                    if not b & 0x80:
                        break
                else:
                    raise MqttError("Ongeldig bericht van de broker.")
                if n > MAX_PACKET:
                    raise MqttError("Te groot bericht van de broker.")
                body = await r.readexactly(n) if n else b""
                self.last_rx = time.monotonic()
                if b0 >> 4 == 9 and body[2:3] == b"\x80":
                    self.refused = True
                    log.warning("MQTT: de broker weigert het meelezen van berichten")
                elif b0 >> 4 == 3 and self.on_message is not None:
                    got = parse_publish(b0 & 0x0F, body)
                    if got is not None:
                        try:
                            self.on_message(*got, bool(b0 & 1))
                        except Exception:  # noqa: BLE001 - a broken listener must not end the connection
                            log.exception("on_message faalde")
        except asyncio.CancelledError:
            raise
        except (asyncio.IncompleteReadError, OSError, MqttError) as e:
            self._lost(f"De verbinding met de broker is weggevallen ({e or 'verbroken'}).")

    async def _ping_loop(self) -> None:
        try:
            while self.connected:
                await asyncio.sleep(self._ping_every or self.keepalive / 2)
                if time.monotonic() - self.last_rx > (self._dead_after or self.keepalive * 1.5):
                    self._lost("De broker antwoordt niet meer (keep-alive verlopen).")
                    return
                await self._write(b"\xc0\x00")
        except asyncio.CancelledError:
            raise
        except MqttError as e:
            self._lost(str(e))

    def _lost(self, why: str) -> None:
        if self.connected:
            self.connected, self.error = False, why
            log.warning("MQTT: %s", why)
            if self.on_lost:
                try:
                    self.on_lost(why)
                except Exception:  # noqa: BLE001
                    log.exception("on_lost faalde")
        w, self._w = self._w, None
        if w is not None:
            w.close()

    async def _write(self, data: bytes) -> None:
        w = self._w
        if w is None or not self.connected:
            raise MqttError(self.error or "Niet verbonden met de broker.")
        async with self._write_lock:
            try:
                w.write(data)
                await asyncio.wait_for(w.drain(), WRITE_TIMEOUT)
            except (asyncio.TimeoutError, OSError, ConnectionError) as e:
                self._lost(f"Versturen naar de broker mislukt ({type(e).__name__}).")
                raise MqttError(self.error) from None

    async def publish(self, topic: str, payload: bytes | str, retain: bool = False) -> None:
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        await self._write(publish_packet(topic, payload, retain))

    async def subscribe(self, topic_filter: str) -> None:
        await self._write(subscribe_packet(1, topic_filter))

    async def close(self) -> None:
        was = self.connected
        self.connected = False
        for t in (self._reader_task, self._ping_task):
            if t is not None and not t.done():
                t.cancel()
        for t in (self._reader_task, self._ping_task):
            if t is not None:
                try:
                    await asyncio.wait_for(t, 2.0)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):  # noqa: BLE001
                    pass
        self._reader_task = self._ping_task = None
        w, self._w, self._r = self._w, None, None
        if w is not None:
            try:
                if was:
                    if self.will is not None:
                        # MQTT 3.1.1 drops the will on a clean DISCONNECT, so say it ourselves: Home Assistant must see 'offline'
                        w.write(publish_packet(self.will[0], self.will[1], self.will[2]))
                    w.write(b"\xe0\x00")
                    await asyncio.wait_for(w.drain(), 1.0)
            except (asyncio.TimeoutError, OSError, ConnectionError):
                pass
            w.close()
            try:
                await asyncio.wait_for(w.wait_closed(), 2.0)
            except (asyncio.TimeoutError, OSError, ConnectionError, ssl.SSLError):
                pass
