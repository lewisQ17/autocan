"""Extras around the acceleration timer (session/drive.py PerfTimers): reaction light, slope of the road, time slip as PDF."""
from __future__ import annotations

import random
import statistics
import time
from typing import Any

from ...extras.gps import haversine_m
from ...i18n import t as _t
from ...service.pdf_report import PdfWriter
from ...session.errors import NotFound

MIN_SLOPE_M = 150.0          # shorter than this the height of a phone says nothing
ALT_ERROR_M = 3.0            # a phone is easily a few metres off


def slope(fixes: list[dict], t0: float, t1: float) -> dict | None:
    """Mean slope in percent over a run, from GPS height: median of the first and last three points. None when it cannot be known."""
    run = [f for f in fixes if t0 - 1.5 <= f["t"] <= t1 + 1.5 and f.get("alt") is not None]
    if len(run) < 6:
        return None
    dist = haversine_m(run[0], run[-1])
    if dist < MIN_SLOPE_M:
        return None
    dh = statistics.median(f["alt"] for f in run[-3:]) - statistics.median(f["alt"] for f in run[:3])
    return {"pct": round(100 * dh / dist, 1), "err": round(100 * ALT_ERROR_M / dist, 1)}


def context_from(extras: Any):
    def context(res: dict) -> dict:
        s = slope(list(extras.gps.ring), res["t0"], res["t"])
        if s is None:
            return {}
        out: dict = {"slope_pct": s["pct"], "slope_err": s["err"]}
        if abs(s["pct"]) >= max(1.0, s["err"]):
            out["slope_note"] = (_t("De weg liep ongeveer {p} % af: de tijd is te gunstig.", p=f"{-s['pct']:.1f}".replace(".", ","))
                                 if s["pct"] < 0 else _t("De weg liep ongeveer {p} % op: de tijd is te ongunstig.", p=f"{s['pct']:.1f}".replace(".", ",")))
        return out
    return context


def green_in() -> float:
    """Seconds until the light turns green; not predictable, like a start light."""
    return 3.0 + random.uniform(0.0, 2.5)


def split_name(m: float) -> str:
    return {0.3048: _t("Eerste 30 cm"), 18.288: _t("60 voet (18 m)"), 201.168: _t("Achtste mijl (201 m)"), 402.336: _t("Kwart mijl (402 m)")}.get(m, f"{m:g} m")


def find_run(perf: Any, t: Any) -> dict:
    try:
        want = float(t)
    except (TypeError, ValueError):
        want = -1.0
    for r in perf.results(limit=200):
        if abs(float(r.get("t") or 0) - want) < 0.001:
            return r
    raise NotFound(_t("Deze meting bestaat niet (meer)."))


def slip_rows(r: dict) -> list[list[str]]:
    def n(v: float, d: int = 2) -> str:
        return f"{v:.{d}f}".replace(".", ",")
    rows = []
    if r.get("reaction_s") is not None:
        rows.append([_t("Reactietijd"), (_t("te vroeg") + " " if r["reaction_s"] < 0 else "") + n(r["reaction_s"]) + " s", ""])
    for s in r.get("splits") or []:
        rows.append([split_name(s["m"]), n(s["s"]) + " s", n(s["kmh"], 1) + " km/u"])
    first = next((s["s"] for s in r.get("splits") or [] if s["m"] < 1), None)
    rows.append([r["label"], n(r["seconds"]) + " s", n(r["speed_kmh"], 1) + " km/u"])
    if first is not None:
        rows.append([_t("Zoals op een dragstrip (klok start na 30 cm)"), n(r["seconds"] - first) + " s", ""])
    if r.get("distance_m") is not None:
        rows.append([_t("Afstand"), n(r["distance_m"], 0) + " m", ""])
    if r.get("slope_pct") is not None:
        rows.append([_t("Helling volgens gps"), n(r["slope_pct"], 1) + " %", "+/- " + n(r["slope_err"], 1) + " %"])
    rows.append([_t("Snelheid kwam binnen om de"), n(r.get("resolution_s") or 0) + " s", ""])
    return rows


def slip_pdf(r: dict, car: dict | None, warning: str) -> bytes:
    pdf = PdfWriter(_t("Tijdbriefje"), footer="AutoCAN")
    pdf.text(_t("Tijdbriefje"), 18, True, gap=4)
    pdf.text("   ".join(x for x in ((car or {}).get("name"), time.strftime("%d-%m-%Y %H:%M", time.localtime(r["t"]))) if x), 10, gap=6)
    pdf.table([_t("Onderdeel"), _t("Tijd"), _t("Snelheid")], slip_rows(r), [4, 1.5, 1.5], size=11, align="lrr")
    for s in (r.get("slope_note"), r.get("note_nl"), warning):
        if s:
            pdf.text(s, 9)
    return pdf.to_bytes()
