"""What was measured before, per car (chassis number), and the verdicts made from it. Only the measured numbers are kept: the sentences are made anew,
so they come in the language of who looks."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

from ...extras.common import JsonStore, nl
from ...i18n import t as _t
from . import crank, cyl, dpf, ev

PARTS = ("ev", "dpf", "cyl", "crank")
KEEP = 40
SAME_TRIP_S = 86400.0           # rest and load belong together when they were measured within a day, at about the same charge
OLD_S = 180 * 86400.0


class Book:
    def __init__(self, home: Path, clock: Callable[[], float] = time.time):
        self.clock = clock
        self._store = JsonStore(Path(home) / "gezondheid.json", lambda: {"cars": {}})
        if not isinstance(self._store.data, dict) or not isinstance(self._store.data.get("cars"), dict):
            self._store.data = {"cars": {}}

    def car(self, key: str) -> dict:
        return self._store.data["cars"].get(key) or {}

    def rows(self, key: str, part: str) -> list[dict]:
        return self.car(key).get(part) or []

    def add(self, key: str, part: str, row: dict, garage: str | None = None) -> None:
        c = self._store.data["cars"].setdefault(key, {})
        if garage:
            c["garage"] = garage
        c[part] = [*(c.get(part) or []), row][-KEEP:]
        self._store.save()

    def put(self, key: str, name: str, value: Any) -> None:
        self._store.data["cars"].setdefault(key, {})[name] = value
        self._store.save()

    def remove(self, key: str, part: str, t: float) -> bool:
        rows = self.rows(key, part)
        left = [r for r in rows if r["t"] != t]
        if len(left) == len(rows):
            return False
        self.put(key, part, left)
        return True

    def forget(self, vins: set[str]) -> None:
        cars = self._store.data["cars"]
        if vins & set(cars):
            self._store.data["cars"] = {k: c for k, c in cars.items() if k not in vins}
            self._store.save()

    def drop_garage_car(self, cid: str) -> None:
        cars = self._store.data["cars"]
        gone = [k for k, c in cars.items() if c.get("garage") == cid]
        for k in gone:
            del cars[k]
        if gone:
            self._store.save()

    # ---- what the screens show --------------------------------------------------------------------------------------------------------
    def ev(self, key: str) -> dict:
        rows = self.rows(key, "ev")
        rest = next((r for r in reversed(rows) if r["phase"] == "rest"), None)
        load = next((r for r in reversed(rows) if r["phase"] == "load"), None)
        if rest and load and (abs(rest["t"] - load["t"]) > SAME_TRIP_S or abs((rest["soc"] or 0) - (load["soc"] or 0)) > 12):
            load = None
        res = ev.judge(rest, load)
        hist = [{"t": r["t"], "phase": r["phase"], "soh": r["soh"], "soc": r["soc"], "amp": r["amp"], "spread": ev.spread(r), "simulated": r.get("simulated", False)} for r in reversed(rows)]
        return {**res, "rest": rest, "load": load, "history": hist, "trend": self._ev_trend([r for r in rows if r["phase"] == "rest"])}

    @staticmethod
    def _ev_trend(rows: list[dict]) -> str | None:
        pts = [(r["t"], s, r) for r in rows if (s := ev.spread(r)) is not None and (r["amp"] is None or abs(r["amp"]) <= ev.REST_A)]
        if len(pts) < 2 or pts[-1][0] - pts[0][0] < 7 * 86400:
            return None
        d, when = pts[-1][1] - pts[0][1], time.strftime("%d-%m-%Y", time.localtime(pts[0][0]))
        if abs(d) <= max(0.02, 1.5 * max(pts[0][2]["step"], pts[-1][2]["step"])):
            return _t("Het verschil tussen de cellen is hetzelfde gebleven sinds {d}.", d=when)
        return _t("Het verschil tussen de cellen is {v} groter dan op {d}.", v=nl(d * 1000, 0, "mV"), d=when) if d > 0 else _t("Het verschil tussen de cellen is kleiner dan op {d}.", d=when)

    def dpf(self, key: str) -> dict:
        rows = self.rows(key, "dpf")
        seen = self.car(key).get("watch") or {}
        last = rows[-1] if rows else None
        res = dpf.judge(last["values"], seen) if last else {"verdict": "onbekend", "parts": [], "missing": []}
        full = {r["t"]: dpf.filled(r["values"]) for r in rows}
        hist = [{"t": r["t"], "soot": r["values"].get("soot_mass") if full[r["t"]] is None else full[r["t"]], "percent": full[r["t"]] is not None, "since": r["values"].get("since_km"),
                 "simulated": r.get("simulated", False)} for r in reversed(rows)]
        return {**res, "last": last, "history": hist, "seen": {"km": round(float(seen.get("km") or 0), 1), "burns": list(reversed(seen.get("burns") or []))[:20]}}

    def cyl(self, key: str, fuel: str | None = None) -> dict:
        rows = self.rows(key, "cyl")
        last = rows[-1] if rows else None
        ride = self.rows(key, "idle")
        d = {**(last or {}), "fuel": fuel}
        if ride:
            d["idle"] = ride[-1]
        res = cyl.judge(d) if last or ride else {"verdict": "onbekend", "parts": [], "missing": [], "weak": None}
        hist = [{"t": r["t"], "misfires": {n: max(c["avg"] or 0, c["now"] or 0) for n, c in r["misfires"].items()}, "simulated": r.get("simulated", False)} for r in reversed(rows)]
        return {**res, "last": last, "idle": ride[-1] if ride else None, "history": hist, "trend": self._cyl_trend(rows)}

    @staticmethod
    def _cyl_trend(rows: list[dict]) -> str | None:
        pts = [(r["t"], {n: c["avg"] for n, c in r["misfires"].items() if c["avg"] is not None}) for r in rows]
        pts = [p for p in pts if p[1]]
        if len(pts) < 2:
            return None
        grow = {n: v - pts[0][1].get(n, v) for n, v in pts[-1][1].items()}
        n = max(grow, key=grow.get)
        when = time.strftime("%d-%m-%Y", time.localtime(pts[0][0]))
        return _t("Cilinder {n} slaat vaker over dan op {d} ({v} erbij).", n=n, d=when, v=nl(grow[n], 0)) if grow[n] >= cyl.FEW else _t("Geen cilinder slaat vaker over dan op {d}.", d=when)

    def crank(self, key: str) -> dict:
        rows = self.rows(key, "crank")
        return {"last": crank.tell(rows[-1]) if rows else None, "history": [{"t": r["t"], "kind": r["kind"], "low": min(c["percent"] for c in r["cylinders"]), "verdict": r["verdict"]} for r in reversed(rows)]}

    def for_purchase(self, key: str) -> dict | None:
        """The cells in one sentence for the purchase check; None when nothing recent was measured."""
        rows = [r for r in self.rows(key, "ev") if self.clock() - r["t"] < OLD_S]
        if not rows:
            return None
        v = self.ev(key)
        say = [p for p in v["parts"] if p["id"] in ("rest", "load") and p["verdict"]]
        return {"soh": v["rest"]["soh"] if v["rest"] else None, "verdict": max((p["verdict"] for p in say), key=ev.RANK.get, default=None), "text": " ".join(p["text"] for p in say), "t": rows[-1]["t"]}
