"""Export center: pick what you want, get one zip with plain files (CSV/JSON/GPX/KML/ASC/...), a README and a manifest.

Everything an AutoCAN screen shows can be exported from here. The zip is built in a worker thread into <home>/exports/ (older
exports are cleaned up), never in memory. `excel: true` writes CSV the way Dutch/Belgian Excel opens it (semicolon, decimal comma).
Collaborators are injected (see ExportSources); a missing one makes that item "niet beschikbaar" instead of failing the export.

Privacy: GPS tracks and trips contain places and times; the README says so. Passwords/tokens of integrations are never included.
"""
from __future__ import annotations

import asyncio
import copy
import csv
import io
import json
import logging
import os
import re
import tempfile
import time
import zipfile
import dataclasses
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..session.errors import BadRequest, NotFound
from . import dtc_advice, gps as gps_mod, integrations, logfmt

log = logging.getLogger("autocan.extras.exporter")

MAX_RECORDING_BYTES = 400 * 1024 * 1024
MAX_TRIPS = 200
KEEP_EXPORTS = 20
KEEP_SECONDS = 24 * 3600
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,100}$")
LOG_FORMATS = list(logfmt.FORMATS)


@dataclass
class ExportSources:
    trips_list: Callable[[], list[dict]] | None = None
    trip_get: Callable[[str], dict] | None = None
    gps_track: Callable[[str], list[dict]] | None = None
    recordings_list: Callable[[], list[dict]] | None = None
    recording_path: Callable[[str], Path | None] | None = None
    scan_history: Callable[[], dict] | None = None
    vehicle: Callable[[], dict | None] | None = None
    dtc_list: Callable[[], dict] | None = None
    signals: Callable[[], dict] | None = None
    settings: Callable[[], dict] | None = None
    garage: Callable[[], dict] | None = None
    maintenance: Callable[[], list[dict]] | None = None
    alerts: Callable[[], dict] | None = None
    laps: Callable[[], dict] | None = None
    dyno: Callable[[], list[dict]] | None = None
    integrations: Callable[[], dict] | None = None
    bookmarks: Callable[[], list[dict]] | None = None
    report_html: Callable[[], str] | None = None
    make: Callable[[], str | None] | None = None
    coding_backups: Callable[[], list[dict]] | None = None          # metadata of the automatic coding backups
    coding_backup_get: Callable[[str], dict] | None = None          # one backup as a self-contained record (session.coding.backup_export)


def _csv_bytes(rows: list[dict], cols: list[str] | None = None, excel: bool = False) -> bytes:
    cols = cols or list(dict.fromkeys(k for r in rows for k in r))
    buf = io.StringIO(newline="")
    w = csv.writer(buf, delimiter=";" if excel else ",", lineterminator="\r\n")
    w.writerow(cols)
    for r in rows:
        out = []
        for c in cols:
            v = r.get(c)
            if v is None:
                out.append("")
            elif isinstance(v, bool):
                out.append("ja" if v else "nee")
            elif isinstance(v, float) and excel:
                out.append(repr(v).replace(".", ","))
            elif isinstance(v, (dict, list)):
                out.append(json.dumps(v, ensure_ascii=False))
            else:
                out.append(str(v))
        w.writerow(out)
    return ("﻿" if excel else "").encode("utf-8") + buf.getvalue().encode("utf-8")


def _json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, indent=1, default=str).encode("utf-8")


def _iso(t: Any) -> str | None:
    try:
        return datetime.fromtimestamp(float(t)).astimezone().isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


CATALOG: list[dict] = [
    {"id": "scans", "label_nl": "Scans en geschiedenis", "what_nl": "De laatste scan van de auto en de geschiedenis van eerdere scans (foutcodes, spanning).", "formats": ["json"]},
    {"id": "foutcodes", "label_nl": "Foutcodes met uitleg", "what_nl": "De opgeslagen foutcodes met uitleg en \"Kan ik rijden?\".", "formats": ["csv", "json"]},
    {"id": "ritten", "label_nl": "Ritten", "what_nl": "Je ritten: overzicht en alle metingen per rit, met route (GPX/KML) als die is opgenomen.", "formats": ["csv", "json", "gpx", "kml"], "privacy": "bevat tijden en eventueel plaatsen"},
    {"id": "opnames", "label_nl": "Opnames", "what_nl": "Opnames van het verkeer in de auto (CAN), desgewenst omgezet naar een formaat voor andere programma's.", "formats": ["origineel"] + LOG_FORMATS},
    {"id": "signalen", "label_nl": "Waarden nu", "what_nl": "Alle waarden zoals ze nu binnenkomen.", "formats": ["csv", "json", "influx"]},
    {"id": "rondetijden", "label_nl": "Rondetijden", "what_nl": "Je rondetijden per sessie.", "formats": ["csv", "json"]},
    {"id": "dyno", "label_nl": "Dyno-schattingen", "what_nl": "Je virtuele dyno-resultaten (schattingen).", "formats": ["csv", "json"]},
    {"id": "garage", "label_nl": "Garage en onderhoud", "what_nl": "Je auto's en onderhoudsherinneringen.", "formats": ["json", "csv"]},
    {"id": "markeringen", "label_nl": "Markeringen", "what_nl": "De momenten die je tijdens het rijden hebt gemarkeerd.", "formats": ["csv", "json"]},
    {"id": "instellingen", "label_nl": "Instellingen", "what_nl": "Instellingen, alarmen en koppelingen (zonder wachtwoorden).", "formats": ["json"]},
    {"id": "coding_backups", "label_nl": "Coding-backups", "what_nl": "De automatische backups van coderingsblokken (hele blok als hex), zodat je ze buiten AutoCAN en buiten je computer kunt bewaren en met een ander diagnoseprogramma kunt terugzetten.", "formats": ["json", "hex"], "privacy": "bevat het chassisnummer"},
    {"id": "rapport", "label_nl": "Rapport voor de garage", "what_nl": "Een afdrukbaar rapport van de auto.", "formats": ["html"]},
]
DEFAULT_FORMAT = {"opnames": "origineel"}


class Exporter:
    def __init__(self, home: Path, src: ExportSources, clock: Callable[[], float] = time.time, version: str = ""):
        self.dir = Path(home) / "exports"
        self.s = src
        self._clock = clock
        self._version = version

    # ---- catalog ---------------------------------------------------------------------------------------------------------
    def _count(self, item_id: str) -> tuple[bool, int | None]:
        s = self.s
        try:
            if item_id == "scans":
                return s.scan_history is not None or s.vehicle is not None, None
            if item_id == "foutcodes":
                return s.dtc_list is not None, len((s.dtc_list() or {}).get("dtcs") or []) if s.dtc_list else None
            if item_id == "ritten":
                n = len(s.trips_list()) if s.trips_list else 0
                return s.trips_list is not None and n > 0, n
            if item_id == "opnames":
                n = len(s.recordings_list()) if s.recordings_list else 0
                return s.recordings_list is not None and n > 0, n
            if item_id == "signalen":
                snap = (s.signals() if s.signals else None) or {}
                n = len(snap.get("values", snap) or {})
                return s.signals is not None and n > 0, n
            if item_id == "rondetijden":
                n = len((s.laps() or {}).get("sessions") or []) if s.laps else 0
                return s.laps is not None and n > 0, n
            if item_id == "dyno":
                n = len(s.dyno()) if s.dyno else 0
                return s.dyno is not None and n > 0, n
            if item_id == "garage":
                n = len((s.garage() or {}).get("cars") or []) if s.garage else 0
                return s.garage is not None, n
            if item_id == "markeringen":
                n = len(s.bookmarks()) if s.bookmarks else 0
                return s.bookmarks is not None and n > 0, n
            if item_id == "instellingen":
                return s.settings is not None, None
            if item_id == "coding_backups":
                n = len(s.coding_backups()) if s.coding_backups else 0
                return s.coding_backups is not None and s.coding_backup_get is not None and n > 0, n
            if item_id == "rapport":
                return s.report_html is not None, None
        except Exception:  # noqa: BLE001 - a broken source only makes its item unavailable
            log.exception("export-bron %s faalde", item_id)
        return False, None

    _LIGHT = ("vehicle", "dtc_list", "signals", "settings", "garage", "maintenance", "alerts", "laps", "dyno", "integrations", "bookmarks")

    def _frozen(self) -> "Exporter":
        """A copy whose in-memory sources were read NOW, on the caller's (event loop) thread. The slow, file-based sources (trips,
        recordings, history, report) stay lazy and are only read inside the worker thread."""
        fz = dataclasses.replace(self.s)
        for name in self._LIGHT:
            fn = getattr(self.s, name)
            if fn is None:
                continue
            try:
                val = copy.deepcopy(fn())
            except Exception:  # noqa: BLE001 - that item becomes unavailable, the rest still works
                log.exception("export-bron %s faalde", name)
                setattr(fz, name, None)
                continue
            setattr(fz, name, lambda v=val: v)
        return Exporter(self.dir.parent, fz, self._clock, self._version)

    async def catalog(self) -> dict:
        return await asyncio.to_thread(self._frozen()._catalog_sync)

    def _catalog_sync(self) -> dict:
        items = []
        for it in CATALOG:
            ok, n = self._count(it["id"])
            items.append({**it, "available": ok, "count": n, "default_format": DEFAULT_FORMAT.get(it["id"], it["formats"][0])})
        return {"items": items, "log_formats": logfmt.catalog(),
                "excel_note_nl": "Kies 'Excel (NL/BE)' om CSV te krijgen met puntkomma's en decimale komma's, zoals Excel in België het verwacht."}

    # ---- building --------------------------------------------------------------------------------------------------------
    async def export(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise BadRequest("Verwacht een JSON-object.")
        what = body.get("what")
        if not isinstance(what, list) or not what or not all(isinstance(w, str) for w in what):
            raise BadRequest("Kies wat je wilt exporteren (een lijst, bv. [\"ritten\", \"foutcodes\"]).")
        known = {c["id"]: c for c in CATALOG}
        for w in what:
            if w not in known:
                raise BadRequest(f"Onbekend onderdeel '{w}'. Kies uit: {', '.join(known)}.")
        fmt = body.get("format")
        formats: dict[str, str] = {}
        for w in dict.fromkeys(what):
            f = (fmt.get(w) if isinstance(fmt, dict) else fmt) or DEFAULT_FORMAT.get(w) or known[w]["formats"][0]
            if f not in known[w]["formats"]:
                if isinstance(fmt, str):
                    f = DEFAULT_FORMAT.get(w) or known[w]["formats"][0]          # one global format: items that lack it use their default
                else:
                    raise BadRequest(f"'{w}' kan niet als {f}. Kies uit: {', '.join(known[w]['formats'])}.")
            formats[w] = f
        excel = body.get("excel") is True
        opts = {"trip_ids": body.get("trip_ids"), "recordings": body.get("recordings"), "excel": excel}
        for k in ("trip_ids", "recordings"):
            if opts[k] is not None and (not isinstance(opts[k], list) or not all(isinstance(x, str) for x in opts[k]) or len(opts[k]) > 500):
                raise BadRequest(f"'{k}' moet een lijst met namen zijn.")
        stamp = datetime.fromtimestamp(self._clock()).strftime("%Y%m%d-%H%M%S")
        self.dir.mkdir(parents=True, exist_ok=True)
        self._cleanup()
        name = f"autocan-export-{stamp}.zip"
        n = 1
        while (self.dir / name).exists():
            n += 1
            name = f"autocan-export-{stamp}-{n}.zip"
        manifest = await asyncio.to_thread(self._frozen()._build, self.dir / name, formats, opts)
        path = self.dir / name
        return {"file": name, "bytes": path.stat().st_size, "download": f"/api/export/file/{name}", **manifest}

    def _cleanup(self) -> None:
        try:
            files = sorted((p for p in self.dir.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime)
        except OSError:
            return
        now = self._clock()
        for p in files:
            try:
                if now - p.stat().st_mtime > KEEP_SECONDS:
                    p.unlink()
            except OSError:
                pass
        try:
            files = sorted((p for p in self.dir.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime)
            for p in files[:-KEEP_EXPORTS]:
                p.unlink()
        except OSError:
            pass

    def _build(self, path: Path, formats: dict[str, str], opts: dict) -> dict:
        items: list[dict] = []
        tmp = path.with_name(path.name + ".part")
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                for w, f in formats.items():
                    entry = {"id": w, "format": f, "files": [], "warnings": []}
                    try:
                        getattr(self, f"_x_{w}")(zf, f, opts, entry)
                    except (BadRequest, NotFound) as e:
                        entry["warnings"].append(str(e))
                    except Exception as e:  # noqa: BLE001 - one broken item must not lose the rest of the export
                        log.exception("export van %s faalde", w)
                        entry["warnings"].append(f"Dit onderdeel kon niet gemaakt worden ({type(e).__name__}).")
                    items.append(entry)
                now = self._clock()
                manifest = {"app": "AutoCAN", "version": self._version, "created": _iso(now), "items": items}
                zf.writestr("manifest.json", _json_bytes(manifest))
                zf.writestr("LEESMIJ.txt", self._readme(items, now).encode("utf-8"))
            os.replace(tmp, path)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        return {"items": items, "created": _iso(self._clock()),
                "text_nl": f"{sum(len(i['files']) for i in items)} bestand(en) in de zip."}

    def _readme(self, items: list[dict], now: float) -> str:
        lines = [f"AutoCAN-export van {_iso(now)}", "", "Wat zit erin:"]
        for i in items:
            lines.append(f"- {i['id']} ({i['format']}): {len(i['files'])} bestand(en)" + ("; let op: " + " ".join(i["warnings"]) if i["warnings"] else ""))
        lines += ["", "Let op: ritten, routes (GPX/KML) en opnames bevatten tijden en mogelijk plaatsen. Deel dit bestand alleen met mensen die dat mogen zien.",
                  "Wachtwoorden en tokens van koppelingen zitten er nooit in. Coding-backups bevatten het chassisnummer van je auto.",
                  "Niets hiervan is ooit op een echte auto gecontroleerd door de makers van AutoCAN; schattingen (dyno, brandstofverbruik) zijn schattingen."]
        lines += ["", "Open gegevens van derden die AutoCAN gebruikt om namen, formules en uitleg te geven (bronvermelding):"]
        try:
            from ..vehicles.attribution import SOURCES
            for src in SOURCES:
                lines.append(f"- {src['name']}: {src['url']} (licentie {src['license']}, {src['license_url']}). {src['credit']}.")
            lines.append("De OBDb-gegevens zijn CC-BY-SA-4.0: wat je ervan afleidt en deelt, moet onder dezelfde licentie.")
        except Exception:  # noqa: BLE001 - the export itself never fails over the credits text
            lines.append("- OBDb (CC-BY-SA-4.0): https://github.com/OBDb; opendbc (MIT): https://github.com/commaai/opendbc; OBDex (CC0), Wal33D (MIT).")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _add(zf: zipfile.ZipFile, entry: dict, arcname: str, data: bytes) -> None:
        zf.writestr(arcname, data)
        entry["files"].append(arcname)

    # ---- items -----------------------------------------------------------------------------------------------------------
    def _x_scans(self, zf, f, o, e):
        if self.s.vehicle is None and self.s.scan_history is None:
            raise NotFound("Scans zijn niet beschikbaar.")
        if self.s.vehicle:
            self._add(zf, e, "scans/laatste-scan.json", _json_bytes(self.s.vehicle()))
        if self.s.scan_history:
            self._add(zf, e, "scans/geschiedenis.json", _json_bytes(self.s.scan_history()))

    def _x_foutcodes(self, zf, f, o, e):
        if self.s.dtc_list is None:
            raise NotFound("Foutcodes zijn niet beschikbaar.")
        dtcs = (self.s.dtc_list() or {}).get("dtcs") or []
        codes = [d.get("code") for d in dtcs if isinstance(d, dict) and d.get("code")]
        make = self.s.make() if self.s.make else None
        rows = []
        for d in dtcs:
            code = d.get("code") if isinstance(d, dict) else None
            if not code:
                continue
            try:
                a = dtc_advice.advice(code, codes, make)
                adv = {"kan_ik_rijden": a["drive"], "waarom": a["why"], "eerste_controles": " | ".join(a["first_checks"])}
            except BadRequest:
                adv = {}
            rows.append({"code": code, "titel": d.get("title_nl") or d.get("title"), "ernst": d.get("severity"), "module": d.get("ecu") or d.get("ecu_name"),
                         "soort": d.get("kind") or d.get("status"), **adv})
        if not rows:
            e["warnings"].append("Er zijn geen foutcodes opgeslagen.")
        if f == "json":
            self._add(zf, e, "foutcodes/foutcodes.json", _json_bytes({"codes": rows, "ruw": dtcs}))
        else:
            self._add(zf, e, "foutcodes/foutcodes.csv", _csv_bytes(rows, excel=o["excel"]))

    def _x_ritten(self, zf, f, o, e):
        if self.s.trips_list is None or self.s.trip_get is None:
            raise NotFound("Ritten zijn niet beschikbaar.")
        metas = self.s.trips_list()
        ids = [m.get("id") for m in metas if isinstance(m, dict) and m.get("id")]
        if o["trip_ids"]:
            ids = [i for i in ids if i in set(o["trip_ids"])]
        ids = ids[:MAX_TRIPS]
        if not ids:
            raise NotFound("Er zijn geen ritten om te exporteren.")
        if f == "csv":
            rows = []
            for m in metas:
                if m.get("id") in ids:
                    s = m.get("summary") or {}
                    rows.append({"id": m["id"], "start": _iso(m.get("started")), "einde": _iso(m.get("ended")), "afstand_km": s.get("distance_km"),
                                 "duur_s": s.get("duration_s"), "gem_kmh": s.get("avg_speed_kmh"), "max_kmh": s.get("max_speed_kmh"),
                                 "max_toeren": s.get("max_rpm"), "score": (s.get("score") or {}).get("total") if isinstance(s.get("score"), dict) else s.get("score"),
                                 "brandstof_l_schatting": (s.get("fuel") or {}).get("liters") if isinstance(s.get("fuel"), dict) else None})
            self._add(zf, e, "ritten/overzicht.csv", _csv_bytes(rows, excel=o["excel"]))
        for tid in ids:
            trip = self.s.trip_get(tid)
            if f == "csv":
                samples = trip.get("samples") or []
                cols = ["t", "v", "n", "ct", "ld", "p", "b", "g", "l", "fh", "u", "k", "a"]
                head = {"t": "tijd_s", "v": "snelheid_kmh", "n": "toeren", "ct": "koelvloeistof_c", "ld": "motorbelasting_pct", "p": "gas_pct",
                        "b": "boost_kpa", "g": "versnelling", "l": "l_per_100km", "fh": "l_per_uur", "u": "volt", "k": "klop_indicatie", "a": "versnelling_ms2"}
                rows = [{head[c]: s.get(c) for c in cols} for s in samples]
                self._add(zf, e, f"ritten/{tid}.csv", _csv_bytes(rows, list(head.values()), o["excel"]))
            elif f == "json":
                self._add(zf, e, f"ritten/{tid}.json", _json_bytes(trip))
            else:
                fixes = self.s.gps_track(tid) if self.s.gps_track else []
                if not fixes:
                    e["warnings"].append(f"Rit {tid}: geen GPS-punten bewaard, dus geen route.")
                    continue
                data = gps_mod.to_gpx(fixes, trip, f"AutoCAN-rit {tid}") if f == "gpx" else gps_mod.to_kml(fixes, trip, f"AutoCAN-rit {tid}")
                self._add(zf, e, f"ritten/{tid}.{f}", data.encode("utf-8"))

    def _x_opnames(self, zf, f, o, e):
        if self.s.recordings_list is None or self.s.recording_path is None:
            raise NotFound("Opnames zijn niet beschikbaar.")
        names = [r["name"] for r in self.s.recordings_list() if isinstance(r, dict) and r.get("name")]
        if o["recordings"]:
            names = [n for n in names if n in set(o["recordings"])]
        if not names:
            raise NotFound("Er zijn geen opnames om te exporteren.")
        paths = []
        for n in names:
            p = self.s.recording_path(n)
            if p is not None and Path(p).is_file():
                paths.append((n, Path(p)))
        total = sum(p.stat().st_size for _, p in paths)
        if total > MAX_RECORDING_BYTES:
            raise BadRequest(f"Deze opnames zijn samen {total // (1024 * 1024)} MB; kies er minder (maximaal {MAX_RECORDING_BYTES // (1024 * 1024)} MB per export).")
        with tempfile.TemporaryDirectory(prefix="autocan-conv-") as td:
            for n, p in paths:
                stem = p.stem
                if f == "origineel":
                    zf.write(p, f"opnames/{n}")
                    e["files"].append(f"opnames/{n}")
                    continue
                out = Path(td) / f"{stem}.{logfmt.FORMATS[f]['ext']}"
                try:
                    res = logfmt.convert(p, out, f)
                except BadRequest as ex:
                    e["warnings"].append(f"{n}: {ex}")
                    continue
                zf.write(out, f"opnames/{out.name}")
                e["files"].append(f"opnames/{out.name}")
                e["warnings"].extend(f"{n}: {w}" for w in res["warnings"])
                out.unlink(missing_ok=True)

    def _x_signalen(self, zf, f, o, e):
        if self.s.signals is None:
            raise NotFound("Waarden zijn niet beschikbaar.")
        snap = self.s.signals() or {}
        vals = snap.get("values", snap)
        if not vals:
            raise NotFound("Er zijn nu geen waarden binnen.")
        rows = [{"sleutel": k, "naam": v.get("label"), "waarde": v.get("v"), "eenheid": v.get("u"), "bron": v.get("src"), "tijd": _iso(v.get("t"))} for k, v in sorted(vals.items())]
        if f == "json":
            self._add(zf, e, "waarden/waarden.json", _json_bytes(vals))
        elif f == "influx":
            t = max((v.get("t") or 0) for v in vals.values()) or self._clock()
            line = integrations.line_protocol({k: v["v"] for k, v in vals.items() if isinstance(v.get("v"), (int, float, str))}, None, "autocan", t)
            self._add(zf, e, "waarden/waarden.lp", ((line or "") + "\n").encode("utf-8"))
        else:
            self._add(zf, e, "waarden/waarden.csv", _csv_bytes(rows, excel=o["excel"]))

    def _x_rondetijden(self, zf, f, o, e):
        if self.s.laps is None:
            raise NotFound("Rondetijden zijn niet beschikbaar.")
        st = self.s.laps() or {}
        sessions = st.get("sessions") or []
        if not sessions:
            raise NotFound("Er zijn nog geen rondetijden.")
        if f == "json":
            self._add(zf, e, "rondetijden/rondetijden.json", _json_bytes(st))
        else:
            self._add(zf, e, "rondetijden/sessies.csv", _csv_bytes(sessions, excel=o["excel"]))

    def _x_dyno(self, zf, f, o, e):
        if self.s.dyno is None:
            raise NotFound("Dyno-resultaten zijn niet beschikbaar.")
        res = self.s.dyno()
        if not res:
            raise NotFound("Er zijn nog geen dyno-resultaten.")
        if f == "json":
            self._add(zf, e, "dyno/dyno.json", _json_bytes(res))
        else:
            rows = [{"id": r.get("id"), "tijd": _iso(r.get("t")), "vermogen_kw_schatting": (r.get("peak") or {}).get("kw"),
                     "pk_schatting": (r.get("peak") or {}).get("pk"), "bij_toeren": (r.get("peak") or {}).get("rpm"),
                     "koppel_nm_schatting": (r.get("peak") or {}).get("nm"), "kwaliteit": r.get("quality"),
                     "gewicht_kg": (r.get("params") or {}).get("weight_kg"), "opmerking": "schatting, geen meting"} for r in res]
            self._add(zf, e, "dyno/dyno.csv", _csv_bytes(rows, excel=o["excel"]))

    def _x_garage(self, zf, f, o, e):
        g = self.s.garage() if self.s.garage else None
        m = self.s.maintenance() if self.s.maintenance else []
        if g is None:
            raise NotFound("De garage is niet beschikbaar.")
        if f == "json":
            self._add(zf, e, "garage/garage.json", _json_bytes({"garage": g, "onderhoud": m}))
        else:
            self._add(zf, e, "garage/autos.csv", _csv_bytes(g.get("cars") or [], excel=o["excel"]))
            self._add(zf, e, "garage/onderhoud.csv", _csv_bytes([{k: v for k, v in i.items() if k != "history"} for i in m], excel=o["excel"]))

    def _x_markeringen(self, zf, f, o, e):
        if self.s.bookmarks is None:
            raise NotFound("Markeringen zijn niet beschikbaar.")
        b = self.s.bookmarks()
        if not b:
            raise NotFound("Er zijn nog geen markeringen.")
        if f == "json":
            self._add(zf, e, "markeringen/markeringen.json", _json_bytes(b))
        else:
            self._add(zf, e, "markeringen/markeringen.csv", _csv_bytes([{"tijd": _iso(x.get("t")), "notitie": x.get("note"), "rit": x.get("trip_id"), **(x.get("values") or {})} for x in b], excel=o["excel"]))

    def _x_instellingen(self, zf, f, o, e):
        out: dict[str, Any] = {}
        if self.s.settings:
            st = dict(self.s.settings())
            for k in list(st):
                if re.search(r"key|token|secret|pass", k, re.I):
                    st.pop(k)
            out["instellingen"] = st
        if self.s.alerts:
            out["alarmen"] = {k: v for k, v in (self.s.alerts() or {}).items() if k in ("enabled", "sound", "rules")}
        if self.s.integrations:
            cfg = (self.s.integrations() or {}).get("config") or {}
            out["koppelingen"] = cfg
        if not out:
            raise NotFound("Instellingen zijn niet beschikbaar.")
        self._add(zf, e, "instellingen/instellingen.json", _json_bytes(out))

    def _x_coding_backups(self, zf, f, o, e):
        if self.s.coding_backups is None or self.s.coding_backup_get is None:
            raise NotFound("Coding-backups zijn niet beschikbaar.")
        metas = self.s.coding_backups()
        if not metas:
            raise NotFound("Er zijn nog geen coding-backups.")
        for m in metas:
            try:
                rec = self.s.coding_backup_get(m["id"])
            except Exception as ex:  # noqa: BLE001 - one damaged backup is reported, the rest still goes in
                e["warnings"].append(f"Back-up {m.get('id')} werd overgeslagen: {ex}")
                continue
            base = re.sub(r"[^A-Za-z0-9_.\-]+", "_", str(rec.get("id") or m["id"]))
            if f == "hex":
                self._add(zf, e, f"coding-backups/{base}.hex.txt",
                          (f"# module {(rec.get('ecu') or {}).get('name') or 'onbekend'}, DID {rec.get('did_hex')}, {rec.get('length')} bytes, "
                           f"sha256 {rec.get('sha256')}\n# {rec.get('restore_hint_nl')}\n{rec.get('hex')}\n").encode("utf-8"))
            else:
                self._add(zf, e, f"coding-backups/{base}.json", _json_bytes(rec))
        if not e["files"]:
            raise NotFound("Geen enkele coding-backup was leesbaar.")

    def _x_rapport(self, zf, f, o, e):
        if self.s.report_html is None:
            raise NotFound("Het rapport is niet beschikbaar.")
        self._add(zf, e, "rapport/rapport.html", self.s.report_html().encode("utf-8"))

    # ---- files ---------------------------------------------------------------------------------------------------------------
    def file_path(self, name: str) -> Path:
        if not isinstance(name, str) or not NAME_RE.match(name) or ".." in name:
            raise BadRequest("Ongeldige bestandsnaam.")
        p = (self.dir / name).resolve()
        if p.parent != self.dir.resolve() or not p.is_file():
            raise NotFound("Dit bestand bestaat niet (meer). Exports worden na een dag opgeruimd.")
        return p
