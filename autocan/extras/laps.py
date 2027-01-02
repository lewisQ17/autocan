"""Lap timer from GPS: a start/finish line, crossings by interpolation between two fixes, best lap and delta.

Route: while a session runs, the accepted fixes are kept in memory; a session that ends with at least one lap saves them next to
laps.json (laps_tracks/<id>.json, [t, lat, lon, speed m/s, accuracy m]) so the route and the MoTeC export can be made later. A session
without a lap is not saved and neither is its route: the position is only kept because the user started a session on purpose.

Honest limits (shown to the user): a phone usually gives about one position per second, so a lap time is accurate to roughly
half a second at best; GPS jitter can miss or double a crossing (a minimum lap time and an accuracy filter limit that). Not a
timing system. Laps are stored in <home>/laps.json.

Geometry: positions are projected to a local flat plane (metres) around the line; the line is a segment; a lap is counted when the
segment between two consecutive fixes crosses it in the line's direction. The crossing time is interpolated linearly.
"""
from __future__ import annotations

import json
import logging
import math
import time
from pathlib import Path
from typing import Callable

from ..safejson import loads as safe_loads
from ..i18n import t as _t
from ..session.durable import write_text_durable
from ..session.errors import BadRequest, NotFound
from .common import JsonStore, new_id, nl, num, text

log = logging.getLogger("autocan.extras.laps")

MAX_ACC_M = 25.0
MAX_GAP_S = 5.0                 # a longer pause between fixes: the crossing time would be a guess
MIN_LAP_S = 15.0
DEFAULT_WIDTH_M = 30.0
MAX_SESSIONS = 50
MAX_LAPS = 500
MAX_IMPORT_POINTS = 100_000     # a file of another logger, often 10 or 20 fixes per second
MAX_TRACK_POINTS = 20_000       # about five and a half hours at one fix per second
PRIVACY_NL = ("Terwijl een sessie loopt houdt AutoCAN de gereden route in het geheugen. Een sessie met minstens één ronde bewaart die "
              "route op deze computer (voor de kaart en de MoTeC-export); een sessie zonder ronde wordt niet bewaard. De route gaat nooit "
              "naar internet. Verwijder je de sessie, dan verdwijnt ook de route.")
LIMIT_NL = ("Een telefoon geeft meestal ongeveer één GPS-positie per seconde; een rondetijd is daardoor hooguit op ongeveer een halve "
            "seconde nauwkeurig. Dit is geen officiële tijdmeting.")


def _proj(lat0: float, lon0: float):
    kx = math.cos(math.radians(lat0)) * 111_320.0
    ky = 110_574.0

    def f(p: dict) -> tuple[float, float]:
        return ((p["lon"] - lon0) * kx, (p["lat"] - lat0) * ky)
    return f


def line_from_heading(lat: float, lon: float, heading: float, width_m: float) -> dict:
    """A finish line across the direction of travel: a segment of `width_m` through the point, perpendicular to `heading`."""
    f = _proj(lat, lon)
    h = math.radians(heading)
    dx, dy = math.sin(h), math.cos(h)              # direction of travel in (east, north)
    px, py = -dy, dx                               # perpendicular
    half = width_m / 2.0
    kx = math.cos(math.radians(lat)) * 111_320.0
    ky = 110_574.0
    a = {"lat": lat + (py * half) / ky, "lon": lon + (px * half) / kx}
    b = {"lat": lat - (py * half) / ky, "lon": lon - (px * half) / kx}
    return {"a": a, "b": b, "heading": heading, "width_m": width_m}


def crossing(line: dict, p0: dict, p1: dict) -> tuple[float, float] | None:
    """(fraction along p0->p1, signed side) when the fix segment crosses the line segment, else None. side = +1/-1 by direction."""
    f = _proj((line["a"]["lat"] + line["b"]["lat"]) / 2, (line["a"]["lon"] + line["b"]["lon"]) / 2)
    ax, ay = f(line["a"])
    bx, by = f(line["b"])
    x0, y0 = f(p0)
    x1, y1 = f(p1)
    rx, ry = x1 - x0, y1 - y0
    sx, sy = bx - ax, by - ay
    den = rx * sy - ry * sx
    if abs(den) < 1e-9:
        return None
    t = ((ax - x0) * sy - (ay - y0) * sx) / den
    u = ((ax - x0) * ry - (ay - y0) * rx) / den
    if not (0.0 <= t < 1.0 and 0.0 <= u <= 1.0):
        return None
    return t, (1.0 if den > 0 else -1.0)


def expected_side(line: dict) -> float | None:
    """The crossing direction (+1/-1) of a line made from a heading: a short synthetic step along the heading."""
    hdg = line.get("heading")
    if hdg is None:
        return None
    mid = {"lat": (line["a"]["lat"] + line["b"]["lat"]) / 2, "lon": (line["a"]["lon"] + line["b"]["lon"]) / 2}
    h = math.radians(hdg)
    kx, ky = math.cos(math.radians(mid["lat"])) * 111_320.0, 110_574.0
    d = 2.0
    p0 = {"lat": mid["lat"] - math.cos(h) * d / ky, "lon": mid["lon"] - math.sin(h) * d / kx}
    p1 = {"lat": mid["lat"] + math.cos(h) * d / ky, "lon": mid["lon"] + math.sin(h) * d / kx}
    cr = crossing(line, p0, p1)
    return cr[1] if cr else None


# ---- comparing two laps ---------------------------------------------------------------------------------------------------------
# Two laps are lined up by DISTANCE: both are cut at the start/finish crossings, their driven length is measured on a flat plane and
# every point gets a fraction 0..1 of its own lap. "Time at 40 % of the lap" in lap B minus the same in lap A is the gap at that spot.
# Same idea as the delta graph of lap-timing apps; no map matching, so a different line through a corner shows up as a small error.
SECTORS = 3
SECTOR_NAMES = ("deel 1 (het begin van de ronde)", "deel 2 (het midden)", "deel 3 (het einde)")
SAME_S = 0.15                     # a smaller gap is called "about the same": at ~1 fix per second nothing finer is honest
DELTA_POINTS = 120
SAME_TRACK_M = 100.0              # two start/finish lines further apart than this are another circuit
LENGTH_WARN = 0.08
MAX_CHOICES = 400
COMPARE_NOTE_NL = ("Beide ronden zijn op afstand gelijkgezet: hetzelfde stuk van de ronde staat onder elkaar. GPS geeft ongeveer één "
                   "positie per seconde, dus verschillen kleiner dan ongeveer een halve seconde zijn niet zeker.")


def lap_nl(s: float | None) -> str:
    """72.345 -> '1:12,35', 17.3 -> '17,30 s' (same as lapText in the web app)."""
    if not isinstance(s, (int, float)) or isinstance(s, bool) or not math.isfinite(s):
        return "–"
    m = int(s // 60)
    rest = f"{s - m * 60:.2f}".replace(".", ",")
    return f"{m}:{rest.zfill(5)}" if m else f"{rest} s"


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _lerp(f0: dict, f1: dict, t: float) -> dict:
    span = f1["t"] - f0["t"]
    u = 0.0 if span <= 0 else min(1.0, max(0.0, (t - f0["t"]) / span))
    s0, s1 = f0.get("spd"), f1.get("spd")
    return {"t": t, "lat": f0["lat"] + (f1["lat"] - f0["lat"]) * u, "lon": f0["lon"] + (f1["lon"] - f0["lon"]) * u,
            "spd": None if s0 is None or s1 is None else s0 + (s1 - s0) * u}


def lap_fixes(session: dict, n: int, fixes: list[dict]) -> list[dict] | None:
    """The fixes of lap `n`, cut exactly at its two line crossings (interpolated end points), with t in seconds since the lap start.

    None when the saved route does not cover the lap (route not kept, or cut off by the point limit)."""
    laps = session.get("laps") or []
    if not isinstance(n, int) or not 1 <= n <= len(laps):
        raise NotFound("Deze ronde bestaat niet (meer).")
    start = session.get("timed_from") if n == 1 else laps[n - 2].get("t")
    end = laps[n - 1].get("t")
    fx = sorted((f for f in fixes if isinstance(f.get("t"), (int, float))), key=lambda f: f["t"])
    if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or end <= start or len(fx) < 2:
        return None
    # the crossings come from unrounded fix times, the saved fixes are rounded to 0.01 s: allow that slack, never more
    if fx[0]["t"] > start + 0.5 or fx[-1]["t"] < end - 0.5:
        return None
    start, end = max(start, fx[0]["t"]), min(end, fx[-1]["t"])

    def at(t: float) -> dict:
        i = 0
        while i + 2 < len(fx) and fx[i + 1]["t"] <= t:
            i += 1
        return _lerp(fx[i], fx[i + 1], t)

    pts = [at(start)] + [f for f in fx if start < f["t"] < end] + [at(end)]
    return [{"t": p["t"] - start, "lat": p["lat"], "lon": p["lon"], "spd": p.get("spd")} for p in pts]


def _cumulative(pts: list[dict], proj) -> list[float]:
    out, d = [0.0], 0.0
    xy = [proj(p) for p in pts]
    for (x0, y0), (x1, y1) in zip(xy, xy[1:]):
        d += math.hypot(x1 - x0, y1 - y0)
        out.append(d)
    return out


def _at_distance(cum: list[float], values: list[float], d: float) -> float:
    """values (time, lat or lon) at distance d along the lap, linear between points; a standstill (same distance) keeps the first."""
    if d <= cum[0]:
        return values[0]
    if d >= cum[-1]:
        return values[-1]
    lo, hi = 0, len(cum) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if cum[mid] < d:
            lo = mid
        else:
            hi = mid
    span = cum[hi] - cum[lo]
    u = 0.0 if span <= 0 else (d - cum[lo]) / span
    return values[lo] + (values[hi] - values[lo]) * u


def compare_laps(a: dict, b: dict, line: dict | None = None) -> dict:
    """Two laps side by side. a/b = {key, session_id, n, time_s, uncertain, name_nl, pts (from lap_fixes)}.

    Returns the two routes, the gap along the lap (delta = time in B minus time in A at the same fraction of the lap: positive = A is
    ahead there), the gap per sector and plain verdict lines. Sector and delta values are as good as the GPS: about half a second."""
    pa, pb = a["pts"], b["pts"]
    if len(pa) < 3 or len(pb) < 3:
        raise BadRequest("Van deze ronde zijn te weinig plaatsen bewaard om te vergelijken.")
    if line and line.get("a") and line.get("b"):
        lat0, lon0 = (line["a"]["lat"] + line["b"]["lat"]) / 2, (line["a"]["lon"] + line["b"]["lon"]) / 2
    else:
        lat0, lon0 = pa[0]["lat"], pa[0]["lon"]
    proj = _proj(lat0, lon0)
    da, db = _cumulative(pa, proj), _cumulative(pb, proj)
    la, lb = da[-1], db[-1]
    if la < 20 or lb < 20:
        raise BadRequest("Deze ronde is te kort gemeten (minder dan 20 m) om te vergelijken.")
    ta, tb = [p["t"] for p in pa], [p["t"] for p in pb]
    tA = lambda f: _at_distance(da, ta, f * la)                                      # noqa: E731
    tB = lambda f: _at_distance(db, tb, f * lb)                                      # noqa: E731
    delta = [[round(tA(i / DELTA_POINTS), 2), round(tB(i / DELTA_POINTS) - tA(i / DELTA_POINTS), 3), round(i / DELTA_POINTS * la, 1)]
             for i in range(DELTA_POINTS + 1)]
    name_a, name_b = a["name_nl"], b["name_nl"]

    def where(f: float) -> dict:
        return {"lat": round(_at_distance(da, [p["lat"] for p in pa], f * la), 7),
                "lon": round(_at_distance(da, [p["lon"] for p in pa], f * la), 7)}

    sectors = []
    for k in range(SECTORS):
        f0, f1 = k / SECTORS, (k + 1) / SECTORS
        sa, sb = tA(f1) - tA(f0), tB(f1) - tB(f0)
        diff = round(sb - sa, 3)
        faster = "a" if diff > SAME_S else "b" if diff < -SAME_S else None
        win = name_a if faster == "a" else name_b
        txt = (f"Hier waren beide ronden ongeveer even snel (minder dan {nl(SAME_S, 2, 's')} verschil)." if faster is None
               else f"Hier was {win} {nl(abs(diff), 2, 's')} sneller.")
        sectors.append({"n": k + 1, "name_nl": SECTOR_NAMES[k] if SECTORS == 3 else f"deel {k + 1}", "a_s": round(sa, 2),
                        "b_s": round(sb, 2), "diff_s": diff, "faster": faster, "text_nl": txt,
                        "from_m": round(f0 * la, 0), "to_m": round(f1 * la, 0), "start": where(f0), "mid": where((f0 + f1) / 2)})

    total = round(b["time_s"] - a["time_s"], 3)
    faster = "a" if total > SAME_S else "b" if total < -SAME_S else None
    verdict = []
    if faster is None:
        verdict.append(f"{_cap(name_a)} en {name_b} waren ongeveer even snel ({lap_nl(a['time_s'])} en {lap_nl(b['time_s'])}).")
    else:
        fast, slow = (a, b) if faster == "a" else (b, a)
        verdict.append(f"{_cap(fast['name_nl'])} was {nl(abs(total), 2, 's')} sneller dan {slow['name_nl']} "
                       f"({lap_nl(fast['time_s'])} tegen {lap_nl(slow['time_s'])}).")
    big = max(sectors, key=lambda s: abs(s["diff_s"]))
    if big["faster"]:
        verdict.append(f"Het meeste verschil zat in {big['name_nl']}: daar was {name_a if big['faster'] == 'a' else name_b} "
                       f"{nl(abs(big['diff_s']), 2, 's')} sneller.")
    wins_a = [str(s["n"]) for s in sectors if s["faster"] == "a"]
    wins_b = [str(s["n"]) for s in sectors if s["faster"] == "b"]
    if wins_a and wins_b:
        part = lambda w: f"deel {' en '.join(w)}" if len(w) < 3 else "alle delen"                     # noqa: E731
        verdict.append(f"{_cap(name_a)} won tijd in {part(wins_a)}; {name_b} in {part(wins_b)}.")
    caveats = [COMPARE_NOTE_NL]
    for x in (a, b):
        if x.get("uncertain"):
            caveats.append(f"{_cap(x['name_nl'])} is onzeker: rond de start/finish-lijn waren er weinig GPS-plaatsen.")
    if abs(la - lb) > LENGTH_WARN * max(la, lb):
        caveats.append(f"De twee ronden zijn niet even lang gemeten ({nl(la, 0, 'm')} en {nl(lb, 0, 'm')}). Misschien werd een ander "
                       "spoor gereden of was het GPS-signaal zwak: vertrouw de verschillen dan minder.")

    def lap_out(x: dict, dist: float) -> dict:
        pts = [[round(p["lat"], 7), round(p["lon"], 7), round(p["t"], 2), None if p.get("spd") is None else round(p["spd"] * 3.6, 1)]
               for p in x["pts"]]
        return {k: x.get(k) for k in ("key", "session_id", "n", "time_s", "uncertain", "name_nl")} | {"distance_m": round(dist, 0), "points": pts}

    return {"a": lap_out(a, la), "b": lap_out(b, lb), "line": ({"a": line["a"], "b": line["b"]} if line and line.get("a") and line.get("b") else None),
            "diff_s": total, "faster": faster, "delta": delta, "sectors": sectors, "verdict_nl": verdict, "caveats_nl": caveats,
            "delta_help_nl": f"Boven de nul ligt {name_a} voor, onder de nul {name_b}. Hoe verder van de nul, hoe groter de voorsprong."}


def _heading(p0: dict, p1: dict) -> float:
    x, y = _proj(p0["lat"], p0["lon"])(p1)
    return math.degrees(math.atan2(x, y)) % 360


def _line_through(fixes: list[dict], i: int) -> dict | None:
    a, b = fixes[i], fixes[min(i + 1, len(fixes) - 1)]
    if (a["lat"], a["lon"]) == (b["lat"], b["lon"]):
        return None
    mid = ((a["lat"] + b["lat"]) / 2, (a["lon"] + b["lon"]) / 2)
    return {**line_from_heading(*mid, _heading(a, b), DEFAULT_WIDTH_M), "name": None}


def _line_at_lap(fixes: list[dict], numbers: list | None) -> dict | None:
    """The line where the file itself starts a new lap."""
    if not numbers:
        return None
    for i in range(1, min(len(fixes), len(numbers))):
        if numbers[i - 1] is not None and numbers[i] is not None and numbers[i] > numbers[i - 1]:
            return _line_through(fixes, i - 1)
    return None


def _guess_lines(fixes: list[dict]) -> list[dict]:
    """Lines at the fastest place and at places spread over the route: the one with the most regular laps wins (_regular)."""
    spots = [max(range(len(fixes)), key=lambda i: fixes[i].get("spd") or 0.0)] + [len(fixes) * k // 12 for k in range(1, 12)]
    return [x for x in (_line_through(fixes, i) for i in spots) if x is not None]


def _regular(session: dict) -> tuple[int, float]:
    """More laps first; then the ones that look most alike."""
    times = [x["time_s"] for x in session["laps"]]
    return len(times), -(max(times) / min(times)) if times else 0.0


def _line_mid(line: dict | None) -> dict | None:
    if not line or not line.get("a") or not line.get("b"):
        return None
    return {"lat": (line["a"]["lat"] + line["b"]["lat"]) / 2, "lon": (line["a"]["lon"] + line["b"]["lon"]) / 2}


def same_track(l1: dict | None, l2: dict | None) -> bool:
    m1, m2 = _line_mid(l1), _line_mid(l2)
    if m1 is None or m2 is None:
        return True
    x, y = _proj(m1["lat"], m1["lon"])(m2)
    return math.hypot(x, y) <= SAME_TRACK_M


class LapTimer:
    def __init__(self, home: Path, clock: Callable[[], float] = time.time, latest_fix: Callable[[], dict | None] | None = None,
                 on_lap: Callable[[dict], None] | None = None):
        self._on_lap = on_lap
        self._clock = clock
        self._latest = latest_fix or (lambda: None)
        self._tracks = Path(home) / "laps_tracks"
        self._track: list[list] = []
        self._store = JsonStore(Path(home) / "laps.json", lambda: {"version": 1, "line": None, "sessions": []})
        d = self._store.data
        if not isinstance(d, dict) or not isinstance(d.get("sessions"), list):
            self._store.data = {"version": 1, "line": None, "sessions": []}
        self.session: dict | None = None
        self._prev: dict | None = None
        self._lap_start: float | None = None
        self._side: float | None = None
        self._lap_max_kmh = 0.0

    @property
    def line(self) -> dict | None:
        return self._store.data.get("line")

    # ---- API ------------------------------------------------------------------------------------------------------------
    def status(self) -> dict:
        s = self.session
        cur = None
        if s and self._lap_start is not None:
            cur = round(self._clock() - self._lap_start, 1)
        sessions = [{k: v for k, v in x.items() if k != "laps"} | {"lap_count": len(x["laps"])} for x in self._store.data["sessions"]]
        best_all = min((l["time_s"] for x in self._store.data["sessions"] for l in x["laps"] if not l.get("uncertain")), default=None)
        return {"line": self.line, "running": s is not None, "session": s, "current_lap_s": cur, "sessions": sessions[-20:],
                "best_ever_s": best_all, "limit_nl": LIMIT_NL, "privacy_nl": PRIVACY_NL, "min_lap_s": MIN_LAP_S,
                "track_points": len(self._track) if s else None,
                "help_nl": ("Zet de start/finish-lijn waar je nu staat, in de rijrichting. Start de sessie en rij: de eerste keer "
                            "over de lijn start de klok, elke volgende keer geeft een ronde.")}

    def set_line(self, body: dict) -> dict:
        width = num(body.get("width_m"), "De breedte van de lijn", 5, 200) or DEFAULT_WIDTH_M
        if isinstance(body.get("a"), dict) and isinstance(body.get("b"), dict):
            pts = {}
            for k in ("a", "b"):
                pts[k] = {"lat": num(body[k].get("lat"), f"lat van punt {k}", -90, 90, required=True),
                          "lon": num(body[k].get("lon"), f"lon van punt {k}", -180, 180, required=True)}
            if pts["a"] == pts["b"]:
                raise BadRequest("De twee punten van de lijn liggen op dezelfde plek.")
            line = {**pts, "heading": None, "width_m": None}
        else:
            lat, lon = body.get("lat"), body.get("lon")
            hdg = num(body.get("heading"), "De rijrichting", 0, 360)
            if lat is None or lon is None:
                fix = self._latest()
                if not fix or self._clock() - fix["t"] > 15:
                    raise BadRequest("Er is geen recente GPS-positie. Zet positie-toegang aan en wacht even.")
                lat, lon = fix["lat"], fix["lon"]
                hdg = hdg if hdg is not None else fix.get("hdg")
            lat = num(lat, "lat", -90, 90, required=True)
            lon = num(lon, "lon", -180, 180, required=True)
            if hdg is None:
                raise BadRequest("Geef de rijrichting (heading, in graden) op, of rij even door zodat de GPS ze zelf kent.")
            line = line_from_heading(lat, lon, hdg, width)
        line["name"] = text(body.get("name"), "De naam", 60)
        self._store.data["line"] = line
        self._store.save()
        self._side = None
        return self.status()

    def clear_line(self) -> dict:
        if self.session:
            raise BadRequest("Stop eerst de sessie.")
        self._store.data["line"] = None
        self._store.save()
        return self.status()

    def start(self) -> dict:
        if self.line is None:
            raise BadRequest("Zet eerst een start/finish-lijn.")
        if self.session:
            return self.status()
        self.session = {"id": new_id(), "started": self._clock(), "ended": None, "line": self.line, "laps": [], "note": None,
                        "timed_from": None, "has_track": False}
        self._track = []
        self._prev, self._lap_start, self._lap_max_kmh = None, None, 0.0
        self._side = expected_side(self.line)
        return self.status()

    def stop(self) -> dict:
        s = self.session
        if s is None:
            return self.status()
        s["ended"] = self._clock()
        if s["laps"]:
            s["has_track"] = self._save_track(s["id"], self._track)
            sess = self._store.data["sessions"]
            sess.append(s)
            gone = [x["id"] for x in sess[:-MAX_SESSIONS]]
            del sess[:-MAX_SESSIONS]
            self._store.save()                   # fails: the laps are still here, and Stop can be pressed again
            for old in gone:
                self._drop_track(old)
        self.session, self._lap_start, self._track = None, None, []
        return {**self.status(), "finished": {k: v for k, v in s.items() if k != "laps"} | {"lap_count": len(s["laps"])},
                "summary": self.summary(s)}

    def import_session(self, fixes: list[dict], *, line: dict | None = None, lap_numbers: list | None = None, source: str = "") -> dict:
        """Laps out of a route driven with another logger (v9/files/trackfiles.py). `fixes` carry absolute times. The line comes from the
        file, else it is your own line when this route crosses it, else the place where the lap number of the file goes up, else a
        place the route passes again and again. The own line and a running session stay as they are."""
        fixes = fixes[:MAX_IMPORT_POINTS]
        options = [(x, how) for x, how in ((line, "bestand"), (self.line, "eigen lijn"), (_line_at_lap(fixes, lap_numbers), "rondenummers"))
                   if x is not None]
        done = None
        for x, how in options:
            done = self._time(fixes, x)
            if done["laps"]:
                break
        if not done or not done["laps"]:
            how = "zelf gekozen"
            done = max((self._time(fixes, x) for x in _guess_lines(fixes)), key=_regular, default=None)
        if not done or not done["laps"]:
            raise BadRequest(_t("Deze route komt nergens twee keer voorbij dezelfde plek. Er zijn dus geen rondes in te tellen."))
        done["note"] = _t("Ingelezen uit {naam}", naam=source[:80]) if source else None
        done["imported"] = how
        track = [[round(f["t"], 3), round(f["lat"], 7), round(f["lon"], 7), None if f.get("spd") is None else round(f["spd"], 2), None] for f in fixes]
        done["has_track"] = self._save_track(done["id"], track)
        sess = self._store.data["sessions"]
        sess.append(done)
        gone = [x["id"] for x in sess[:-MAX_SESSIONS]]
        del sess[:-MAX_SESSIONS]
        self._store.save()
        for old in gone:
            self._drop_track(old)
        return {**done, "summary": self.summary(done)}

    def _time(self, fixes: list[dict], line: dict) -> dict:
        """The laps of a route over one line, with the same rules as a live session; nothing is saved."""
        timer = object.__new__(LapTimer)
        timer.__dict__.update(self.__dict__, _on_lap=None, _track=[], _prev=None, _lap_start=None, _lap_max_kmh=0.0, _side=expected_side(line))
        timer.session = s = {"id": new_id(), "started": fixes[0]["t"], "ended": fixes[-1]["t"], "line": line, "laps": [], "note": None,
                             "timed_from": None, "has_track": False}
        for f in fixes:
            timer.feed(f)
        return s

    def get_session(self, sid: str) -> dict:
        for s in self._store.data["sessions"]:
            if s["id"] == sid:
                return {**s, "summary": self.summary(s)}
        raise NotFound("Deze sessie bestaat niet (meer).")

    # ---- route of a session ---------------------------------------------------------------------------------------------
    def _track_path(self, sid: str) -> Path:
        if not isinstance(sid, str) or not sid.isalnum():
            raise BadRequest("Ongeldige sessie-id.")
        return self._tracks / f"{sid}.json"

    def _save_track(self, sid: str, track: list[list]) -> bool:
        if len(track) < 2:
            return False
        try:
            self._tracks.mkdir(parents=True, exist_ok=True)
            write_text_durable(self._track_path(sid), json.dumps({"version": 1, "points": track}, separators=(",", ":")))
            return True
        except OSError as e:
            log.error("route van de sessie bewaren mislukt: %s", e)
            return False

    def _drop_track(self, sid: str) -> None:
        try:
            self._track_path(sid).unlink(missing_ok=True)
        except (OSError, BadRequest) as e:
            log.error("route van de sessie wissen mislukt: %s", e)

    def track(self, sid: str) -> list[dict]:
        """Fixes of a saved session as {t, lat, lon, spd, acc, hdg, alt} (unknown = None); [] when none were saved."""
        try:
            raw = safe_loads(self._track_path(sid).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as e:
            log.error("route van de sessie onleesbaar: %s", e)
            return []
        out = []
        for p in raw.get("points", []) if isinstance(raw, dict) else []:
            if isinstance(p, list) and len(p) >= 3:
                out.append({"t": p[0], "lat": p[1], "lon": p[2], "spd": p[3] if len(p) > 3 else None,
                            "acc": p[4] if len(p) > 4 else None, "hdg": None, "alt": None})
        return out

    def delete_session(self, sid: str) -> dict:
        sess = self._store.data["sessions"]
        before = len(sess)
        self._store.data["sessions"] = [s for s in sess if s["id"] != sid]
        if len(self._store.data["sessions"]) == before:
            raise NotFound("Deze sessie bestaat niet (meer).")
        self._store.save()
        self._drop_track(sid)
        return self.status()

    # ---- compare two laps -----------------------------------------------------------------------------------------------
    def lap_choices(self) -> list[dict]:
        """Every lap that can be compared (its session kept the route), newest session first."""
        out = []
        for s in reversed(self._store.data["sessions"]):
            if not s.get("has_track"):
                continue
            line = s.get("line") or {}
            for lap in s["laps"]:
                out.append({"key": f"{s['id']}:{lap['n']}", "session_id": s["id"], "n": lap["n"], "time_s": lap["time_s"],
                            "uncertain": bool(lap.get("uncertain")), "started": s.get("started"), "line_name": line.get("name")})
            if len(out) >= MAX_CHOICES:
                break
        return out[:MAX_CHOICES]

    def _pick(self, key: str) -> tuple[dict, int]:
        if not isinstance(key, str) or key.count(":") != 1:
            raise BadRequest("Kies twee ronden om te vergelijken.")
        sid, n = key.split(":")
        if not sid.isalnum() or not n.isdigit():
            raise BadRequest("Kies twee ronden om te vergelijken.")
        for s in self._store.data["sessions"]:
            if s["id"] == sid:
                return s, int(n)
        raise NotFound("Deze sessie bestaat niet (meer).")

    def compare(self, a: str | None = None, b: str | None = None) -> dict:
        """GET /api/lap-compare: the laps to choose from, the chosen keys and (with two laps) the comparison.

        Without a and b: your fastest lap against your latest other lap on the same circuit."""
        choices = self.lap_choices()
        out = {"choices": choices, "a": None, "b": None, "compare": None, "same_s": SAME_S,
               "default_nl": "Standaard staat je snelste ronde tegenover je laatste ronde.",
               "note_nl": None}
        if not a and not b:
            if len(choices) < 2:
                out["note_nl"] = "Om te vergelijken heb je minstens twee ronden nodig van een sessie waarvan de route bewaard is."
                return out
            certain = [c for c in choices if not c["uncertain"]] or choices
            best = min(certain, key=lambda c: c["time_s"])
            line_of = {s["id"]: s.get("line") for s in self._store.data["sessions"]}
            others = [c for c in choices if c["key"] != best["key"]]
            near = [c for c in others if same_track(line_of.get(c["session_id"]), line_of.get(best["session_id"]))]
            pool = near or others
            latest_session = pool[0]["session_id"]
            b_pick = max((c for c in pool if c["session_id"] == latest_session), key=lambda c: c["n"])
            a, b = best["key"], b_pick["key"]
        if not a or not b:
            raise BadRequest("Kies twee ronden om te vergelijken.")
        if a == b:
            raise BadRequest("Kies twee verschillende ronden.")
        (sa, na), (sb, nb) = self._pick(a), self._pick(b)
        if not same_track(sa.get("line"), sb.get("line")):
            raise BadRequest("Deze twee ronden zijn niet op hetzelfde circuit gereden: de start/finish-lijnen liggen meer dan "
                             f"{nl(SAME_TRACK_M, 0, 'm')} uit elkaar.")

        def name(s: dict, n: int) -> str:
            if sa["id"] == sb["id"]:
                return f"ronde {n}"
            return f"ronde {n} van {time.strftime('%d-%m %H:%M', time.localtime(s.get('started') or 0))}"

        laps = []
        for s, n, key in ((sa, na, a), (sb, nb, b)):
            if not 1 <= n <= len(s["laps"]):
                raise NotFound("Deze ronde bestaat niet (meer).")
            pts = lap_fixes(s, n, self.track(s["id"]))
            if pts is None:
                raise BadRequest(f"Van {name(s, n)} is de route niet (volledig) bewaard, dus vergelijken op de kaart kan niet.")
            lap = s["laps"][n - 1]
            laps.append({"key": key, "session_id": s["id"], "n": n, "time_s": lap["time_s"], "uncertain": bool(lap.get("uncertain")),
                         "name_nl": name(s, n), "pts": pts})
        out.update(a=a, b=b, compare=compare_laps(laps[0], laps[1], sa.get("line")))
        return out

    @staticmethod
    def summary(s: dict) -> dict:
        ok = [l["time_s"] for l in s["laps"] if not l.get("uncertain")]
        best = min(ok) if ok else None
        return {"laps": len(s["laps"]), "best_s": best, "average_s": round(sum(ok) / len(ok), 3) if ok else None,
                "best_lap": next((l["n"] for l in s["laps"] if best is not None and l["time_s"] == best and not l.get("uncertain")), None),
                "text_nl": (f"{len(s['laps'])} ronde(s); beste {nl(best, 2, 's')}." if best is not None else "Nog geen volledige ronde.")}

    # ---- feed -----------------------------------------------------------------------------------------------------------
    def feed(self, fix: dict) -> dict | None:
        """Call for every accepted GPS fix. Returns the new lap when one was completed."""
        s = self.session
        if s is None:
            return None
        if fix.get("acc") is not None and fix["acc"] > MAX_ACC_M:
            return None
        if fix.get("spd") is not None:
            self._lap_max_kmh = max(self._lap_max_kmh, fix["spd"] * 3.6)
        if len(self._track) < MAX_TRACK_POINTS:
            self._track.append([round(fix["t"], 2), round(fix["lat"], 7), round(fix["lon"], 7),
                                None if fix.get("spd") is None else round(fix["spd"], 2),
                                None if fix.get("acc") is None else round(fix["acc"], 1)])
        prev, self._prev = self._prev, fix
        if prev is None:
            return None
        gap = fix["t"] - prev["t"]
        if gap <= 0:
            return None
        cr = crossing(s["line"], prev, fix)
        if cr is None:
            return None
        frac, side = cr
        if gap > MAX_GAP_S:
            return None                                 # no honest crossing time across a long gap
        if self._side is None:
            self._side = side                           # the first crossing fixes the direction
        elif side != self._side:
            return None                                 # crossing the wrong way
        t_cross = prev["t"] + frac * gap
        if self._lap_start is None:
            self._lap_start = t_cross
            self._lap_max_kmh = 0.0
            s["timed_from"] = round(t_cross, 3)
            return None
        dur = t_cross - self._lap_start
        if dur < MIN_LAP_S:
            return None
        if len(s["laps"]) >= MAX_LAPS:
            return None
        best = min((l["time_s"] for l in s["laps"] if not l.get("uncertain")), default=None)
        lap = {"n": len(s["laps"]) + 1, "time_s": round(dur, 3), "t": round(t_cross, 3),
               "delta_best_s": round(dur - best, 3) if best is not None else None,
               "max_kmh": round(self._lap_max_kmh, 0) if self._lap_max_kmh else None,
               "uncertain": gap > 2.5, "resolution_s": round(gap, 2)}
        s["laps"].append(lap)
        self._lap_start = t_cross
        self._lap_max_kmh = 0.0
        if self._on_lap is not None:
            try:
                self._on_lap({**lap, "text_nl": f"Ronde {lap['n']}: {nl(dur, 2, 's')}"})
            except Exception:  # noqa: BLE001 - a broken listener must not lose the lap
                log.exception("ronde melden faalde")
        return lap
