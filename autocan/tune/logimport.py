"""Import a datalog from another logger (CSV) into the AutoCAN log format, so health/query/compare work on it (docs/V4.md v4.1).

How a column is recognised
* The header name is normalised (lowercase, unit in "(...)" or "[...]" split off, separators to spaces) and looked up in a
  list of common NL/EN/DE names per AutoCAN column. These name lists are AutoCAN's own matching help, not a claim about the
  exact format of any particular logger.
* The unit comes from the header (or from `units` given by the caller). Only exact physical conversions are done (psi, bar,
  mbar/hPa -> kPa; degF, K -> degC; mph -> km/h; kg/h -> g/s; ms -> s). A value whose unit is unknown, or that has no unit
  where the unit matters (pressure, temperature, speed), is NOT mapped to a standard column: it is kept as an extra column
  with its own name, and the report says why. AFR is never turned into lambda (that needs the fuel's stoichiometric ratio).
* `mapping` overrides the automatic choice per header: a column name, or "" to leave the header out.
Nothing is guessed silently: every decision is in the returned report. Nothing here has been tested with real logger files.
"""
from __future__ import annotations

from ..i18n import t as _t
import csv
import hashlib
import io
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .datalog import (COLUMN_KEYS, COLUMN_LABELS, COLUMN_UNITS, EXTRA_COL_RE, LOG_ID_RE, MAX_ROWS, DatalogError,
                      _fmt, _slug, _write_json_atomic, logs_dir)

MAX_IMPORT_BYTES = 8 * 1024 * 1024
MAX_IMPORT_COLUMNS = 60
MAX_EXTRA_COLUMNS = 40
DECIMALS = 7                          # a position in degrees needs them: the fourth decimal is ten metres

# AutoCAN column -> normalised header names (unit removed). Matching help only.
SYNONYMS: dict[str, tuple[str, ...]] = {
    "rpm": ("rpm", "engine rpm", "engine speed", "toerental", "motortoerental", "drehzahl", "motordrehzahl", "n mot"),
    "speed": ("speed", "vehicle speed", "snelheid", "voertuigsnelheid", "geschwindigkeit", "fahrzeuggeschwindigkeit"),
    "load": ("load", "engine load", "calculated load", "calculated engine load", "motorbelasting", "belasting",
             "motorlast"),
    "map": ("map", "manifold absolute pressure", "intake manifold pressure", "intake manifold absolute pressure",
            "inlaatdruk", "saugrohrdruck"),
    "boost": ("boost", "boost pressure", "turbo boost", "turbodruk", "laaddruk", "ladedruck"),
    "baro": ("baro", "barometric pressure", "luchtdruk", "ambient pressure", "umgebungsdruck"),
    "iat": ("iat", "intake air temperature", "intake air temp", "intake temp", "inlaattemperatuur",
            "inlaatluchttemperatuur", "ansauglufttemperatur"),
    "ambient": ("ambient", "ambient temperature", "ambient air temperature", "ambient air temp", "buitentemperatuur",
                "outside temperature", "aussentemperatur"),
    "lambda_meas": ("lambda", "lambda actual", "measured lambda", "wideband lambda", "lambda gemeten", "lambda ist"),
    "lambda_cmd": ("lambda target", "commanded lambda", "lambda commanded", "lambda request", "lambda setpoint",
                   "gevraagde lambda", "lambda soll"),
    "stft": ("stft", "short term fuel trim", "short term fuel trim bank 1", "stft b1", "brandstofcorrectie kort"),
    "ltft": ("ltft", "long term fuel trim", "long term fuel trim bank 1", "ltft b1", "brandstofcorrectie lang"),
    "advance": ("timing", "ignition timing", "timing advance", "ignition advance", "ontsteking", "ontstekingsvoorsprong",
                "zundwinkel", "zuendwinkel"),
    "retard": ("knock retard", "ignition retard", "ontsteking teruggenomen", "ontsteking terugname"),
    "coolant": ("coolant", "coolant temp", "coolant temperature", "engine coolant temperature", "ect", "koelvloeistof",
                "koelvloeistoftemperatuur", "kuhlmitteltemperatur", "kuehlmitteltemperatur"),
    "oil": ("oil temp", "oil temperature", "engine oil temperature", "olietemperatuur", "oltemperatur", "oeltemperatur"),
    "throttle": ("throttle", "throttle position", "tps", "gasklep", "throttle angle", "drosselklappe"),
    "pedal": ("pedal", "accelerator pedal", "accelerator pedal position", "pedal position", "gaspedaal", "app",
              "fahrpedal"),
    "gear": ("gear", "current gear", "versnelling", "gang"),
    "maf": ("maf", "mass air flow", "air mass", "luchtmassa", "luftmasse"),
    "volt": ("voltage", "battery voltage", "control module voltage", "accu", "accuspanning", "batteriespannung"),
}
TIME_NAMES = ("t", "time", "tijd", "zeit", "seconds", "sec", "timestamp", "elapsed", "elapsed time", "log time",
              "time s", "time ms")

_PRESSURE = {"kpa": 1.0, "psi": 6.894757, "bar": 100.0, "mbar": 0.1, "hpa": 0.1}
_TEMP = {"c", "°c", "degc", "deg c", "f", "°f", "degf", "deg f", "k"}
_SPEED = {"km/h": 1.0, "kmh": 1.0, "kph": 1.0, "km/u": 1.0, "mph": 1.609344}
# unit group per column: (accepted units -> factor | "temp"), and whether an empty unit is acceptable (dimension clear).
_GROUP: dict[str, tuple[str, bool]] = {
    "rpm": ("rpm", True), "speed": ("speed", False), "load": ("pct", True), "map": ("pressure", False),
    "boost": ("pressure", False), "baro": ("pressure", False), "iat": ("temp", False), "ambient": ("temp", False),
    "lambda_meas": ("lambda", True), "lambda_cmd": ("lambda", True), "stft": ("pct", True), "ltft": ("pct", True),
    "advance": ("deg", True), "retard": ("deg", True), "coolant": ("temp", False), "oil": ("temp", False),
    "throttle": ("pct", True), "pedal": ("pct", True), "gear": ("none", True), "maf": ("maf", False),
    "volt": ("volt", True), "lambda": ("lambda", True), "klop": ("none", True), "torque": ("pct", False),
    "power_kw": ("kw", False), "fuel_lh": ("lh", False),
}
_SIMPLE = {"rpm": {"rpm": 1.0, "tpm": 1.0, "1/min": 1.0, "min-1": 1.0, "u/min": 1.0},
           "pct": {"%": 1.0, "pct": 1.0, "percent": 1.0},
           "lambda": {"lambda": 1.0, "λ": 1.0},
           "deg": {"°": 1.0, "deg": 1.0, "degrees": 1.0, "graden": 1.0, "°kw": 1.0, "°ca": 1.0, "° btdc": 1.0},
           "none": {},
           "maf": {"g/s": 1.0, "kg/h": 1 / 3.6},
           "volt": {"v": 1.0, "volt": 1.0},
           "kw": {"kw": 1.0},
           "lh": {"l/h": 1.0, "l/u": 1.0}}


def _norm(header: str) -> tuple[str, str]:
    """(normalised name, unit) of a header like 'Engine RPM (rpm)' or 'Boost [psi]' or 'iat_c'."""
    h = str(header or "").strip().strip('"').strip()
    unit = ""
    m = re.search(r"[\(\[]([^\)\]]{0,20})[\)\]]\s*$", h)
    if m:
        unit = m.group(1).strip()
        h = h[:m.start()]
    name = re.sub(r"[_\-.:/]+", " ", h.lower())
    name = re.sub(r"[^\w °%]+", " ", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name, unit


def _convert(col: str, unit: str) -> tuple[Any, str | None]:
    """(converter or None, Dutch reason when it cannot be mapped). Converter: callable float -> float."""
    group, empty_ok = _GROUP.get(col, ("none", True))
    u = unit.strip().lower().replace("º", "°")
    if u == "":
        if empty_ok:
            return (lambda x: x), None
        return None, f"geen eenheid in de kop; voor {COLUMN_LABELS.get(col, col)} moet die bekend zijn (geef 'units' mee)"
    if group == "pressure":
        f = _PRESSURE.get(u)
        return ((lambda x, f=f: x * f), None) if f is not None else (None, f"eenheid '{unit}' onbekend voor druk")
    if group == "temp":
        if u in ("c", "°c", "degc", "deg c"):
            return (lambda x: x), None
        if u in ("f", "°f", "degf", "deg f"):
            return (lambda x: (x - 32.0) * 5.0 / 9.0), None
        if u == "k":
            return (lambda x: x - 273.15), None
        return None, f"eenheid '{unit}' onbekend voor temperatuur"
    if group == "speed":
        f = _SPEED.get(u)
        return ((lambda x, f=f: x * f), None) if f is not None else (None, f"eenheid '{unit}' onbekend voor snelheid")
    if group == "lambda" and u in ("afr", "a/f", "lucht/brandstof"):
        return None, "AFR wordt niet omgerekend naar lambda: daarvoor is de stoichiometrie van de brandstof nodig"
    f = _SIMPLE.get(group, {}).get(u)
    if f is None:
        return None, f"eenheid '{unit}' past niet bij {COLUMN_LABELS.get(col, col)} ({COLUMN_UNITS.get(col) or 'geen eenheid'})"
    return (lambda x, f=f: x * f), None


def _parse_num(cell: str, decimal_comma: bool) -> float | None:
    c = cell.strip().strip('"')
    if c == "" or c.lower() in ("nan", "null", "none", "-", "n/a"):
        return None
    if decimal_comma:
        c = c.replace(".", "").replace(",", ".") if c.count(",") == 1 and c.count(".") >= 1 else c.replace(",", ".")
    try:
        v = float(c)
    except ValueError:
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


_CLOCK_RE = re.compile(r"^(\d{1,2}):(\d{2}):(\d{2}(?:[.,]\d+)?)$")


def _parse_time(cell: str, decimal_comma: bool, ms: bool) -> float | None:
    c = cell.strip().strip('"')
    m = _CLOCK_RE.match(c)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3).replace(",", "."))
    v = _parse_num(c, decimal_comma)
    if v is None:
        return None
    return v / 1000.0 if ms else v


@dataclass
class ImportResult:
    t: list[float]
    cols: dict[str, list[float | None]]
    units: dict[str, str]
    labels: dict[str, str]
    report: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    time_column: str | None = None
    dropped_rows: int = 0


def _sniff_delimiter(sample: str) -> str:
    first = next((ln for ln in sample.splitlines() if ln.strip() and not ln.lstrip().startswith("#")), "")
    counts = {d: first.count(d) for d in (",", ";", "\t", "|")}
    best = max(counts, key=lambda d: counts[d])
    return best if counts[best] > 0 else ","


def _extra_name(header: str, used: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", _norm(header)[0].lower()).strip("_")[:20] or "kolom"
    if not base[0].isalpha():
        base = "x_" + base[:18]
    if base in COLUMN_KEYS:
        base = "x_" + base[:18]
    name, n = base, 2
    while name in used:
        name = f"{base[:18]}_{n}"
        n += 1
    return name


def parse_csv(data: bytes | str, *, mapping: dict | None = None, units: dict | None = None,
              time_column: str | None = None, hz: float | None = None, max_bytes: int = MAX_IMPORT_BYTES) -> ImportResult:
    """Parse a CSV from another logger. Raises DatalogError (Dutch) when it cannot be used. `max_bytes` is larger for tables that
    AutoCAN made itself out of a measurement file (v9/files/logs.py limits those)."""
    if isinstance(data, bytes):
        if len(data) > max_bytes:
            raise DatalogError(_t("Dit bestand is te groot (max {v} MB).", v=max_bytes // (1024 * 1024)))
        text = None
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        assert text is not None
    else:
        text = data
        if len(text.encode("utf-8", "replace")) > max_bytes:
            raise DatalogError(_t("Deze tekst is te groot (max {v} MB).", v=max_bytes // (1024 * 1024)))
    text = text.lstrip("﻿")
    mapping = {str(k): v for k, v in (mapping or {}).items()} if isinstance(mapping, dict) else {}
    units = {str(k): str(v)[:20] for k, v in (units or {}).items()} if isinstance(units, dict) else {}
    delim = _sniff_delimiter(text[:20000])
    try:
        rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim)
                if r and any(c.strip() for c in r) and not r[0].lstrip().startswith("#")]
    except csv.Error as e:
        raise DatalogError(_t("Dit bestand is geen leesbare CSV ({v}). Een veld is te groot of de aanhalingstekens kloppen niet.", v=str(e)[:80])) from None
    if len(rows) < 3:
        raise DatalogError(_t("Er staan te weinig regels in dit bestand (een kopregel en minstens twee metingen nodig)."))
    header = [h.strip() for h in rows[0]]
    if len(header) > MAX_IMPORT_COLUMNS:
        raise DatalogError(_t("Te veel kolommen ({v}); hoogstens {MAX_IMPORT_COLUMNS}.", v=len(header), MAX_IMPORT_COLUMNS=MAX_IMPORT_COLUMNS))
    body = rows[1:]
    decimal_comma = delim != "," and any("," in c for r in body[:50] for c in r)
    report: list[dict] = []
    warnings: list[str] = []
    # ---- time column ----
    ti: int | None = None
    if time_column is not None:
        if time_column not in header:
            raise DatalogError(_t("Tijdkolom '{v}' staat niet in de kopregel.", v=str(time_column)[:40]))
        ti = header.index(time_column)
    else:
        for i, h in enumerate(header):
            name, _u = _norm(h)
            if name in TIME_NAMES or name.startswith("time ") or name.startswith("tijd "):
                ti = i
                break
    ms = False
    if ti is not None:
        name, unit = _norm(header[ti])
        unit = units.get(header[ti], unit).lower()
        ms = unit == "ms" or name.endswith(" ms")
        report.append({"header": header[ti], "column": "t", "unit": "ms" if ms else "s",
                       "note": "tijdkolom" + (" (milliseconden, omgerekend naar seconden)" if ms else "")})
    elif hz is not None and 0 < hz <= 1000:
        warnings.append(f"Geen tijdkolom: de tijd is berekend uit de opgegeven {hz:g} Hz.")
    else:
        raise DatalogError(_t("Ik vind geen tijdkolom (bv. 'Time', 'Tijd', 't'). Geef 'time_column' of 'hz' mee."))
    # ---- map the other headers ----
    plan: list[tuple[int, str, Any]] = []
    used: set[str] = set()
    out_units: dict[str, str] = {}
    labels: dict[str, str] = {}
    for i, h in enumerate(header):
        if i == ti:
            continue
        name, unit = _norm(h)
        unit = units.get(h, unit)
        target: str | None = None
        how = "automatisch"
        if h in mapping:
            m = mapping[h]
            if m in ("", None):
                report.append({"header": h, "column": None, "note": "weggelaten op verzoek"})
                continue
            if not isinstance(m, str) or not (m in COLUMN_KEYS or EXTRA_COL_RE.match(m)):
                raise DatalogError(_t("Koppeling voor '{v}' is ongeldig: kies een AutoCAN-kolom of laat leeg.", v=h[:40]))
            target, how = m, "door jou gekozen"
        else:
            target = next((c for c, names in SYNONYMS.items() if name in names), None)
        if target is not None and target in used:
            report.append({"header": h, "column": None, "note": f"'{target}' is al gekoppeld aan een andere kolom"})
            target = None
        conv = None
        if target is not None and target in COLUMN_KEYS:
            conv, why = _convert(target, unit)
            if conv is None:
                report.append({"header": h, "column": None, "unit": unit, "note": f"niet als {target} gebruikt: {why}"})
                target = None
        elif target is not None:
            conv = lambda x: x  # noqa: E731 - an extra column chosen by name keeps its own unit
        if target is None:
            if len([p for p in plan if p[1] not in COLUMN_KEYS]) >= MAX_EXTRA_COLUMNS:
                report.append({"header": h, "column": None, "note": "te veel extra kolommen; weggelaten"})
                continue
            target = _extra_name(h, used)
            conv = lambda x: x  # noqa: E731
            out_units[target] = unit
            labels[target] = h[:80]
            report.append({"header": h, "column": target, "unit": unit, "note": "extra kolom (geen standaardkolom herkend)"})
        else:
            out_units[target] = COLUMN_UNITS.get(target, unit) if target in COLUMN_KEYS else unit
            labels[target] = COLUMN_LABELS.get(target, h[:80])
            report.append({"header": h, "column": target, "unit_from": unit, "unit": out_units[target], "note": how})
        used.add(target)
        plan.append((i, target, conv))
    if not plan:
        raise DatalogError(_t("Er is geen enkele meetkolom om te bewaren."))
    # ---- rows ----
    t: list[float] = []
    cols: dict[str, list[float | None]] = {c: [] for _i, c, _f in plan}
    dropped = 0
    last: float | None = None
    for n, r in enumerate(body):
        if len(t) >= MAX_ROWS:
            warnings.append(f"Afgekapt na {MAX_ROWS} regels.")
            break
        if ti is not None:
            tv = _parse_time(r[ti], decimal_comma, ms) if ti < len(r) else None
        else:
            tv = n / float(hz)  # type: ignore[arg-type]
        if tv is None or (last is not None and tv <= last):
            dropped += 1
            continue
        last = tv
        t.append(tv)
        for i, c, f in plan:
            v = _parse_num(r[i], decimal_comma) if i < len(r) else None
            cols[c].append(None if v is None else round(f(v), DECIMALS))
    if len(t) < 2:
        raise DatalogError(_t("Er bleven minder dan twee bruikbare metingen over (tijd ontbreekt of loopt niet op)."))
    if dropped:
        warnings.append(f"{dropped} regel(s) overgeslagen: geen leesbare tijd of tijd liep niet op.")
    t0 = t[0]
    t = [round(x - t0, 4) for x in t]
    empty = [c for c, v in cols.items() if not any(x is not None for x in v)]
    for c in empty:
        warnings.append(f"Kolom {c} bevat geen enkel getal.")
    return ImportResult(t, cols, out_units, labels, report, warnings,
                        header[ti] if ti is not None else None, dropped)


def save_import(res: ImportResult, *, name: str, home: Path | None = None, filename: str = "", role: str = "",
                author: str = "mens", clock=time.time, started: float | None = None) -> dict:
    """Write the parsed log as an AutoCAN log (<home>/tune/logs/<id>.csv + .json) and return its meta. `started`: the moment of
    the first measurement when the file says it."""
    d = logs_dir(home)
    now = clock()
    name = (name or filename or "import").strip()[:80] or "import"
    base = f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}-import-{_slug(name)}"
    log_id, n = base, 1
    while (d / f"{log_id}.csv").exists() or (d / f"{log_id}.json").exists():
        n += 1
        log_id = f"{base}-{n}"
    if not LOG_ID_RE.match(log_id):
        raise DatalogError(_t("Ongeldige log-naam."))
    names = list(res.cols)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["t", *names])
    for i, tv in enumerate(res.t):
        w.writerow([_fmt(tv), *[_fmt(res.cols[c][i], DECIMALS) for c in names]])
    raw = buf.getvalue().encode("utf-8")
    (d / f"{log_id}.csv").write_bytes(raw)
    rows = len(res.t)
    meta = {
        "id": log_id, "name": name, "role": role, "note": "", "state": "klaar", "source": "import",
        "started": started or now, "ended": now, "hz": None, "rows": rows, "duration_s": res.t[-1] if res.t else 0.0,
        "columns": {c: {"key": f"import:{res.labels.get(c, c)}", "unit": res.units.get(c, ""),
                        "label": res.labels.get(c, c)} for c in names},
        "coverage": {c: round(sum(1 for v in res.cols[c] if v is not None) / rows, 3) if rows else 0.0 for c in names},
        "missing": [c for c in names if not any(v is not None for v in res.cols[c])],
        "sha256": hashlib.sha256(raw).hexdigest(), "annotations": [],
        "import": {"start_known": bool(started), "file": str(filename)[:120], "by": str(author)[:80], "time_column": res.time_column,
                   "mapping": res.report, "warnings": res.warnings},
        "notes_nl": ["Ingelezen uit een ander programma; AutoCAN heeft deze metingen niet zelf gedaan.",
                     "Eenheden zijn alleen omgerekend waar dat exact kan; zie 'import.mapping'.",
                     "Niet getest op een echte auto."],
    }
    _write_json_atomic(d / f"{log_id}.json", meta)
    return meta
