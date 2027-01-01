"""Is there a newer AutoCAN? Off by default; otherwise once a day, or when the human presses the button.

One GET to the public list of releases. Nothing about this computer or the car goes along: no version, no number, a fixed name as sender.
AutoCAN never replaces itself: it shows the page where the new version is.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Callable

import aiohttp

from ...core.model import AdapterError
from ...extras.common import JsonStore
from ...i18n import t as _t
from ...service.community import REPO
from ...session.errors import BadRequest

log = logging.getLogger("autocan.program.updates")

URL = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases/"
DAY, MAX_ANSWER = 24 * 3600.0, 512 * 1024


def version_key(text: Any) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d{1,5})\.(\d{1,5})(?:\.(\d{1,5}))?", text.strip()) if isinstance(text, str) else None
    return tuple(int(x or 0) for x in m.groups()) if m else None


class Updates:
    def __init__(self, home: Path, version: str, clock: Callable[[], float] = time.time,
                 http: Callable[[], aiohttp.ClientSession] | None = None, url: str = URL):
        self._store = JsonStore(Path(home) / "update.json", dict)
        if not isinstance(self._store.data, dict):
            self._store.data = {}
        self.version, self._clock, self.url = version, clock, url
        self._http = http or (lambda: aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15), headers={"User-Agent": "AutoCAN", "Accept": "application/vnd.github+json"}))
        self._task: asyncio.Task | None = None

    def to_json(self) -> dict:
        d = self._store.data
        latest, mine = version_key(d.get("latest")), version_key(self.version)
        return {"auto": d.get("auto") is True, "version": self.version, "latest": d.get("latest") if latest else None, "checked": d.get("checked"),
                "newer": bool(latest and mine and latest > mine), "url": f"{PAGE}tag/v{'.'.join(map(str, latest))}" if latest else PAGE}

    def set_auto(self, on: Any) -> dict:
        if not isinstance(on, bool):
            raise BadRequest(_t("Kies aan of uit."))
        self._store.data = {**self._store.data, "auto": on}
        self._store.save()
        self.start()
        return self.to_json()

    async def check(self) -> dict:
        try:
            async with self._http() as s, s.get(self.url, allow_redirects=False) as r:
                raw = await r.content.read(MAX_ANSWER + 1)
                if r.status == 404:
                    raise AdapterError(_t("Er is nog geen uitgave om mee te vergelijken."))
                if r.status != 200 or len(raw) > MAX_ANSWER:
                    raise AdapterError(_t("De lijst met versies is nu niet te lezen ({status}).", status=r.status))
            doc = json.loads(raw)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            raise AdapterError(_t("Geen verbinding met internet ({kind}).", kind=type(e).__name__)) from None
        except ValueError:
            raise AdapterError(_t("De lijst met versies is nu niet te lezen ({status}).", status="?")) from None
        tag = doc.get("tag_name") if isinstance(doc, dict) else None
        if version_key(tag) is None:
            raise AdapterError(_t("De lijst met versies is nu niet te lezen ({status}).", status="?"))
        # only the number is taken from the answer; the address is our own
        self._store.data = {**self._store.data, "latest": ".".join(map(str, version_key(tag))), "checked": self._clock()}
        self._store.save()
        return self.to_json()

    # ---- once a day, when the human switched that on ----
    def start(self) -> None:
        self.stop()
        if self._store.data.get("auto") is True:
            self._task = asyncio.get_running_loop().create_task(self._daily(), name="update-check")

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _daily(self) -> None:
        while True:
            last = self._store.data.get("checked")
            wait = DAY - (self._clock() - last) if isinstance(last, (int, float)) and last <= self._clock() else 0
            await asyncio.sleep(max(5.0, wait))
            try:
                await self.check()
            except (AdapterError, BadRequest) as e:
                log.info("versie nakijken lukte niet: %s", e)
                await asyncio.sleep(3600)
