"""Where a script may send a message: `melding "..." naar "naam"`. Only receivers that a human typed in here, all off after a restore.

Three kinds: `json` (POST of {title, level, text, script, t}), `tekst` (POST of the plain text, title and priority in the headers, as push
services take it) and `mqtt` (through the MQTT link of the integrations). What leaves is the text of the script, with chassis numbers and
serial numbers blanked. Redirects are not followed, TLS is verified, and a token is kept in a separate 0600 file and never returned.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import aiohttp

from ...core.model import AdapterError
from ...extras.common import JsonStore
from ...extras.integrations import HTTP_TIMEOUT, Integrations, read_secrets, write_secrets
from ...i18n import t as _t
from ...session.errors import BadRequest, NotFound
from .crashlog import scrub

log = logging.getLogger("autocan.program.notify")

KINDS = ("json", "tekst", "mqtt")
MAX_TARGETS, PER_MINUTE = 8, 12
_ADDRESS = "\x1f"                                                # before the name in the secret file; a name cannot hold it
_NAME = re.compile(r"^[^\x00-\x1f\"]{1,40}$")
_PRIORITY = {"info": "3", "ok": "3", "warn": "4", "error": "5"}


class Receivers:
    def __init__(self, home: Path, integrations: Integrations, clock: Callable[[], float] = time.time):
        self._store = JsonStore(Path(home) / "meldingen.json", lambda: {"targets": []})
        self._secret_path = Path(home) / "meldingen.secret.json"
        self._secrets = read_secrets(self._secret_path)
        self._int, self._clock = integrations, clock
        self._times: dict[str, deque] = {}
        self.state: dict[str, dict] = {}
        if not isinstance(self._store.data, dict) or not isinstance(self._store.data.get("targets"), list):
            self._store.data = {"targets": []}

    def _url(self, name: str) -> str:
        """An address is often the secret itself: it lives with the tokens. One in meldingen.json (a foreign backup) is not used: the token would go there."""
        return self._secrets.get(_ADDRESS + name) or ""

    def _targets(self) -> list[dict]:
        return [x for x in self._store.data["targets"] if isinstance(x, dict) and isinstance(x.get("name"), str) and x.get("kind") in KINDS]

    def names(self) -> list[str]:
        return [x["name"] for x in self._targets() if x.get("enabled") is True]

    def to_json(self, human: bool = True) -> dict:
        def shown(x: dict) -> str:
            url = self._url(x["name"])
            return url if human or not url else "{0.scheme}://{0.hostname}/…".format(urlsplit(url))
        return {"targets": [{**{k: x.get(k) for k in ("name", "kind")}, "url": shown(x), "enabled": x.get("enabled") is True, "has_token": bool(self._secrets.get(x["name"])),
                             **self.state.get(x["name"], {"last_ok": None, "last_error_nl": None})} for x in self._targets()], "kinds": list(KINDS)}

    def put(self, body: dict) -> dict:
        """Add or change one receiver. The routes let only the human in."""
        name = body.get("name")
        if not isinstance(name, str) or not _NAME.match(name.strip()):
            raise BadRequest(_t("Geef de ontvanger een korte naam, bijvoorbeeld telefoon."))
        name, kind = name.strip(), body.get("kind")
        if kind not in KINDS:
            raise BadRequest(_t("Kies hoe de melding verstuurd wordt."))
        enabled = body.get("enabled", True)
        if not isinstance(enabled, bool):
            raise BadRequest(_t("Kies aan of uit."))
        url = "" if kind == "mqtt" else Integrations._url(body.get("url"), _t("Het webadres"), True)
        targets = [x for x in self._targets() if x["name"] != name]
        if len(targets) >= MAX_TARGETS:
            raise BadRequest(_t("Je hebt al {n} ontvangers. Verwijder er eerst een.", n=MAX_TARGETS))
        token = body.get("token")
        if token is not None:
            if not isinstance(token, str) or len(token) > 500 or not token.isprintable():
                raise BadRequest(_t("Het wachtwoord/token is ongeldig of te lang."))
            new = {k: v for k, v in self._secrets.items() if k != name}
            self._secrets = {**new, name: token} if token else new
            write_secrets(self._secret_path, self._secrets)
        elif self._url(name) != url and name in self._secrets:
            self._secrets = {k: v for k, v in self._secrets.items() if k != name}       # a token belongs to one address: never hand it to another
            write_secrets(self._secret_path, self._secrets)
        if self._url(name) != url:
            self._secrets = {**self._secrets, _ADDRESS + name: url}
            write_secrets(self._secret_path, self._secrets)
        self._store.data = {"targets": sorted([*targets, {"name": name, "kind": kind, "enabled": enabled}], key=lambda x: x["name"])}
        self._store.save()
        self.state.pop(name, None)
        return self.to_json()

    def delete(self, name: str) -> dict:
        left = [x for x in self._targets() if x["name"] != name]
        if len(left) == len(self._targets()):
            raise NotFound(_t("Deze ontvanger bestaat niet."))
        self._store.data = {"targets": left}
        self._store.save()
        if [k for k in (name, _ADDRESS + name) if self._secrets.pop(k, None) is not None]:
            write_secrets(self._secret_path, self._secrets)
        return self.to_json()

    async def send(self, name: str, level: str, text: str, script: str, test: bool = False) -> None:
        """Raises AdapterError with a plain reason; the script log shows it and the script goes on."""
        t = next((x for x in self._targets() if x["name"] == name), None)
        if t is None or (t.get("enabled") is not True and not test):
            raise AdapterError(_t("er is geen ontvanger \"{name}\" (Instellingen, Koppelingen).", name=name))
        times = self._times.setdefault(name, deque(maxlen=PER_MINUTE))
        now = self._clock()
        if len(times) == PER_MINUTE and now - times[0] < 60:
            raise AdapterError(_t("te veel meldingen: hoogstens {n} per minuut.", n=PER_MINUTE))
        times.append(now)
        title, text = scrub(f"AutoCAN: {script}")[:120], scrub(text)[:500]
        try:
            await asyncio.wait_for(self._deliver(t, title, level, text, script, now), HTTP_TIMEOUT + 5)
        except AdapterError as e:
            self._failed(name, str(e))
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as e:
            why = _t("geen verbinding met de ontvanger ({kind}).", kind=type(e).__name__)
            self._failed(name, why)
            raise AdapterError(why) from None
        self.state[name] = {"last_ok": now, "last_error_nl": None}

    def _failed(self, name: str, why: str) -> None:
        self.state[name] = {"last_ok": (self.state.get(name) or {}).get("last_ok"), "last_error_nl": why}

    async def _deliver(self, t: dict, title: str, level: str, text: str, script: str, now: float) -> None:
        doc = {"title": title, "level": level, "text": text, "script": scrub(script)[:120], "t": round(now, 3)}
        if t["kind"] == "mqtt":
            await self._int.publish_own("melding", json.dumps(doc, ensure_ascii=False))
            return
        url, token = self._url(t["name"]), self._secrets.get(t["name"])
        if not url:                                             # put back from a backup, which never holds addresses
            raise AdapterError(_t("vul het webadres van {name} opnieuw in (Instellingen, Koppelingen).", name=t["name"]))
        auth = {"Authorization": f"Bearer {token}"} if token else {}
        if t["kind"] == "json":
            await self._int._post("melding", url, json.dumps(doc, ensure_ascii=False), {"Content-Type": "application/json", **auth})
        else:                                                   # header values are plain ASCII: anything else goes as =?UTF-8?B?...?=
            from email.header import Header
            await self._int._post("melding", url, text.encode("utf-8"),
                                  {"Content-Type": "text/plain; charset=utf-8", "Title": Header(title, "utf-8", maxlinelen=400).encode() if not title.isascii() else title,
                                   "Priority": _PRIORITY.get(level, "3"), **auth})
