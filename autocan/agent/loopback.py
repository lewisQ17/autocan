"""Loopback client: how the agent tools reach module endpoints that have no Session method (docs/V3.md).

The request goes to 127.0.0.1 on the port the app listens on and passes the app's own middleware like any browser
request. It never carries the UI token, so routes that need the human (approve, level, coding apply, settings) answer 403
here by themselves: that is a second wall behind the level check, not the only one.

Fixed host, no redirects, bounded time and size. Error answers become the same AdapterError subclasses the app maps
to HTTP codes, so the agent gets the same Dutch sentence the UI would show.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import json
import logging
import secrets
from typing import Any
from urllib.parse import quote

import aiohttp

# Per-process secret that marks a request as coming from this in-process agent loopback (attribution of the agent
# name in the tune audit). A local caller cannot guess it; a plain "1" could be sent by anyone.
LOOPBACK_SECRET = secrets.token_hex(32)

from ..core.model import (AdapterError, AdapterTimeout, Blocked, Busy, NoData, NotConnected, Unsupported)
from ..session.errors import BadRequest, NotFound

log = logging.getLogger("autocan.agent.loopback")

TIMEOUT_S = 25.0
MAX_BYTES = 4 * 1024 * 1024
MAX_TEXT = 200_000
_ERRORS = {"blocked": Blocked, "bad_request": BadRequest, "not_connected": NotConnected, "busy": Busy,
           "unsupported": Unsupported, "timeout": AdapterTimeout, "no_data": NoData}


async def read_capped(response: aiohttp.ClientResponse, limit: int) -> bytes:
    """The whole body up to `limit` bytes. (StreamReader.read(n) returns only what has arrived so far, not n bytes.)"""
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.content.iter_chunked(65536):
        chunks.append(chunk)
        total += len(chunk)
        if total >= limit:
            break
    return b"".join(chunks)[:limit]


def error_from(status: int, payload: Any) -> AdapterError:
    msg = payload.get("error") if isinstance(payload, dict) else None
    code = payload.get("code") if isinstance(payload, dict) else None
    text = str(msg or f"AutoCAN gaf een fout (HTTP {status}).")
    if status == 404:
        return NotFound(text if msg else "Dit bestaat niet in deze versie van AutoCAN.")
    return _ERRORS.get(str(code), AdapterError)(text)


def _agent_header() -> str:
    """The calling agent's token name (tools.CURRENT_AGENT) as a safe header value, so module routes can record who
    asked. Only trusted together with X-Agent-Loopback."""
    from .tools import CURRENT_AGENT
    name = CURRENT_AGENT.get() or ""
    return "".join(ch for ch in name if ch.isalnum() or ch in " ._-")[:60] or "onbekend"


class Loopback:
    def __init__(self, port: int | None = None, timeout: float = TIMEOUT_S):
        self.port = port
        self._timeout = aiohttp.ClientTimeout(total=timeout, sock_connect=3.0)
        self._http: aiohttp.ClientSession | None = None

    def remember_port(self, port: int | None) -> None:
        if isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536:
            self.port = port

    async def __call__(self, method: str, path: str, query: dict | None = None, body: dict | None = None) -> Any:
        if self.port is None:
            raise Unsupported(_t("AutoCAN weet nog niet op welke poort het draait. Probeer het zo opnieuw."))
        if not path.startswith("/api/") or ".." in path or method not in ("GET", "POST", "PUT", "DELETE"):
            raise Blocked(_t("Ongeldig verzoek naar AutoCAN."))
        if self._http is None:
            self._http = aiohttp.ClientSession(timeout=self._timeout)
        url = f"http://127.0.0.1:{self.port}{path}"
        params = {k: v for k, v in (query or {}).items() if v is not None}
        try:
            async with self._http.request(method, url, params=params or None,
                                          json=body if method in ("POST", "PUT") else None,
                                          headers={"X-Agent-Loopback": LOOPBACK_SECRET,
                                                   "X-Agent-Name": _agent_header()},
                                          allow_redirects=False) as r:
                raw = await read_capped(r, MAX_BYTES)
                status, ctype = r.status, r.content_type
        except aiohttp.ClientConnectorError:
            raise Unsupported(_t("AutoCAN is niet bereikbaar op deze computer.")) from None
        except asyncio.TimeoutError:
            raise AdapterTimeout(_t("AutoCAN antwoordde niet op tijd.")) from None
        except aiohttp.ClientError as e:
            log.warning("HTTP-fout naar AutoCAN: %s", type(e).__name__)
            raise Unsupported(_t("De verbinding met AutoCAN mislukte.")) from None
        text = raw.decode("utf-8", "replace")
        data: Any
        if ctype == "application/json":
            try:
                data = json.loads(text)
            except ValueError:
                data = {"text": text[:MAX_TEXT]}
        else:
            clipped = len(text) > MAX_TEXT
            data = {"text": text[:MAX_TEXT], "afgekapt": clipped, "type": ctype}
        if status >= 300:                                  # redirects are never followed: an error
            raise error_from(status, data)
        return data

    async def close(self) -> None:
        if self._http is not None:
            await self._http.close()
            self._http = None


def expand(path: str, args: dict, names: tuple[str, ...]) -> str:
    """Fill {placeholders} with URL-quoted arguments. Values were validated against the tool's schema first."""
    out = path
    for n in names:
        out = out.replace("{" + n + "}", quote(str(args[n]), safe=""))
    return out
