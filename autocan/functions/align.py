"""Proxi alignment without another tool: copy the body computer's configuration block to the modules that hold the same block.

What alignment is (public Multiecuscan logs of two Giulias, docs/research/proxi-uitlijning.md): the tool writes the body computer's
block, unchanged and without a checksum, to every module that keeps a copy. No routine is involved. Which number (DID) that block
has is not public, so nothing is assumed: a module is only ever written when it was SEEN, by reading, to hold this very block (same
number, same length, the fixed text OUTPUT-SIT on the same place). A module that cannot be read back is never written.

A module without a known name is not written either: the RF hub (keys) holds the same block and may be the nameless one.

Order: the steering first, the airbag last (it hung with a poor adapter for two other 2024 owners, then the rest is done). On a real 2024 Giulia that is the module that refused a value, so a refusal then costs nothing. A refusal
puts back what this run wrote, and the body computer. Silence is not a refusal: then nothing more is written and the person is told.
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections import Counter
from typing import Any, Awaitable, Callable

from ..safejson import loads as safe_loads
from ..core.model import AdapterError, Blocked
from ..i18n import t as _t
from ..protocols.uds import UdsNegative
from ..session.errors import BadRequest
from . import proxi as px

log = logging.getLogger("autocan.functions.align")

SURVEY_TTL_S = 900.0
CONFIRM_WORD = "afstemmen"
REASON_DID = 0x102A            # where a refusing module explains itself, as printed in the 2024 Giulia log ("[102A] errors"); only read, after a refusal
LANE_BYTE = 166
HUMAN_ONLY_NL = "Modules afstemmen kan alleen een mens, in de AutoCAN-app zelf. Een agent of script kan het niet starten."
GARAGE_NL = "Een garage kan dit wel bijwerken. Lees de foutcodes met AutoCAN en noteer ze."
# service/roles.py role -> place in line. Steering, camera, radar and brakes decide whether the assistance works.
_ORDER = {"eps": 0, "camera": 1, "radar": 2, "abs": 3, "ecm": 5, "tcm": 6, "orc": 90}
NEEDED_ROLES = ("eps", "camera", "radar", "abs")
ROLE_NL = {"eps": "stuurbekrachtiging", "camera": "voorruitcamera", "radar": "radar", "abs": "remsysteem (ABS)"}


def lane_problem(block: bytes, base: int) -> str | None:
    """Byte 166, bits 4-5 on 3 ("active lane management"): refused by the steering of a real 2024 Giulia (B7), accepted on 2 (AF)."""
    i = LANE_BYTE - base
    if 0 <= i < len(block) and (block[i] >> 4) & 3 == 3:
        return _t("Byte 166 staat op {v}: de rijstrookhulp staat daarin op stand 3. De stuurbekrachtiging van een Giulia uit 2024 weigerde dat, en dan "
                  "blijft de auto met foutmeldingen achter. Op stand 2 lukte het wel. AutoCAN begint er zo niet aan.", v=format(block[i], "02X"))
    return None


def _role(ecu: dict) -> str | None:
    from ..service import roles
    return roles.role_of(ecu)


class AlignManager:
    def __init__(self, coding: Any, guard: Any, ecus: Callable[[], list[dict]], confirmed: Callable[[], dict | None],
                 vin: Callable[[], str | None], wired: Callable[[], bool | None], refresh: Callable[[], Awaitable[None]],
                 clock: Callable[[], float] = time.time):
        self._coding = coding
        self._guard = guard
        self._ecus = ecus
        self._confirmed = confirmed
        self._vin = vin
        self._wired = wired
        self._refresh = refresh
        self._clock = clock
        self._survey: dict | None = None
        self._last_run: dict | None = None
        self._stop = False
        self._running = False
        self._blocks: dict[str, bytes] = {}                    # what each module held at the last survey, for the way back
        self._holders: dict[str | None, dict[str, str]] = {}   # per car: modules ever seen to hold the block; one that goes silent is not forgotten
        if coding is not None:                                 # the functions also start without a coding service
            coding.add_block_listener(self._on_write)

    def _on_write(self, _ecu: str, _did: int, _block: bytes | None) -> None:
        """Something else was written: what we saw, and a finished result, are no longer true. An unfinished run stays on screen."""
        if not self._running:
            self._survey = None
            if self._last_run and self._last_run["ok"]:
                self._last_run = None

    # ---- reading ------------------------------------------------------------------------------------------------------------
    def _source(self) -> dict:
        conf = self._confirmed()
        if conf is None:
            raise Blocked(_t("Zoek en bevestig eerst het instellingenblok van je auto (Functies › Zoek mijn instellingen)."))
        if conf.get("base") not in (0, 1):
            raise Blocked(_t("De nummering van het bevestigde blok is niet bewezen: AutoCAN stemt daarmee niets af."))
        return conf

    async def _bcm_block(self, conf: dict) -> bytes:
        block = await self._coding.read_only(conf["ecu"], conf["did"])
        if not px.find_output_sit(block):
            raise Blocked(_t("In dit blok staat de vaste tekst OUTPUT-SIT niet. Dan is niet te bewijzen dat andere modules hetzelfde blok hebben, dus "
                             "AutoCAN stemt niets af."))
        return block

    async def _look(self, ecu: dict, did: int, source: bytes, base: int, twice: bool) -> dict:
        out = {"key": ecu["key"], "name": ecu.get("name") or ecu["key"], "role": _role(ecu), "diff": [], "why": "", "holds": False, "behind": False}
        cls, why = self._guard.align_class(ecu)
        if twice:
            return {**out, "state": "nooit", "why": _t("Staat twee keer in de modulelijst: AutoCAN weet niet welke het is.")}
        if cls not in ("ok", "nooit", "onbekend"):
            return {**out, "state": "nooit", "why": why}
        try:
            data = await self._coding.read_only(ecu["key"], did)
        except AdapterError as e:
            text = _t("Geeft dit blok niet vrij (NRC {n}).", n=format(e.nrc, "02X")) if isinstance(e, UdsNegative) else _t("Antwoordde niet op de vraag naar dit blok.")
            return {**out, "state": "niet_leesbaar" if cls == "ok" else "nooit", "why": text if cls == "ok" else why}
        holds = self.same_kind(data, source)
        if cls != "ok":                    # never written; whether it holds the block too is still worth knowing beforehand
            return {**out, "state": "naamloos" if cls == "onbekend" and holds else "nooit", "why": why, "holds": holds, "behind": holds and data != source}
        if not holds:
            return {**out, "state": "ander_blok", "why": _t("Heeft onder dit nummer iets anders staan. Wordt nooit beschreven.")}
        self._blocks[ecu["key"]] = data
        self._holders.setdefault(self._vin(), {})[ecu["key"]] = str(out["name"])
        diff = [{"byte": i + base, "module": f"{a:02x}", "bcm": f"{b:02x}"} for i, (a, b) in enumerate(zip(data, source)) if a != b]
        return {**out, "state": "verschilt" if diff else "gelijk", "diff": diff}

    @staticmethod
    def same_kind(data: bytes, source: bytes) -> bool:
        """Is this a copy of the body computer's block? Same length and the fixed text on the same place."""
        hits = px.find_output_sit(source)
        return bool(hits) and len(data) == len(source) and px.find_output_sit(data) == hits

    async def survey(self, job: Any = None) -> dict:
        """Read-only: which modules hold a copy, and does it equal the body computer's? Do this before the first change."""
        self._survey = None
        conf = self._source()
        source = await self._bcm_block(conf)
        todo = [e for e in self._ecus() or [] if isinstance(e, dict) and e.get("key") != conf["ecu"]]
        keys = [e.get("key") for e in todo]
        modules = []
        self._blocks = {}
        for n, ecu in enumerate(todo):
            if job is not None:
                job.update(n / max(1, len(todo)), _t("{name} bekijken (alleen lezen)", name=ecu.get("name") or ecu.get("key")))
            modules.append(await self._look(ecu, conf["did"], source, conf["base"], keys.count(ecu.get("key")) > 1))
        modules.sort(key=lambda m: (_ORDER.get(m["role"], 50), str(m["name"])))
        self._survey = {"t": self._clock(), "vin": self._vin(), "ecu": conf["ecu"], "did": conf["did"], "base": conf["base"],
                        "source": source, "modules": modules}
        if not self._lost(self._survey) and all(m["state"] != "verschilt" for m in modules) and any(m["state"] == "gelijk" for m in modules):
            self._remember(None)                                # everything matches again: an unfinished run is history
            if self._last_run and not self._last_run["ok"]:
                self._last_run = None
        if job is not None:
            job.result = self.status()
        return self.status()

    def _live(self) -> dict | None:
        s = self._survey
        if s is None or s["vin"] != self._vin() or self._clock() - s["t"] > SURVEY_TTL_S:
            return None
        return s

    def _lost(self, s: dict) -> list[str]:
        """Names of modules that held the block earlier in this session and cannot be read, or are not in the list, now."""
        now = {m["key"] for m in s["modules"] if m["state"] in ("gelijk", "verschilt")}
        return [name for key, name in self._holders.get(s["vin"], {}).items() if key not in now]

    def _problem(self, s: dict) -> str | None:
        lost = self._lost(s)
        if lost:
            return _t("{names} had dit blok eerder wel, maar is nu niet te lezen. Contact aan, wacht even en kijk opnieuw na: anders blijft die module "
                      "achter.", names=", ".join(lost))
        return lane_problem(s["source"], s["base"])

    # ---- an unfinished run survives a restart ----------------------------------------------------------------------------------
    def _remember(self, run: dict | None) -> None:
        path = self._coding.align_file()
        try:
            if run is None:
                path.unlink(missing_ok=True)
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(run), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as e:
            if run is not None:
                raise AdapterError(_t("AutoCAN kan het verloop niet bewaren ({e}) en schrijft daarom niet.", e=e)) from e
            log.exception("verloop van het afstemmen kon niet opgeruimd worden")

    @staticmethod
    def _interrupted(run: dict) -> str:
        done = ", ".join(str(d["name"]) for d in run["done"]) or "-"
        return _t("Het afstemmen is halverwege afgebroken. Klaar: {done}. Bezig met: {now}. Kijk de modules opnieuw na en ga verder. Niet rijden "
                  "zolang modules verschillen.", done=done, now=run.get("current") or "-")

    def last_run(self) -> dict | None:
        """The last run on this car, or the unfinished one AutoCAN found on disk."""
        run = self._last_run
        if run is None or run.get("vin") != self._vin():
            if self._coding is None:
                return None
            try:
                run = safe_loads(self._coding.align_file().read_text(encoding="utf-8"))
                run["explain"] = run["explain"] or self._interrupted(run)
            except FileNotFoundError:
                return None
            except (OSError, ValueError, KeyError, TypeError):
                log.exception("verloop van het afstemmen is niet leesbaar")
                return None
        return run if run.get("vin") == self._vin() else None

    def status(self) -> dict:
        s = self._live()
        if s is None:
            return {"verdict": "onbekend", "ready": False, "modules": [], "missing_roles": [], "last_run": self.last_run(),
                    "summary_nl": _t("Nog niet nagekeken. AutoCAN leest eerst welke modules dit blok ook hebben; er wordt niets gewijzigd.")}
        mods = s["modules"]
        have = {m["role"] for m in mods if m["state"] in ("gelijk", "verschilt")}
        missing = [r for r in NEEDED_ROLES if r not in have]
        unnamed = sum(1 for m in mods if m["state"] == "naamloos")
        problem = self._problem(s)
        differ = [m for m in mods if m["state"] == "verschilt"]
        same = [m for m in mods if m["state"] == "gelijk"]
        verdict = "afstemmen" if differ else ("gelijk" if same else "geen")
        if verdict == "geen":
            text = _t("Geen enkele andere module toont dit blok. AutoCAN kan dan niet zelf afstemmen. Wijzig nog niets.") + " " + _t(GARAGE_NL)
        elif differ:
            text = _t("{n} module(s) hebben nog de oude instellingen en moeten afgestemd worden.", n=len(differ))
        else:
            text = _t("Alle {n} leesbare modules hebben hetzelfde blok als de bodycomputer.", n=len(same))
        if missing and verdict != "geen":
            text += " " + _t("Niet gevonden of niet te lezen: {roles}. Die kan AutoCAN dan niet afstemmen, dus reken er niet op voor rijhulp.",
                             roles=", ".join(_t(ROLE_NL[r]) for r in missing)) + " " + _t(GARAGE_NL)
        if unnamed:
            text += " " + _t("{n} module(s) zonder bekende naam hebben het blok ook. AutoCAN schrijft daar niet, want de sleutelmodule kan erbij zitten.",
                             n=unnamed) + " " + _t(GARAGE_NL)
        behind = [str(m["name"]) for m in mods if m["holds"] and m["state"] == "nooit"]
        if behind:
            text += " " + _t("{names} bewaart dit blok ook, maar AutoCAN schrijft daar nooit (sleutels). Na een wijziging kan de auto daarover blijven "
                             "klagen, bijvoorbeeld met knipperende kilometers.", names=", ".join(behind)) + " " + _t(GARAGE_NL)
        return {"verdict": verdict, "ready": not missing and verdict != "geen" and not self._lost(s), "modules": mods, "missing_roles": missing,
                "summary_nl": text, "did_hex": f"{s['did']:04x}", "age_s": round(self._clock() - s["t"]), "confirm_word": CONFIRM_WORD,
                "problem_nl": problem, "last_run": self.last_run()}

    def ask_stop(self) -> None:
        """Stop after the module that is being written now. Putting back after a refusal is not interrupted."""
        self._stop = True

    # ---- writing --------------------------------------------------------------------------------------------------------------
    async def apply(self, body: Any, *, human: bool = False, job: Any = None) -> dict:
        if human is not True:
            raise Blocked(HUMAN_ONLY_NL)
        body = body if isinstance(body, dict) else {}
        if body.get("confirm") is not True or str(body.get("confirm_text") or "").strip().casefold() != CONFIRM_WORD:
            raise Blocked(_t("Typ het woord 'afstemmen' om te bevestigen. Dit schrijft ook naar stuur, remmen en airbag."))
        conf, s = self._source(), self._live()
        if s is None or (s["ecu"], s["did"]) != (conf["ecu"], conf["did"]):
            raise Blocked(_t("Het overzicht van de modules is te oud of hoort bij een ander blok. Kijk de modules opnieuw na."))
        targets = [m for m in s["modules"] if m["state"] == "verschilt"]
        wanted = body.get("modules")
        if not isinstance(wanted, list) or sorted(map(str, wanted)) != sorted(m["key"] for m in targets):
            raise Blocked(_t("De lijst met modules is niet meer dezelfde als op je scherm. Kijk de modules opnieuw na."))
        if not targets:
            raise BadRequest(_t("Alle modules zijn al gelijk: er valt niets af te stemmen."))
        problem = self._problem(s)
        if problem:
            raise Blocked(problem)
        charger, wired = body.get("charger_connected") is True, self._wired()
        self._stop = False
        async with self._coding.align_run(self.ask_stop):       # until the end, the way back included, nothing else gets to write
            self._running = True
            try:
                return await self._run(conf, s, targets, charger, wired, job)
            finally:
                self._running = False

    async def _run(self, conf: dict, s: dict, targets: list[dict], charger: bool, wired: Any, job: Any) -> dict:
        await self._refresh()
        if await self._bcm_block(conf) != s["source"]:
            self._survey = None
            raise Blocked(_t("Het blok in de bodycomputer is intussen veranderd. Kijk de modules opnieuw na."))
        home = self._home(s, targets)
        for m in targets:                                       # every rule for every module, before the first byte leaves
            self._coding.check_align(m["key"], charger=charger, wired=wired)
        run: dict = {"ok": False, "t": self._clock(), "vin": s["vin"], "done": [], "current": None, "failed": None, "rolled_back": None, "rollback": [],
                     "explain": "", "total": len(targets), "not_aligned": [str(m["name"]) for m in s["modules"] if m["behind"]]}
        try:
            for n, m in enumerate(targets):
                if self._stop:
                    run["stopped"] = True
                    break
                run["current"] = str(m["name"])
                self._remember(run)
                if job is not None:
                    job.update(n / len(targets), _t("{name} afstemmen. Laat het contact aan en de kabel zitten.", name=m["name"]))
                res = await self._one(m, s, charger, wired)
                if res["ok"]:
                    run["done"].append({"key": m["key"], "name": m["name"], "backup": res.get("backup")})
                    continue
                run["failed"] = {"key": m["key"], "name": m["name"], "nrc": res.get("nrc"), "written": res.get("written"),
                                 "refused": res.get("nrc") is not None or (res.get("written") is True and res.get("known") is True),
                                 "explain": res["explain"], "reason_hex": res.get("reason_hex")}
                break
            if run["failed"] and run["failed"]["refused"]:
                await self._undo(run, s, home, charger, wired)
            else:
                await self._close(run, conf, s)
            self._remember(None if run["ok"] or run["rolled_back"] else run)
        finally:
            run["explain"] = run["explain"] or self._interrupted(run)
            self._survey = None                                 # what we saw before is no longer true
            self._last_run = run
        return run

    async def _close(self, run: dict, conf: dict, s: dict) -> None:
        """The end of a run without a refusal: say exactly what is true."""
        if run["failed"]:                                       # silence, a rule or the link: nobody knows more, so nothing else is written
            run["explain"] = _t("Gestopt bij {name}: {why} Er is verder niets geschreven. Los dit op, kijk de modules opnieuw na en ga verder. "
                                "Niet rijden zolang modules verschillen.", name=run["failed"]["name"], why=run["failed"]["explain"])
            return
        if run.get("stopped"):
            run["explain"] = _t("Gestopt op jouw vraag: {n} van {m} modules zijn afgestemd. Kijk de modules opnieuw na en ga verder. Niet rijden "
                                "zolang modules verschillen.", n=len(run["done"]), m=run["total"])
            return
        try:
            same = await self._bcm_block(conf) == s["source"]
        except AdapterError:
            same = False
        if not same:
            run["explain"] = _t("De modules zijn geschreven, maar de bodycomputer toont nu iets anders of antwoordt niet. Kijk de modules opnieuw na. Niet "
                                "rijden zolang modules verschillen.")
            return
        run.update(ok=True, explain=_t("Alle {n} modules zijn afgestemd en teruggelezen.", n=run["total"]))
        if run["not_aligned"]:
            run["explain"] += " " + _t("Niet meegenomen: {names}. Daar schrijft AutoCAN niet; blijft de auto klagen, lees dan de foutcodes en noteer ze. Een garage kan die module bijwerken.",
                                       names=", ".join(run["not_aligned"]))

    async def _one(self, m: dict, s: dict, charger: bool, wired: Any) -> dict:
        try:
            await self._refresh()
            res = await self._coding.align_write(m["key"], s["did"], s["source"], self.same_kind, charger=charger, wired=wired, human=True)
        except AdapterError as e:                               # a rule (battery, speed, stop) or the link, before anything was sent
            return {"ok": False, "stage": "regels", "written": False, "nrc": None, "explain": str(e)}
        if not res["ok"] and res.get("nrc") is not None:
            res["reason_hex"] = await self._reason(m["key"])
            if res["nrc"] == 0x22:
                res["explain"] += " " + _t("Soms helpt het om het contact uit te zetten, de auto op slot te doen en vijf minuten te wachten.")
        return res

    async def _reason(self, key: str) -> str | None:
        try:
            return (await self._coding.read_only(key, REASON_DID)).hex() or None
        except AdapterError:
            return None

    def _home(self, s: dict, targets: list[dict]) -> tuple[bytes, dict]:
        """(the block the modules hold now, the body computer's backup of exactly that block). Chosen before the first write: without
        it a refusal could not be undone, so then nothing starts."""
        for block, _n in Counter(self._blocks[m["key"]] for m in targets).most_common():
            backup = self._coding.find_backup(s["ecu"], s["did"], block=block)
            if backup is not None:
                return block, backup
        raise Blocked(_t("AutoCAN heeft geen back-up van de bodycomputer die past bij wat de modules nu hebben, dus weigert er één, dan is er geen weg "
                         "terug. Dat gebeurt als de wijziging niet met AutoCAN gemaakt is. Laat het afstemmen dan aan een garage over."))

    async def _undo(self, run: dict, s: dict, home: tuple[bytes, dict], charger: bool, wired: Any) -> None:
        """Put back what this run wrote (last one first), what an earlier unfinished run wrote, and the body computer. Then read it all."""
        old, bcm = home
        failed = run["failed"]
        steps = [(d["key"], d["name"], d["backup"], self._blocks[d["key"]]) for d in reversed(run["done"]) if d["backup"]]
        written, before = failed["written"], self._blocks[failed["key"]]
        if written is None:                                    # nobody knows: look. It has to be seen as it was, or it is not "all put back"
            try:
                held = await self._coding.read_only(failed["key"], s["did"])
            except AdapterError:
                run["rollback"].append({"key": failed["key"], "name": failed["name"], "ok": False, "explain": failed["explain"], "want": before.hex()})
            else:
                written = held != before
                if not written:
                    run["rollback"].append({"key": failed["key"], "name": failed["name"], "ok": True, "explain": "", "want": before.hex()})
        if written is True:
            mine = self._coding.find_backup(failed["key"], s["did"], reason="voor afstemmen", block=before)
            steps.insert(0, (failed["key"], failed["name"], mine and mine["id"], before))
        for m in s["modules"]:
            if m["state"] == "gelijk":                         # written by an earlier run of ours, or by something else: then there is no backup
                b = self._coding.find_backup(m["key"], s["did"], reason="voor afstemmen", block=old, since=bcm["created"] or 0)
                steps.append((m["key"], m["name"], b and b["id"], old))

        async def back(key: str, name: str, backup: str | None, want: bytes, how: Callable[[str], Awaitable[dict]]) -> None:
            try:
                if backup is None:
                    raise Blocked(_t("Er is geen back-up van AutoCAN van voor deze wijziging."))
                await self._refresh()
                r = await how(backup)
            except AdapterError as e:
                r = {"ok": False, "explain": str(e)}
            run["rollback"].append({"key": key, "name": name, "ok": bool(r["ok"]), "explain": r.get("explain", ""), "want": want.hex()})

        for key, name, backup, want in steps:
            await back(key, name, backup, want, lambda b: self._coding.align_restore(b, charger=charger, wired=wired, human=True))
        await back(s["ecu"], _t("Bodycomputer"), bcm["id"], old, lambda b: self._coding.restore(b, True, charger, human=True))
        for x in run["rollback"]:                              # the claim below is about the car, so it is read from the car
            try:
                x["ok"] = (await self._coding.read_only(x["key"], s["did"])).hex() == x.pop("want")
            except AdapterError:
                x["ok"] = False
                x.pop("want", None)
        run["rolled_back"] = all(x["ok"] for x in run["rollback"])
        run["explain"] = _t("{name} weigerde: {why}", name=failed["name"], why=failed["explain"]) + " " + (
            _t("AutoCAN heeft alles teruggezet zoals het was.") if run["rolled_back"] else
            _t("Terugzetten lukte niet overal: {names}. Niet rijden. Zet deze back-ups terug bij Coderen › Back-ups.",
               names=", ".join(x["name"] for x in run["rollback"] if not x["ok"])))
