"""Dry run: replay a recorded signal timeline against one script and report what WOULD happen. Transmits nothing:
the port used here has no way to reach the car. Uses the same ScriptRuntime as the live engine, so timing and cooldowns
match what a real run would do at the sampled moments."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from . import limits as L
from .interp import Act, Pending, RateWindow, ScriptRuntime, SignalHistory, value_text
from .names import canonical
from .nodes import Script

log = logging.getLogger("autocan.script.dryrun")


@dataclass(slots=True)
class _Sig:
    value: Any
    t: float


class _View:
    def __init__(self, history: SignalHistory) -> None:
        self.values: dict[str, _Sig] = {}
        self.history = history

    def signal(self, name: str) -> _Sig | None:
        return self.values.get(canonical(name))

    def samples(self, key: str, since: float) -> list[tuple[float, float]]:
        return self.history.samples(key, since)


class _DryPort:
    """Writes every effect to `entries`. Holds no callable that can reach the car."""

    def __init__(self, t0: float, lookup: Callable[[str], dict | None] | None, view: _View):
        self.t0 = t0
        self.lookup = lookup
        self.view = view
        self.entries: list[dict] = []
        self.dropped_entries = 0

    def _add(self, now: float, kind: str, text: str, line: int, note: str | None = None) -> None:
        if len(self.entries) >= L.DRY_MAX_ENTRIES:
            self.dropped_entries += 1
            return
        e = {"t": round(now, 3), "offset_s": round(now - self.t0, 3), "kind": kind, "text": text, "line": line}
        if note:
            e["note"] = note
        self.entries.append(e)

    def perform(self, rt: ScriptRuntime, act: Act, now: float) -> Pending:
        p = Pending()
        p.finish(True)
        if act.kind == "melding":
            to = f"; naar {act.arg[2]} (in een droogtest niet verstuurd)" if act.arg[2] else ""
            self._add(now, "melding", act.arg[1], act.line, f"niveau: {act.arg[0]}{to}")
        elif act.kind in ("lees_uds", "lees_obd", "lees_foutcodes"):
            what = {"lees_uds": "uds", "lees_obd": "obd", "lees_foutcodes": "foutcodes"}[act.kind]
            self._add(now, "lees", what, act.line, "In een droogtest wordt niets opgevraagd; het antwoord blijft onbekend.")
        elif act.kind == "stuur":
            ident, data, _bus, _ext, answer = act.arg
            shown = data if isinstance(data, str) else " ".join(f"{int(x):02X}" for x in data if 0 <= x <= 255)
            self._add(now, "antwoord" if answer else "stuur", f"{value_text(ident)}: {shown}", act.line,
                      "Niet verstuurd: dit is een droogtest.")
        elif act.kind == "csv":
            self._add(now, "schrijf", f"{act.arg[0]}: {', '.join(value_text(v) for v in act.arg[1])}", act.line)
        elif act.kind == "publiceer":
            name, value, unit = act.arg
            self.view.values[f"script.{name}"] = _Sig(value, now)
            self._add(now, "publiceer", f"{name} = {value_text(value)} {unit}".strip(), act.line)
        elif act.kind == "doe":
            note = self._doe_note(act.arg)
            self._add(now, "doe", act.arg, act.line, note)
            if note and note.startswith("Zou geweigerd"):
                p.finish(False, note, abort=True)
        else:
            self._add(now, act.kind, value_text(act.arg) if act.arg != "" else "", act.line)
        return p

    def _doe_note(self, name: str) -> str | None:
        if self.lookup is None:
            return "Of deze actie is geleerd en mag, wordt hier niet gecontroleerd."
        action = self.lookup(name)
        if action is None:
            return f'Zou geweigerd worden: actie "{name}" is nog niet geleerd.'
        max_speed = action.get("max_speed_kmh")
        speed = self.view.signal("snelheid")
        if isinstance(max_speed, (int, float)):
            if speed is None or not isinstance(speed.value, (int, float)):
                return "Zou geweigerd worden: snelheid is op dit moment onbekend."
            if speed.value > max_speed:
                return f"Zou geweigerd worden: {value_text(speed.value)} km/h is boven de limiet van {value_text(max_speed)}."
        return None

    def dropped(self, rt: ScriptRuntime, act: Act, why: str, now: float) -> None:
        text = act.arg if isinstance(act.arg, str) else str(act.arg)
        self._add(now, "overgeslagen", text, act.line, why)

    def warning(self, rt: ScriptRuntime, msg: str, line: int, now: float) -> None:
        self._add(now, "waarschuwing", msg, line)

    def fired(self, rt: ScriptRuntime, label: str, line: int, now: float) -> None:
        self._add(now, "trigger", label, line)

    def run_ended(self, rt: ScriptRuntime, reason: str, line: int, now: float) -> None:
        if reason != "klaar":
            self._add(now, "gestopt", reason, line)


def _normalize(events: Iterable[dict]) -> tuple[list[dict], bool]:
    out: list[dict] = []
    truncated = False
    for e in events:
        if len(out) >= L.DRY_MAX_EVENTS:
            truncated = True
            break
        if not isinstance(e, dict):
            continue
        t = e.get("t")
        if isinstance(t, bool) or not isinstance(t, (int, float)):
            continue
        if "event" in e or "key" in e:
            out.append(e)
    out.sort(key=lambda x: x["t"])
    return out, truncated


EVENTS = ("start_rit", "einde_rit", "foutcode", "bericht", "toets", "bediening", "buiten", "verbonden", "verbroken")


class DryRun:
    """One replay that can stop at a line and go on again (debugger). Without breakpoints `go` runs to the end."""

    def __init__(self, script: Script, timeline: Iterable[dict], lookup: Callable[[str], dict | None] | None = None,
                 tick: float = L.DRY_TICK_SECONDS, script_id: str = "", breakpoints: Iterable[int] | None = None,
                 values: dict | None = None):
        self.events, self.truncated = _normalize(timeline)
        self.done = not self.events
        self.t0 = float(self.events[0]["t"]) if self.events else 0.0
        self.t1 = float(self.events[-1]["t"]) if self.events else 0.0
        self.span = max(self.t1 - self.t0, 0.0)
        self.step = max(tick, self.span / L.DRY_MAX_TICKS)
        self.history = SignalHistory()
        self.view = _View(self.history)
        self.port = _DryPort(self.t0, lookup, self.view)
        self.rt = ScriptRuntime(script, self.view, self.port, RateWindow(), script_id, values=values)
        if breakpoints is not None:
            self.rt.breakpoints = set(breakpoints)
        self.history.watch(self.rt.window_keys)
        self.i, self.ticks, self.t = 0, 0, self.t0
        self.signals: set[str] = set()
        self.unfinished = 0

    def _feed(self, e: dict) -> None:
        rt, kind = self.rt, e.get("event")
        if "event" not in e:
            key = canonical(str(e["key"]))
            self.view.values[key] = _Sig(e.get("value"), float(e["t"]))
            self.history.add(key, float(e["t"]), e.get("value"))
            self.signals.add(key)
            return
        rt.now = float(e["t"])
        if kind == "start_rit":
            rt.event_trip("start", rt.now)
        elif kind == "einde_rit":
            rt.event_trip("einde", rt.now)
        elif kind == "foutcode" and isinstance(e.get("code"), str):
            rt.event_dtc(e["code"].upper(), bool(e.get("nieuw", True)), rt.now)
        elif kind == "bericht" and isinstance(e.get("id"), int) and isinstance(e.get("data"), (bytes, bytearray)):
            rt.event_frame(e["id"], int(e.get("bus") or 0), bytes(e["data"]), rt.now)
        elif kind == "toets" and isinstance(e.get("key"), str):
            rt.event_key(e["key"].lower())
        elif kind == "bediening" and isinstance(e.get("name"), str):
            rt.event_control(str(e.get("kind")), e["name"], e.get("value"))
        elif kind == "buiten" and isinstance(e.get("name"), str):
            rt.event_outside(e["name"], e.get("value"))
        elif kind in ("verbonden", "verbroken"):
            rt.event_link(kind)

    def go(self, stepping: bool = False) -> int | None:
        """Run on. Returns the line it stopped before, or None when the replay is finished."""
        rt = self.rt
        if self.done:
            return None
        rt.stepping = stepping
        if rt.paused is not None:
            rt.resume()
            if rt.paused is not None:
                return rt.paused
            self.t += self.step
        while self.t <= self.t1 + 1e-9 and self.ticks < L.DRY_MAX_TICKS + 1 and not rt.fault:
            while self.i < len(self.events) and self.events[self.i]["t"] <= self.t:
                self._feed(self.events[self.i])
                self.i += 1
            rt.tick(self.t)
            self.ticks += 1
            if rt.paused is not None:
                return rt.paused
            self.t += self.step
        self.unfinished = rt.running_runs()
        rt.halt()
        self.done = True
        return None

    def report(self) -> dict:
        note = "Proefrit: er werd niets verzonden."
        if not self.events:
            return {"ok": True, "duration_s": 0, "ticks": 0, "signals": [], "entries": [], "warnings": [],
                    "truncated": False, "note": note + " Er waren geen opgenomen signalen om af te spelen."}
        return {
            "ok": self.rt.fault is None,
            "fault": self.rt.fault,
            "duration_s": round(self.span, 3),
            "ticks": self.ticks,
            "tick_s": self.step,
            "signals": sorted(self.signals),
            "entries": self.port.entries,
            "entries_dropped": self.port.dropped_entries,
            "warnings": sorted({w["msg"] for w in self.rt.warnings.values()}),
            "unfinished_runs": self.unfinished,
            "truncated": self.truncated,
            "note": note,
        }


def dry_run(script: Script, timeline: Iterable[dict], lookup: Callable[[str], dict | None] | None = None,
            tick: float = L.DRY_TICK_SECONDS, script_id: str = "") -> dict:
    """timeline: dicts {t, key, value} and/or {t, event: one of EVENTS, ...}."""
    run = DryRun(script, timeline, lookup, tick, script_id)
    run.go()
    return run.report()


def timeline_from_samples(samples: Iterable[dict]) -> list[dict]:
    """[{t, koelvloeistof: 90, snelheid: 12, ...}] -> timeline. Nested {values: {...}} works too."""
    out: list[dict] = []
    for s in samples:
        if not isinstance(s, dict):
            continue
        t = s.get("t")
        if isinstance(t, bool) or not isinstance(t, (int, float)):
            continue
        vals = s.get("values") if isinstance(s.get("values"), dict) else s
        for k, v in vals.items():
            if k != "t" and k != "values" and isinstance(v, (bool, int, float, str)):
                out.append({"t": float(t), "key": str(k), "value": v})
    return out


# TripRecorder's short column names (session/drive.py) -> script names. A column missing here stays unknown.
TRIP_COLUMNS = {"v": "snelheid", "n": "toerental", "ct": "koelvloeistof", "ld": "motorbelasting", "p": "gaspedaal",
                "b": "turbodruk", "g": "versnelling", "l": "verbruik", "fh": "verbruik_per_uur", "u": "accu", "k": "klop"}


def timeline_from_trip(trip: dict) -> list[dict]:
    """A TripRecorder trip -> timeline, with start/einde rit events at its first and last sample."""
    samples = trip.get("samples") if isinstance(trip, dict) else None
    out = [{**e, "key": TRIP_COLUMNS[e["key"]]} for e in timeline_from_samples(samples or []) if e["key"] in TRIP_COLUMNS]
    if out:
        times = [e["t"] for e in out]
        out.append({"t": min(times), "event": "start_rit"})
        out.append({"t": max(times), "event": "einde_rit"})
    return out
