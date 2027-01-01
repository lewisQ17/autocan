"""Driven routes with GPS from other loggers: VBO, GPX, NMEA 0183 and CSV with a position, and a VBO writer.

Sources: VBO from the maker's public page "VBO file structure" (developers.racelogic.co.uk: sections, standard channels with fixed
units, positions in minutes, longitude positive to the WEST, lap timing gates as longitude latitude longitude latitude); GPX 1.1
(topografix.com); NMEA 0183 sentences RMC and GGA with their checksum. The CSV reader looks for a latitude and a longitude column
by name, so the exports of lap timers work whose first lines and column order differ per version.

Every reader gives {"start": seconds since 1970 or 0, "fixes": [{t, lat, lon, spd (m/s), hdg, alt}], "channels": [(name, unit,
values)], "line": start/finish line or None, "laps": lap number per fix or None, "notes": [...]}. Times count from the first fix.
Positions that do not exist and times that run backwards are left out and counted.
"""
from __future__ import annotations

import csv
import io
import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ...i18n import t as _t
from ...session.errors import BadRequest

MAX_BYTES = 64 * 1024 * 1024
MAX_FIXES = 400_000
MAX_CHANNELS = 200
KMH = {"kmh": 1 / 3.6, "km/h": 1 / 3.6, "kph": 1 / 3.6, "km/u": 1 / 3.6, "mph": 0.44704, "knots": 1852 / 3600, "kn": 1852 / 3600,
       "kt": 1852 / 3600, "kts": 1852 / 3600, "m/s": 1.0}


class TrackError(BadRequest):
    """A file that cannot be read (Dutch text for the user)."""


def _num(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _text(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _stamp(d: date, seconds: float) -> float:
    return (datetime(d.year, d.month, d.day, tzinfo=timezone.utc) + timedelta(seconds=seconds)).timestamp()


def _hms(text: str) -> float | None:
    """Seconds of hhmmss.sss"""
    m = re.fullmatch(r"(\d{2})(\d{2})(\d{2}(?:\.\d+)?)", text)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else None


def _finish(rows: list[dict], channels: list[tuple[str, str, list]], *, line: dict | None = None, laps: list | None = None,
            notes: list[str] | None = None) -> dict:
    """Sort out the rows: real positions, times that go up, counted from the first one."""
    keep, last = [], None
    for i, r in enumerate(rows):
        t, lat, lon = r["t"], r["lat"], r["lon"]
        if t is None or lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            continue
        if last is not None and t <= last:
            continue
        last = t
        keep.append(i)
        if len(keep) >= MAX_FIXES:
            break
    if len(keep) < 2:
        raise TrackError(_t("In dit bestand staan geen twee posities met een tijd."))
    notes = list(notes or [])
    if len(keep) < len(rows):
        notes.append(_t("{n} regels zonder bruikbare positie of tijd zijn overgeslagen.", n=len(rows) - len(keep)))
    t0 = rows[keep[0]]["t"]
    fixes = [{**rows[i], "t": round(rows[i]["t"] - t0, 3)} for i in keep]
    out = []
    for name, unit, vals in channels[:MAX_CHANNELS]:
        v = [vals[i] if i < len(vals) else None for i in keep]
        if any(x is not None for x in v):
            out.append((name, unit, v))
    return {"start": t0 if t0 > 1e8 else 0.0, "fixes": fixes, "channels": out, "line": line,
            "laps": [laps[i] for i in keep] if laps else None, "notes": notes}


# ---- VBO -------------------------------------------------------------------------------------------------------------------
_STANDARD = {"satellites", "time", "latitude", "longitude", "heading", "height", "event 1 time", "gps_sats", "glonass_sats", "lat accel g",
             "gps_latacc", "long accel g", "gps_longacc", "solution type", "avifileindex", "avisynctime", "yaw rate", "yaw_rate", "latacc",
             "yaw rate deg/s", "yaw rate 2", "yaw_rate2", "lateral accel (yaw sensor)", "latacc 2", "latacc_2", "radius of turn",
             "distance m", "distance feet", "incremental time in seconds", "long acc calc", "lat acc calc", "x position in metres",
             "y position in metres", "x position in feet", "y position in feet", "relative height", "centre line deviation",
             "absolute heading", "dgps status"}
_UNITS = {"distance m": "m", "distance feet": "ft", "lat accel g": "g", "long accel g": "g", "gps_latacc": "g", "gps_longacc": "g",
          "yaw rate": "deg/s", "yaw rate deg/s": "deg/s"}


def _standard(name: str) -> bool:
    return name in _STANDARD or bool(re.match(r"(velocity|vertical velocity)\b", name))


def parse_vbo(data: bytes) -> dict:
    sections: dict[str, list[str]] = {}
    lines = _text(data).splitlines()
    now: list[str] = sections.setdefault("", [])
    for ln in lines:
        m = re.fullmatch(r"\s*\[([^\]]{1,40})\]\s*", ln)
        if m:
            now = sections.setdefault(m.group(1).strip().lower(), [])
        else:
            now.append(ln.strip())
    head = [x.lower() for x in sections.get("header", []) if x]
    if not {"time", "latitude", "longitude"} <= set(head) or not sections.get("data"):
        raise TrackError(_t("Dit VBO-bestand mist de tijd, de positie of de metingen."))
    made = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", " ".join(sections[""][:5]))
    try:
        day = date(int(made[3]), int(made[2]), int(made[1])) if made else None
    except ValueError:
        day = None
    own = [h for h in head if not _standard(h)]
    units = dict(zip(own, sections.get("channel units", [])))
    shown = " ".join(sections.get("column names", [])).split()
    i_time, i_lat, i_lon = head.index("time"), head.index("latitude"), head.index("longitude")
    i_spd = next((i for i, h in enumerate(head) if re.match(r"velocity (kmh|mph|knots|m/s)$", h)), None)
    factor = KMH[head[i_spd].split()[1]] if i_spd is not None else 1.0
    i_hdg = head.index("heading") if "heading" in head else None
    i_alt = head.index("height") if "height" in head else None
    extra = [i for i in range(len(head)) if i not in (i_time, i_lat, i_lon, i_spd, i_hdg, i_alt)][:MAX_CHANNELS]
    rows, cols = [], [[] for _ in extra]
    days, last = 0, None
    for ln in sections["data"]:
        cell = ln.split()
        if len(cell) < 3 or len(rows) >= MAX_FIXES:
            continue

        def at(i: int | None) -> float | None:
            return _num(cell[i]) if i is not None and i < len(cell) else None

        sec = _hms(cell[i_time]) if i_time < len(cell) else None
        if sec is not None:
            if last is not None and sec < last - 43200:            # past midnight
                days += 1
            last = sec
            sec = (_stamp(day, sec) if day else sec) + days * 86400
        lat, lon, spd = at(i_lat), at(i_lon), at(i_spd)
        rows.append({"t": sec, "lat": None if lat is None else lat / 60, "lon": None if lon is None else -lon / 60,
                     "spd": None if spd is None else spd * factor, "hdg": at(i_hdg), "alt": at(i_alt)})
        for col, i in zip(cols, extra):
            col.append(at(i))
    names = shown if len(shown) == len(head) else head
    channels = [(names[i], units.get(head[i], "") or _UNITS.get(head[i], ""), col) for i, col in zip(extra, cols)
                if head[i] not in ("avifileindex", "avisynctime")]
    line = None
    for ln in sections.get("laptiming", []):
        m = re.match(r"start\s+" + r"\s+".join([r"([+-]?\d+(?:\.\d+)?)"] * 4), ln, re.I)
        if m:
            lon1, lat1, lon2, lat2 = (float(x) / 60 for x in m.groups())
            line = {"a": {"lat": lat1, "lon": -lon1}, "b": {"lat": lat2, "lon": -lon2}, "heading": None, "width_m": None, "name": None}
            break
    notes = [] if day else [_t("Het bestand zegt niet op welke dag dit gereden is.")]
    return _finish(rows, channels, line=line, notes=notes)


# ---- GPX -------------------------------------------------------------------------------------------------------------------
def _iso(text: str) -> float | None:
    try:
        d = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def parse_gpx(data: bytes) -> dict:
    from ...flashtools.odx import FormatError, parse_xml    # the same limits on size, depth, DOCTYPE and entities
    try:
        root = parse_xml(data)
    except FormatError as e:
        raise TrackError(str(e)) from None
    if root.tag != "GPX":
        raise TrackError(_t("Dit is geen GPX-bestand."))
    rows = []
    for p in root.all("TRKPT"):
        speed = next((e for e in p.all("SPEED")), None)
        course = next((e for e in p.all("COURSE")), None)
        rows.append({"t": _iso(p.value("TIME")), "lat": _num(p.attr.get("LAT")), "lon": _num(p.attr.get("LON")),
                     "spd": _num(speed.text) if speed is not None else None, "hdg": _num(course.text) if course is not None else None,
                     "alt": _num(p.value("ELE"))})
    if rows and all(r["t"] is None for r in rows):
        raise TrackError(_t("In dit GPX-bestand staan geen tijden. Dan is het een kaart en geen gereden rit."))
    return _finish(rows, [])


# ---- NMEA ------------------------------------------------------------------------------------------------------------------
_NMEA = re.compile(r"\$([A-Z]{2})(RMC|GGA),([^*]*)(?:\*([0-9A-Fa-f]{2}))?")


def _angle(text: str, side: str) -> float | None:
    """ddmm.mmmm or dddmm.mmmm with N/S/E/W"""
    m = re.fullmatch(r"(\d{1,3})(\d{2}(?:\.\d+)?)", text)
    if not m or side not in ("N", "S", "E", "W"):
        return None
    v = int(m[1]) + float(m[2]) / 60
    return -v if side in "SW" else v


def parse_nmea(data: bytes) -> dict:
    rows: dict[float, dict] = {}
    day: date | None = None
    bad = 0
    loose: dict[float, float] = {}                            # height per time of day, until the sentence with the date comes
    for m in _NMEA.finditer(data.decode("ascii", "replace")):
        if len(rows) >= MAX_FIXES:
            break
        if m[4]:
            total = 0
            for ch in m[0][1:m[0].index("*")]:
                total ^= ord(ch)
            if total != int(m[4], 16):
                bad += 1
                continue
        c = m[3].split(",")
        sec = _hms(c[0]) if c else None
        if sec is None:
            continue
        if m[2] == "GGA":
            alt = _num(c[8]) if len(c) > 8 and c[5] != "0" else None
            if alt is not None:
                if day and _stamp(day, sec) in rows:
                    rows[_stamp(day, sec)]["alt"] = alt
                else:
                    loose = {sec: alt}
            continue
        if len(c) < 9 or c[1] != "A":
            continue
        try:
            day = datetime.strptime(c[8], "%d%m%y").date()
        except ValueError:
            continue
        knots, course = _num(c[6]), _num(c[7])
        t = _stamp(day, sec)
        rows[t] = {"t": t, "lat": _angle(c[2], c[3]), "lon": _angle(c[4], c[5]), "spd": None if knots is None else knots * 1852 / 3600,
                   "hdg": course, "alt": loose.get(sec)}
    if not rows:
        raise TrackError(_t("In dit bestand staan geen geldige NMEA-posities (RMC-regels)."))
    notes = [_t("{n} beschadigde NMEA-regels zijn overgeslagen.", n=bad)] if bad else []
    return _finish([rows[t] for t in sorted(rows)], [], notes=notes)


# ---- CSV with a position ------------------------------------------------------------------------------------------------------
def _column(cell: str) -> tuple[str, str]:
    """(plain name, unit) of "Speed (km/h)" or "lap_number"."""
    m = re.search(r"[(\[]([^)\]]{0,20})[)\]]\s*$", cell.strip())
    unit = m.group(1).strip() if m else ""
    name = re.sub(r"[^a-z0-9#]+", " ", (cell[:m.start()] if m else cell).lower()).strip()
    return name, unit


def _lat_lon(cells: list[str]) -> bool:
    names = {_column(c)[0] for c in cells}
    return bool(names & {"latitude", "lat", "gps latitude"}) and bool(names & {"longitude", "lon", "long", "lng", "gps longitude"})


def has_position(data: bytes) -> bool:
    return any(_lat_lon(re.split(r"[,;\t]", ln)) for ln in _text(data[:65536]).splitlines()[:60])


def parse_csv(data: bytes) -> dict:
    text = _text(data)
    lines = text.splitlines()
    top = next((i for i, ln in enumerate(lines[:60]) if _lat_lon(re.split(r"[,;\t]", ln))), None)
    if top is None:
        raise TrackError(_t("In dit CSV-bestand staan geen kolommen met een breedtegraad en een lengtegraad."))
    delim = max(",;\t", key=lines[top].count)
    try:
        table = list(csv.reader(io.StringIO("\n".join(lines[top:])), delimiter=delim))
    except csv.Error:
        raise TrackError(_t("Dit CSV-bestand is beschadigd.")) from None
    heads = [_column(c) for c in table[0]]
    names = [h[0] for h in heads]
    units = [h[1] for h in heads]
    body = table[1:]
    i_lat = next(i for i, n in enumerate(names) if n in ("latitude", "lat", "gps latitude"))
    i_lon = next(i for i, n in enumerate(names) if n in ("longitude", "lon", "long", "lng", "gps longitude"))
    comma = delim != "," and any("," in r[i_lat] for r in body[:20] if i_lat < len(r))

    def cell(r: list[str], i: int | None) -> float | None:
        return _num(r[i].replace(",", ".") if comma else r[i]) if i is not None and i < len(r) else None

    while body and cell(body[0], i_lat) is None:                # a line with units, and sometimes one with where a value came from
        if not any(units):
            units = [c.strip() for c in body[0]] + [""] * len(names)
        body = body[1:]

    def find(*wanted: str) -> int | None:
        return next((names.index(w) for w in wanted if w in names), None)

    i_time = find("timestamp", "time", "utc time", "elapsed time", "t", "tijd")
    if i_time is None:
        raise TrackError(_t("In dit CSV-bestand staat geen tijd bij de posities."))
    i_spd, i_hdg, i_alt = find("speed", "gps speed", "velocity", "snelheid"), find("bearing", "heading", "course"), find("altitude", "height")
    i_lap = find("lap number", "lap #", "lap")
    factor = KMH.get(units[i_spd].lower()) if i_spd is not None else None
    notes = []
    if i_spd is not None and factor is None:
        notes.append(_t("Het bestand zegt niet in welke eenheid de snelheid staat. Ze is daarom niet overgenomen als snelheid."))
    used = {i_time, i_lat, i_lon, i_hdg, i_alt, i_lap} | ({i_spd} if factor else set())
    extra = [i for i in range(len(names)) if i not in used and names[i]][:MAX_CHANNELS]
    scale = 1e-3 if units[i_time].lower() in ("ms", "milliseconds") else 1.0
    rows, cols, laps = [], [[] for _ in extra], []
    for r in body[:MAX_FIXES]:
        t = cell(r, i_time)
        if t is None and i_time < len(r):
            t = _iso(r[i_time])
        spd = cell(r, i_spd) if factor else None
        rows.append({"t": None if t is None else t * scale, "lat": cell(r, i_lat), "lon": cell(r, i_lon),
                     "spd": None if spd is None else spd * factor, "hdg": cell(r, i_hdg), "alt": cell(r, i_alt)})
        laps.append(cell(r, i_lap))
        for col, i in zip(cols, extra):
            col.append(cell(r, i))
    channels = [(re.sub(r"\s*[(\[][^)\]]*[)\]]\s*$", "", table[0][i]).strip(), units[i], col) for i, col in zip(extra, cols)]
    return _finish(rows, channels, laps=laps if any(x is not None for x in laps) else None, notes=notes)


# ---- any of them ---------------------------------------------------------------------------------------------------------------
def kind_of(data: bytes, filename: str) -> str | None:
    """"vbo" | "gpx" | "nmea" | "csv", or None when it is no route."""
    head = data[:4096]
    low = head.lower()
    if b"[header]" in low and (b"file created" in low or b"[data]" in data[:65536].lower()):
        return "vbo"
    if b"<gpx" in low:
        return "gpx"
    if _NMEA.search(data[:65536].decode("ascii", "replace")):
        return "nmea"
    return "csv" if has_position(data) else None


def parse(data: bytes, filename: str) -> dict:
    if len(data) > MAX_BYTES:
        raise TrackError(_t("Het bestand is te groot."))
    kind = kind_of(data, filename)
    if kind is None:
        raise TrackError(_t("Dit is geen bestand met een gereden route. AutoCAN leest VBO, GPX, NMEA en CSV met een breedtegraad en lengtegraad."))
    return {**{"vbo": parse_vbo, "gpx": parse_gpx, "nmea": parse_nmea, "csv": parse_csv}[kind](data), "kind": kind}


def as_groups(track: dict) -> list[dict]:
    """The route as measurements for a log: position, speed and everything else the file holds."""
    fx = track["fixes"]
    cols = [("lat", "deg", [f["lat"] for f in fx]), ("lon", "deg", [f["lon"] for f in fx]),
            ("GPS speed", "km/h", [None if f["spd"] is None else f["spd"] * 3.6 for f in fx]),
            ("heading", "deg", [f["hdg"] for f in fx]), ("altitude", "m", [f["alt"] for f in fx]), *track["channels"]]
    if track["laps"]:
        cols.append(("lap", "", track["laps"]))
    return [{"t": [f["t"] for f in fx], "cols": [c for c in cols if any(v is not None for v in c[2])]}]


# ---- writing VBO ------------------------------------------------------------------------------------------------------------------
def solid(t: list[float], v: list) -> list[float] | None:
    """A column without holes for formats that know no empty cell: short holes between two measurements on a straight line; None when
    more than a tenth is missing (then the column is better left out)."""
    known = [i for i, x in enumerate(v) if x is not None]
    if not known or len(known) < 0.9 * len(v):
        return None
    out, k = [], 0
    for i, x in enumerate(v):
        if x is None:
            while k + 1 < len(known) and known[k + 1] < i:
                k += 1
            a = known[k]
            b = known[k + 1] if k + 1 < len(known) else a
            x = v[a] if b == a or a > i else v[a] + (v[b] - v[a]) * (t[i] - t[a]) / (t[b] - t[a])
        out.append(float(x))
    return out


def write_vbo(fixes: list[dict], *, line: dict | None = None, comment: str = "") -> bytes:
    """fixes: {t: seconds since 1970, lat, lon, spd m/s, hdg, alt}."""
    fx = sorted((f for f in fixes if f.get("lat") is not None and f.get("lon") is not None), key=lambda f: f["t"])
    if len(fx) < 2:
        raise TrackError(_t("Er is geen route bewaard, dus er is niets om op te slaan."))
    t = [f["t"] for f in fx]
    cols: list[tuple[str, str, str, list[float]]] = []
    for key, head, name, fmt, factor in (("spd", "velocity kmh", "velocity", "{:07.3f}", 3.6), ("hdg", "heading", "heading", "{:06.2f}", 1.0),
                                         ("alt", "height", "height", "{:+09.2f}", 1.0)):
        v = solid(t, [f.get(key) for f in fx])
        if v is not None:
            cols.append((head, name, fmt, [x * factor for x in v]))
    first = datetime.fromtimestamp(t[0], timezone.utc)
    out = [f"File created on {first:%d/%m/%Y} @ {first:%H:%M:%S}", "", "[header]", "time", "latitude", "longitude", *[c[0] for c in cols], "",
           "[channel units]", "", "[comments]", "AutoCAN", *[x for x in [" ".join(comment.split())] if x], ""]
    if line and line.get("a") and line.get("b"):
        a, b = line["a"], line["b"]
        name = "".join(ch for ch in str(line.get("name") or "StartFinish") if ch.isprintable())[:60]
        out += ["[laptiming]", "Start   " + " ".join(f"{v:+.6f}" for v in (-a["lon"] * 60, a["lat"] * 60, -b["lon"] * 60, b["lat"] * 60))
                + f" \u00ac {name}", ""]
    out += ["[column names]", " ".join(["time", "lat", "long", *[c[1] for c in cols]]), "", "[data]"]
    for i, f in enumerate(fx):
        d = datetime.fromtimestamp(round(f["t"], 2), timezone.utc)
        out.append(" ".join([f"{d:%H%M%S}.{d.microsecond // 10000:02d}", f"{f['lat'] * 60:+012.5f}", f"{-f['lon'] * 60:+012.5f}",
                             *[c[2].format(c[3][i]) for c in cols]]))
    return ("\r\n".join(out) + "\r\n").encode("utf-8")
