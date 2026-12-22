"""The service engine (docs/V6.md §2-3): runs a vetted or owner-learned recipe on one module, for a human, under every
condition of §3, and always puts the module back (returnControlToECU per IO-DID, routine stop, 0x10 01).

Only path for 0x2F/0x31/0x2E to a drive-critical module: every changing step passes Guard.check_service_run first.
Seeds and keys of SecurityAccess never reach a log, a job, a file or an answer."""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import hashlib
import json
import logging
import re
import secrets
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

from ..core.model import AdapterError, Blocked
from ..protocols.uds import UdsNegative
from ..session.errors import BadRequest, NotFound
from . import forbidden as fb
from . import preconditions as pc
from .journal import Journal
from .modules import ecu_label, exchange
from .roles import role_of

log = logging.getLogger("autocan.service.engine")

WATCHDOG_S = 0.5
TESTER_PRESENT_S = 2.0
TOKEN_TTL = 120
FINAL = frozenset({"gelukt", "niet_gelukt", "niet_te_controleren", "gestopt", "fout"})
HUMAN_ONLY_NL = "Een service- of actuatorfunctie start alleen een mens, in de AutoCAN-app zelf. Een agent kan het alleen vragen."
KEY_FILE_NL = "Hiervoor is jouw eigen sleutelbestand nodig, of een extern toestel."
MAX_JOBS = 200


class _Stopped(Exception):
    pass


def _canon(params: dict) -> str:
    return json.dumps(params, sort_keys=True, separators=(",", ":"))


def _binding(recipe_id: str, ecu_key: str, params: dict) -> str:
    return hashlib.sha256(f"{recipe_id}|{ecu_key}|{_canon(params)}".encode()).hexdigest()


def _step_text(step: dict) -> str:
    t = step.get("text_nl")
    if t:
        return str(t)
    typ = step.get("type")
    if typ == "session":
        return "Diagnosesessie " + ("uitgebreid" if step.get("session") == 3 else "standaard")
    if typ in ("routine", "poll"):
        return {"start": "Routine starten", "stop": "Routine stoppen", "result": "Resultaat van de routine lezen"}.get(
            "result" if typ == "poll" else step.get("op"), "Routine")
    if typ == "io":
        return f"Uitgang {step.get('did')} aansturen"
    if typ == "write":
        return f"Waarde {step.get('did')} schrijven (met back-up)"
    if typ == "wait":
        return f"{step.get('seconds')} s wachten"
    if typ == "reset":
        return "Module herstarten"
    if typ == "security":
        return "Toegang vragen met jouw sleutelbestand"
    return str(typ)


def _names_module(value: Any, ecu: dict) -> bool:
    """The second confirmation of v7: the human typed or picked exactly this module's name (case and spaces ignored)."""
    if not isinstance(value, str) or not value.strip():
        return False
    norm = lambda t: " ".join(str(t).split()).casefold()     # noqa: E731
    return norm(value) == norm(ecu_label(ecu))


class _Run:
    def __init__(self, job: dict, recipe: dict, ecu: dict, params: dict, key_fn: Any, onbevestigd_ok: bool, key_ok: bool):
        self.job = job
        self.recipe = recipe
        self.ecu = ecu
        self.params = params
        self.key_fn = key_fn
        self.onbevestigd_ok = onbevestigd_ok
        self.key_ok = key_ok
        self.critical_ok = False         # v7: the human named this module as rijkritisch at the start
        self.task: asyncio.Task | None = None
        self.answer: asyncio.Future | None = None
        self.touched: list[int] = []
        self.routines: list[int] = []
        self.session_kind = 1
        self.stop_reason: str | None = None
        self.cleaning = False


class ServiceEngine:
    def __init__(self, session: Any, *, owner_store: Any = None, catalog_source: Callable[[], list[dict]] | None = None,
                 clock: Callable[[], float] = time.time, key_loader: Callable[[dict], Any] | None = None):
        self.s = session
        self.owner = owner_store
        self._catalog_source = catalog_source
        self._bundled: list[dict] | None = None
        self._clock = clock
        self._key_loader = key_loader
        self._tokens: dict[str, tuple[str, float]] = {}
        self._jobs: OrderedDict[str, dict] = OrderedDict()
        self._runs: dict[str, _Run] = {}
        self._active: _Run | None = None
        base = Path(session.home) / "service"
        self.dir = base
        self.journal = Journal(base / "inflight.json")
        self._runs_file = base / "runs.jsonl"
        self._backups = base / "backups"

    # ---- catalogue ----------------------------------------------------------------------------------------
    def _bundled_items(self) -> list[dict]:
        if self._catalog_source is not None:
            return list(self._catalog_source() or [])
        if self._bundled is None:
            try:
                from .catalog import load_bundled
                self._bundled = list(load_bundled())
            except ImportError:
                log.info("catalogus (autocan.service.catalog) niet aanwezig: geen gekeurde recepten")
                self._bundled = []
            except Exception:  # noqa: BLE001 - a broken catalogue never stops the app
                log.exception("catalogus laden mislukt")
                self._bundled = []
        return list(self._bundled)

    def _simulation(self) -> bool:
        try:
            return bool(self.s._is_simulation())
        except Exception:  # noqa: BLE001
            return False

    def _all(self) -> list[dict]:
        sim = self._simulation()
        out = [r for r in self._bundled_items() if isinstance(r, dict) and (sim or r.get("sim_only") is not True)]
        if self.owner is not None:
            try:
                out += [r for r in self.owner.list_valid() if isinstance(r, dict)]
            except Exception:  # noqa: BLE001
                log.exception("eigen recepten niet leesbaar")
        return out

    @staticmethod
    def module_matches(recipe: dict, ecu: dict) -> bool:
        mod = recipe.get("module") if isinstance(recipe.get("module"), dict) else {}
        tx = ecu.get("tx_id")
        if isinstance(mod.get("tx_id"), int):
            return mod["tx_id"] == tx
        have = role_of(ecu)
        if have is not None:
            return have == mod.get("role")
        text = " " + re.sub(r"[^A-Z0-9]+", " ", f"{ecu.get('name') or ''}".upper()) + " "
        return any(f" {re.sub(r'[^A-Z0-9]+', ' ', str(n).upper()).strip()} " in text for n in mod.get("names") or [] if str(n).strip())

    def recipes(self, ecu_key: str | None = None, kind: str | None = None) -> list[dict]:
        items = self._all()
        if kind:
            items = [r for r in items if r.get("kind") == kind]
        if ecu_key:
            ecu = self.s._ecu(ecu_key)
            items = [r for r in items if self.module_matches(r, ecu)]
        return items

    def recipe(self, rid: Any) -> dict:
        for r in self._all():
            if r.get("id") == rid:
                return r
        raise NotFound(_t("Deze functie bestaat niet (of niet voor deze verbinding)."))

    # ---- params ---------------------------------------------------------------------------------------------
    @staticmethod
    def _params(recipe: dict, params: Any) -> dict:
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise BadRequest(_t("params moet een object zijn."))
        defs = {p.get("name"): p for p in recipe.get("params") or [] if isinstance(p, dict)}
        out: dict[str, str] = {}
        for k in params:
            if k not in defs:
                raise BadRequest(_t("Onbekende parameter '{v}'.", v=str(k)[:30]))
        for name, d in defs.items():
            v = params.get(name)
            if not isinstance(v, str) or not v.strip():
                raise BadRequest(_t("Vul '{v}' in.", v=d.get('label_nl') or name))
            v = v.strip()
            if d.get("type") == "hex":
                v = re.sub(r"[\s:_-]", "", v).upper()
            pat = d.get("pattern")
            if isinstance(pat, str) and pat:
                try:
                    if not re.fullmatch(pat, v):
                        raise BadRequest(_t("'{v}' heeft niet de juiste vorm.", v=d.get('label_nl') or name))
                except re.error:
                    raise BadRequest(_t("Het recept heeft een ongeldig patroon voor '{name}'.", name=name)) from None
            if d.get("type") == "hex" and (len(v) % 2 or not re.fullmatch(r"[0-9A-F]*", v)):
                raise BadRequest(_t("'{v}' moet een even aantal hex-tekens zijn.", v=d.get('label_nl') or name))
            out[name] = v
        return out

    @staticmethod
    def _data(value: Any, params: dict) -> bytes:
        if value is None or value == "":
            return b""
        s = str(value)
        if s.startswith("param:"):
            s = params.get(s[6:], "")
        s = re.sub(r"[\s:_-]", "", s)
        if s.lower().startswith("0x"):
            s = s[2:]
        try:
            return bytes.fromhex(s)
        except ValueError:
            raise Blocked(_t("Het recept bevat ongeldige gegevens.")) from None

    # ---- key file -------------------------------------------------------------------------------------------
    def _load_key(self, recipe: dict) -> tuple[Any, str | None]:
        if not pc.needs_key_file(recipe):
            return None, None
        if self._key_loader is None:
            return None, KEY_FILE_NL
        try:
            fn = self._key_loader(recipe)
        except Exception as e:  # noqa: BLE001 - KeyFileError and anything a broken loader raises
            return None, f"{KEY_FILE_NL} ({e})"
        if not callable(fn):
            return None, KEY_FILE_NL
        return fn, None

    def _extra_problems(self, recipe: dict) -> list[str]:
        """Engine-side refusals on top of the guard (stricter only): a known km DID; a diesel-only service on another or unknown fuel."""
        out = []
        odo = fb.odometer_step_problem(recipe, getattr(self.s, "home", None))
        if odo:
            out.append(odo)
        if recipe.get("diesel_only") is True:
            try:
                kind = self.s._car_kind()
            except Exception:  # noqa: BLE001
                kind = None
            if kind != "diesel":
                out.append("Deze functie is alleen voor een dieselmotor." if kind else
                           "Deze functie is alleen voor een dieselmotor, en AutoCAN weet nog niet welke brandstof deze auto "
                           "gebruikt. Doe eerst een scan.")
        return out

    # ---- preflight ------------------------------------------------------------------------------------------
    def preflight(self, recipe_id: Any, ecu_key: Any, params: Any, *, human: bool) -> dict:
        recipe = self.recipe(recipe_id)
        ecu = self.s._ecu(ecu_key)
        params = self._params(recipe, params)
        _fn, key_why = self._load_key(recipe)
        key_ok = pc.needs_key_file(recipe) and key_why is None
        ctx = pc.build_ctx(self.s, human=True, run_token_ok=True, onbevestigd_ok=True, key_file_ok=key_ok, critical_ok=True)
        checks = pc.evaluate(recipe, ecu, self.s, ctx)
        problems = self.s.guard.service_run_problems(ecu, recipe, ctx) + self._extra_problems(recipe)
        if self._active is not None:
            problems.append("Er loopt al een functie. Stop die eerst.")
        ok = not problems
        token = None
        if ok and human is True:
            token = secrets.token_urlsafe(24)
            now = self._clock()
            self._tokens = {k: v for k, v in self._tokens.items() if v[1] > now}
            self._tokens[token] = (_binding(recipe["id"], str(ecu.get("key")), params), now + TOKEN_TTL)
        onb = pc.needs_onbevestigd(recipe)
        summary = ("Alles klaar. " + ("Vink aan dat de nummers niet bewezen zijn en " if onb else "") + "start zelf.") if ok \
            else problems[0]
        crit = fb.needs_critical_confirm(recipe) or fb.needs_critical_confirm(recipe, ecu)
        return {"ok": ok, "checks": checks, "run_token": token, "expires_in": TOKEN_TTL, "onbevestigd": onb,
                "critical_confirm": {"needed": crit, "module_nl": ecu_label(ecu),
                                     "text_nl": (f"Ik weet dat '{ecu_label(ecu)}' rijkritisch is. Ik doe dit op eigen risico, aan "
                                                 "mijn eigen auto, stilstaand en met een acculader.") if crit else None},
                "needs_key_file": pc.needs_key_file(recipe), "summary_nl": summary, "problems_nl": problems}

    def _use_token(self, token: Any, binding: str) -> bool:
        if not isinstance(token, str):
            return False
        hit = self._tokens.pop(token, None)          # single use, also when it does not match
        return hit is not None and hit[1] > self._clock() and secrets.compare_digest(hit[0], binding)

    # ---- start ----------------------------------------------------------------------------------------------
    async def start(self, recipe_id: Any, ecu_key: Any, params: Any, run_token: Any, confirm: Any, *, human: bool) -> dict:
        if human is not True:
            raise Blocked(HUMAN_ONLY_NL)
        recipe = self.recipe(recipe_id)
        ecu = self.s._ecu(ecu_key)
        params = self._params(recipe, params)
        if not isinstance(confirm, dict) or confirm.get("approve") is not True:
            raise Blocked(_t("Keur deze run uitdrukkelijk goed (approve)."))
        if not self._use_token(run_token, _binding(recipe["id"], str(ecu.get("key")), params)):
            raise Blocked(_t("Deze goedkeuring is verlopen, al gebruikt of hoort bij andere keuzes. Doe de controle opnieuw."))
        if self._active is not None:
            raise Blocked(_t("Er loopt al een functie. Stop die eerst."))
        lock = self.s.coding.write_lock
        if lock.locked():
            raise Blocked(_t("AutoCAN schrijft al iets naar de auto (codering of een andere functie). Wacht tot dat klaar is."))
        refresh = getattr(self.s, "_refresh_safety_signals", None)
        if refresh is not None:
            await refresh()
            if self._active is not None or lock.locked():          # someone else started while we were measuring
                raise Blocked(_t("AutoCAN schrijft al iets naar de auto (codering of een andere functie). Wacht tot dat klaar is."))
        key_fn, key_why = self._load_key(recipe)
        onb_ok = confirm.get("onbevestigd_ok") is True
        crit_ok = _names_module(confirm.get("critical_module"), ecu)
        ctx = pc.build_ctx(self.s, human=True, run_token_ok=True, onbevestigd_ok=onb_ok,
                           key_file_ok=key_fn is not None, critical_ok=crit_ok)
        problems = self.s.guard.service_run_problems(ecu, recipe, ctx) + self._extra_problems(recipe)
        if key_why and KEY_FILE_NL not in problems:
            problems.append(key_why)
        if problems:
            exc = Blocked(problems[0])
            exc.problems = problems     # type: ignore[attr-defined]
            raise exc
        now = self._clock()
        rid = "run_" + secrets.token_hex(6)
        job = {"id": rid, "recipe_id": recipe["id"], "recipe_name_nl": recipe.get("name_nl"), "kind": recipe.get("kind"),
               "ecu_key": ecu.get("key"), "module_name": ecu_label(ecu), "state": "loopt", "started": now, "ended": None,
               "deadline": now + pc.time_limit(recipe), "step_index": 0,
               "steps": [{"id": st.get("id"), "type": st.get("type"), "text_nl": _step_text(st), "state": "wacht", "detail_nl": None}
                         for st in recipe.get("steps") or []],
               "ask": None, "verify": [], "stop_reason_nl": None, "cleanup": {"done": False, "detail_nl": "Nog bezig."},
               "onbevestigd": pc.needs_onbevestigd(recipe), "by": "mens", "demo": self._simulation()}
        run = _Run(job, recipe, ecu, params, key_fn, onb_ok, key_fn is not None)
        run.critical_ok = crit_ok
        if fb.needs_critical_confirm(recipe) or fb.needs_critical_confirm(recipe, ecu):
            job["rijkritisch"] = True
            log.warning("v7: eigen recept %s schrijft/ontgrendelt rijkritische module %s, bevestigd door de mens",
                        recipe["id"], ecu_label(ecu))
        self._runs[rid] = run
        self._jobs[rid] = job
        while len(self._jobs) > MAX_JOBS:
            old, _ = self._jobs.popitem(last=False)
            self._runs.pop(old, None)
        self._active = run
        log.warning("v6-functie %s gestart op %s (run %s)", recipe["id"], ecu_label(ecu), rid)
        run.task = asyncio.create_task(self._run(run))
        self._emit(run)
        return self._copy(job)

    # ---- reading jobs ---------------------------------------------------------------------------------------
    @staticmethod
    def _copy(job: dict) -> dict:
        return json.loads(json.dumps(job))

    def _emit(self, run: _Run) -> None:
        try:
            self.s.emit("service_run", self._copy(run.job))
        except Exception:  # noqa: BLE001
            log.debug("service_run event faalde", exc_info=True)

    def active(self) -> dict | None:
        return self._copy(self._active.job) if self._active is not None else None

    def job(self, run_id: Any) -> dict:
        j = self._jobs.get(run_id) if isinstance(run_id, str) else None
        if j is None:
            for h in self.history():
                if h.get("id") == run_id:
                    return h
            raise NotFound(_t("Deze run bestaat niet (meer)."))
        return self._copy(j)

    def jobs(self, limit: int = 20) -> list[dict]:
        return [self._copy(j) for j in reversed(list(self._jobs.values()))][:max(1, min(int(limit), MAX_JOBS))]

    def history(self, since: float | None = None, until: float | None = None) -> list[dict]:
        out: dict[str, dict] = {}
        try:
            for line in self._runs_file.read_text(encoding="utf-8").splitlines():
                try:
                    j = json.loads(line)
                except ValueError:
                    continue
                if isinstance(j, dict) and j.get("id"):
                    out[j["id"]] = j
        except FileNotFoundError:
            pass
        for j in self._jobs.values():
            if j.get("state") in FINAL:
                out[j["id"]] = self._copy(j)
        items = [j for j in out.values() if (since is None or (j.get("started") or 0) >= since)
                 and (until is None or (j.get("started") or 0) <= until)]
        return sorted(items, key=lambda j: j.get("started") or 0, reverse=True)

    # ---- human answers and stopping -------------------------------------------------------------------------
    async def answer(self, run_id: Any, step_id: Any, answer: Any, *, human: bool) -> dict:
        if human is not True:
            raise Blocked(_t("Een stap beantwoorden kan alleen een mens, in de AutoCAN-app zelf."))
        run = self._runs.get(run_id) if isinstance(run_id, str) else None
        if run is None:
            raise NotFound(_t("Deze run bestaat niet (meer)."))
        ask = run.job.get("ask")
        if not ask or ask.get("step_id") != step_id or run.answer is None or run.answer.done():
            raise BadRequest(_t("Deze stap wacht niet op een antwoord."))
        if answer not in ("ok", "nee"):
            raise BadRequest(_t("Antwoord met 'ok' of 'nee'."))
        run.answer.set_result(answer)
        await asyncio.sleep(0)
        return self._copy(run.job)

    async def stop(self, run_id: Any, reason_nl: Any = None) -> dict:
        run = self._runs.get(run_id) if isinstance(run_id, str) else None
        if run is None:
            raise NotFound(_t("Deze run bestaat niet (meer)."))
        await self._stop_run(run, str(reason_nl or "Gestopt op jouw vraag.")[:200])
        return self._copy(run.job)

    async def _stop_run(self, run: _Run, reason: str) -> None:
        task = run.task
        if task is None or task.done():
            return
        if run.stop_reason is None:
            run.stop_reason = reason
        if not run.cleaning:
            task.cancel()
        await asyncio.wait({task}, timeout=30)
        if task.done() and self._active is run:          # stopped before the first step: _run never reached its own cleanup
            job = run.job
            job["state"], job["stop_reason_nl"], job["ended"] = "gestopt", run.stop_reason or "Gestopt.", self._clock()
            job["cleanup"] = {"done": True, "detail_nl": "Er was nog niets gestuurd."}
            self._active = None
            self._finish(run)

    async def stop_all(self, reason_nl: str) -> None:
        run = self._active
        if run is not None:
            await self._stop_run(run, str(reason_nl or "Gestopt."))

    def stop_all_soon(self, reason_nl: str) -> None:
        """For synchronous hooks (adapter lost, noodstop): schedule stop_all on the running loop."""
        if self._active is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self.stop_all(reason_nl))

    # ---- the run --------------------------------------------------------------------------------------------
    def _ctx(self, run: _Run):
        return pc.build_ctx(self.s, human=True, run_token_ok=True, onbevestigd_ok=run.onbevestigd_ok, key_file_ok=run.key_ok,
                            critical_ok=run.critical_ok)

    def _journal_entry(self, run: _Run) -> dict:
        e = run.ecu
        on_stop = [fb.step_id_value(st, "rid") for st in run.recipe.get("on_stop") or []
                   if isinstance(st, dict) and st.get("type") == "routine" and st.get("op") == "stop"]
        return {"run_id": run.job["id"], "recipe_id": run.recipe.get("id"), "t": self._clock(),
                "ecu": {k: e.get(k) for k in ("key", "name", "tx_id", "rx_id", "extended", "bus")},
                "io_dids": list(run.touched), "routines": list(run.routines),
                "routine_stops": [r for r in on_stop if isinstance(r, int)] if run.routines else []}

    def _journal(self, run: _Run) -> None:
        try:
            self.journal.write(self._journal_entry(run))
        except OSError:
            log.exception("journaal schrijven mislukt")
            raise Blocked(_t("AutoCAN kon het veiligheidsjournaal niet bewaren en stopt.")) from None

    async def _send(self, run: _Run, payload: bytes, timeout: float = 2.0) -> bytes:
        return await exchange(self.s, run.ecu, payload, source="service", timeout=timeout)

    async def _run(self, run: _Run) -> None:
        job = run.job
        lock = self.s.coding.write_lock
        state = "fout"
        async with lock:
            tp = asyncio.create_task(self._tester_present(run))
            wd = asyncio.create_task(self._watchdog(run))
            cur: dict | None = None
            try:
                self._journal(run)
                for i, step in enumerate(run.recipe.get("steps") or []):
                    job["step_index"] = i
                    cur = job["steps"][i]
                    cur["state"] = "loopt"
                    self._emit(run)
                    cur["detail_nl"] = await self._step(run, step)
                    cur["state"] = "ok"
                    self._emit(run)
                cur = None
                job["verify"] = await self._verify(run)
                results = [v["result"] for v in job["verify"]]
                state = ("niet_gelukt" if "fout" in results else
                         "gelukt" if results and all(r == "ok" for r in results) else "niet_te_controleren")
            except (asyncio.CancelledError, _Stopped) as e:
                t = asyncio.current_task()
                if t is not None and isinstance(e, asyncio.CancelledError):
                    t.uncancel()
                state = "gestopt"
                if isinstance(e, _Stopped) and run.stop_reason is None:
                    run.stop_reason = str(e)
                job["stop_reason_nl"] = run.stop_reason or "Gestopt."
                if cur is not None:
                    cur["state"] = "overgeslagen" if cur["state"] == "loopt" else cur["state"]
            except (AdapterError, Exception) as e:  # noqa: BLE001 - every error ends in cleanup + a Dutch message
                state = "fout"
                if cur is not None:
                    cur["state"] = "fout"
                    cur["detail_nl"] = str(e)[:300] or type(e).__name__
                job["stop_reason_nl"] = str(e)[:300] or "Er ging iets mis."
                if not isinstance(e, AdapterError):
                    log.exception("v6-run %s faalde", job["id"])
            finally:
                run.cleaning = True
                for t in (tp, wd):
                    t.cancel()
                job["ask"] = None
                for st in job["steps"]:
                    if st["state"] == "wacht":
                        st["state"] = "overgeslagen"
                try:
                    job["cleanup"] = await self._cleanup(run.ecu, run.touched, run.routines, self._routine_stops(run))
                except Exception as e:  # noqa: BLE001
                    log.exception("opruimen faalde")
                    job["cleanup"] = {"done": False, "detail_nl": f"Opruimen lukte niet ({type(e).__name__})."}
                if job["cleanup"]["done"]:
                    self.journal.clear()
                else:
                    self.s.toast("error", "AutoCAN kon de module niet netjes terugzetten. Dat gebeurt automatisch bij de "
                                          "volgende verbinding.")
                job["state"] = state
                job["ended"] = self._clock()
                self._active = None if self._active is run else self._active
                self._finish(run)

    def _routine_stops(self, run: _Run) -> list[int]:
        if not run.routines:
            return []
        out = []
        for st in run.recipe.get("on_stop") or []:
            if isinstance(st, dict) and st.get("type") == "routine" and st.get("op") == "stop":
                rid = fb.step_id_value(st, "rid")
                if isinstance(rid, int):
                    out.append(rid)
        return out

    def _finish(self, run: _Run) -> None:
        job = run.job
        log.warning("v6-run %s klaar: %s", job["id"], job["state"])
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(self._runs_file, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(job) + "\n")
        except OSError:
            log.exception("runs.jsonl schrijven mislukt")
        if job["state"] == "gelukt" and run.recipe.get("source") == "eigen" and self.owner is not None:
            try:
                self.owner.mark_tested(run.recipe["id"], job["id"])
            except Exception:  # noqa: BLE001
                log.exception("eigen recept niet als getest gemarkeerd")
        self._emit(run)

    async def _tester_present(self, run: _Run) -> None:
        while True:
            await asyncio.sleep(TESTER_PRESENT_S)
            if run.session_kind != 1 and not run.cleaning:
                try:
                    await exchange(self.s, run.ecu, b"\x3e\x80", source="service", timeout=0.1, expect_answer=False)
                except (AdapterError, asyncio.TimeoutError):
                    pass

    async def _watchdog(self, run: _Run) -> None:
        refresh = getattr(self.s, "_refresh_safety_signals", None)
        while True:
            await asyncio.sleep(WATCHDOG_S)
            if run.cleaning:
                return
            if self._clock() > run.job["deadline"]:
                await self._watch_stop(run, "Tijdslimiet bereikt: AutoCAN stopt en zet de module terug.")
                return
            if self.s.guard.estop:
                await self._watch_stop(run, "Noodstop: AutoCAN stopt meteen en zet de module terug.")
                return
            if refresh is not None:
                try:
                    await refresh()
                except Exception:  # noqa: BLE001 - unknown facts refuse below
                    pass
            problems = self.s.guard.service_run_problems(run.ecu, run.recipe, self._ctx(run))
            if problems:
                await self._watch_stop(run, "Gestopt: " + problems[0])
                return

    async def _watch_stop(self, run: _Run, reason: str) -> None:
        if run.task is not None and not run.task.done() and not run.cleaning:
            if run.stop_reason is None:
                run.stop_reason = reason
            run.task.cancel()

    def _check(self, run: _Run, step: dict) -> None:
        self.s.guard.check_service_run(run.ecu, run.recipe, step, self._ctx(run))

    async def _step(self, run: _Run, step: dict) -> str | None:  # noqa: C901 - one branch per step type
        typ = step.get("type")
        if typ == "ask":
            loop = asyncio.get_running_loop()
            run.answer = loop.create_future()
            run.job["ask"] = {"step_id": step.get("id"), "text_nl": _step_text(step), "choices": ["ok", "nee"]}
            run.job["state"] = "wacht_op_mens"
            self._emit(run)
            try:
                ans = await run.answer
            finally:
                run.job["ask"] = None
                run.job["state"] = "loopt"
            if ans != "ok":
                raise _Stopped("Je antwoordde 'nee': AutoCAN stopt en zet de module terug.")
            return "Bevestigd door jou."
        if typ == "wait":
            secs = step.get("seconds")
            secs = float(secs) if isinstance(secs, (int, float)) and not isinstance(secs, bool) else 1.0
            await asyncio.sleep(max(0.0, min(secs, run.job["deadline"] - self._clock() + 0.5)))
            return None
        self._check(run, step)
        if typ == "session":
            k = int(step.get("session"))
            await self._send(run, bytes([0x10, k]))
            run.session_kind = k
            return "Sessie actief."
        if typ in ("routine", "poll"):
            rid = fb.step_id_value(step, "rid")
            if rid is None:
                raise Blocked(_t("Het nummer van deze routine is niet gekend: leer het eerst (Leren > Opnemen)."))
            if typ == "poll":
                return await self._poll(run, step, rid)
            op = step.get("op")
            sub = fb.ROUTINE_OP[op]
            data = self._data(step.get("data"), run.params)
            if op == "start":
                run.routines.append(rid)
                self._journal(run)
            to = step.get("timeout_s")
            to = float(to) if isinstance(to, (int, float)) and not isinstance(to, bool) and 0 < to <= 10 else 2.0
            p = await self._send(run, bytes([0x31, sub, rid >> 8, rid & 0xFF]) + data, timeout=to)
            if op == "stop" and rid in run.routines:
                run.routines.remove(rid)
                self._journal(run)
            res = p[4:].hex()
            exp = step.get("expect")
            if isinstance(exp, str) and exp and not res.startswith(self._data(exp, run.params).hex()):
                raise Blocked(_t("De module meldt een ander resultaat dan verwacht ({v}).", v=res or 'leeg'))
            return f"Module antwoordt{(': ' + res) if res else '.'}"
        if typ == "io":
            did = fb.step_id_value(step, "did")
            if did is None:
                raise Blocked(_t("Het nummer van deze uitgang is niet gekend: leer het eerst (Leren > Opnemen)."))
            ctrl = fb.IO_CONTROL[step.get("control")]
            state = self._data(step.get("state"), run.params) if ctrl == 0x03 else b""
            if ctrl != 0x00 and did not in run.touched:
                run.touched.append(did)
                self._journal(run)
            await self._send(run, bytes([0x2F, did >> 8, did & 0xFF, ctrl]) + state)
            if ctrl == 0x00:
                if did in run.touched:
                    run.touched.remove(did)
                    self._journal(run)
                return "Uitgang teruggegeven aan de module."
            hold = step.get("hold_s")
            if isinstance(hold, (int, float)) and not isinstance(hold, bool) and hold > 0:
                await asyncio.sleep(min(float(hold), pc.IO_HOLD_MAX_S))
                await self._send(run, bytes([0x2F, did >> 8, did & 0xFF, 0x00]))
                run.touched.remove(did)
                self._journal(run)
                return f"{min(float(hold), pc.IO_HOLD_MAX_S):g} s aangestuurd, daarna teruggegeven."
            return "Aangestuurd."
        if typ == "write":
            did = fb.step_id_value(step, "did")
            if did is None:
                raise Blocked(_t("Het nummer van deze waarde is niet gekend: leer het eerst (Leren > Opnemen)."))
            data = self._data(step.get("data"), run.params)
            p = await self._send(run, bytes([0x22, did >> 8, did & 0xFF]))
            vin = (getattr(self.s, "vehicle", None) or {}).get("vin")
            if fb.looks_like_vin(bytes(p[3:]), vin) or fb.looks_like_vin(data, vin):
                raise Blocked(_t("Deze waarde bevat een chassisnummer (VIN): AutoCAN schrijft ze nooit. {NEVER_NL}.", NEVER_NL=fb._NEVER_NL))
            self._backup(run, did, bytes(p[3:]))
            await self._send(run, bytes([0x2E, did >> 8, did & 0xFF]) + data, timeout=5.0)
            back = await self._send(run, bytes([0x22, did >> 8, did & 0xFF]))
            if bytes(back[3:]) != data:
                raise Blocked(_t("Teruglezen klopt niet: de module bewaarde {v}.", v=bytes(back[3:]).hex() or 'niets'))
            return "Geschreven en teruggelezen (back-up bewaard)."
        if typ == "reset":
            await self._send(run, b"\x11\x01", timeout=5.0)
            run.session_kind = 1
            return "Module herstart."
        if typ == "security":
            lvl = int(step.get("level"))
            if run.key_fn is None:
                raise Blocked(KEY_FILE_NL)
            p = await self._send(run, bytes([0x27, lvl]))
            seed = bytes(p[2:])
            if seed and any(seed):
                try:
                    key = run.key_fn(seed, lvl)
                except Exception:  # noqa: BLE001 - never show what the key file did with the seed
                    raise Blocked(_t("Jouw sleutelbestand gaf een fout terug.")) from None
                del seed
                if not isinstance(key, (bytes, bytearray)) or not key:
                    raise Blocked(_t("Jouw sleutelbestand gaf geen geldige sleutel terug."))
                await self._send(run, bytes([0x27, lvl + 1]) + bytes(key))
            return "Toegang verleend."
        raise Blocked(_t("Onbekend staptype '{v}'.", v=str(typ)[:20]))

    async def _poll(self, run: _Run, step: dict, rid: int) -> str:
        until = step.get("until_hex")
        every = step.get("every_s")
        every = float(every) if isinstance(every, (int, float)) and not isinstance(every, bool) and every > 0 else 1.0
        max_s = step.get("max_s")
        max_s = float(max_s) if isinstance(max_s, (int, float)) and not isinstance(max_s, bool) and max_s > 0 else 30.0
        end = self._clock() + max_s
        want = self._data(until, run.params).hex() if isinstance(until, str) and until else None
        while True:
            p = await self._send(run, bytes([0x31, 0x03, rid >> 8, rid & 0xFF]))
            res = p[4:].hex()
            if want is None:
                return f"Resultaat: {res or 'leeg'}."
            if res.startswith(want):
                return "Klaar volgens de module."
            if self._clock() >= end:
                raise Blocked(_t("De module meldde niet op tijd dat ze klaar was."))
            await asyncio.sleep(every)

    def _backup(self, run: _Run, did: int, data: bytes) -> None:
        self._backups.mkdir(parents=True, exist_ok=True)
        path = self._backups / f"{run.job['id']}_{did:04X}.json"
        payload = {"run_id": run.job["id"], "recipe_id": run.recipe.get("id"), "ecu_key": run.ecu.get("key"),
                   "tx_id": run.ecu.get("tx_id"), "did": did, "hex": data.hex(), "t": self._clock()}
        path.write_text(json.dumps(payload), encoding="utf-8")

    # ---- verification ---------------------------------------------------------------------------------------
    async def _verify(self, run: _Run) -> list[dict]:
        out = []
        for v in run.recipe.get("verify") or []:
            if not isinstance(v, dict):
                continue
            text = v.get("text_nl") or {"read_did": "Waarde teruglezen", "routine_result": "Resultaat van de module",
                                        "dtc_absent": "Geen foutcode meer"}.get(v.get("type"), "Controle")
            try:
                result, detail = await self._verify_one(run, v)
            except UdsNegative as e:
                result, detail = "fout", str(e)
            except AdapterError as e:
                result, detail = "onbekend", f"Niet te lezen: {e}"
            out.append({"text_nl": text, "result": result, "detail_nl": detail})
        return out

    async def _verify_one(self, run: _Run, v: dict) -> tuple[str, str | None]:
        typ = v.get("type")
        if typ == "read_did":
            did = fb.step_id_value(v, "did")
            if did is None:
                return "onbekend", "Het nummer van deze waarde is niet gekend."
            p = await self._send(run, bytes([0x22, did >> 8, did & 0xFF]))
            got = bytes(p[3:]).hex()
            exp = v.get("expect")
            if not isinstance(exp, str) or not exp:
                return "onbekend", f"Gelezen: {got or 'leeg'} (niets om mee te vergelijken)."
            want = self._data(exp, run.params).hex()
            return ("ok", f"Gelezen: {got}.") if got == want else ("fout", f"Gelezen {got or 'leeg'}, verwacht {want}.")
        if typ == "routine_result":
            rid = fb.step_id_value(v, "rid")
            if rid is None:
                return "onbekend", "Het nummer van deze routine is niet gekend."
            p = await self._send(run, bytes([0x31, 0x03, rid >> 8, rid & 0xFF]))
            got = p[4:].hex()
            exp = v.get("expect")
            if not isinstance(exp, str) or not exp:
                return "onbekend", f"De module antwoordt {got or 'leeg'}; AutoCAN weet niet wat 'gelukt' hier is."
            want = self._data(exp, run.params).hex()
            return ("ok", None) if got.startswith(want) else ("fout", f"Module meldt {got or 'leeg'}, verwacht {want}.")
        if typ == "dtc_absent":
            p = await self._send(run, b"\x19\x02\xff")
            body = p[3:]
            present = []
            from ..kb import dtc as kb_dtc
            for i in range(0, len(body) - 3, 4):
                code, _ = kb_dtc.from_uds_bytes(bytes(body[i:i + 3]))
                present.append((code, body[i + 3]))
            codes = [str(c).upper() for c in v.get("codes") or []]
            if codes:
                hit = [c for c, _ in present if c.upper() in codes]
                return ("fout", "Nog aanwezig: " + ", ".join(hit)) if hit else ("ok", None)
            active = [c for c, st in present if st & 0x01]
            return ("fout", "Nog actief: " + ", ".join(active)) if active else ("ok", None)
        return "onbekend", "Onbekende controle."

    # ---- cleanup and journal replay -------------------------------------------------------------------------
    async def _cleanup(self, ecu: dict, io_dids: list[int], routines: list[int], routine_stops: list[int]) -> dict:
        """Always: returnControl per touched IO-DID, stop started routines (recipe on_stop), then 0x10 01. Not through the
        guard: putting a module back is always allowed, also with the noodstop on."""
        failures = []
        for did in list(io_dids):
            try:
                await exchange(self.s, ecu, bytes([0x2F, did >> 8, did & 0xFF, 0x00]), source="service")
                if did in io_dids:
                    io_dids.remove(did)
            except AdapterError as e:
                failures.append(f"uitgang {did:04X}: {e}")
        for rid in routine_stops:
            try:
                await exchange(self.s, ecu, bytes([0x31, 0x02, rid >> 8, rid & 0xFF]), source="service")
            except UdsNegative:
                pass                    # already stopped by itself
            except AdapterError as e:
                failures.append(f"routine {rid:04X}: {e}")
        try:
            await exchange(self.s, ecu, b"\x10\x01", source="service")
        except UdsNegative:
            pass
        except AdapterError as e:
            failures.append(f"standaardsessie: {e}")
        if failures:
            return {"done": False, "detail_nl": "Niet alles kon teruggezet worden (" + "; ".join(failures)[:300] +
                                                "). AutoCAN probeert het opnieuw bij de volgende verbinding."}
        return {"done": True, "detail_nl": "Module teruggezet: uitgangen teruggegeven en standaardsessie."}

    async def replay_journal(self) -> bool | None:
        """After a connect: finish the cleanup of a run that was cut off. None = nothing to do; True = done; False = still open."""
        if self._active is not None:
            return None
        entry = self.journal.read()
        if entry is None:
            return None
        ecu = entry.get("ecu") if isinstance(entry.get("ecu"), dict) else None
        if entry.get("unreadable") or ecu is None or not isinstance(ecu.get("tx_id"), int):
            self.s.toast("error", "Er staat een onleesbaar veiligheidsjournaal. Zet het contact even af en aan om de "
                                  "modules zelf te laten herstarten.")
            return False
        ios = [d for d in entry.get("io_dids") or [] if isinstance(d, int)]
        stops = [r for r in entry.get("routine_stops") or [] if isinstance(r, int)]
        try:
            res = await self._cleanup(dict(ecu), ios, [], stops)
        except Exception:  # noqa: BLE001
            log.exception("journaal afwerken faalde")
            return False
        name = ecu.get("name") or ecu.get("key")
        if res["done"]:
            self.journal.clear()
            self.s.toast("warn", f"Een onderbroken functie op {name} is nu netjes afgesloten: uitgangen teruggegeven en "
                                 "standaardsessie.")
            return True
        self.s.toast("error", f"Een onderbroken functie op {name} kon nog niet afgesloten worden. AutoCAN probeert opnieuw.")
        return False
