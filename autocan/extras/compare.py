"""Ritten vergelijken: two saved trips side by side (numbers, differences, overlay of speed/rpm/temperature, route shapes).

Pure functions over the trip dicts that session/drive.py stores (`summary`, `events`, `samples`, optional GPS fixes). Nothing is
transmitted and nothing is invented: a figure that one of the trips does not have shows up as unknown (None) and is never counted in a
verdict. Two trips are only fairly comparable when they followed the same road; when GPS says they did not, or when we cannot know, the
verdict says so instead of declaring a winner.
"""
from __future__ import annotations

import math
from typing import Any

from ..session.errors import BadRequest
from .common import nl

MAX_OVERLAY_POINTS = 300
MAX_ROUTE_POINTS = 250
SAME_ROUTE_END_M = 400.0         # start and end within this distance of each other: probably the same road
SAME_ROUTE_LEN_REL = 0.2         # and the covered distance within 20 %
DIFFERENT_DISTANCE_REL = 0.25    # without GPS: distances that differ more than this are very probably not the same trip
OVERLAY = (("v", "Snelheid", "km/u"), ("n", "Toerental", "tpm"), ("ct", "Koelvloeistof", "°C"), ("ld", "Motorbelasting", "%"),
           ("b", "Turbodruk", "kPa"), ("p", "Gaspedaal", "%"))


def _f(v: Any) -> float | None:
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    x = float(v)
    return x if math.isfinite(x) else None


def _score(s: dict) -> tuple[float | None, dict[str, float | None]]:
    sc = s.get("score")
    if isinstance(sc, (int, float)) and not isinstance(sc, bool):
        return float(sc), {}
    if not isinstance(sc, dict):
        return None, {}
    tot = _f(sc.get("totaal", sc.get("total")))
    parts = {k: _f((v or {}).get("score")) for k, v in (sc.get("onderdelen") or {}).items() if isinstance(v, dict)}
    return tot, parts


def _fields(trip: dict) -> dict[str, Any]:
    s = trip.get("summary") or {}
    fuel = s.get("fuel") or {}
    tot, parts = _score(s)
    events = [e for e in trip.get("events") or [] if isinstance(e, dict)]
    return {"distance_km": _f(s.get("distance_km")), "duration_s": _f(s.get("duration_s")), "avg_kmh": _f(s.get("avg_speed_kmh")),
            "max_kmh": _f(s.get("max_speed_kmh")), "l100": _f(fuel.get("l100")), "liters": _f(fuel.get("liters")),
            "score": tot, "rustig": parts.get("rustig"), "motor_zorg": parts.get("motor_zorg"), "zuinig": parts.get("zuinig"),
            "events": len(events), "events_by_kind": _kinds(events)}


def _kinds(events: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in events:
        k = e.get("title_nl") or e.get("kind") or "gebeurtenis"
        out[str(k)] = out.get(str(k), 0) + 1
    return out


# (id, label, unit, decimals, better: "laag"|"hoog"|None)
ROWS = (("distance_km", "Afstand", "km", 1, None), ("duration_s", "Duur", "min", 0, None), ("avg_kmh", "Gemiddelde snelheid", "km/u", 0, None),
        ("max_kmh", "Hoogste snelheid", "km/u", 0, None), ("l100", "Verbruik (schatting)", "L/100 km", 1, "laag"),
        ("score", "Score", "", 0, "hoog"), ("rustig", "Rustig rijden", "", 0, "hoog"), ("motor_zorg", "Zorg voor de motor", "", 0, "hoog"),
        ("zuinig", "Zuinig rijden", "", 0, "hoog"), ("events", "Gebeurtenissen", "", 0, "laag"))


def _row(rid: str, label: str, unit: str, dec: int, better: str | None, a: dict, b: dict) -> dict:
    va, vb = a.get(rid), b.get(rid)
    if rid == "duration_s":
        va = va / 60.0 if va is not None else None
        vb = vb / 60.0 if vb is not None else None
    row: dict[str, Any] = {"id": rid, "label_nl": label, "unit": unit, "a": va, "b": vb, "diff": None, "diff_nl": None, "better": None}
    if va is None or vb is None:
        row["diff_nl"] = "Onbekend bij een van de twee ritten."
        return row
    d = vb - va
    row["diff"] = round(d, 3)
    sign = "+" if d > 0 else ("−" if d < 0 else "")
    row["diff_nl"] = f"{sign}{nl(abs(d), dec, unit)}" if d else "Gelijk"
    if better and abs(d) >= 10 ** (-dec) / 2 and d != 0:
        row["better"] = ("a" if va < vb else "b") if better == "laag" else ("a" if va > vb else "b")
    elif better and d == 0:
        row["better"] = "gelijk"
    return row


def _downsample(pts: list[tuple[float, float]], n: int = MAX_OVERLAY_POINTS) -> list[list[float]]:
    if len(pts) <= n:
        return [[round(t, 1), v] for t, v in pts]
    step = len(pts) / n
    out, i = [], 0.0
    while int(i) < len(pts) and len(out) < n:
        t, v = pts[int(i)]
        out.append([round(t, 1), v])
        i += step
    t, v = pts[-1]
    if out[-1][0] != round(t, 1):
        out.append([round(t, 1), v])
    return out


def _series(trip: dict, key: str) -> list[tuple[float, float]]:
    out = []
    for r in trip.get("samples") or []:
        if isinstance(r, dict) and _f(r.get(key)) is not None and _f(r.get("t")) is not None:
            out.append((float(r["t"]), float(r[key])))
    return out


def overlay(a: dict, b: dict) -> list[dict]:
    res = []
    for key, label, unit in OVERLAY:
        sa, sb = _series(a, key), _series(b, key)
        if len(sa) >= 2 or len(sb) >= 2:
            res.append({"key": key, "label_nl": label, "unit": unit, "a": _downsample(sa), "b": _downsample(sb)})
    return res


def _hav(p: dict, q: dict) -> float:
    r = 6371000.0
    p1, p2 = math.radians(p["lat"]), math.radians(q["lat"])
    dp, dl = p2 - p1, math.radians(q["lon"] - p["lon"])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


def _clean_fixes(fixes: list[dict] | None) -> list[dict]:
    out = []
    for p in fixes or []:
        if isinstance(p, dict) and _f(p.get("lat")) is not None and _f(p.get("lon")) is not None \
                and abs(p["lat"]) <= 90 and abs(p["lon"]) <= 180:
            out.append({"lat": float(p["lat"]), "lon": float(p["lon"])})
    return out


def _length_m(p: list[dict]) -> float:
    return sum(_hav(p[i], p[i + 1]) for i in range(len(p) - 1))


def route_info(fa: list[dict] | None, fb: list[dict] | None, fa_km: float | None, fb_km: float | None) -> dict:
    """Route shapes (thinned) plus a careful answer to "was it the same road?" (True / False / None = cannot tell)."""
    pa, pb = _clean_fixes(fa), _clean_fixes(fb)
    thin = lambda p: [p[int(i * (len(p) - 1) / (MAX_ROUTE_POINTS - 1))] for i in range(MAX_ROUTE_POINTS)] if len(p) > MAX_ROUTE_POINTS else p  # noqa: E731
    out: dict[str, Any] = {"a": thin(pa), "b": thin(pb), "same_route": None, "note_nl": None}
    if len(pa) >= 2 and len(pb) >= 2:
        la, lb = _length_m(pa), _length_m(pb)
        ends = max(_hav(pa[0], pb[0]), _hav(pa[-1], pb[-1]))
        rel = abs(la - lb) / max(la, lb, 1.0)
        same = ends <= SAME_ROUTE_END_M and rel <= SAME_ROUTE_LEN_REL
        out["same_route"] = bool(same)
        out["note_nl"] = ("Volgens de plaatsgegevens reden jullie ongeveer dezelfde weg." if same else
                          "Volgens de plaatsgegevens reden jullie niet dezelfde weg: vergelijk verbruik en tijd niet één op één.")
    elif fa_km is not None and fb_km is not None and max(fa_km, fb_km) > 0 \
            and abs(fa_km - fb_km) / max(fa_km, fb_km) > DIFFERENT_DISTANCE_REL:
        out["same_route"] = False
        out["note_nl"] = "De afstanden verschillen sterk: dit was waarschijnlijk niet dezelfde weg."
    else:
        out["note_nl"] = ("Zonder plaatsgegevens van beide ritten weten we niet of het dezelfde weg was. Vergelijk verbruik en tijd alleen als "
                          "jullie dezelfde weg reden. (Zet 'Plaats meegeven' aan tijdens een rit om de route te bewaren.)")
    return out


def _brief(trip: dict, f: dict) -> dict:
    return {"id": trip.get("id"), "name": trip.get("name"), "started": trip.get("started"), "distance_km": f["distance_km"],
            "duration_s": f["duration_s"], "reason": trip.get("reason")}


def compare(a: dict, b: dict, fixes_a: list[dict] | None = None, fixes_b: list[dict] | None = None) -> dict:
    """`a` and `b` are full trips (summary, events, samples). Returns the comparison; raises BadRequest when it is the same trip."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        raise BadRequest("Kies twee ritten om te vergelijken.")
    if a.get("id") is not None and a.get("id") == b.get("id"):
        raise BadRequest("Kies twee verschillende ritten.")
    fa, fb = _fields(a), _fields(b)
    rows = [_row(rid, label, unit, dec, better, fa, fb) for rid, label, unit, dec, better in ROWS]
    kinds = sorted(set(fa["events_by_kind"]) | set(fb["events_by_kind"]))
    ev_rows = [{"title_nl": k, "a": fa["events_by_kind"].get(k, 0), "b": fb["events_by_kind"].get(k, 0)} for k in kinds]
    route = route_info(fixes_a, fixes_b, fa["distance_km"], fb["distance_km"])
    lines: list[str] = []
    same = route["same_route"]
    by = {r["id"]: r for r in rows}
    if same is False:
        lines.append("Dit waren waarschijnlijk twee verschillende wegen. De cijfers hieronder zijn niet eerlijk te vergelijken: een verschil in "
                     "verbruik of tijd komt dan vooral door de weg, niet door hoe je reed.")
    r = by["score"]
    if r["a"] is not None and r["b"] is not None:
        if r["better"] in ("a", "b"):
            lines.append(f"De score van rit {r['better'].upper()} is hoger ({nl(max(r['a'], r['b']), 0)} tegen {nl(min(r['a'], r['b']), 0)}): "
                         "die rit was rustiger en zorgzamer voor de motor.")
        else:
            lines.append("De score is gelijk.")
    r = by["l100"]
    if r["a"] is not None and r["b"] is not None and r["better"] in ("a", "b") and same is not False:
        lo, hi = min(r["a"], r["b"]), max(r["a"], r["b"])
        pct = (hi - lo) / hi * 100 if hi else 0
        lines.append(f"Rit {r['better'].upper()} verbruikte ongeveer {nl(pct, 0, '%')} minder ({nl(lo, 1)} tegen {nl(hi, 1)} L/100 km, "
                     "een schatting van AutoCAN, geen meting aan de tank).")
    r = by["events"]
    if r["a"] is not None and r["b"] is not None and r["a"] != r["b"]:
        fewer = "A" if r["a"] < r["b"] else "B"
        lines.append(f"In rit {fewer} gebeurde minder dat opviel ({nl(min(r['a'], r['b']), 0)} tegen {nl(max(r['a'], r['b']), 0)} gebeurtenissen).")
    if not lines:
        lines.append("Er is te weinig gemeenschappelijke informatie om een verschil te benoemen.")
    caveats = ["Verbruik is een schatting uit wat de auto meldt; een koude motor, wind, verkeer en de weg tellen mee.",
               "Vergelijk liefst ritten op dezelfde weg, met dezelfde auto en vergelijkbaar weer."]
    ov = overlay(a, b)
    return {"a": _brief(a, fa), "b": _brief(b, fb), "rows": rows, "event_rows": ev_rows, "overlay": ov, "route": route,
            "verdict_nl": lines, "caveats_nl": caveats, "has_overlay": bool(ov)}
