"""Guided fault finding: a small declarative format (kb/flows/*.json) and the runner that walks a person through it.

One file is one flow: {"id", "title_nl", "intro_nl", "concepts": [kb/symptoms ids], "codes": ["P0300-P0312", "P0171"], "fuel": "" | "benzine" | "diesel",
"steps": {name: step}}. The first step is the start; every path ends in an "end" step. A step is one of

  {"ask": question, "help": why or how, "yes": step, "no": step, "skip": step}          skip (optional) is the button "Weet ik niet"
  {"read": {name: key | {"sum": [keys]} | {"diff": [key, key]}}, "text": what to do first, "seconds": 5,
   "if": [[[[name, op, number], ...], step], ...], "else": step, "unknown": step}        name.max, name.min and name.swing are statistics
  {"mode06": [[first, last], ...], "text": ..., "fails": step, "passes": step, "unknown": step}
  {"codes": ["P0171-P0175"], "yes": step, "no": step}                                    decided without asking
  {"end": "waarschijnlijk" | "mogelijk" | "onbekend" | "goed", "text": conclusion, "next": [what to do now]}

Only reading: standard OBD requests, the same as the live screen. A value the car does not give takes the "unknown" road, never a guess.
The numbers in the flows are workshop rules of thumb (kb/ranges.py names the sources), not limits of a manufacturer. Nothing here was tried on a real car.
"""
from __future__ import annotations

import asyncio
import json
import logging
import operator
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

from ...safejson import loads as safe_loads
from ...core.model import AdapterError, NotConnected
from ...extras.common import JsonStore
from ...i18n import t as _t
from ...kb import dtc as kb_dtc, pids as kb_pids
from ...protocols.obd import Obd
from ...session.errors import BadRequest, NotFound

log = logging.getLogger("autocan.v9.knowledge")
DIR = Path(__file__).resolve().parents[2] / "kb" / "flows"
OPS = {"<": operator.lt, ">": operator.gt, "<=": operator.le, ">=": operator.ge}
STATS = ("max", "min", "swing")
ENDS = ("waarschijnlijk", "mogelijk", "onbekend", "goed")
MAX_RUNS, MAX_RESULTS, MAX_SECONDS, MAX_STEPS = 20, 200, 12, 60
ASK = {"yes": "Ja", "no": "Nee", "skip": "Weet ik niet"}


@lru_cache(maxsize=1)
def pid_of() -> dict[str, int]:
    """value key -> the PID that gives it."""
    out: dict[str, int] = {}
    for d in kb_pids.all():
        for k in (d.key, *(f[0] for f in d.fields)):
            out.setdefault(k, d.pid)
    return out


def _parts(src: Any) -> list[str]:
    return [src] if isinstance(src, str) else list(src.get("sum") or src.get("diff") or [])


def code_in(code: str, patterns: list[str]) -> bool:
    return any((a := p.partition("-"))[0] <= code <= (a[2] or a[0]) for p in patterns)


def targets(step: dict) -> list[str]:
    return [step[k] for k in ("yes", "no", "skip", "else", "unknown", "fails", "passes") if k in step] + [go for _, go in step.get("if", [])]


def problems(flow: dict) -> list[str]:
    """What is wrong with a flow file (empty = good): used by the tests and when loading."""
    bad: list[str] = []
    steps = flow.get("steps") or {}
    for k in ("id", "title_nl", "intro_nl"):
        if not isinstance(flow.get(k), str) or not flow[k]:
            bad.append(f"{k} ontbreekt")
    if not steps:
        return [*bad, "geen stappen"]
    for name, s in steps.items():
        kind = next((k for k in ("ask", "read", "mode06", "codes", "end") if k in s), None)
        need = {"ask": ("yes", "no"), "read": ("text", "if", "else", "unknown"), "mode06": ("text", "fails", "passes", "unknown"),
                "codes": ("yes", "no"), "end": ("text", "next")}.get(kind or "", ())
        bad += [f"{name}: {k} ontbreekt" for k in need if k not in s] if kind else [f"{name}: onbekende stap"]
        bad += [f"{name}: {go} bestaat niet" for go in targets(s) if go not in steps]
        if kind == "end" and s["end"] not in ENDS:
            bad.append(f"{name}: onbekende uitkomst {s['end']}")
        if kind == "read":
            bad += [f"{name}: waarde {k} bestaat niet" for src in s["read"].values() for k in _parts(src) if k not in pid_of()]
            for conds, _go in s["if"]:
                for n, op, val in conds:
                    base, _, stat = n.partition(".")
                    if base not in s["read"] or (stat and stat not in STATS) or op not in OPS or not isinstance(val, (int, float)):
                        bad.append(f"{name}: voorwaarde {n} {op} {val} klopt niet")
    seen, todo = set(), [next(iter(steps))]
    while todo:
        n = todo.pop()
        if n not in seen and n in steps:
            seen.add(n)
            todo += targets(steps[n])
    return bad + [f"{n}: onbereikbaar" for n in steps if n not in seen]


@lru_cache(maxsize=1)
def load() -> dict[str, dict]:
    out = {}
    for p in sorted(DIR.glob("*.json")):
        try:
            flow = safe_loads(p.read_text(encoding="utf-8"))
            bad = problems(flow)
        except (OSError, ValueError, TypeError, AttributeError) as e:
            bad, flow = [str(e)], {}
        if bad:
            log.error("foutzoeker %s niet geladen: %s", p.name, "; ".join(bad[:5]))
        else:
            out[flow["id"]] = flow
    return out


def brief(f: dict) -> dict:
    return {"id": f["id"], "title_nl": f["title_nl"], "intro_nl": f["intro_nl"], "fuel": f.get("fuel", "")}


def suggest(codes: list[str] = (), concepts: list[str] = (), fuel: str | None = None) -> list[dict]:
    """Flows that fit, best first: a code says more than a complaint. Without codes and concepts: all of them."""
    out = []
    for f in load().values():
        if fuel and f.get("fuel") and f["fuel"] != fuel:
            continue
        mine = [c for c in map(kb_dtc.normalize, codes) if code_in(c, f["codes"])]
        fits = [c for c in concepts if c in f["concepts"]]
        score = 10 * len(mine) + sum(6 - min(concepts.index(c), 4) - min(f["concepts"].index(c), 3) for c in fits)
        if score > 0 or not (codes or concepts):
            out.append((-score, f["title_nl"], {**brief(f), "for_codes": mine}))
    return [x[2] for x in sorted(out, key=lambda x: x[:2])]


def _nl_number(v: float) -> str:
    if abs(v) >= 100:
        return f"{v:.0f}"
    return f"{v:.{2 if abs(v) < 10 else 1}f}".rstrip("0").rstrip(".").replace(".", ",")


class Runner:
    def __init__(self, session: Any, home: Path, car_id: Any = lambda: None):
        self.s = session
        self._car_id = car_id
        self._runs: dict[str, dict] = {}
        self._store = JsonStore(Path(home) / "foutzoeken.json", lambda: {"version": 1, "results": []})
        if not isinstance(self._store.data, dict) or not isinstance(self._store.data.get("results"), list):
            self._store.data = {"version": 1, "results": []}

    # ---- life of one run --------------------------------------------------------------------------------------
    async def start(self, flow_id: Any) -> dict:
        flow = load().get(flow_id) if isinstance(flow_id, str) else None
        if flow is None:
            raise NotFound(_t("Deze zoektocht bestaat niet."))
        while len(self._runs) >= MAX_RUNS:
            del self._runs[next(iter(self._runs))]
        run = {"id": uuid.uuid4().hex[:12], "flow": flow, "step": next(iter(flow["steps"])), "trail": [], "at": time.time(), "busy": False}
        self._runs[run["id"]] = run
        return await self._settle(run)

    async def next(self, run_id: Any, body: dict) -> dict:
        run = self._runs.get(run_id) if isinstance(run_id, str) else None
        if run is None:
            raise NotFound(_t("Deze zoektocht is afgelopen. Begin opnieuw."))
        if run["busy"]:
            raise BadRequest(_t("Er loopt nog een meting."))
        run["busy"] = True
        try:
            if body.get("back") is True:
                return self._back(run)
            step = run["flow"]["steps"][run["step"]]
            answer = body.get("answer")
            if "ask" in step:
                if answer not in ASK or answer not in step:
                    raise BadRequest(_t("Kies een van de antwoorden."))
                self._go(run, step[answer], step["ask"], ASK[answer])
            elif "read" in step or "mode06" in step:
                if answer == "skip":
                    self._go(run, step["unknown"], step["text"], "Niet gemeten")
                else:
                    await (self._read if "read" in step else self._mode06)(run, step)
            else:
                raise BadRequest(_t("Deze zoektocht is afgelopen. Begin opnieuw."))
            return await self._settle(run)
        finally:
            run["busy"] = False

    def _go(self, run: dict, to: str, text: str, answer: str, values: list[dict] | None = None) -> None:
        if len(run["trail"]) >= MAX_STEPS:
            raise BadRequest(_t("Deze zoektocht is te lang geworden. Begin opnieuw."))
        run["trail"].append({"step": run["step"], "text_nl": text, "answer_nl": answer, "values": values or []})
        run["step"] = to

    def _back(self, run: dict) -> dict:
        if run["trail"]:
            run["step"] = run["trail"].pop()["step"]
        return self._view(run)

    async def _settle(self, run: dict) -> dict:
        """Pass the steps that need nobody (codes), keep the result when it is over."""
        step = run["flow"]["steps"][run["step"]]
        while "codes" in step:
            have = sorted(c for c in self.codes() if code_in(c, step["codes"]))
            run["step"] = step["yes" if have else "no"]
            step = run["flow"]["steps"][run["step"]]
        if "end" in step and not run.get("saved"):
            run["saved"] = uuid.uuid4().hex[:12]
            self._store.data["results"] = [*self._store.data["results"], {
                "id": run["saved"], "car_id": self._car_id(), "at": time.time(), "flow": run["flow"]["id"], "title_nl": run["flow"]["title_nl"],
                "end": step["end"], "text_nl": step["text"], "trail": [{k: x[k] for k in ("text_nl", "answer_nl", "values")} for x in run["trail"]]}][-MAX_RESULTS:]
            await self._store.asave()
        return self._view(run)

    def _view(self, run: dict) -> dict:
        s = run["flow"]["steps"][run["step"]]
        kind = "ask" if "ask" in s else "end" if "end" in s else "measure"
        out = {"run": run["id"], "flow": brief(run["flow"]), "kind": kind, "text_nl": s.get("ask") or s["text"], "help_nl": s.get("help"),
               "trail": [{k: x[k] for k in ("text_nl", "answer_nl", "values")} for x in run["trail"]]}
        if kind == "ask":
            out["options"] = [{"id": k, "text_nl": v} for k, v in ASK.items() if k in s]
        if kind == "end":
            # "Doe de zoektocht ..." in the advice becomes a button
            out.update(end=s["end"], next_nl=s["next"], links=[brief(f) for f in load().values() if f is not run["flow"] and any(f["title_nl"] in n for n in s["next"])])
        return out

    # ---- what the car says ------------------------------------------------------------------------------------
    def codes(self) -> set[str]:
        v = self.s.vehicle or {}
        return {kb_dtc.normalize(d["code"]) for e in v.get("ecus") or [] for lst in (e.get("dtcs") or {}).values() for d in lst or [] if d.get("code")}

    async def _sample(self, keys: list[str], seconds: float) -> dict[str, list[float]]:
        """Every value again and again for a few seconds, straight from the car (the answer also lands on the live bus)."""
        pids = {k: pid_of()[k] for k in keys}
        got: dict[str, list[float]] = {k: [] for k in keys}
        silent: set[int] = set()
        self.s._refuse_while_writing()
        end = time.monotonic() + min(seconds, MAX_SECONDS)
        while True:
            for pid in dict.fromkeys(pids.values()):
                if pid in silent:
                    continue
                before = time.time()
                try:
                    await self.s._script_read_pid(pid)
                except NotConnected:
                    raise
                except AdapterError:
                    silent.add(pid)          # not supported: do not keep asking
                    continue
                for k in (k for k, p in pids.items() if p == pid):
                    sig = self.s.bus.get(k)
                    if sig is not None and sig.t >= before and isinstance(sig.value, (int, float)) and not isinstance(sig.value, bool):
                        got[k].append(float(sig.value))
            if time.monotonic() >= end or len(silent) == len(set(pids.values())):
                return got
            await asyncio.sleep(0.15)

    async def _read(self, run: dict, step: dict) -> None:
        keys = list(dict.fromkeys(k for src in step["read"].values() for k in _parts(src)))
        got = await self._sample(keys, step.get("seconds", 3))
        defs = {k: kb_pids.get(pid_of()[k]) for k in keys}
        values: dict[str, float] = {}
        shown = []
        for name, src in step["read"].items():
            rows = [got[k] for k in _parts(src)]
            if not rows or not all(rows):
                continue
            mean = [sum(r) / len(r) for r in rows]
            values[name] = mean[0] if isinstance(src, str) else sum(mean) if "sum" in src else mean[0] - mean[1]
            if isinstance(src, str):
                values |= {f"{name}.max": max(rows[0]), f"{name}.min": min(rows[0]), f"{name}.swing": max(rows[0]) - min(rows[0])}
        for k in keys:
            label = next((f[1] for f in defs[k].fields if f[0] == k), defs[k].name_nl)
            unit = next((f[2] for f in defs[k].fields if f[0] == k), defs[k].unit)
            if got[k]:
                lo, hi = min(got[k]), max(got[k])
                num = _nl_number(sum(got[k]) / len(got[k])) if hi - lo < 0.02 * max(1.0, abs(hi)) else f"{_nl_number(lo)} … {_nl_number(hi)}"
                shown.append({"label_nl": label, "text": f"{num} {unit}".strip()})
            else:
                shown.append({"label_nl": label, "text": "geeft de auto niet"})
        wanted = {n.partition(".")[0] for conds, _ in step["if"] for n, _o, _v in conds}
        if any(all(n in values for n, _o, _v in conds) for conds, _ in step["if"]):
            # a rule whose values are all there may decide, also when another one misses its value; without any hit every value must be known
            go = next((go for conds, go in step["if"] if all(n in values and OPS[op](values[n], v) for n, op, v in conds)), None)
            go = go or (step["else"] if wanted <= set(values) else step["unknown"])
        else:
            go = step["unknown"]
        self._go(run, go, step["text"], "Gemeten", shown)

    async def _mode06(self, run: dict, step: dict) -> None:
        self.s._refuse_while_writing()
        try:
            raw = await Obd(self.s._diag()).mode6()
        except NotConnected:
            raise
        except AdapterError as e:
            log.info("zelftests niet gelezen: %s", e)
            raw = {}
        from ...extras.mode06 import interpret
        tests = [m for e in interpret(raw)["ecus"] for m in e["monitors"] if any(a <= m["mid"] <= b for a, b in step["mode06"])] if raw else []
        judged = [m for m in tests if m["status"] != "onbekend"]
        bad = [m for m in judged if m["status"] in ("faalt", "dicht_bij_grens")]
        look = {"faalt": "faalt", "dicht_bij_grens": "dicht bij de grens", "slaagt": "slaagt", "onbekend": "onbekend"}
        self._go(run, step["fails" if bad else "passes" if judged else "unknown"], step["text"], "Gemeten",
                 [{"label_nl": m["name_nl"], "text": look[m["status"]]} for m in (bad or judged)[:12]] or [{"label_nl": "Zelftests motor", "text": "geeft de auto niet"}])

    # ---- what was found before --------------------------------------------------------------------------------
    def results(self, since: float = 0.0, until: float = float("inf")) -> list[dict]:
        return [r for r in self._store.data["results"] if since <= r.get("at", 0) <= until]
