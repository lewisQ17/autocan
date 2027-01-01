"""Logs: CSV download, delete, calculated channels, and MegaSquirt .msl / .mlg import.

.mlg follows EFI Analytics' public "MLVLG" binary log format specification, version 2 (header, 89-byte field records,
data and marker blocks, one-byte sum over each record). .msl is the tab-separated text log: free header lines, a line of
column names, a line of units, one line per sample, `MARK` lines in between. Both are only tried on files made by the
tests, not on a log from a real engine.
"""
from __future__ import annotations

import csv
import io
import math
import re
import struct

from ..i18n import t as _t
from ..core.model import Blocked
from ..session.errors import BadRequest, NotFound
from ..tune.datalog import LOG_ID_RE, DatalogError, Log, TuneLogger, _fmt, _units_of, load_log, logs_dir
from ..tune.logimport import MAX_IMPORT_BYTES, MAX_IMPORT_COLUMNS, SYNONYMS, TIME_NAMES, _norm
from ..tune.scaling import ScaleError, compile_formula
from . import store

MAX_CHANNELS = 30
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
MAX_RECORDS = 200_000


def load(mgr, log_id) -> Log:
    if not isinstance(log_id, str) or not LOG_ID_RE.match(log_id) or ".." in log_id:
        raise BadRequest(_t("Ongeldige log-naam."))
    try:
        return load_log(log_id, mgr.home)
    except DatalogError as e:
        if not (logs_dir(mgr.home) / f"{log_id}.csv").exists():
            raise NotFound(_t("Deze log bestaat niet.")) from None
        raise BadRequest(str(e)) from None


# ---- calculated channels ------------------------------------------------------------------------------------------
def channels(mgr) -> list[dict]:
    return [c for c in store.load(mgr.home, "channels", []) if isinstance(c, dict) and _NAME.match(str(c.get("name")))]


def set_channel(mgr, name, expr, unit) -> list[dict]:
    name = str(name or "").strip().lower()
    if not _NAME.match(name):
        raise BadRequest(_t("Een kanaalnaam begint met een letter en bevat alleen kleine letters, cijfers en _."))
    expr = str(expr or "").strip()
    with store.LOCK:
        cur = channels(mgr)
        rest = [c for c in cur if c["name"] != name]
        if expr:
            words = {w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z_0-9]*", expr)} - {name}
            try:
                compile_formula(expr, words)       # syntax and functions; which names exist depends on the log
            except ScaleError as e:
                raise BadRequest(str(e)) from None
            if len(rest) >= MAX_CHANNELS:
                raise BadRequest(_t("Hoogstens {n} eigen kanalen.", n=MAX_CHANNELS))
            new = {"name": name, "expr": expr, "unit": store.clean(unit, 12)}
            at = next((i for i, c in enumerate(cur) if c["name"] == name), len(rest))
            rest.insert(at, new)
        store.save(mgr.home, "channels", rest)
    return rest


def with_channels(mgr, log: Log) -> tuple[Log, list[dict]]:
    """The log plus every calculated channel whose inputs it has; (log, channels that could not be calculated)."""
    missing = []
    units = dict(log.meta.get("columns") or {})
    for c in channels(mgr):
        if c["name"] in log.cols:
            continue
        try:
            f = compile_formula(c["expr"], log.cols)
        except ScaleError as e:
            missing.append({"name": c["name"], "reason": str(e)})
            continue
        log.cols[c["name"]] = [f({n: log.cols[n][i] for n in f.names}) for i in range(len(log.t))]
        units[c["name"]] = {"unit": c.get("unit", ""), "label": c["name"]}
    log.meta = {**log.meta, "columns": units}
    return log, missing


# ---- download and delete ------------------------------------------------------------------------------------------
def csv_bytes(log: Log) -> bytes:
    units = _units_of(log)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    names = list(log.cols)
    w.writerow(["t (s)", *[f"{n} ({units[n]})" if units.get(n) else n for n in names]])
    for i, tv in enumerate(log.t):
        w.writerow([_fmt(tv), *[_fmt(log.cols[n][i], 7) for n in names]])
    return buf.getvalue().encode("utf-8")


def delete(mgr, log_id) -> None:
    load(mgr, log_id)
    running = (mgr.logs().get("running") or {})
    if running.get("id") == log_id:
        raise Blocked(_t("Dit log loopt nog; stop het eerst."))
    TuneLogger(None, mgr.home).delete(log_id)


# ---- .msl ----------------------------------------------------------------------------------------------------------
def _safe_header(name: str, unit: str) -> str:
    name = re.sub(r"[\(\)\[\]]", " ", name).strip() or "kolom"
    unit = re.sub(r"[\(\)\[\]]", "", unit).strip()
    return f"{name} ({unit})" if unit else name


def _to_csv(names: list[str], units: list[str], rows: list[list[str]]) -> tuple[str, list[str]]:
    """CSV text for the normal importer, and the columns that had to be left out (the importer takes 60)."""
    known = {n for group in SYNONYMS.values() for n in group} | set(TIME_NAMES)
    heads = [_safe_header(n, u) for n, u in zip(names, units)]
    order = sorted(range(len(heads)), key=lambda i: (_norm(heads[i])[0] not in known, i))
    keep = sorted(order[:MAX_IMPORT_COLUMNS])
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([heads[i] for i in keep])
    for r in rows:
        w.writerow([r[i] if i < len(r) else "" for i in keep])
    return buf.getvalue(), [heads[i] for i in order[MAX_IMPORT_COLUMNS:]]


def parse_msl(data: bytes) -> dict:
    lines = data.decode("utf-8-sig", "replace").replace("\r\n", "\n").split("\n")
    head = next((i for i, ln in enumerate(lines[:200]) if ln.count("\t") >= 1 and not ln.startswith(('"', "MARK"))), None)
    if head is None:
        raise BadRequest(_t("Dit is geen leesbare .msl-log: er is geen regel met kolomnamen (met tabs)."))
    names = [c.strip() for c in lines[head].split("\t")]
    body = lines[head + 1:]
    units = [""] * len(names)
    if body and not re.match(r"\s*-?\d", body[0]):
        units = [c.strip() for c in body[0].split("\t")] + units
        body = body[1:]
    rows, marks = [], []
    for ln in body:
        if not ln.strip():
            continue
        if ln.startswith("MARK"):
            marks.append((len(rows), ln[4:].strip(" \t-:") or "MARK"))
            continue
        rows.append(ln.split("\t"))
        if len(rows) > MAX_RECORDS:
            break
    if len(rows) < 2:
        raise BadRequest(_t("Deze log bevat minder dan twee metingen."))
    ti = next((i for i, n in enumerate(names) if _norm(n)[0] in TIME_NAMES), None)
    notes = []
    if ti is not None:
        def when(k: int) -> float | None:
            try:
                return float(rows[min(k, len(rows) - 1)][ti].replace(",", ".")) - float(rows[0][ti].replace(",", "."))
            except (ValueError, IndexError):
                return None
        notes = [(x, text) for x, text in ((when(k), text) for k, text in marks) if x is not None and x >= 0]
    return {"names": names, "units": units[:len(names)], "rows": rows, "notes": notes}


# ---- .mlg ----------------------------------------------------------------------------------------------------------
_MLG_TYPES = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "q", 7: "f", 10: "B", 11: "H", 12: "I"}
_FIELD_LEN = 89


def _cstr(b: bytes) -> str:
    return b.split(b"\0", 1)[0].decode("latin-1").strip()


def parse_mlg(data: bytes) -> dict:
    bad = BadRequest(_t("Dit .mlg-bestand is beschadigd of onvolledig."))
    if data[:6] != b"MLVLG\0" or len(data) < 24:
        raise BadRequest(_t("Dit is geen .mlg-log (de kenmerkende eerste bytes ontbreken)."))
    version = struct.unpack_from(">H", data, 6)[0]
    if version != 2:
        raise BadRequest(_t("Dit is .mlg-versie {v}; alleen versie 2 heeft een openbare beschrijving die AutoCAN volgt.", v=version))
    _stamp, _info, begin, record_len, count = struct.unpack_from(">IIIHH", data, 8)
    if not 1 <= count <= 1000 or 24 + count * _FIELD_LEN > len(data) or not 24 <= begin <= len(data):
        raise bad
    fields = []
    for i in range(count):
        at = 24 + i * _FIELD_LEN
        kind = data[at]
        if kind not in _MLG_TYPES:
            raise bad
        scale, transform = struct.unpack_from(">ff", data, at + 46) if kind < 10 else (1.0, 0.0)
        digits = struct.unpack_from(">b", data, at + 54)[0] if kind < 10 else 0
        fields.append((kind, _cstr(data[at + 1:at + 35]), _cstr(data[at + 35:at + 45]), scale, transform, digits))
    fmt = ">" + "".join(_MLG_TYPES[f[0]] for f in fields)
    if struct.calcsize(fmt) != record_len:
        raise bad
    rows, notes = [], []
    pos, last, clock, broken = begin, None, 0.0, 0
    while pos + 4 <= len(data) and len(rows) < MAX_RECORDS:
        block, _counter, stamp = struct.unpack_from(">BBH", data, pos)
        if last is not None:
            clock += ((stamp - last) & 0xFFFF) * 1e-5           # 10 us per step, 16 bits wide
        if block == 0:
            end = pos + 4 + record_len + 1
            if end > len(data):
                break                                           # torn last record
            rec = data[pos + 4:end - 1]
            last = stamp
            if sum(rec) & 0xFF == data[end - 1]:
                vals = struct.unpack(fmt, rec)
                out = [f"{clock:.5f}"]
                for v, (_k, _n, _u, scale, transform, digits) in zip(vals, fields):
                    x = (v + transform) * scale
                    out.append(f"{x:.{max(0, min(6, digits + 2))}f}" if math.isfinite(x) else "")
                rows.append(out)
            else:
                broken += 1
            pos = end
        elif block == 1:
            if pos + 54 > len(data):
                break
            last = stamp
            notes.append((clock, _cstr(data[pos + 4:pos + 54]) or "MARK"))
            pos += 54
        else:
            raise bad
    if len(rows) < 2:
        raise BadRequest(_t("Deze log bevat minder dan twee metingen."))
    # an own time column from the logger would clash with the block clock: the block clock is the time axis
    names = ["Time"] + [f"{n} mlg" if _norm(n)[0] in TIME_NAMES else n for _k, n, *_ in fields]
    units = ["s"] + [u for _k, _n, u, *_ in fields]
    return {"names": names, "units": units, "rows": rows, "notes": notes, "broken": broken}


def import_ecu_log(mgr, data: bytes, filename: str, name: str = "") -> dict:
    if not data:
        raise BadRequest(_t("Kies een logbestand."))
    if len(data) > MAX_IMPORT_BYTES:
        raise BadRequest(_t("Het bestand is te groot (maximaal {v} MB).", v=MAX_IMPORT_BYTES // (1024 * 1024)))
    lower = filename.lower()
    if data[:5] == b"MLVLG" or lower.endswith(".mlg"):
        got = parse_mlg(data)
    elif lower.endswith((".msl", ".txt", ".log")):
        got = parse_msl(data)
    else:
        raise BadRequest(_t("Kies een .msl- of .mlg-log. CSV importeer je met de gewone knop voor logs."))
    text, left_out = _to_csv(got["names"], got["units"], got["rows"])
    res = mgr.import_log(text, filename, {"name": name or filename}, human=True)
    logger = TuneLogger(None, mgr.home)
    for at, note in got["notes"][:200]:
        try:
            logger.annotate(res["id"], at, note, "mens")
        except DatalogError:
            break
    warnings = list(res.get("warnings") or [])
    if left_out:
        warnings.append(_t("{n} kolommen weggelaten (hoogstens {max}); herkende kolommen gingen voor.", n=len(left_out),
                           max=MAX_IMPORT_COLUMNS))
    if got.get("broken"):
        warnings.append(_t("{n} beschadigde metingen overgeslagen.", n=got["broken"]))
    return {**res, "warnings": warnings}
