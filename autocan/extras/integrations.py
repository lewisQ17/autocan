"""Integrations: MQTT (with Home Assistant discovery), HTTP push and InfluxDB line protocol. ALL OFF by default.

Privacy rules (shown in the UI text): nothing leaves this computer until a human enables a target here; only the signals the user
selected are sent; never the VIN (unless `include_vin` is switched on, and only in the HTTP/Influx tags), never a position (GPS
positions are not on the SignalBus at all). `put()` needs `human=True` (the routes pass it only for the UI's own token): an agent or a
script cannot switch a data flow to a third party on. Passwords and tokens are stored in a separate 0600 file and are never returned.

Formats (checked 2026-11):
* MQTT 3.1.1, QoS 0: see mqtt.py. Topics: `<base>/<car>/state/<key>` per signal, `<base>/<car>/status` = online/offline (retained, last
  will). Home Assistant discovery: topic `<prefix>/sensor/<object_id>/config` with default prefix `homeassistant`, JSON payload with
  `name`, `unique_id`, `state_topic`, `unit_of_measurement`, `device_class`, `state_class`, `availability_topic`, `device{identifiers,
  name, manufacturer, model}` (home-assistant.io/integrations/mqtt/, section MQTT discovery, read 2026-11). Discovery payloads are
  sent retained, so they survive a Home Assistant restart. We do not subscribe to Home Assistant's birth message; discovery is re-sent
  on every (re)connect.
* HTTP push: POST of a JSON document; redirects are not followed; TLS is verified; a bearer token is optional.
* InfluxDB line protocol: `measurement,tag=v field=1.5,other=2i 1556813561098000000` (ns precision by default); escapes: measurement
  comma+space, tag keys/values and field keys comma+equals+space, string values double-quote+backslash
  (docs.influxdata.com/influxdb/v2/reference/syntax/line-protocol/). Write endpoints used: v2 `POST /api/v2/write?org=&bucket=&precision=ns`
  with `Authorization: Token <token>`; v1 `POST /write?db=&precision=ns` (InfluxDB API reference; not re-read for this release).
Failures never stop the app: each target backs off (5 s doubling to 5 min) and shows its last error in plain Dutch.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import secrets as _secrets
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import aiohttp

from ..safejson import loads as safe_loads
from ..core.model import AdapterError, Blocked
from ..session.errors import BadRequest
from .common import JsonStore, num, text
from .mqtt import MqttClient, MqttError

log = logging.getLogger("autocan.extras.integrations")

KEY_RE = re.compile(r"^[a-z0-9_.]{1,80}$")
BASE_RE = re.compile(r"^[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+){0,3}$")
DEFAULT_SIGNALS = ["speed", "rpm", "coolant_temp", "engine_load", "ecu_voltage", "fuel_level"]
MAX_SIGNALS = 40
MAX_AGE_S = 10.0
MIN_INTERVAL = 1.0
BACKOFF_START, BACKOFF_MAX = 5.0, 300.0
HTTP_TIMEOUT = 10.0
PRIVACY_NL = ("Alles staat standaard uit en je gegevens blijven op deze computer. Zet je een koppeling aan, dan worden alleen de waarden die "
              "je hieronder kiest verstuurd, naar de server die je zelf invult. Het chassisnummer en je positie worden niet meegestuurd.")
HA_CLASS = {"°C": ("temperature", "°C"), "V": ("voltage", "V"), "kPa": ("pressure", "kPa"), "km/u": ("speed", "km/h"),
            "km/h": ("speed", "km/h"), "tpm": (None, "rpm"), "%": (None, "%"), "g/s": (None, "g/s"), "km": ("distance", "km")}

DEFAULTS: dict[str, Any] = {
    "version": 1, "include_vin": False,
    "mqtt": {"enabled": False, "host": "", "port": 1883, "tls": False, "username": None, "base_topic": "autocan",
             "ha_discovery": True, "discovery_prefix": "homeassistant", "listen": False, "interval_s": 5, "signals": list(DEFAULT_SIGNALS)},
    "http": {"enabled": False, "url": "", "interval_s": 10, "signals": list(DEFAULT_SIGNALS)},
    "influx": {"enabled": False, "url": "", "version": 2, "org": "", "bucket": "", "db": "", "username": None, "measurement": "autocan",
               "interval_s": 10, "signals": list(DEFAULT_SIGNALS)},
}
SECRET_FIELDS = {"mqtt": "password", "http": "token", "influx": "token"}


# ---- secrets: a separate 0600 file, never returned ---------------------------------------------------------------------------
def read_secrets(path: Path) -> dict:
    try:
        d = safe_loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write_secrets(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except OSError as e:
        raise BadRequest(f"Wachtwoord bewaren mislukt: {e.strerror or e}") from None


# ---- pure formatting --------------------------------------------------------------------------------------------------------
def _esc(s: str, chars: str) -> str:
    for c in chars:
        s = s.replace(c, "\\" + c)
    return s


def field_key(key: str) -> str:
    return _esc(key, ", =")


def line_protocol(values: dict[str, Any], tags: dict[str, str] | None = None, measurement: str = "autocan", t: float | None = None) -> str | None:
    """One InfluxDB line (None when there is no usable field). Floats stay floats, bools true/false, strings quoted, NaN/inf dropped."""
    fields = []
    for k in sorted(values):
        v = values[k]
        if isinstance(v, bool):
            fields.append(f"{field_key(k)}={'true' if v else 'false'}")
        elif isinstance(v, (int, float)):
            if isinstance(v, float) and not math.isfinite(v):
                continue
            fields.append(f"{field_key(k)}={float(v)!r}")                   # always a float: a field may not change type later
        elif isinstance(v, str):
            fields.append(f'{field_key(k)}="{_esc(v, chr(92) + chr(34))}"')
    if not fields:
        return None
    tag_s = "".join(f",{_esc(str(k), ', =')}={_esc(str(v), ', =')}" for k, v in sorted((tags or {}).items()) if v not in (None, ""))
    ts = f" {int(round(t * 1e6)) * 1000}" if t is not None else ""        # microsecond precision, ns unit (a float cannot hold ns)
    return f"{_esc(measurement, ', ')}{tag_s} {','.join(fields)}{ts}"


def ha_discovery(base: str, car_id: str, car: dict, key: str, label: str, unit: str, prefix: str, numeric: bool) -> tuple[str, dict]:
    """(topic, payload) of the Home Assistant discovery message for one sensor."""
    object_id = f"autocan_{car_id}_{key.replace('.', '_')}"
    payload: dict[str, Any] = {"name": label or key, "unique_id": object_id, "state_topic": f"{base}/{car_id}/state/{key}",
                               "availability_topic": f"{base}/{car_id}/status", "payload_available": "online",
                               "payload_not_available": "offline",
                               "device": {"identifiers": [f"autocan_{car_id}"], "name": car.get("name") or "Mijn auto",
                                          "manufacturer": car.get("make") or "AutoCAN", "model": car.get("model") or "OBD/CAN-gegevens"}}
    if numeric:
        dc, ha_unit = HA_CLASS.get(unit, (None, unit or None))
        if ha_unit:
            payload["unit_of_measurement"] = ha_unit
        if dc:
            payload["device_class"] = dc
        payload["state_class"] = "measurement"
    return f"{prefix}/sensor/{object_id}/config", payload


def _val_text(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return repr(round(v, 4))
    return str(v)


# ---- manager --------------------------------------------------------------------------------------------------------------
class Integrations:
    def __init__(self, home: Path, bus: Any, car_info: Callable[[], dict] | None = None, vin: Callable[[], str | None] | None = None,
                 clock: Callable[[], float] = time.time, http_session_factory: Callable[[], aiohttp.ClientSession] | None = None):
        self.home = Path(home)
        self._bus = bus
        self._car = car_info or (lambda: {})
        self._vin = vin or (lambda: None)
        self._clock = clock
        self._session_factory = http_session_factory or (lambda: aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT)))
        self._store = JsonStore(self.home / "integrations.json", lambda: json.loads(json.dumps(DEFAULTS)))
        cfg = self._store.data
        if not isinstance(cfg, dict):
            cfg = json.loads(json.dumps(DEFAULTS))
        for k, v in DEFAULTS.items():                       # fill what an older/damaged file lacks
            if isinstance(v, dict):
                merged = dict(v)
                merged.update(cfg.get(k) if isinstance(cfg.get(k), dict) else {})
                cfg[k] = merged
            else:
                cfg.setdefault(k, v)
        self._store.data = cfg
        self._store.settle()
        self._secrets = self._load_secrets()
        self._tasks: dict[str, asyncio.Task] = {}
        self.state: dict[str, dict] = {k: self._blank_state() for k in SECRET_FIELDS}
        self._mqtt: MqttClient | None = None
        self.on_outside: Callable[[str, str], Any] | None = None       # (name, text) of a message on <base>/<car>/in/<name>

    @staticmethod
    def _blank_state() -> dict:
        return {"state": "uit", "last_ok": None, "last_error_nl": None, "sent": 0, "next_retry_s": None}

    # ---- secrets (0600, never returned) ---------------------------------------------------------------------------------
    @property
    def _secret_path(self) -> Path:
        return self.home / "integrations.secret.json"

    def _load_secrets(self) -> dict:
        return read_secrets(self._secret_path)

    def _save_secrets(self) -> None:
        write_secrets(self._secret_path, self._secrets)

    # ---- config -------------------------------------------------------------------------------------------------------------
    def get(self) -> dict:
        cfg = json.loads(json.dumps(self._store.data))
        for name, field in SECRET_FIELDS.items():
            cfg[name]["has_" + field] = bool(self._secrets.get(name))
        return {"config": cfg, "state": self.state, "privacy_nl": PRIVACY_NL,
                "tested_nl": ("De MQTT-koppeling is getest met een nagebouwde broker, nog niet met Mosquitto of Home Assistant zelf; HTTP en "
                              "InfluxDB zijn getest met een testserver. Gebruik de testknop bij de eerste keer."), "preview": self.preview(),
                "defaults": {"signals": DEFAULT_SIGNALS}, "available_signals": self._available(),
                "help_nl": {"mqtt": "Stuur waarden naar een MQTT-broker, bijvoorbeeld die van Home Assistant. Met 'Home Assistant' aan verschijnen de "
                                    "waarden vanzelf als sensoren.",
                            "http": "Stuur de waarden elke paar seconden als JSON naar een eigen webadres.",
                            "influx": "Stuur de waarden naar InfluxDB (versie 1 of 2) in line-protocol."}}

    def _available(self) -> list[dict]:
        out = []
        try:
            for k, s in sorted(self._bus.snapshot().items()):
                if isinstance(s.get("v"), (int, float, str)) and not k.startswith("gps."):
                    out.append({"key": k, "label": s.get("label") or k, "unit": s.get("u", "")})
        except Exception:  # noqa: BLE001
            log.exception("signalen lijst faalde")
        return out

    @staticmethod
    def _signals(raw: Any) -> list[str]:
        if not isinstance(raw, list) or len(raw) > MAX_SIGNALS:
            raise BadRequest(f"Kies hoogstens {MAX_SIGNALS} waarden (een lijst).")
        out = []
        for k in raw:
            if not isinstance(k, str) or not KEY_RE.match(k.strip().lower()) or k.strip().lower().startswith("gps."):
                raise BadRequest(f"Ongeldige waarde in de lijst: {k!r}. (Positie wordt nooit verstuurd.)")
            if k.strip().lower() not in out:
                out.append(k.strip().lower())
        return out

    @staticmethod
    def _url(raw: Any, what: str, required: bool) -> str:
        if raw in (None, ""):
            if required:
                raise BadRequest(f"{what} is verplicht.")
            return ""
        if not isinstance(raw, str) or len(raw) > 500:
            raise BadRequest(f"{what} moet een webadres zijn.")
        u = urlsplit(raw.strip())
        if u.scheme not in ("http", "https") or not u.hostname:
            raise BadRequest(f"{what} moet beginnen met http:// of https:// en een computernaam bevatten.")
        if u.username or u.password:
            raise BadRequest(f"{what}: zet geen wachtwoord in het webadres; gebruik het token-veld.")
        return raw.strip().rstrip("/")

    def _clean(self, name: str, body: dict, cur: dict) -> dict:
        new = dict(cur)
        if "enabled" in body:
            if not isinstance(body["enabled"], bool):
                raise BadRequest("'enabled' moet true of false zijn.")
            new["enabled"] = body["enabled"]
        if "signals" in body:
            new["signals"] = self._signals(body["signals"])
        if "interval_s" in body:
            new["interval_s"] = float(num(body["interval_s"], "Het interval", MIN_INTERVAL, 3600, required=True))
        if name == "mqtt":
            if "host" in body:
                h = text(body["host"], "De broker", 253) or ""
                if h and not re.match(r"^[A-Za-z0-9.\-:\[\]]+$", h):
                    raise BadRequest("De naam van de broker bevat ongeldige tekens.")
                new["host"] = h
            if "port" in body:
                new["port"] = int(num(body["port"], "De poort", 1, 65535, required=True, integer=True))
            for k in ("tls", "ha_discovery", "listen"):
                if k in body:
                    if not isinstance(body[k], bool):
                        raise BadRequest(f"'{k}' moet true of false zijn.")
                    new[k] = body[k]
            if "username" in body:
                new["username"] = text(body["username"], "De gebruikersnaam", 120)
            for k, rx, label in (("base_topic", BASE_RE, "Het basis-onderwerp"), ("discovery_prefix", BASE_RE, "Het discovery-voorvoegsel")):
                if k in body:
                    v = text(body[k], label, 60, required=True)
                    if not rx.match(v):
                        raise BadRequest(f"{label} mag alleen letters, cijfers, - en _ bevatten (met / ertussen), zonder + of #.")
                    new[k] = v
            if new["enabled"] and not new["host"]:
                raise BadRequest("Vul het adres van de MQTT-broker in.")
        elif name == "http":
            if "url" in body:
                new["url"] = self._url(body["url"], "Het webadres", False)
            if new["enabled"] and not new["url"]:
                raise BadRequest("Vul het webadres in waarnaartoe verstuurd moet worden.")
        else:
            if "url" in body:
                new["url"] = self._url(body["url"], "Het InfluxDB-adres", False)
            if "version" in body:
                if body["version"] not in (1, 2):
                    raise BadRequest("InfluxDB-versie is 1 of 2.")
                new["version"] = body["version"]
            for k, label in (("org", "De organisatie"), ("bucket", "De bucket"), ("db", "De database"), ("username", "De gebruikersnaam")):
                if k in body:
                    new[k] = text(body[k], label, 120) or ("" if k != "username" else None)
            if "measurement" in body:
                new["measurement"] = text(body["measurement"], "De meetnaam", 60, required=True)
            if new["enabled"]:
                if not new["url"]:
                    raise BadRequest("Vul het InfluxDB-adres in.")
                if new["version"] == 2 and not (new["org"] and new["bucket"]):
                    raise BadRequest("Voor InfluxDB 2 zijn organisatie en bucket nodig.")
                if new["version"] == 1 and not new["db"]:
                    raise BadRequest("Voor InfluxDB 1 is een database nodig.")
        return new

    async def put(self, body: dict, human: bool = False) -> dict:
        if not human:
            raise Blocked("Dit kan alleen een mens vanuit de AutoCAN-app zelf instellen: het stuurt gegevens naar een andere server.")
        if not isinstance(body, dict):
            raise BadRequest("Verwacht een JSON-object.")
        cfg = json.loads(json.dumps(self._store.data))
        secrets = dict(self._secrets)
        changed: list[str] = []
        if "include_vin" in body:
            if not isinstance(body["include_vin"], bool):
                raise BadRequest("'include_vin' moet true of false zijn.")
            cfg["include_vin"] = body["include_vin"]
        for name, field in SECRET_FIELDS.items():
            sec = body.get(name)
            if sec is None:
                continue
            if not isinstance(sec, dict):
                raise BadRequest(f"'{name}' moet een object zijn.")
            cfg[name] = self._clean(name, sec, cfg[name])
            if field in sec:
                v = sec[field]
                if v in (None, ""):
                    secrets.pop(name, None)
                elif isinstance(v, str) and len(v) <= 500:
                    secrets[name] = v
                else:
                    raise BadRequest("Het wachtwoord/token is ongeldig of te lang.")
                changed.append(name)
        if changed:
            old, self._secrets = self._secrets, secrets
            try:
                self._save_secrets()
            except BadRequest:
                self._secrets = old
                raise
        self._store.data = cfg
        self._store.save()
        await self.reload()
        return self.get()

    # ---- what would be sent -----------------------------------------------------------------------------------------------
    def snapshot(self, keys: list[str], now: float | None = None) -> dict[str, dict]:
        """Fresh values of the selected signals {key: {v, u, label, t}}. Unknown or stale ones are simply left out."""
        now = self._clock() if now is None else now
        out: dict[str, dict] = {}
        for k in keys:
            s = self._bus.get(k)
            if s is None:
                continue
            if now - s.t > MAX_AGE_S or s.t - now > 5.0:
                continue
            if isinstance(s.value, float) and not math.isfinite(s.value):
                continue
            out[s.key] = {"v": s.value, "u": s.unit, "label": s.label or s.key, "t": s.t}
        return out

    def _car_id(self) -> str:
        c = self._car() or {}
        cid = str(c.get("id") or "auto")
        return re.sub(r"[^a-z0-9_]", "_", cid.lower())[:30] or "auto"

    def _tags(self) -> dict:
        c = self._car() or {}
        tags = {"auto": c.get("name") or None}
        if self._store.data.get("include_vin") and self._vin():
            tags["vin"] = self._vin()
        return tags

    def preview(self) -> dict:
        """The exact payloads each target would send right now (also when it is off), so the user sees what leaves."""
        cfg = self._store.data
        out: dict[str, Any] = {}
        m = self.snapshot(cfg["mqtt"]["signals"])
        base, cid = cfg["mqtt"]["base_topic"], self._car_id()
        first = next(iter(m.items()), None)
        k0, v0 = first if first else ("speed", {"v": 0, "u": "km/u", "label": "Snelheid"})
        topic, payload = ha_discovery(base, cid, self._car() or {}, k0, v0["label"], v0["u"], cfg["mqtt"]["discovery_prefix"],
                                      isinstance(v0["v"], (int, float)) and not isinstance(v0["v"], bool))
        out["mqtt"] = {"messages": [{"topic": f"{base}/{cid}/state/{k}", "payload": _val_text(v["v"])} for k, v in m.items()][:50],
                       "discovery_example": {"topic": topic, "payload": payload}}
        h = self.snapshot(cfg["http"]["signals"])
        out["http"] = self._http_body(h)
        i = self.snapshot(cfg["influx"]["signals"])
        out["influx"] = {"line": line_protocol({k: v["v"] for k, v in i.items()}, self._tags(), cfg["influx"]["measurement"], self._clock())}
        return out

    def _http_body(self, snap: dict) -> dict:
        body: dict[str, Any] = {"t": round(self._clock(), 3), "values": {k: {"v": v["v"], "u": v["u"], "label": v["label"]} for k, v in snap.items()}}
        c = self._car() or {}
        if c.get("name"):
            body["car"] = c["name"]
        if self._store.data.get("include_vin") and self._vin():
            body["vin"] = self._vin()
        return body

    # ---- running -------------------------------------------------------------------------------------------------------------
    async def start(self) -> None:
        await self.reload()

    async def reload(self) -> None:
        await self.stop()
        cfg = self._store.data
        for name, fn in (("mqtt", self._run_mqtt), ("http", self._run_http), ("influx", self._run_influx)):
            if cfg[name]["enabled"]:
                self.state[name] = {**self._blank_state(), "state": "verbinden"}
                self._tasks[name] = asyncio.get_running_loop().create_task(fn(), name=f"integratie-{name}")
            else:
                self.state[name] = self._blank_state()

    async def stop(self) -> None:
        tasks, self._tasks = self._tasks, {}
        for t in tasks.values():
            t.cancel()
        for t in tasks.values():
            try:
                await asyncio.wait_for(t, 5.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):  # noqa: BLE001
                pass
        if self._mqtt is not None:
            await self._mqtt.close()
            self._mqtt = None
        for name in self.state:
            self.state[name] = self._blank_state()

    def _fail(self, name: str, why: str, wait: float) -> None:
        self.state[name].update(state="fout", last_error_nl=why, next_retry_s=round(wait))
        log.warning("integratie %s: %s (nieuwe poging over %.0f s)", name, why, wait)

    def _ok(self, name: str, n: int = 1) -> None:
        st = self.state[name]
        st.update(state="verbonden", last_ok=self._clock(), last_error_nl=None, next_retry_s=None)
        st["sent"] += n

    async def _run_mqtt(self) -> None:
        wait = BACKOFF_START
        while True:
            cfg = self._store.data["mqtt"]
            cid = self._car_id()
            base = cfg["base_topic"]
            client = MqttClient(cfg["host"], cfg["port"], f"autocan-{_secrets.token_hex(3)}", cfg["username"],
                                self._secrets.get("mqtt"), cfg["tls"], 30, will=(f"{base}/{cid}/status", b"offline", True))
            self._mqtt = client
            last: dict[str, Any] = {}
            last_sent = 0.0
            try:
                await client.connect()
                await client.publish(f"{base}/{cid}/status", b"online", True)
                self._ok("mqtt", 0)
                if cfg.get("listen") is True:
                    client.on_message = self._incoming
                    await client.subscribe(f"{base}/{cid}/in/+")
                announced: set[str] = set()
                wait = BACKOFF_START
                while client.connected:
                    cfg = self._store.data["mqtt"]
                    snap = self.snapshot(cfg["signals"])
                    now = time.monotonic()
                    n = 0
                    for k, v in snap.items():
                        if cfg["ha_discovery"] and k not in announced:
                            topic, payload = ha_discovery(base, cid, self._car() or {}, k, v["label"], v["u"], cfg["discovery_prefix"],
                                                          isinstance(v["v"], (int, float)) and not isinstance(v["v"], bool))
                            await client.publish(topic, json.dumps(payload, ensure_ascii=False), True)
                            announced.add(k)
                        if last.get(k) != v["v"] or now - last_sent >= 60:
                            await client.publish(f"{base}/{cid}/state/{k}", _val_text(v["v"]))
                            last[k] = v["v"]
                            n += 1
                    if now - last_sent >= 60:
                        last_sent = now
                    self.state["mqtt"]["sent"] += n
                    self.state["mqtt"]["last_ok"] = self._clock() if n else self.state["mqtt"]["last_ok"]
                    await asyncio.sleep(cfg["interval_s"])
                raise MqttError(client.error or "Verbinding verbroken.")
            except asyncio.CancelledError:
                raise
            except AdapterError as e:
                self._fail("mqtt", str(e), wait)
            except Exception as e:  # noqa: BLE001 - never kill the loop
                log.exception("MQTT-lus faalde")
                self._fail("mqtt", f"Onverwachte fout ({type(e).__name__}).", wait)
            finally:
                await client.close()
            await asyncio.sleep(wait)
            wait = min(BACKOFF_MAX, wait * 2)

    def _incoming(self, topic: str, payload: bytes, kept: bool) -> None:
        """A kept message is an old one that the broker repeats at every connect: it starts nothing."""
        name = topic.rsplit("/", 1)[-1]
        if kept or self.on_outside is None or len(payload) > 1000 or not KEY_RE.match(name.replace("-", "_")):
            return
        self.on_outside(name, payload.decode("utf-8", "replace"))

    async def publish_own(self, topic: str, payload: str) -> None:
        """One message next to the values, over the connection that is already there."""
        if self._mqtt is None or not self._mqtt.connected:
            raise MqttError("De MQTT-koppeling is niet verbonden.")
        await self._mqtt.publish(f"{self._store.data['mqtt']['base_topic']}/{self._car_id()}/{topic}", payload)

    async def _post(self, name: str, url: str, data: str | bytes, headers: dict[str, str]) -> None:
        async with self._session_factory() as s:
            async with s.post(url, data=data, headers=headers, allow_redirects=False) as r:
                if r.status >= 300:
                    body = (await r.content.read(200)).decode("utf-8", "replace").strip()
                    raise AdapterError(f"De server antwoordde {r.status}" + (f": {body}" if body else "") + ".")

    async def _push_loop(self, name: str, build: Callable[[], tuple[str, str | bytes, dict] | None]) -> None:
        wait = BACKOFF_START
        while True:
            cfg = self._store.data[name]
            try:
                item = build()
                if item is not None:
                    url, data, headers = item
                    await asyncio.wait_for(self._post(name, url, data, headers), HTTP_TIMEOUT + 5)
                    self._ok(name)
                    wait = BACKOFF_START
                await asyncio.sleep(cfg["interval_s"])
                continue
            except asyncio.CancelledError:
                raise
            except AdapterError as e:
                self._fail(name, str(e), wait)
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
                self._fail(name, f"Geen verbinding met de server ({type(e).__name__}).", wait)
            except Exception as e:  # noqa: BLE001
                log.exception("integratie %s faalde", name)
                self._fail(name, f"Onverwachte fout ({type(e).__name__}).", wait)
            await asyncio.sleep(wait)
            wait = min(BACKOFF_MAX, wait * 2)

    def _build_http(self) -> tuple[str, str, dict] | None:
        cfg = self._store.data["http"]
        snap = self.snapshot(cfg["signals"])
        if not snap:
            return None
        h = {"Content-Type": "application/json"}
        if self._secrets.get("http"):
            h["Authorization"] = "Bearer " + self._secrets["http"]
        return cfg["url"], json.dumps(self._http_body(snap), ensure_ascii=False), h

    def _build_influx(self) -> tuple[str, str, dict] | None:
        cfg = self._store.data["influx"]
        snap = self.snapshot(cfg["signals"])
        line = line_protocol({k: v["v"] for k, v in snap.items()}, self._tags(), cfg["measurement"], self._clock()) if snap else None
        if line is None:
            return None
        h = {"Content-Type": "text/plain; charset=utf-8"}
        tok = self._secrets.get("influx")
        if cfg["version"] == 2:
            from urllib.parse import urlencode
            url = f"{cfg['url']}/api/v2/write?" + urlencode({"org": cfg["org"], "bucket": cfg["bucket"], "precision": "ns"})
            if tok:
                h["Authorization"] = "Token " + tok
        else:
            from urllib.parse import urlencode
            q = {"db": cfg["db"], "precision": "ns"}
            if cfg.get("username") and tok:
                q.update(u=cfg["username"], p=tok)
            url = f"{cfg['url']}/write?" + urlencode(q)
        return url, line, h

    async def _run_http(self) -> None:
        await self._push_loop("http", self._build_http)

    async def _run_influx(self) -> None:
        await self._push_loop("influx", self._build_influx)

    # ---- test button --------------------------------------------------------------------------------------------------------
    async def test(self, target: str, human: bool = False) -> dict:
        """Send one message to a target (even when it is off) and report plainly what happened. Human only."""
        if not human:
            raise Blocked("Dit kan alleen een mens vanuit de AutoCAN-app zelf doen.")
        if target not in SECRET_FIELDS:
            raise BadRequest("Kies mqtt, http of influx.")
        cfg = self._store.data[target]
        try:
            if target == "mqtt":
                if not cfg["host"]:
                    raise BadRequest("Vul eerst het adres van de broker in.")
                base, cid = cfg["base_topic"], self._car_id()
                c = MqttClient(cfg["host"], cfg["port"], f"autocan-test-{_secrets.token_hex(2)}", cfg["username"], self._secrets.get("mqtt"), cfg["tls"], 30)
                try:
                    await c.connect()
                    await c.publish(f"{base}/{cid}/test", b"hallo van AutoCAN", False)
                finally:
                    await c.close()
            elif target == "http":
                if not cfg["url"]:
                    raise BadRequest("Vul eerst het webadres in.")
                item = self._build_http() or (cfg["url"], json.dumps({"test": True}), {"Content-Type": "application/json"})
                await asyncio.wait_for(self._post("http", *item), HTTP_TIMEOUT + 5)
            else:
                if not cfg["url"]:
                    raise BadRequest("Vul eerst het InfluxDB-adres in.")
                item = self._build_influx()
                if item is None:
                    raise BadRequest("Er zijn nu geen verse waarden om te sturen. Verbind met de auto of de simulator en probeer opnieuw.")
                await asyncio.wait_for(self._post("influx", *item), HTTP_TIMEOUT + 5)
        except (AdapterError, BadRequest) as e:
            return {"ok": False, "message_nl": str(e)}
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            return {"ok": False, "message_nl": f"Geen verbinding met de server ({type(e).__name__})."}
        return {"ok": True, "message_nl": "Gelukt: de server heeft het bericht aangenomen."}
