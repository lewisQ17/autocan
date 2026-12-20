"""MoTeC i2 CSV export of a trip or a lap session, plus the routes for the drawn route and the downloads.

STATUS, said plainly everywhere it is shown: this file was NOT opened in MoTeC i2. i2 is Windows software that needs a licence for
the import; nothing here has been tried in it. The layout follows what other programs write for i2 and what MoTeC itself said on its
forum. It may still be refused. If it is, that is a bug to report, not something to work around by guessing.

What the format looks like, and where that comes from (no byte or field here was invented):
- MoTeC's own support (forum.motec.com.au/viewtopic.php?f=26&t=3864, March 2018): there is no official documentation; "exporting some
  data to csv and copying that is the best way"; every field is quoted ("the quotes are required for every field", because some
  regions use a comma as decimal sign); Beacon Markers are "the number of seconds to 3dp since the start of the log file", separated by
  a single space (not comma-space).
- The header block of 11 lines (Format, Venue, Vehicle, Driver, Device, Comment, Log Date, Log Time, Sample Rate, Duration, Range),
  then two empty lines, a row of channel names starting with "Time" and a row of units starting with "s", is what the open-source
  writer of B'Energy Racing produces for i2 (github.com/BenergyRacing/racing-data-converter, src/converters/motec/motec-csv.writer.ts).
- A real i2 header with a "Beacon Markers" line after "Range", and a file with units such as km/h, rpm, C, %, kPa, V:
  forum.motec.com.au/viewtopic.php?f=26&t=4317 (April 2020, a complete example header and data rows).
- Same forum thread: i2 takes the date and time of the log from the moment of import, not from "Log Date"/"Log Time", and the event/
  session name does not show up (reported by a user to MoTeC in 2018). So those two lines are written but may be ignored.
- MyRaceLab's help (myracelab.com/device-support/motec) describes the export that i2 itself makes: "Entire Outing", sample rate, time stamp.

Not decided by any source, so a guess that is listed here: the order of day and month in "Log Date" (dd/mm/yyyy is the order in the .ld
file header per github.com/gotzl/ldparser; the B'Energy writer writes month first), empty cells for unknown values (the B'Energy
writer also leaves them empty and unquoted) and LF line ends (as that writer; i2 itself runs on Windows). The channel names (Ground Speed, Engine RPM, GPS Latitude ...) are the usual MoTeC names
but nothing here proves that i2 builds a track map from them.

Unknown stays unknown: a value that was not measured near a grid time is an empty cell, never a repeated or made-up number. A channel
that has no value at all in the trip is left out. A trip is sampled by AutoCAN at 2 Hz and a phone gives about 1 Hz GPS, so the
file says so in the Comment line.
"""
from __future__ import annotations

import asyncio
import logging
import statistics
from datetime import datetime
from typing import Any, Callable

from aiohttp import web

from ..session.errors import BadRequest, NotFound
from . import gps as gps_mod

log = logging.getLogger("autocan.extras.motec")

FORMAT_NAME = "MoTeC CSV File"
NOT_TESTED_NL = ("Niet geprobeerd in MoTeC i2: dat is Windows-software met een licentie die hier niet beschikbaar is. Het bestand volgt "
                 "het formaat zoals andere programma's het voor i2 schrijven. Lukt het importeren niet, dan is dat een fout in AutoCAN: meld het.")
SOURCES = [
    {"title": "MoTeC Global Forum: documentation for MoTeC CSV format (support, 2018)", "url": "https://forum.motec.com.au/viewtopic.php?f=26&t=3864"},
    {"title": "MoTeC Global Forum: importing CSVs (voorbeeld van een kop, 2019-2020)", "url": "https://forum.motec.com.au/viewtopic.php?f=26&t=4317"},
    {"title": "B'Energy Racing racing-data-converter: MoTeC CSV writer (open source)",
     "url": "https://github.com/BenergyRacing/racing-data-converter/blob/main/src/converters/motec/motec-csv.writer.ts"},
]
MAX_ROWS = 400_000          # a trip is capped by the recorder (~2 Hz for hours); this only stops a runaway request

# AutoCAN trip sample key -> (MoTeC-style channel name, unit, decimals)
TRIP_CHANNELS: list[tuple[str, str, str, int]] = [
    ("v", "Ground Speed", "km/h", 1), ("n", "Engine RPM", "rpm", 0), ("p", "Throttle Pedal", "%", 1), ("ld", "Engine Load", "%", 1),
    ("ct", "Coolant Temp", "C", 1), ("b", "Boost Pressure", "kPa", 1), ("g", "Gear", "none", 0), ("fh", "Fuel Flow", "l/h", 2),
    ("l", "Fuel Economy", "l/100km", 1), ("u", "Battery Volts", "V", 2), ("k", "Knock Indicator", "none", 2),
]
GPS_CHANNELS = [("lat", "GPS Latitude", "deg", 7), ("lon", "GPS Longitude", "deg", 7), ("kmh", "GPS Speed", "km/h", 1),
                ("acc", "GPS Accuracy", "m", 1)]


def info() -> dict:
    return {"format": FORMAT_NAME, "tested_in_i2": False, "note_nl": NOT_TESTED_NL, "sources": SOURCES,
            "limits_nl": ["Een rit wordt twee keer per seconde bewaard; GPS van een telefoon geeft ongeveer één positie per seconde.",
                          "Wat niet gemeten is, blijft in het bestand leeg."]}


# ---- writing -------------------------------------------------------------------------------------------------------------------
def _s(v: Any) -> str:
    """A header string: MoTeC's own parsers cannot take a quote or a line break in a field."""
    return "" if v is None else str(v).replace('"', "").replace("\r", " ").replace("\n", " ").strip()


def _n(v: float | None, dec: int) -> str:
    """A number with at most `dec` decimals and no trailing zeros; empty when unknown (never a stand-in)."""
    if v is None:
        return ""
    t = f"{float(v):.{dec}f}"
    if "." in t:
        t = t.rstrip("0").rstrip(".")
    return "0" if t in ("-0", "") else t


def _q(v: str) -> str:
    return f'"{v}"'


def _log_stamp(t: float) -> tuple[str, str]:
    d = datetime.fromtimestamp(t)
    h12 = d.hour % 12 or 12
    return d.strftime("%d/%m/%Y"), f"{h12}:{d.minute:02d}:{d.second:02d} {'AM' if d.hour < 12 else 'PM'}"


def render(meta: dict, rate_hz: float, channels: list[tuple[str, str, int, list[float | None]]], beacons: list[float] | None = None,
           *, start_distance_m: float | None = 0.0, end_distance_m: float | None = None) -> str:
    """The whole CSV text. `channels` = [(name, unit, decimals, values)], every list as long as the time grid."""
    rows = len(channels[0][3]) if channels else 0
    if rows < 2:
        raise BadRequest("Er zijn te weinig meetpunten om een bestand te maken.")
    if rows > MAX_ROWS:
        raise BadRequest("Deze opname is te groot voor een MoTeC-bestand.")
    for name, _u, _d, vals in channels:
        if len(vals) != rows:
            raise ValueError(f"kanaal {name}: {len(vals)} waarden voor {rows} tijdstippen")
    dur = (rows - 1) / rate_hz
    date_s, time_s = _log_stamp(meta["t0"])
    comma3 = lambda *f: ",".join(f)                                                         # noqa: E731
    head = [
        comma3(_q("Format"), _q(FORMAT_NAME), "", "", _q("Workbook"), _q("")),
        comma3(_q("Venue"), _q(_s(meta.get("venue"))), "", "", _q("Worksheet"), _q("")),
        comma3(_q("Vehicle"), _q(_s(meta.get("vehicle"))), "", "", _q(""), _q("")),
        comma3(_q("Driver"), _q(_s(meta.get("driver"))), "", "", _q("Engine ID"), _q("")),
        comma3(_q("Device"), _q(_s(meta.get("device") or "AutoCAN"))),
        comma3(_q("Comment"), _q(_s(meta.get("comment"))), "", "", _q("Session"), _q(_s(meta.get("session")))),
        comma3(_q("Log Date"), _q(date_s), "", "", _q("Origin Time"), _q("0.000"), _q("s")),
        comma3(_q("Log Time"), _q(time_s), "", "", _q("Start Time"), _q("0.000"), _q("s")),
        comma3(_q("Sample Rate"), _q(_n(rate_hz, 3)), _q("Hz"), "", _q("End Time"), _q(_n(dur, 3)), _q("s")),
        comma3(_q("Duration"), _q(_n(dur, 3)), _q("s"), "", _q("Start Distance"), _q(_n(start_distance_m, 0)), _q("m")),
        comma3(_q("Range"), _q("Entire Outing"), "", "", _q("End Distance"), _q(_n(end_distance_m, 0)), _q("m")),
    ]
    if beacons:
        head.append(comma3(_q("Beacon Markers"), _q(" ".join(_n(b, 3) for b in beacons))))
    names = comma3(_q("Time"), *[_q(_s(c[0])) for c in channels])
    units = comma3(_q("s"), *[_q(_s(c[1])) for c in channels])
    body = []
    for i in range(rows):
        cells = [_q(_n(i / rate_hz, 3))]
        for _name, _u, dec, vals in channels:
            v = vals[i]
            cells.append(_q(_n(v, dec)) if v is not None else "")
        body.append(",".join(cells))
    return "\n".join(head) + "\n\n\n" + names + "\n" + units + "\n" + "\n".join(body) + "\n"


# ---- resampling ---------------------------------------------------------------------------------------------------------------
def _nearest(times: list[float], vals: list[float | None], grid_n: int, rate: float, tol: float) -> list[float | None]:
    """For every grid time k/rate the value of the closest measurement within `tol` seconds, else None. `times` must be sorted."""
    out: list[float | None] = []
    j = 0
    n = len(times)
    for k in range(grid_n):
        t = k / rate
        while j + 1 < n and abs(times[j + 1] - t) <= abs(times[j] - t):
            j += 1
        out.append(vals[j] if n and abs(times[j] - t) <= tol and vals[j] is not None else None)
    return out


def _rate(times: list[float], lo: int = 1, hi: int = 10) -> float:
    if len(times) < 3:
        return float(lo)
    gaps = [b - a for a, b in zip(times, times[1:]) if b > a]
    if not gaps:
        return float(lo)
    med = statistics.median(gaps)
    return float(min(hi, max(lo, round(1.0 / med)))) if med > 0 else float(hi)


def _vehicle_text(vehicle: dict | None) -> str:
    v = vehicle or {}
    parts = [v.get("name") or " ".join(str(x) for x in (v.get("make"), v.get("model")) if x), v.get("year")]
    return " ".join(str(p) for p in parts if p)


# ---- trip -----------------------------------------------------------------------------------------------------------------------
def trip_csv(trip: dict, fixes: list[dict] | None = None, vehicle: dict | None = None) -> str:
    """CSV of a recorded trip: the car's own samples (2 Hz) and, when the trip has them, the GPS fixes."""
    samples = [s for s in (trip.get("samples") or []) if isinstance(s, dict) and isinstance(s.get("t"), (int, float))]
    samples.sort(key=lambda s: s["t"])
    if len(samples) < 2:
        raise NotFound("Deze rit heeft te weinig meetpunten voor een bestand.")
    t0 = float(trip.get("started") or 0.0)
    times = [float(s["t"]) for s in samples]
    rate = _rate(times)
    n = int(round((times[-1] - times[0]) * rate)) + 1
    shift = times[0]
    times0 = [t - shift for t in times]
    chans: list[tuple[str, str, int, list[float | None]]] = []
    for key, name, unit, dec in TRIP_CHANNELS:
        col = [float(s[key]) if isinstance(s.get(key), (int, float)) and not isinstance(s.get(key), bool) else None for s in samples]
        if any(v is not None for v in col):
            chans.append((name, unit, dec, _nearest(times0, col, n, rate, 1.0 / rate)))
    gps_n = 0
    fx = sorted([f for f in (fixes or []) if isinstance(f.get("t"), (int, float))], key=lambda f: f["t"])
    if fx and t0:
        gt = [f["t"] - t0 - shift for f in fx]
        cols = {"lat": [f["lat"] for f in fx], "lon": [f["lon"] for f in fx],
                "kmh": [None if f.get("spd") is None else f["spd"] * 3.6 for f in fx], "acc": [f.get("acc") for f in fx]}
        for key, name, unit, dec in GPS_CHANNELS:
            if any(v is not None for v in cols[key]):
                chans.append((name, unit, dec, _nearest(gt, cols[key], n, rate, 2.0)))
        gps_n = len(fx)
    if not chans:
        raise NotFound("In deze rit staat niets om te exporteren.")
    dist = ((trip.get("summary") or {}).get("distance_km"))
    comment = (f"AutoCAN-export van een rit. Meetpunten van de auto {rate:g} keer per seconde"
               + (f"; GPS {gps_n} punten, ongeveer 1 per seconde" if gps_n else "; zonder GPS")
               + ". Lege cellen zijn niet gemeten. Niet geprobeerd in MoTeC i2.")
    meta = {"t0": t0 + shift, "venue": "", "vehicle": _vehicle_text(vehicle), "driver": "", "device": "AutoCAN", "comment": comment,
            "session": trip.get("name") or ""}
    return render(meta, rate, chans, None, end_distance_m=(dist * 1000.0 if isinstance(dist, (int, float)) else None))


# ---- lap session ----------------------------------------------------------------------------------------------------------------
def lap_csv(session: dict, fixes: list[dict], vehicle: dict | None = None) -> str:
    """CSV of a lap session: GPS channels, a Lap Number channel and the crossings of the start/finish line as Beacon Markers."""
    fx = sorted([f for f in fixes if isinstance(f.get("t"), (int, float))], key=lambda f: f["t"])
    if len(fx) < 2:
        raise NotFound("Van deze sessie is de route niet bewaard, dus er is niets om te exporteren.")
    t0 = fx[0]["t"]
    times = [f["t"] - t0 for f in fx]
    rate = _rate(times)
    n = int(round(times[-1] * rate)) + 1
    cols = {"lat": [f["lat"] for f in fx], "lon": [f["lon"] for f in fx],
            "kmh": [None if f.get("spd") is None else f["spd"] * 3.6 for f in fx], "acc": [f.get("acc") for f in fx]}
    tol = max(2.0, 2.0 / rate)
    chans = [(name, unit, dec, _nearest(times, cols[key], n, rate, tol)) for key, name, unit, dec in GPS_CHANNELS
             if any(v is not None for v in cols[key])]
    crossings = []
    if session.get("timed_from") is not None:
        crossings.append(float(session["timed_from"]) - t0)
    crossings += [float(l["t"]) - t0 for l in session.get("laps", []) if isinstance(l.get("t"), (int, float))]
    # a crossing is interpolated from unrounded fix times while the saved fixes are rounded to 0.01 s, so the last crossing (on the last
    # fix) can land a few ms after it: allow half a second of slack and clamp, instead of losing that beacon now and then
    crossings = [min(max(c, 0.0), times[-1]) for c in crossings if -0.5 <= c <= times[-1] + 0.5]
    lap_no = []
    for k in range(n):
        t = k / rate
        lap_no.append(float(sum(1 for c in crossings if c <= t)) if crossings else None)
    if crossings:
        chans.append(("Lap Number", "none", 0, lap_no))
    laps = session.get("laps", [])
    best = min((l["time_s"] for l in laps if not l.get("uncertain")), default=None)
    line = session.get("line") or {}
    comment = (f"AutoCAN-export van een rondesessie: {len(laps)} ronde(s)"
               + (f", beste {_n(best, 2)} s" if best is not None else "")
               + f". Alleen GPS (ongeveer {rate:g} per seconde); de tijden zijn hooguit op ongeveer een halve seconde nauwkeurig. "
               "Beacon Markers zijn de keren over de start/finish-lijn. Niet geprobeerd in MoTeC i2.")
    meta = {"t0": t0, "venue": line.get("name") or "", "vehicle": _vehicle_text(vehicle), "driver": "", "device": "AutoCAN",
            "comment": comment, "session": ""}
    dist = gps_mod.track_summary(fx).get("distance_km")
    return render(meta, rate, chans, crossings or None, end_distance_m=(dist * 1000.0 if dist is not None else None))


# ---- routes ---------------------------------------------------------------------------------------------------------------------
def add_track_routes(app: web.Application, mgr: Any, ok: Callable[[Any], web.Response]) -> None:
    """GET /api/motec, /api/trips/{id}/route, /api/trips/{id}/export.motec.csv, /api/laps/{id}/route, /api/laps/{id}/export.motec.csv."""

    async def trip_and_fixes(tid: str) -> tuple[dict, list[dict]]:
        if mgr.d.trip_get is None:
            raise NotFound("Ritten zijn niet beschikbaar.")
        trip = await asyncio.to_thread(mgr.d.trip_get, tid)
        fixes = await asyncio.to_thread(mgr.gps.track, tid)
        return trip, fixes

    def vehicle() -> dict | None:
        try:
            return mgr.garage.active()
        except Exception:  # noqa: BLE001 - the name is a nicety, never a reason to refuse the export
            return None

    def csv_response(text: str, name: str) -> web.Response:
        return web.Response(body=text.encode("utf-8"), content_type="text/csv", charset="utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    async def h_info(_r):
        return ok(info())

    async def h_trip_route(r):
        tid = r.match_info["id"]
        trip, fixes = await trip_and_fixes(tid)
        return ok({"id": tid, **gps_mod.route_json(fixes, trip)})

    async def h_trip_motec(r):
        tid = r.match_info["id"]
        trip, fixes = await trip_and_fixes(tid)
        return csv_response(await asyncio.to_thread(trip_csv, trip, fixes, vehicle()), f"autocan-rit-{tid}-motec.csv")

    async def h_lap_route(r):
        sid = r.match_info["id"]
        s = mgr.laps.get_session(sid)
        fixes = mgr.laps.track(sid)
        out = gps_mod.route_json(fixes, None, t0=fixes[0]["t"] if fixes else None)
        if fixes:
            t0 = fixes[0]["t"]
            out["laps"] = [{"n": l["n"], "t": round(l["t"] - t0, 1), "time_s": l["time_s"]} for l in s.get("laps", [])
                           if isinstance(l.get("t"), (int, float))]
            out["start_s"] = None if s.get("timed_from") is None else round(s["timed_from"] - t0, 1)
            line = s.get("line") or {}
            out["line"] = {"a": line.get("a"), "b": line.get("b")} if line.get("a") and line.get("b") else None
        out["id"] = sid
        return ok(out)

    async def h_lap_motec(r):
        sid = r.match_info["id"]
        s = mgr.laps.get_session(sid)
        return csv_response(await asyncio.to_thread(lap_csv, s, mgr.laps.track(sid), vehicle()), f"autocan-rondes-{sid}-motec.csv")

    R = app.router
    R.add_get("/api/motec", h_info)
    R.add_get("/api/trips/{id}/route", h_trip_route)
    R.add_get("/api/trips/{id}/export.motec.csv", h_trip_motec)
    R.add_get("/api/laps/{id}/route", h_lap_route)
    R.add_get("/api/laps/{id}/export.motec.csv", h_lap_motec)
