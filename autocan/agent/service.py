"""AgentService: the door. Checks the token, applies the level the human set, runs the tool, logs everything.

One path for every agent call (HTTP, OpenAPI clients and the MCP bridge all end up in `call`):

    token valid?  ->  level > 0?  ->  tool known?  ->  arguments valid?  ->  policy pre-check
        -> level >= tool minimum?  yes: run (Guard applies inside)   no: store a proposal for a human
    -> clean + mask the VIN + delimit the result -> write the audit entry

What this class cannot do, on purpose: change the level, create or delete tokens, or approve a proposal on behalf of a
caller. `set_level`, `create_token`, `delete_token` and `approve` exist for the Agents screen; routes.py only reaches
them when the request carries the UI token. Nothing in `call` calls them (tests/agent/test_adversarial.py pins that).
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import json
import logging
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable

from ..core.model import AdapterError, Blocked, Busy
from ..session.core import ConfirmRequired
from .api import SessionApi
from .audit import AuditLog, summarize_args
from .loopback import Loopback
from .proposals import ProposalStore
from .store import AgentStore
from .tools import CURRENT_AGENT, ToolRegistry
from .tooldefs import BY_NAME, LEVEL_NAMES, MAX_LEVEL, NOT_AVAILABLE, TOOLS, validate
from .untrusted import Redactor, clean, clean_text, wrap

log = logging.getLogger("autocan.agent.service")

MAX_ARGS_JSON = 64_000
# A few tools carry data, not commands: a CSV log from another logger (docs/V4.md v4.1). Below the MCP line limit (1 MiB).
MAX_ARGS_JSON_BY_TOOL = {"tune_log_import": 950_000}
MAX_CONCURRENT = 6
RATE_WINDOW_S = 10.0
RATE_MAX = 40
AUTH_LOG_EVERY_S = 5.0
RESULT_STORE_LIMIT = 16_000
DEFAULT_PORT = 8742

# call status -> HTTP status (routes.py) ; "voorstel" = accepted, waiting for a human
HTTP_STATUS = {"uitgevoerd": 200, "voorstel": 202, "ongeldig": 400, "geweigerd": 403, "fout": 422}


class AgentAuthError(Blocked):
    """No valid token. The route answers HTTP 401."""


class AgentRateLimited(Busy):
    """Too many calls from one token. The route answers HTTP 429."""


def _level_text(level: int) -> str:
    return f"niveau {level} ({LEVEL_NAMES[level][0].lower()})"


class AgentService:
    def __init__(self, session: Any, *, home: Path | None = None, collaborators: dict[str, Any] | None = None,
                 http: Any = None, clock: Callable[[], float] = time.time, notify: Callable[[str, Any], None] | None = None):
        base = (home if home is not None else Path(session.home)) / "agent"
        self._clock = clock
        self.store = AgentStore(base / "state.json", clock)
        self.audit = AuditLog(base / "log.jsonl", clock)
        self.proposals = ProposalStore(base / "proposals.json", clock)
        self.loopback = Loopback()
        self.api = session if getattr(session, "is_agent_api", False) is True else SessionApi(
            session, collaborators, http if http is not None else self.loopback)
        self.registry = ToolRegistry(self.api, share_vin=lambda: self.store.share_vin,
                                     extras={"activity": self.activity, "proposals": self.list_proposals})
        emit = notify if notify is not None else getattr(session, "emit", None)
        self._notify = emit if callable(emit) else (lambda _t, _d: None)
        self._slots = asyncio.Semaphore(MAX_CONCURRENT)
        self._rate: dict[str, deque[float]] = {}
        self._auth_last_log = 0.0
        self._auth_suppressed = 0

    # ---- events and log ---------------------------------------------------------------------
    def _emit(self, kind: str, data: Any = None) -> None:
        try:
            self._notify("agent", {"kind": kind, "level": self.store.level, "pending": self.proposals.pending_count(),
                                   "entry": data})
        except Exception:  # noqa: BLE001 - a broken listener must never fail an agent call
            log.exception("agent-melding versturen faalde")

    def _log(self, **fields: Any) -> dict:
        entry = self.audit.add(**fields)
        self._emit("log", entry)
        return entry

    def activity(self, n: int = 100) -> list[dict]:
        return self.audit.recent(n)

    # ---- the human's side (Agents screen; routes check the UI token) -----------------------------
    def set_level(self, value: Any, share_vin: Any = None) -> dict:
        before = self.store.level
        level = self.store.set_level(value, share_vin)
        log.warning("Agentniveau door de gebruiker gezet: %d -> %d", before, level)
        self._log(kind="niveau", by="mens", tool=None, outcome="ok", detail=f"Niveau {before} -> {level} ({LEVEL_NAMES[level][0]})")
        return self.status()

    def create_token(self, name: Any) -> dict:
        rec, secret = self.store.create_token(name)
        self._log(kind="sleutel", by="mens", tool=None, outcome="ok", detail=f"Sleutel '{rec['name']}' gemaakt", token_id=rec["id"])
        return {**rec, "token": secret, "uitleg": "Bewaar deze sleutel nu: je ziet hem nooit meer. AutoCAN bewaart er alleen een controlegetal van."}

    def delete_token(self, token_id: str) -> dict:
        self.store.delete_token(token_id)
        self._rate.pop(token_id, None)
        self._log(kind="sleutel", by="mens", tool=None, outcome="ok", detail="Sleutel ingetrokken", token_id=token_id)
        return {"ok": True}

    def status(self, port: int | None = None) -> dict:
        level = self.store.level
        port = port or self.loopback.port or DEFAULT_PORT
        counts = {n: sum(1 for t in TOOLS if t.level == n) for n in range(1, MAX_LEVEL + 1)}
        exe = sys.executable or "python3"
        return {
            "level": level, "level_name": LEVEL_NAMES[level][0],
            "levels": [{"level": n, "name": nm, "what": what, "tools": counts.get(n, 0)} for n, (nm, what) in LEVEL_NAMES.items()],
            "share_vin": self.store.share_vin,
            "tokens": self.store.list_tokens(),
            "pending_proposals": self.proposals.pending_count(),
            "tools_total": len(TOOLS),
            "not_available": [{"what": w, "why": y} for w, y in NOT_AVAILABLE],
            "mcp": {"command": f"{exe} -m autocan mcp --port {port}", "token_env": "AUTOCAN_AGENT_TOKEN",
                    "config": {"mcpServers": {"autocan": {"command": exe, "args": ["-m", "autocan", "mcp", "--port", str(port)],
                                                          "env": {"AUTOCAN_AGENT_TOKEN": "<jouw sleutel>"}}}},
                    "note": "Zet de sleutel in de omgevingsvariabele AUTOCAN_AGENT_TOKEN (of geef --token mee; die zie je dan in de proceslijst)."},
            "examples": [
                f"curl -s -H 'Authorization: Bearer <jouw sleutel>' http://127.0.0.1:{port}/api/agent/guide",
                f"curl -s -H 'Authorization: Bearer <jouw sleutel>' -H 'Content-Type: application/json' "
                f"-d '{{\"tool\":\"get_state\",\"args\":{{}}}}' http://127.0.0.1:{port}/api/agent/call",
                f"OpenAPI: http://127.0.0.1:{port}/api/openapi.json",
            ],
        }

    def tool_list(self) -> dict:
        level = self.store.level
        items = []
        for d in self.registry.definitions():
            items.append({**d, "allowed_now": level > 0 and d["min_level"] <= level,
                          "above_level": "voorstel" if level > 0 and d["min_level"] > level and BY_NAME[d["name"]].proposable else None})
        return {"level": level, "level_name": LEVEL_NAMES[level][0], "tools": items,
                "not_available": [{"what": w, "why": y} for w, y in NOT_AVAILABLE]}

    # ---- proposals ---------------------------------------------------------------------------
    def list_proposals(self) -> list[dict]:
        return self.proposals.list()

    def reject(self, proposal_id: str) -> dict:
        p = self.proposals.reject(proposal_id)
        self._log(kind="voorstel", by="mens", tool=p["tool"], outcome="afgewezen", detail=p["title"], proposal_id=p["id"])
        return p

    async def approve(self, proposal_id: str, body: Any, *, from_ui: bool = False) -> dict:
        """Only the UI route calls this. from_ui defaults to False so no other path can approve by accident."""
        if from_ui is not True:
            raise Blocked(_t("Een voorstel kan alleen door een mens in de AutoCAN-app worden goedgekeurd."))
        if not isinstance(body, dict) or body.get("confirm") is not True:
            raise ConfirmRequired(_t("Bevestig eerst dat je dit voorstel wilt uitvoeren (confirm: true)."))
        proposal = self.proposals.claim(proposal_id)
        name, args = proposal["tool"], proposal["args"]
        tool = BY_NAME.get(name)
        try:
            if tool is None or validate(tool.schema, args) is not None:
                raise Blocked(_t("Dit voorstel past niet meer bij deze versie van AutoCAN."))
            await self.registry.precheck(name, args)              # policy still applies when a human approves
            agent_ctx = CURRENT_AGENT.set(str(proposal.get("token") or "onbekend"))
            try:
                async with asyncio.timeout(tool.timeout):
                    payload = await self.registry.execute(name, args)
            finally:
                CURRENT_AGENT.reset(agent_ctx)
        except TimeoutError:
            return self._finish_proposal(proposal, error="Uitvoeren duurde te lang en is afgebroken.")
        except AdapterError as e:
            return self._finish_proposal(proposal, error=str(e) or "Uitvoeren mislukt.")
        except asyncio.CancelledError:
            self.proposals.finish(proposal_id, error="Afgebroken.")
            raise
        except Exception:  # noqa: BLE001 - recorded on the proposal; the traceback goes to the log
            log.exception("Voorstel %s uitvoeren faalde", proposal_id)
            return self._finish_proposal(proposal, error="Interne fout bij het uitvoeren. Bekijk het logboek.")
        return self._finish_proposal(proposal, result=payload)

    def _finish_proposal(self, proposal: dict, *, result: Any = None, error: str | None = None) -> dict:
        stored = None
        if error is None:
            stored = self._redact(clean(result))
            text = json.dumps(stored, ensure_ascii=False, default=str)
            if len(text) > RESULT_STORE_LIMIT:
                stored = {"afgekapt": True, "tekst": text[:RESULT_STORE_LIMIT]}
        done = self.proposals.finish(proposal["id"], result=stored, error=error)
        log.warning("Agentvoorstel %s (%s) %s door de gebruiker", proposal["id"], proposal["tool"],
                    "uitgevoerd" if error is None else "mislukt na goedkeuring")
        self._log(kind="voorstel", by="mens", tool=proposal["tool"], outcome="uitgevoerd" if error is None else "fout",
                  detail=clean_text(error or proposal["title"], 200), proposal_id=proposal["id"])
        return done

    # ---- the agent's side -----------------------------------------------------------------
    def _redact(self, payload: Any) -> Any:
        return Redactor(self.store.share_vin, self.api.known_vins()).apply(payload)

    def _check_rate(self, token_id: str) -> None:
        now = time.monotonic()
        q = self._rate.setdefault(token_id, deque())
        while q and now - q[0] > RATE_WINDOW_S:
            q.popleft()
        if len(q) >= RATE_MAX:
            raise AgentRateLimited(_t("Te veel verzoeken na elkaar. Wacht een paar seconden."))
        q.append(now)

    def _auth_failed(self) -> AgentAuthError:
        now = time.monotonic()
        if now - self._auth_last_log >= AUTH_LOG_EVERY_S:
            extra = f" (+{self._auth_suppressed} eerdere pogingen)" if self._auth_suppressed else ""
            self._log(kind="aanroep", by="agent", tool=None, outcome="geweigerd", detail="Ongeldige of ingetrokken sleutel" + extra)
            self._auth_last_log, self._auth_suppressed = now, 0
        else:
            self._auth_suppressed += 1
        return AgentAuthError(_t("Ongeldige of ingetrokken sleutel. Maak een nieuwe in het Agents-scherm van AutoCAN."))

    def _result(self, name: str, payload: Any, *, status: str, level: int, proposal: dict | None = None,
                started: float) -> dict:
        error = status in ("geweigerd", "ongeldig", "fout")
        try:
            redacted = self._redact(clean(payload))
        except Exception:  # noqa: BLE001 - if masking cannot run, withhold the result rather than risk the VIN
            log.exception("VIN-masker kon niet draaien")
            redacted, error, status = {"fout": "Resultaat achtergehouden: de VIN-maskering lukte niet."}, True, "fout"
        text, suspicious = wrap(name, redacted, error=error)
        if suspicious:
            log.warning("Tool %s gaf gegevens terug die op een instructie lijken; behandeld als gewone gegevens.", name)
        return {"tool": name, "ok": status in ("uitgevoerd", "voorstel"), "status": status, "is_error": error, "level": level,
                "data": redacted, "untrusted": True, "content": text, "proposal": proposal,
                "ms": int((time.monotonic() - started) * 1000)}

    async def call(self, token: Any, tool: Any, args: Any = None, *, rationale: Any = None) -> dict:
        """Raises AgentAuthError (no valid token) or AgentRateLimited. Every other outcome is a result dict whose
        `status` is uitgevoerd | voorstel | geweigerd | ongeldig | fout; it never raises for a tool failure."""
        started = time.monotonic()
        rec = self.store.verify(token)
        if rec is None:
            raise self._auth_failed()
        self._check_rate(rec["id"])
        self.store.touch(rec["id"])
        level = self.store.level
        who = {"token_id": rec["id"], "token_name": rec["name"]}
        name = tool if isinstance(tool, str) else None
        shown_args = summarize_args(args) if isinstance(args, dict) else None

        def done(status: str, payload: Any, detail: str, proposal: dict | None = None) -> dict:
            res = self._result(name or "onbekend", payload, status=status, level=level, proposal=proposal, started=started)
            self._log(kind="aanroep", by="agent", tool=name, args=shown_args, level=level, outcome=res["status"],
                      detail=clean_text(detail, 200), ms=res["ms"], proposal_id=(proposal or {}).get("id"), **who)
            return res

        td = BY_NAME.get(name) if name else None
        if td is None:
            return done("ongeldig", {"fout": "Deze tool bestaat niet. Zie /api/agent/tools."}, "Onbekende tool")
        if level == 0:
            return done("geweigerd", {"fout": "De agenttoegang staat uit. Een mens kan dat aanpassen in het Agents-scherm."},
                        "Agenttoegang staat uit")
        a = {} if args is None else args
        if not isinstance(a, dict):
            return done("ongeldig", {"fout": "args moet een object zijn."}, "args is geen object")
        try:
            if len(json.dumps(a, default=str)) > MAX_ARGS_JSON_BY_TOOL.get(name, MAX_ARGS_JSON):
                return done("ongeldig", {"fout": "De argumenten zijn te groot."}, "Argumenten te groot")
        except (TypeError, ValueError):
            return done("ongeldig", {"fout": "De argumenten zijn geen geldige JSON."}, "Argumenten ongeldig")
        if (err := validate(td.schema, a)) is not None:
            return done("ongeldig", {"fout": err}, err)
        note = clean_text(rationale, 500) if isinstance(rationale, str) else ""
        try:
            await self.registry.precheck(name, a)
        except Blocked as e:
            return done("geweigerd", {"fout": str(e)}, str(e))
        except AdapterError as e:
            return done("fout", {"fout": str(e) or "Er ging iets mis."}, str(e))
        except Exception:  # noqa: BLE001
            log.exception("Voorcontrole van tool %s faalde", name)
            return done("fout", {"fout": "Interne fout in de voorcontrole. Bekijk het logboek."}, "Interne fout")
        if level < td.level:
            return self._propose(done, td, a, note, level, rec)
        agent_ctx = CURRENT_AGENT.set(rec["name"])
        try:
            async with self._slots:
                async with asyncio.timeout(td.timeout):
                    payload = await self.registry.execute(name, a)
        except TimeoutError:
            return done("fout", {"fout": "De auto of AutoCAN antwoordde niet op tijd."}, "Time-out")
        except Blocked as e:
            log.info("Agent-aanroep %s geweigerd door de veiligheidscontrole: %s", name, e)
            return done("geweigerd", {"fout": str(e)}, str(e))
        except AdapterError as e:
            payload_err: dict[str, Any] = {"fout": str(e) or "Er ging iets mis."}
            to_json = getattr(e, "to_json", None)
            if callable(to_json):
                try:
                    payload_err.update(to_json())              # script errors: one entry per line
                except Exception:  # noqa: BLE001
                    log.exception("foutdetails opbouwen faalde")
            return done("fout", payload_err, str(e))
        except asyncio.CancelledError:
            self._log(kind="aanroep", by="agent", tool=name, args=shown_args, level=level, outcome="afgebroken",
                      detail="De aanvrager brak af", **who)
            raise
        except Exception:  # noqa: BLE001 - a bug in one tool must not end the door; the traceback goes to the log
            log.exception("Agent-tool %s faalde", name)
            return done("fout", {"fout": "Interne fout in deze tool. Bekijk het logboek."}, "Interne fout")
        finally:
            CURRENT_AGENT.reset(agent_ctx)
        return done("uitgevoerd", payload, "ok")

    def _propose(self, done: Callable[..., dict], td: Any, a: dict, note: str, level: int, rec: dict) -> dict:
        if level < 1 or not td.proposable:
            return done("geweigerd", {"fout": f"Deze tool vraagt {_level_text(td.level)}; het niveau staat op {_level_text(level)}."},
                        "Boven het niveau")
        try:
            p = self.proposals.create(td.name, td.title, clean(a, limit=8000), note, level_needed=td.level, level_now=level,
                                      token=rec["name"])
        except AdapterError as e:
            return done("geweigerd", {"fout": str(e)}, str(e))
        self._emit("voorstel", {"id": p["id"], "tool": td.name})
        msg = (f"Niets uitgevoerd. '{td.name}' vraagt {_level_text(td.level)} en het niveau staat op {_level_text(level)}. "
               "Er is een voorstel gemaakt dat een mens kan goedkeuren in het Agents-scherm van AutoCAN. "
               "Volg het met list_proposals.")
        return done("voorstel", {"voorstel_id": p["id"], "status": p["state"], "uitleg": msg}, f"Voorstel {p['id']}", proposal=p)

    async def close(self) -> None:
        await self.loopback.close()
