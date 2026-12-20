"""SessionApi: the narrow view of the app that agent tools may use. The only file here that knows the Session.

Two ways to reach a function, both injected so every part can be tested without a car:

- `call("name")` / `call("scripts.status")`: a method of the Session (or of one of its collaborators), looked up by dotted
  name. `collaborators` overrides the Session (tests and other wiring). A missing one means "not available in this
  version": a Dutch Unsupported, never an invented answer.
- `http(method, path, query, body)`: the module endpoints of docs/V3.md (vehicles, decode, functions, extras, script
  library). The default is the app itself over loopback (loopback.py), which goes through the same guard middleware as
  the browser: it never carries the UI token, so UI-only routes stay closed to agents.

Everything a send or write needs is decided by the Session and the Guard behind these calls; nothing here sends anything.
"""
from __future__ import annotations

from ..i18n import t as _t
import inspect
import logging
from typing import Any, Awaitable, Callable

from ..core.model import Capability, Unsupported
from ..kb import dtc as kb_dtc
from ..kb import pids as kb_pids
from ..protocols.obd import Obd

log = logging.getLogger("autocan.agent.api")

Http = Callable[[str, str, "dict | None", "dict | None"], Awaitable[Any]]


async def maybe(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


class SessionApi:
    is_agent_api = True

    def __init__(self, session: Any, collaborators: dict[str, Any] | None = None, http: Http | None = None):
        self._s = session
        self._c = dict(collaborators or {})
        self._http = http

    # ---- generic lookup -------------------------------------------------------------------
    def attr(self, path: str, what: str | None = None) -> Any:
        head, _, rest = path.partition(".")
        obj = self._c[head] if head in self._c else getattr(self._s, head, None)
        for part in rest.split(".") if rest else ():
            obj = getattr(obj, part, None) if obj is not None else None
        if obj is None:
            raise Unsupported(_t("{v} is nog niet beschikbaar in deze versie van AutoCAN.", v=what or path))
        return obj

    async def call(self, path: str, *args: Any) -> Any:
        fn = self.attr(path)
        if not callable(fn):
            raise Unsupported(_t("{path} is niet beschikbaar in deze versie van AutoCAN.", path=path))
        return await maybe(fn(*args))

    def has(self, path: str) -> bool:
        try:
            self.attr(path)
        except Unsupported:
            return False
        return True

    async def http(self, method: str, path: str, query: dict | None = None, body: dict | None = None) -> Any:
        if self._http is None:
            raise Unsupported(_t("Dit onderdeel van AutoCAN is niet bereikbaar voor agents in deze opstelling."))
        return await self._http(method, path, query, body)

    # ---- settings (read only, a few keys) ---------------------------------------------------
    def setting(self, name: str, default: Any = None) -> Any:
        try:
            return self.attr("settings").get(name)
        except (KeyError, Unsupported):
            return default

    def vehicle(self) -> dict | None:
        v = self._c["vehicle"] if "vehicle" in self._c else getattr(self._s, "vehicle", None)
        return v if isinstance(v, dict) else None

    # ---- direct reads that need more than one call --------------------------------------------
    def known_vins(self) -> list[str]:
        v = self.vehicle() or {}
        return [v["vin"]] if isinstance(v.get("vin"), str) else []

    async def read_pids(self, pids: list[int]) -> list[dict]:
        ad = self.attr("conn").require()
        if not ad.has(Capability.DIAG):
            raise Unsupported(_t("Deze verbinding kan geen diagnose doen."))
        answers = await Obd(ad).read_pids(pids)
        out = []
        for rx, by_pid in sorted(answers.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)):
            values = []
            for pid, data in sorted(by_pid.items()):
                values.extend(v.to_json() for v in kb_pids.decode(pid, data))
            out.append({"ecu": None if rx is None else f"{rx:X}", "values": values})
        return out

    @staticmethod
    def kb_search(query: str) -> dict:
        q = query.strip()
        codes = [d.to_json() for d in kb_dtc.search(q, limit=12)]
        low = q.lower()
        pid_hits = [d.as_dict() for d in kb_pids.all() if low in d.name_nl.lower() or low in d.name_en.lower()
                    or low == d.key.lower()][:12]
        return {"dtc": codes, "pid": pid_hits}

    def estop_active(self) -> bool:
        try:
            guard = self.attr("guard")
        except Unsupported:
            return False
        return bool(guard.estop)

    async def send_learned(self, ident: str) -> Any:
        """One send of a learned action, by id. The Session may offer `learned_send`; otherwise the same steps its test
        button takes: refresh speed and voltage read-only, then LearnedStore.send (which asks the Guard)."""
        if self.has("learned_send"):
            return await self.call("learned_send", ident)
        if self.has("_refresh_safety_signals"):
            await self.call("_refresh_safety_signals")
        return await self.call("learned.send", {"id": ident})
