"""GPS from the browser (phone or laptop) into trips, plus GPX and KML export.

The browser's Geolocation API (`coords.latitude/longitude/accuracy/altitude/heading/speed`, `timestamp` in ms; MDN "GeolocationCoordinates")
is posted to `POST /api/gps`. Fixes are kept in memory (last 10 minutes) and, while a trip is being recorded, appended to
<home>/gps/<trip id>.jsonl. Without a running trip nothing about the position is written to disk. The position is never put on the
SignalBus (so scripts/integrations cannot pick it up by accident): only `gps.snelheid` (km/h), `gps.nauwkeurigheid` (m) and
`gps.richting` (graden) are, and only when the device gave them. Unknown stays unknown: no value, no fake zero.

Exports: GPX 1.1 (topografix.com/GPX/1/1; times in UTC, `ele` only when known, trip data as namespaced `extensions`) and KML 2.2
(a LineString for every viewer plus a `gx:Track` with times for Google Earth; developers.google.com/kml/documentation/kmlreference).
"""
from __future__ import annotations

import json
import logging
import math
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape

from ..session.errors import BadRequest, NotFound
from ..session.signals import SignalBus
from .common import num

log = logging.getLogger("autocan.extras.gps")

MAX_ACCURACY_M = 200.0        # worse than this is not stored (a cell-tower fix is not a track point)
MAX_CLOCK_SKEW_S = 600.0
MIN_DT = 0.2
RING = 600
MAX_POINTS_PER_TRIP = 200_000
NS_AC = "https://autocan.local/gpx/1"


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_ms(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def haversine_m(a: dict, b: dict) -> float:
    r = 6371000.0
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dp, dl = p2 - p1, math.radians(b["lon"] - a["lon"])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


def clean_fix(body: dict, now: float) -> dict:
    """Validated fix {t, lat, lon, acc, spd (m/s), hdg, alt}. Raises BadRequest with a Dutch reason."""
    if not isinstance(body, dict):
        raise BadRequest("Verwacht een JSON-object met lat en lon.")
    lat = num(body.get("lat"), "De breedtegraad (lat)", -90, 90, required=True)
    lon = num(body.get("lon"), "De lengtegraad (lon)", -180, 180, required=True)
    t = body.get("t")
    if t is None and body.get("t_ms") is not None:
        t = num(body.get("t_ms"), "De tijd (t_ms)", 0, 4e12, required=True) / 1000.0
    t = now if t is None else num(t, "De tijd (t)", 0, 4e9, required=True)
    if abs(t - now) > MAX_CLOCK_SKEW_S:
        raise BadRequest("De klok van het toestel wijkt meer dan 10 minuten af van die van AutoCAN: de positie wordt niet gebruikt.")
    return {"t": float(t), "lat": float(lat), "lon": float(lon),
            "acc": num(body.get("accuracy_m", body.get("acc")), "De nauwkeurigheid", 0, 1e6),
            "spd": num(body.get("speed_ms", body.get("spd")), "De snelheid", 0, 150),
            "hdg": num(body.get("heading", body.get("hdg")), "De richting", 0, 360),
            "alt": num(body.get("altitude_m", body.get("alt")), "De hoogte", -1000, 20000)}


class GpsTracker:
    def __init__(self, home: Path, bus: SignalBus | None, trip_status: Callable[[], dict] | None = None,
                 clock: Callable[[], float] = time.time):
        self.dir = Path(home) / "gps"
        self._bus = bus
        self._trip = trip_status or (lambda: {"running": False})
        self._clock = clock
        self.ring: deque[dict] = deque(maxlen=RING)
        self.listeners: list[Callable[[dict], None]] = []
        self._count: dict[str, int] = {}
        self.rejected = 0

    def latest(self) -> dict | None:
        return dict(self.ring[-1]) if self.ring else None

    def status(self) -> dict:
        last = self.latest()
        now = self._clock()
        age = round(now - last["t"], 1) if last else None
        return {"has_fix": last is not None, "age_s": age, "fresh": age is not None and age < 10, "accuracy_m": (last or {}).get("acc"),
                "rejected": self.rejected,
                "privacy_nl": ("De positie wordt alleen bewaard terwijl een rit wordt opgenomen, op deze computer. Ze wordt nooit "
                               "naar de OBD-poort of naar internet gestuurd (tenzij je zelf een koppeling aanzet)."),
                "limit_nl": "Een telefoon geeft meestal ongeveer één positie per seconde (hangt van het toestel af)."}

    def add_fix(self, body: dict) -> dict:
        now = self._clock()
        try:
            fix = clean_fix(body, now)
        except BadRequest:
            self.rejected += 1
            raise
        if fix["acc"] is not None and fix["acc"] > MAX_ACCURACY_M:
            self.rejected += 1
            return {"accepted": False, "stored": False, "reason_nl": f"Te onnauwkeurig ({fix['acc']:.0f} m): wacht op een beter GPS-signaal."}
        if self.ring and fix["t"] - self.ring[-1]["t"] < MIN_DT:
            return {"accepted": True, "stored": False, "reason_nl": "Te kort na de vorige positie; overgeslagen."}
        if self.ring and fix["t"] < self.ring[-1]["t"]:
            self.rejected += 1
            return {"accepted": False, "stored": False, "reason_nl": "Deze positie is ouder dan de vorige; overgeslagen."}
        self.ring.append(fix)
        if self._bus is not None:
            if fix["spd"] is not None:
                self._bus.publish("gps.snelheid", round(fix["spd"] * 3.6, 1), "km/u", "gps", "GPS-snelheid", fix["t"])
            if fix["acc"] is not None:
                self._bus.publish("gps.nauwkeurigheid", round(fix["acc"], 1), "m", "gps", "GPS-nauwkeurigheid", fix["t"])
            if fix["hdg"] is not None:
                self._bus.publish("gps.richting", round(fix["hdg"], 0), "°", "gps", "GPS-richting", fix["t"])
        trip_id = None
        stored = False
        try:
            st = self._trip() or {}
            trip_id = st.get("id") if st.get("running") else None
        except Exception:  # noqa: BLE001
            log.exception("rit-status lezen faalde")
        if trip_id:
            stored = self._append(trip_id, fix)
        for fn in list(self.listeners):
            try:
                fn(fix)
            except Exception:  # noqa: BLE001 - the lap timer must not break the position feed
                log.exception("GPS-luisteraar faalde")
        return {"accepted": True, "stored": stored, "trip_id": trip_id}

    def _path(self, trip_id: str) -> Path:
        if not isinstance(trip_id, str) or not trip_id.replace("-", "").isdigit():
            raise BadRequest("Ongeldige rit-id.")
        return self.dir / f"{trip_id}.jsonl"

    def _append(self, trip_id: str, fix: dict) -> bool:
        n = self._count.get(trip_id, 0)
        if n >= MAX_POINTS_PER_TRIP:
            return False
        try:
            path = self._path(trip_id)
        except BadRequest:
            log.warning("onverwachte rit-id; GPS-punt niet bewaard")
            return False
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({k: v for k, v in fix.items() if v is not None}, separators=(",", ":")) + "\n")
            self._count[trip_id] = n + 1
            return True
        except OSError as e:
            log.error("GPS-punt bewaren mislukt: %s", e)
            return False

    def track(self, trip_id: str) -> list[dict]:
        p = self._path(trip_id)
        out: list[dict] = []
        try:
            with open(p, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        o = json.loads(line)
                        if isinstance(o, dict) and "lat" in o and "lon" in o and "t" in o:
                            out.append({"acc": None, "spd": None, "hdg": None, "alt": None, **o})
                    except ValueError:
                        continue
        except FileNotFoundError:
            return []
        except OSError as e:
            log.error("GPS-bestand onleesbaar: %s", e)
            return []
        return out

    def has_track(self, trip_id: str) -> bool:
        try:
            return self._path(trip_id).exists()
        except BadRequest:
            return False

    def delete_track(self, trip_id: str) -> None:
        try:
            self._path(trip_id).unlink(missing_ok=True)
        except OSError as e:
            log.error("GPS-bestand wissen mislukt: %s", e)
        self._count.pop(trip_id, None)


# ---- export ---------------------------------------------------------------------------------------------------------------
def _join(fixes: list[dict], trip: dict | None) -> list[dict]:
    """Attach the nearest trip sample (<= 1.5 s away) to each fix: obd speed, rpm."""
    samples = (trip or {}).get("samples") or []
    t0 = (trip or {}).get("started")
    if not samples or t0 is None:
        return [{**f, "obd": None} for f in fixes]
    out, j = [], 0
    for f in fixes:
        rel = f["t"] - t0
        while j + 1 < len(samples) and abs(samples[j + 1]["t"] - rel) <= abs(samples[j]["t"] - rel):
            j += 1
        s = samples[j]
        out.append({**f, "obd": s if abs(s["t"] - rel) <= 1.5 else None})
    return out


def _need(fixes: list[dict]) -> None:
    if not fixes:
        raise NotFound("Voor deze rit zijn geen GPS-punten bewaard. Open AutoCAN op je telefoon met positie-toegang tijdens de rit.")


def to_gpx(fixes: list[dict], trip: dict | None = None, name: str = "AutoCAN-rit") -> str:
    _need(fixes)
    pts = []
    for f in _join(fixes, trip):
        parts = [f'<trkpt lat="{f["lat"]:.7f}" lon="{f["lon"]:.7f}">']
        if f.get("alt") is not None:
            parts.append(f"<ele>{f['alt']:.1f}</ele>")
        parts.append(f"<time>{_iso_ms(f['t'])}</time>")
        ext = []
        if f.get("spd") is not None:
            ext.append(f"<ac:gps_speed_ms>{f['spd']:.2f}</ac:gps_speed_ms>")
        if f.get("acc") is not None:
            ext.append(f"<ac:accuracy_m>{f['acc']:.1f}</ac:accuracy_m>")
        o = f.get("obd") or {}
        if o.get("v") is not None:
            ext.append(f"<ac:obd_speed_kmh>{o['v']}</ac:obd_speed_kmh>")
        if o.get("n") is not None:
            ext.append(f"<ac:rpm>{o['n']}</ac:rpm>")
        if ext:
            parts.append("<extensions>" + "".join(ext) + "</extensions>")
        parts.append("</trkpt>")
        pts.append("".join(parts))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<gpx version="1.1" creator="AutoCAN" xmlns="http://www.topografix.com/GPX/1/1" xmlns:ac="{NS_AC}">\n'
            f"<metadata><name>{escape(name)}</name><time>{_iso(fixes[0]['t'])}</time></metadata>\n"
            f"<trk><name>{escape(name)}</name><trkseg>\n" + "\n".join(pts) + "\n</trkseg></trk>\n</gpx>\n")


def to_kml(fixes: list[dict], trip: dict | None = None, name: str = "AutoCAN-rit") -> str:
    _need(fixes)

    def c(f: dict) -> str:
        return f"{f['lon']:.7f},{f['lat']:.7f}" + (f",{f['alt']:.1f}" if f.get("alt") is not None else "")

    when = "".join(f"<when>{_iso_ms(f['t'])}</when>" for f in fixes)
    coord = "".join(f"<gx:coord>{f['lon']:.7f} {f['lat']:.7f}" + (f" {f['alt']:.1f}" if f.get("alt") is not None else "")
                    + "</gx:coord>" for f in fixes)
    s = (trip or {}).get("summary") or {}
    desc = ""
    if s.get("distance_km") is not None:
        desc = f"<description>{escape('Afstand volgens de auto: %s km' % s['distance_km'])}</description>"
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:gx="http://www.google.com/kml/ext/2.2">\n<Document>\n'
            f"<name>{escape(name)}</name>\n"
            f"<Placemark><name>{escape(name)}</name>{desc}<LineString><tessellate>1</tessellate><coordinates>"
            + " ".join(c(f) for f in fixes) + "</coordinates></LineString></Placemark>\n"
            f"<Placemark><name>{escape(name)} (met tijd)</name><gx:Track>{when}{coord}</gx:Track></Placemark>\n"
            f"<Placemark><name>Start</name><Point><coordinates>{c(fixes[0])}</coordinates></Point></Placemark>\n"
            f"<Placemark><name>Einde</name><Point><coordinates>{c(fixes[-1])}</coordinates></Point></Placemark>\n"
            "</Document>\n</kml>\n")


def track_summary(fixes: list[dict]) -> dict:
    if len(fixes) < 2:
        return {"points": len(fixes), "distance_km": None}
    d = sum(haversine_m(a, b) for a, b in zip(fixes, fixes[1:]) if b["t"] - a["t"] < 30)
    return {"points": len(fixes), "distance_km": round(d / 1000, 2), "duration_s": round(fixes[-1]["t"] - fixes[0]["t"], 1)}


# ---- route for drawing ----------------------------------------------------------------------------------------------------
MAX_ROUTE_POINTS = 1200      # a phone draws this many points of an SVG line without stalling


def thin(items: list, n: int = MAX_ROUTE_POINTS) -> list:
    """At most `n` items, evenly spread, always keeping the first and the last."""
    if n < 2 or len(items) <= n:
        return list(items)
    step = (len(items) - 1) / (n - 1)
    return [items[round(i * step)] for i in range(n)]


def route_json(fixes: list[dict], trip: dict | None = None, t0: float | None = None, max_points: int = MAX_ROUTE_POINTS) -> dict:
    """The shape of a drive for the screen: `points` = [lat, lon, seconds since the start, km/h | None].

    Speed comes from the GPS (when the device gave it) or else from the car's own speed at the same moment (trip samples within 1.5 s);
    `speed_source` says which. A point whose speed is not known has None: the line is then drawn plain there, never with a made-up colour.
    """
    if not fixes:
        return {"points": [], "count": 0, "distance_km": None, "speed_source": None, "min_kmh": None, "max_kmh": None,
                "note_nl": "Voor deze rit zijn geen GPS-punten bewaard. Zet “Plaats meegeven” aan tijdens een rit, in een beveiligde browser."}
    base = t0 if t0 is not None else ((trip or {}).get("started") if (trip or {}).get("started") is not None else fixes[0]["t"])
    n_gps = n_obd = 0
    pts = []
    for f in _join(fixes, trip):
        kmh = None
        if f.get("spd") is not None:
            kmh, n_gps = f["spd"] * 3.6, n_gps + 1
        elif (f.get("obd") or {}).get("v") is not None:
            kmh, n_obd = float(f["obd"]["v"]), n_obd + 1
        pts.append([round(f["lat"], 6), round(f["lon"], 6), round(f["t"] - base, 1), None if kmh is None else round(kmh, 1)])
    known = [p[3] for p in pts if p[3] is not None]
    summ = track_summary(fixes)
    return {"points": thin(pts, max_points), "count": len(pts), "distance_km": summ.get("distance_km"),
            "speed_source": None if not known else ("gps" if not n_obd else "auto" if not n_gps else "gemengd"),
            "min_kmh": min(known) if known else None, "max_kmh": max(known) if known else None,
            "note_nl": _route_note(n_gps, n_obd)}


def _route_note(n_gps: int, n_obd: int) -> str:
    base = "Alleen de vorm van de route, geen kaart. Noord is boven."
    if not n_gps and not n_obd:
        return base + " De snelheid is niet bekend: de lijn is effen."
    src = "volgens het GPS van dit toestel" if not n_obd else "volgens de auto" if not n_gps else "volgens GPS en auto door elkaar"
    return f"{base} De kleur van de lijn is de snelheid, {src}."
