"""WebSocket hub: fan-out of session events to browser clients, each with its own bounded queue.

Every message is serialised once and shared. Per client:
- 'state' is coalesced (only the newest pending state is kept),
- 'monitor' and 'live' keep at most a few pending batches (older ones are dropped for slow clients),
- if the backlog still grows past HARD_LIMIT the client is disconnected (the UI reconnects and re-fetches).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from collections import deque

from aiohttp import WSMsgType, web

log = logging.getLogger("autocan.server.hub")
_BG: set = set()          # fire-and-forget tasks: the event loop only holds tasks weakly

KEEP_PENDING = {"monitor": 2, "live": 4, "signals": 2, "v6_live": 4}
HARD_LIMIT = 1000
SEND_TIMEOUT = 5.0


def _clean(o):
    """Replace NaN/Infinity (not valid JSON; the browser's JSON.parse throws on them) by null."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o


def safe_dumps(obj, **kw) -> str:
    """json.dumps that never emits the invalid tokens NaN/Infinity."""
    try:
        return json.dumps(obj, default=str, allow_nan=False, **kw)
    except ValueError:
        return json.dumps(_clean(obj), default=str, allow_nan=False, **kw)


def _dumps(obj) -> str:
    return safe_dumps(obj, separators=(",", ":"))


class _Client:
    def __init__(self, ws: web.WebSocketResponse, peer: str, sees_pairing_code: bool = False):
        self.ws = ws
        self.peer = peer
        self.sees_pairing_code = sees_pairing_code
        self.q: deque[tuple[str, str]] = deque()
        self.wake = asyncio.Event()
        self.dropped = 0
        self.closed = False

    def push(self, typ: str, text: str) -> None:
        if self.closed:
            return
        q = self.q
        if typ == "state":
            for i, (t, _) in enumerate(q):
                if t == "state":
                    del q[i]
                    break
        elif typ in KEEP_PENDING:
            same = [i for i, (t, _) in enumerate(q) if t == typ]
            while len(same) >= KEEP_PENDING[typ]:
                del q[same.pop(0)]
                same = [i - 1 for i in same]
                self.dropped += 1
        q.append((typ, text))
        if len(q) > HARD_LIMIT:
            log.warning("WebSocket-client %s is te traag; verbinding gesloten", self.peer)
            self.closed = True
            q.clear()
            t = asyncio.ensure_future(self.ws.close(code=1013, message=b"te traag"))
            _BG.add(t)                       # the loop only holds tasks weakly: keep it until it is done
            t.add_done_callback(_BG.discard)
        self.wake.set()


class Hub:
    def __init__(self, session):
        self.session = session
        self.clients: set[_Client] = set()
        # LAN mode: adds the pairing code to `state`, only for the app on this computer (see server/lan.py)
        self.with_pairing_code = None
        self.sees_pairing_code = lambda _request: False
        session.add_listener(self.on_event)

    def on_event(self, typ: str, data) -> None:
        if not self.clients:
            return
        try:
            text = _dumps({"type": typ, "data": data})
        except (TypeError, ValueError) as e:
            log.error("WS-bericht %s niet te serialiseren: %s", typ, e)
            return
        own = text
        if typ == "state" and self.with_pairing_code is not None and any(c.sees_pairing_code for c in self.clients):
            own = _dumps({"type": typ, "data": self.with_pairing_code(data)})
        for c in list(self.clients):
            c.push(typ, own if c.sees_pairing_code else text)

    async def close_all(self) -> None:
        for c in list(self.clients):
            c.closed = True
            c.wake.set()
            try:
                await asyncio.wait_for(c.ws.close(code=1001, message=b"server stopt"), 2.0)
            except (asyncio.TimeoutError, ConnectionError, RuntimeError):
                pass

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30.0, max_msg_size=64 * 1024, compress=False)  # local link: compression only adds a race when a tab closes
        await ws.prepare(request)
        client = _Client(ws, request.remote or "?", self.sees_pairing_code(request))
        self.clients.add(client)
        log.debug("WebSocket open: %s (%d clients)", client.peer, len(self.clients))
        first = self.session.state_json()
        if client.sees_pairing_code and self.with_pairing_code is not None:
            first = self.with_pairing_code(first)
        client.push("state", _dumps({"type": "state", "data": first}))
        sender = asyncio.create_task(self._sender(client), name="ws-sender")
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        o = json.loads(msg.data)
                    except ValueError:
                        continue
                    if isinstance(o, dict) and o.get("type") == "ping":
                        client.push("pong", '{"type":"pong"}')
                elif msg.type == WSMsgType.ERROR:
                    log.debug("WebSocket-fout: %s", ws.exception())
                    break
        finally:
            client.closed = True
            client.wake.set()
            self.clients.discard(client)
            sender.cancel()
            try:
                await asyncio.wait_for(sender, 2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
            except Exception:  # noqa: BLE001
                log.debug("ws-sender eindigde met fout", exc_info=True)
            log.debug("WebSocket dicht: %s", client.peer)
        return ws

    async def _sender(self, c: _Client) -> None:
        while not c.closed:
            await c.wake.wait()
            c.wake.clear()
            while c.q and not c.closed:
                _, text = c.q.popleft()
                try:
                    await asyncio.wait_for(c.ws.send_str(text), SEND_TIMEOUT)
                except (ConnectionError, RuntimeError, asyncio.TimeoutError) as e:
                    log.debug("WebSocket zenden naar %s mislukt: %s", c.peer, e or type(e).__name__)
                    c.closed = True
                    try:
                        await asyncio.wait_for(c.ws.close(), 2.0)
                    except (asyncio.TimeoutError, ConnectionError, RuntimeError):
                        pass
                    return
