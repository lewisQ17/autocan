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
            self._add(now, "melding", act.arg[1], act.line, f"niveau: {act.arg[0]}")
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


def dry_run(script: Script, timeline: Iterable[dict], lookup: Callable[[str], dict | None] | None = None,
            tick: float = L.DRY_TICK_SECONDS, script_id: str = "") -> dict:
    """timeline: dicts {t, key, value} and/or {t, event: "start_rit"|"einde_rit"|"foutcode", code?}."""
    events, truncated = _normalize(timeline)
    note = "Proefrit: er werd niets verzonden."
    if not events:
        return {"ok": True, "duration_s": 0, "ticks": 0, "signals": [], "entries": [], "warnings": [], "truncated": False,
                "note": note + " Er waren geen opgenomen signalen om af te spelen."}
    t0, t1 = float(events[0]["t"]), float(events[-1]["t"])
    span = max(t1 - t0, 0.0)
    step = max(tick, span / L.DRY_MAX_TICKS)
    history = SignalHistory()
    view = _View(history)
    port = _DryPort(t0, lookup, view)
    rt = ScriptRuntime(script, view, port, RateWindow(), script_id)
    history.watch(rt.window_keys)
    i, n, ticks, t = 0, len(events), 0, t0
    signals: set[str] = set()
    while t <= t1 + 1e-9 and ticks < L.DRY_MAX_TICKS + 1 and not rt.fault:
        while i < n and events[i]["t"] <= t:
            e = events[i]
            i += 1
            if "event" in e:
                kind = e.get("event")
                rt.now = float(e["t"])
                if kind == "start_rit":
                    rt.event_trip("start", rt.now)
                elif kind == "einde_rit":
                    rt.event_trip("einde", rt.now)
                elif kind == "foutcode" and isinstance(e.get("code"), str):
                    rt.event_dtc(e["code"].upper(), bool(e.get("nieuw", True)), rt.now)
            else:
                key = canonical(str(e["key"]))
                view.values[key] = _Sig(e.get("value"), float(e["t"]))
                history.add(key, float(e["t"]), e.get("value"))
                signals.add(key)
        rt.tick(t)
        ticks += 1
        t += step
    still = rt.running_runs()
    rt.halt()
    return {
        "ok": rt.fault is None,
        "fault": rt.fault,
        "duration_s": round(span, 3),
        "ticks": ticks,
        "tick_s": step,
        "signals": sorted(signals),
        "entries": port.entries,
        "entries_dropped": port.dropped_entries,
        "warnings": sorted({w["msg"] for w in rt.warnings.values()}),
        "unfinished_runs": still,
        "truncated": truncated,
        "note": note,
    }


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
