"""User alerts: "tell me when <value> goes above/below <threshold>", with an optional second condition and a sound flag.

Complements the fixed safety alerts of session/drive.py (AlertMonitor): those cannot be changed, these are the user's own.
Read-only: it only reads the SignalBus. A value that is unknown or stale NEVER triggers (and never clears a running alert early
because of a guess): unknown stays unknown. Emits ("alert", {...}) with the same shape as AlertMonitor plus `source: "gebruiker"` and
`sound`. The UI plays the sound (the server cannot).

Presets are examples with rule-of-thumb thresholds (same numbers as kb/advice.py, "richtwaarden", not manufacturer limits): the user
must adapt them to their own engine.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Any, Callable

from ..session.errors import BadRequest
from ..session.signals import SignalBus
from .common import JsonStore, new_id, nl, num, text

log = logging.getLogger("autocan.extras.alerts")

OPS = {">": lambda a, b: a > b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}
OP_TEXT = {">": "boven", ">=": "op of boven", "<": "onder", "<=": "op of onder"}
SEVERITIES = ("info", "let op", "ernstig")
KEY_RE = re.compile(r"^[a-z0-9_.]{1,80}$")
MAX_RULES = 30
MAX_AGE_S = 10.0
CLEAR_AFTER_S = 3.0
PRESETS = [
    {"name": "Koelvloeistof warm", "signal": "coolant_temp", "op": ">", "threshold": 108, "sustain_s": 5, "severity": "let op",
     "note_nl": "Voorbeeld (richtwaarde). Pas aan aan je eigen motor."},
    {"name": "Laadspanning laag", "signal": "ecu_voltage", "op": "<", "threshold": 12.6, "sustain_s": 30, "severity": "let op",
     "only_if": {"signal": "rpm", "op": ">", "threshold": 600},
     "note_nl": "Voorbeeld (richtwaarde, alleen terwijl de motor draait)."},
    {"name": "Toerental hoog", "signal": "rpm", "op": ">", "threshold": 6000, "sustain_s": 0.3, "severity": "let op",
     "note_nl": "Voorbeeld: kijk in het instructieboekje naar het maximum van jouw motor."},
    {"name": "Olie heet", "signal": "oil_temp", "op": ">", "threshold": 145, "sustain_s": 10, "severity": "let op",
     "note_nl": "Voorbeeld (richtwaarde)."},
    {"name": "Brandstofpeil laag", "signal": "fuel_level", "op": "<", "threshold": 15, "sustain_s": 10, "severity": "info",
     "note_nl": "Voorbeeld: handig als de meter in je auto onduidelijk is."},
]


def _cond(raw: Any, what: str) -> dict:
    if not isinstance(raw, dict):
        raise BadRequest(f"{what} moet een object zijn met signal, op en threshold.")
    sig = raw.get("signal")
    if not isinstance(sig, str) or not KEY_RE.match(sig.strip().lower()):
        raise BadRequest(f"{what}: kies een waarde (signaal), bv. coolant_temp of 'koelvloeistof'.")
    if raw.get("op") not in OPS:
        raise BadRequest(f"{what}: kies een vergelijking: >, >=, < of <=.")
    return {"signal": sig.strip().lower(), "op": raw["op"],
            "threshold": float(num(raw.get("threshold"), f"{what}: de drempel", -1e9, 1e9, required=True))}


def clean_rule(raw: Any, existing_id: str | None = None) -> dict:
    if not isinstance(raw, dict):
        raise BadRequest("Elke regel moet een object zijn.")
    c = _cond(raw, "De regel")
    sev = raw.get("severity", "let op")
    if sev not in SEVERITIES:
        raise BadRequest("Ernst is een van: " + ", ".join(SEVERITIES) + ".")
    rule = {"id": raw.get("id") if isinstance(raw.get("id"), str) and re.match(r"^[a-z0-9]{4,20}$", raw["id"]) else (existing_id or new_id()),
            **c, "name": text(raw.get("name"), "De naam", 60), "message": text(raw.get("message"), "Het bericht", 140),
            "sustain_s": float(num(raw.get("sustain_s"), "De wachttijd", 0, 600) or 0.0),
            "cooldown_s": float(num(raw.get("cooldown_s"), "De pauze", 5, 3600) or 60.0), "severity": sev,
            "sound": bool(raw["sound"]) if isinstance(raw.get("sound"), bool) else True,
            "enabled": bool(raw["enabled"]) if isinstance(raw.get("enabled"), bool) else True,
            "only_if": _cond(raw["only_if"], "De extra voorwaarde") if raw.get("only_if") else None}
    return rule


class UserAlerts:
    def __init__(self, home: Path, bus: SignalBus, emit: Callable[[str, Any], None], clock: Callable[[], float] = time.time):
        self.bus = bus
        self._emit = emit
        self._clock = clock
        self._store = JsonStore(Path(home) / "alerts.json", lambda: {"version": 1, "enabled": True, "sound": True, "rules": []})
        d = self._store.data
        if not isinstance(d, dict) or not isinstance(d.get("rules"), list):
            self._store.data = d = {"version": 1, "enabled": True, "sound": True, "rules": []}
        d.setdefault("enabled", True)
        d.setdefault("sound", True)
        self._since: dict[str, float] = {}
        self._fired: dict[str, float] = {}
        self._active: dict[str, dict] = {}
        self._last_true: dict[str, float] = {}
        self._task: asyncio.Task | None = None
        self._err = 0.0

    # ---- config ---------------------------------------------------------------------------------------------------------
    def get(self) -> dict:
        d = self._store.data
        sig = []
        for key, s in sorted(self.bus.snapshot().items()):
            if isinstance(s.get("v"), (int, float)) and not isinstance(s.get("v"), bool):
                sig.append({"key": key, "label": s.get("label") or key, "unit": s.get("u", ""), "value": s.get("v")})
        rules = []
        for r in d["rules"]:
            val = self._val(r["signal"], self._clock())
            rules.append({**r, "current": val, "state": "actief" if r["id"] in self._active else ("geen waarde" if val is None else "rustig"),
                          "text_nl": self._title(r)})
        return {"enabled": d["enabled"], "sound": d["sound"], "rules": rules, "presets": PRESETS, "signals": sig,
                "active": list(self._active.values()), "ops": list(OPS), "max_rules": MAX_RULES,
                "help_nl": ("Kies een waarde, een grens en hoe lang die overschreden moet zijn. Als de waarde niet bekend is (bijvoorbeeld "
                            "omdat ze niet wordt uitgelezen) gaat het alarm niet af. Dit zijn jouw eigen alarmen, naast de vaste "
                            "waarschuwingen van AutoCAN.")}

    def put(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise BadRequest("Verwacht een JSON-object.")
        d = self._store.data
        new = {"version": 1, "enabled": d["enabled"], "sound": d["sound"], "rules": d["rules"]}
        for k in ("enabled", "sound"):
            if k in body:
                if not isinstance(body[k], bool):
                    raise BadRequest(f"'{k}' moet true of false zijn.")
                new[k] = body[k]
        if "rules" in body:
            if not isinstance(body["rules"], list) or len(body["rules"]) > MAX_RULES:
                raise BadRequest(f"'rules' moet een lijst zijn van hoogstens {MAX_RULES} regels.")
            old = {r["id"]: r for r in d["rules"]}
            rules, seen = [], set()
            for raw in body["rules"]:
                r = clean_rule(raw)
                if r["id"] in seen:
                    r["id"] = new_id()
                seen.add(r["id"])
                rules.append(r)
            new["rules"] = rules
            for rid in set(old) - seen:                     # a deleted rule stops being active
                self._since.pop(rid, None)
                self._active.pop(rid, None)
        self._store.data = new
        self._store.save()
        return self.get()

    # ---- evaluation -----------------------------------------------------------------------------------------------------
    def _val(self, key: str, now: float) -> float | None:
        s = self.bus.get(key)
        if s is None or isinstance(s.value, bool) or not isinstance(s.value, (int, float)):
            return None
        ttl = getattr(self.bus, "ttl", None)
        if now - s.t > max(MAX_AGE_S, ttl(key) if callable(ttl) else 0.0) or s.t - now > 5.0:
            return None
        return float(s.value)

    def _title(self, r: dict) -> str:
        s = self.bus.get(r["signal"])
        label = (r.get("name") or (s.label if s and s.label else r["signal"]))
        unit = s.unit if s else ""
        return f"{label} {OP_TEXT[r['op']]} {nl(r['threshold'], 1 if r['threshold'] % 1 else 0, unit)}".strip()

    def _holds(self, c: dict, now: float) -> bool:
        v = self._val(c["signal"], now)
        return v is not None and OPS[c["op"]](v, c["threshold"])

    def start_ticker(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run(), name="user-alert-ticker")

    async def close(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await asyncio.wait_for(task, 3.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                now = time.monotonic()
                if now - self._err > 10:
                    self._err = now
                    log.exception("alarm-tick faalde")

    def tick(self, now: float | None = None) -> list[dict]:
        now = self._clock() if now is None else now
        d = self._store.data
        out: list[dict] = []
        if not d["enabled"]:
            return out
        for r in d["rules"]:
            rid = r["id"]
            if not r.get("enabled", True):
                self._since.pop(rid, None)
                continue
            holds = self._holds(r, now) and (r.get("only_if") is None or self._holds(r["only_if"], now))
            if holds:
                self._last_true[rid] = now
                t0 = self._since.setdefault(rid, now)
                if now - t0 >= r["sustain_s"] and rid not in self._active and now - self._fired.get(rid, -1e9) >= r["cooldown_s"]:
                    self._fired[rid] = now
                    ev = {"state": "actief", "t": now, "kind": f"gebruiker.{rid}", "source": "gebruiker", "severity": r["severity"],
                          "title_nl": self._title(r),
                          "advice_nl": r.get("message") or "Dit is een alarm dat je zelf hebt ingesteld.",
                          "values": {r["signal"]: self._val(r["signal"], now)}, "sound": bool(r["sound"] and d["sound"])}
                    self._active[rid] = ev
                    out.append(ev)
                    self._safe_emit(ev)
            else:
                self._since.pop(rid, None)
                if rid in self._active and self._val(r["signal"], now) is not None and now - self._last_true.get(rid, 0) >= CLEAR_AFTER_S:
                    ev = dict(self._active.pop(rid), state="voorbij", t=now, sound=False)
                    self._safe_emit(ev)
                elif rid in self._active and now - self._last_true.get(rid, 0) >= 60.0:
                    # the value has been unknown for a minute: close the alert instead of showing it forever
                    ev = dict(self._active.pop(rid), state="voorbij", t=now, sound=False)
                    self._safe_emit(ev)
        return out

    def _safe_emit(self, ev: dict) -> None:
        try:
            self._emit("alert", ev)
        except Exception:  # noqa: BLE001
            log.exception("alarm versturen faalde")

    def active(self) -> list[dict]:
        return [dict(v) for v in self._active.values()]
