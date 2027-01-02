"""Tune datalogger: record SignalBus values to CSV + JSON meta, detect full-throttle pulls, judge engine health (docs/V4.md).

What this module is and is not
* It records only values that the SignalBus really carries (standard OBD PIDs from kb.pids, `afgeleid.*` from
  session/derived.py, and extra keys the caller configures, e.g. manufacturer DIDs). A value that is not fresh is left
  empty in the CSV: unknown is never a guess.
* Knock is INDIRECT: standard OBD has no knock sensor data. `afgeleid.klop_indicatie` / `ontsteking_terugname` come from
  the ignition advance PID dropping below its own recent median (see session/derived.py). Gearbox torque intervention or
  heat give the same picture.
* Judgement is RELATIVE to a baseline log (the owner's own stock log). The relative thresholds in `Thresholds` are
  AutoCAN heuristics, not manufacturer limits (docs/research/tune-ecu.md section 6: no primary/OEM source exists for
  numerical limits). The only absolute threshold is the WOT lambda quoted from forum consensus, shown as `let_op` with
  the label "indicatief (forumbron)". Nothing here has been verified on a real car or ECU.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import asyncio
import csv
import hashlib
import json
import logging
import math
import os
import re
import statistics
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..session import paths
from ..session.signals import SignalBus
from .model import Finding, Health

_log = logging.getLogger("autocan.tune.datalog")

# ---- what is recorded ----------------------------------------------------------------------------------------------------
# (csv column, SignalBus key, unit, Dutch label). Only keys that exist in kb/pids.py or session/derived.py.
COLUMNS: tuple[tuple[str, str, str, str], ...] = (
    ("rpm", "rpm", "tpm", "Toerental"),
    ("speed", "speed", "km/u", "Snelheid"),
    ("load", "engine_load", "%", "Motorbelasting"),
    ("map", "map", "kPa", "Inlaatdruk (absoluut)"),
    ("boost", "afgeleid.boost_kpa", "kPa", "Turbodruk (inlaatdruk min luchtdruk)"),
    ("baro", "baro", "kPa", "Luchtdruk"),
    ("iat", "intake_temp", "°C", "Inlaattemperatuur"),
    ("ambient", "ambient_temp", "°C", "Buitentemperatuur"),
    ("lambda", "afgeleid.lambda", "", "Lambda (gemeten of gevraagd)"),
    ("lambda_meas", "lambda_s1", "", "Lambda (gemeten, sensor 1)"),
    ("lambda_cmd", "lambda_commanded", "", "Lambda (gevraagd door de motor)"),
    ("stft", "stft_b1", "%", "Brandstofcorrectie kort (bank 1)"),
    ("ltft", "ltft_b1", "%", "Brandstofcorrectie lang (bank 1)"),
    ("advance", "timing_advance", "°", "Ontstekingsvoorsprong"),
    ("klop", "afgeleid.klop_indicatie", "", "Klop-indicatie (indirect)"),
    ("retard", "afgeleid.ontsteking_terugname", "°", "Ontsteking teruggenomen (indirect)"),
    ("coolant", "coolant_temp", "°C", "Koelvloeistof"),
    ("oil", "oil_temp", "°C", "Olietemperatuur"),
    ("throttle", "throttle", "%", "Gasklep"),
    ("pedal", "afgeleid.gaspedaal", "%", "Gaspedaal"),
    ("gear", "afgeleid.versnelling", "", "Versnelling"),
    ("torque", "torque_actual", "%", "Werkelijk koppel (% van referentie)"),
    ("maf", "maf", "g/s", "Luchtmassa"),
    ("power_kw", "afgeleid.vermogen_kw", "kW", "Vermogen (schatting)"),
    ("fuel_lh", "afgeleid.verbruik_lh", "l/u", "Verbruik (schatting uit OBD)"),
    ("volt", "afgeleid.accu", "V", "Accu"),
)
COLUMN_KEYS: dict[str, str] = {c: k for c, k, _u, _l in COLUMNS}
COLUMN_UNITS: dict[str, str] = {c: u for c, _k, u, _l in COLUMNS}
COLUMN_LABELS: dict[str, str] = {c: lbl for c, _k, _u, lbl in COLUMNS}

HZ_MIN, HZ_MAX = 1.0, 20.0
MAX_ROWS = 200_000                    # ~5.5 h at 10 Hz; the logger stops by itself
FRESH_MAX_AGE = 1.5                   # s; a slower-polled value stays current longer via SignalBus.set_ttl
LOG_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,95}$")
EXTRA_COL_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
LOG_ROLES = ("", "stock", "tune")
LIVE_BUFFER = 1200                    # rows kept in memory for the live read (2 min at 10 Hz)
LIVE_EVENTS = 200
LIVE_MAX_ROWS = 600                   # most rows one live read returns
MAX_NOTES = 500


class DatalogError(Exception):
    """Dutch message, safe to show to the user."""


# ---- storage -------------------------------------------------------------------------------------------------------------
def logs_dir(home: Path | None = None) -> Path:
    p = (Path(home) if home is not None else paths.home()) / "tune" / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def _fmt(v: float | None, decimals: int = 4) -> str:
    if v is None:
        return ""
    return repr(round(v, decimals)) if v != int(v) or abs(v) > 1e15 else str(int(v))


def _write_json_atomic(path: Path, obj: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s[:40] or "log"


@dataclass(slots=True)
class Log:
    """A loaded datalog: time axis + one list per column (None = unknown at that moment)."""
    id: str
    meta: dict
    t: list[float]
    cols: dict[str, list[float | None]]

    def __len__(self) -> int:
        return len(self.t)

    @property
    def name(self) -> str:
        return str(self.meta.get("name") or self.id)

    @property
    def role(self) -> str:
        return str(self.meta.get("role") or "")

    @property
    def duration(self) -> float:
        return (self.t[-1] - self.t[0]) if len(self.t) > 1 else 0.0

    def col(self, name: str) -> list[float | None] | None:
        """The column when it has at least one known value, else None."""
        c = self.cols.get(name)
        if c is None or not any(v is not None for v in c):
            return None
        return c

    @staticmethod
    def from_columns(t: list[float], cols: dict[str, list[float | None]], name: str = "", role: str = "",
                     log_id: str = "", meta: dict | None = None) -> "Log":
        """Build a log in memory (tests, imports). Every column must have len(t) values."""
        for k, v in cols.items():
            if len(v) != len(t):
                raise DatalogError(_t("Kolom {k} heeft {v} waarden, verwacht {v2}.", k=k, v=len(v), v2=len(t)))
        m = {"name": name, "role": role, **(meta or {})}
        return Log(log_id or name or "geheugen", m, list(t), {k: list(v) for k, v in cols.items()})


class TuneLogger:
    """Samples a SignalBus at a fixed rate into <home>/tune/logs/<id>.csv (+ <id>.json meta). One log at a time.

    `sample(now)` takes one row and is what the background task calls; tests (and callers without an event loop) call it
    directly with their own clock. `start()` creates the asyncio task only when a loop is running and `auto=True`.
    """

    def __init__(self, bus: SignalBus, home: Path | None = None, clock: Callable[[], float] = time.time):
        self.bus = bus
        self._home = Path(home) if home is not None else None
        self._clock = clock
        self._task: asyncio.Task | None = None
        self._fh = None
        self._writer = None
        self._id: str | None = None
        self._meta: dict = {}
        self._cols: list[tuple[str, str]] = []           # (column, bus key) in file order
        self._t0 = 0.0
        self._rows = 0
        self._seen: dict[str, int] = {}
        self._hz = 10.0
        self._period = 0.1
        self._last_row_t: float | None = None
        # live view (docs/V4.md v4.1): a cursor (seq) over the rows of the running log, plus events seen while sampling
        self._seq = 0
        self._start_seq = 0                      # _seq when the running log began (rows of earlier logs are not 'lost')
        self.on_finish: Callable[[str], None] | None = None   # called with the log id when a log ends, however it ends
        self._live: deque[tuple[int, float, list[float | None]]] = deque(maxlen=LIVE_BUFFER)
        self._events: deque[dict] = deque(maxlen=LIVE_EVENTS)
        self._ev_wot_since: float | None = None
        self._ev_wot_last: float | None = None
        self._ev_klop = False
        self._live_id: str | None = None
        self._live_cols: dict[str, dict] = {}

    # ---- paths ----
    @property
    def dir(self) -> Path:
        return logs_dir(self._home)

    def _path(self, log_id: str, ext: str) -> Path:
        if not isinstance(log_id, str) or not LOG_ID_RE.match(log_id) or ".." in log_id:
            raise DatalogError(_t("Ongeldige log-naam."))
        return self.dir / f"{log_id}.{ext}"

    # ---- state ----
    @property
    def active(self) -> bool:
        return self._id is not None

    def status(self) -> dict:
        return {"active": self.active, "id": self._id, "rows": self._rows, "hz": self._hz if self.active else None,
                "seconds": round(self._last_row_t, 1) if self._last_row_t is not None else 0.0,
                "name": self._meta.get("name") if self.active else None}

    # ---- recording ----
    def start(self, name: str, hz: float = 10.0, *, extra: dict[str, str] | None = None, role: str = "",
              note: str = "", context: dict | None = None, auto: bool = True, columns: list[str] | None = None,
              extra_units: dict[str, str] | None = None) -> str:
        """Open a new log and return its id. `extra` maps a new column name to a SignalBus key (e.g. a manufacturer DID).
        `columns` picks a subset of the standard columns (None = all)."""
        if self.active:
            raise DatalogError(_t("Er loopt al een log; stop die eerst."))
        if role not in LOG_ROLES:
            raise DatalogError(_t("Onbekende rol; kies stock of tune."))
        hz = _num(hz)
        if hz is None or not (HZ_MIN <= hz <= HZ_MAX):
            raise DatalogError(_t("Opnamefrequentie moet tussen {HZ_MIN} en {HZ_MAX} Hz liggen.", HZ_MIN=format(HZ_MIN, "g"), HZ_MAX=format(HZ_MAX, "g")))
        name = (name or "").strip()[:80] or "log"
        if columns is not None:
            bad = [c for c in columns if c not in COLUMN_KEYS]
            if bad:
                raise DatalogError(_t("Onbekende kolom {v}. Kies uit: {v2}.", v=repr(str(bad[0])[:40]), v2=', '.join(COLUMN_KEYS)))
        cols = [(c, k) for c, k, _u, _l in COLUMNS if columns is None or c in columns]
        units = dict(COLUMN_UNITS)
        labels = dict(COLUMN_LABELS)
        for col, key in (extra or {}).items():
            if not EXTRA_COL_RE.match(col) or col in COLUMN_KEYS or not isinstance(key, str) or not key or len(key) > 120:
                raise DatalogError(_t("Ongeldige extra kolom {col}.", col=repr(col)))
            cols.append((col, key))
            units[col] = str((extra_units or {}).get(col) or "")[:16]
            labels[col] = key
        if not cols:
            raise DatalogError(_t("Kies minstens één kolom."))
        now = self._clock()
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        base = f"{stamp}-{_slug(name)}"
        log_id, n = base, 1
        while self._path(log_id, "csv").exists() or self._path(log_id, "json").exists():
            n += 1
            log_id = f"{base}-{n}"
        self._cols = cols
        self._id = log_id
        self._t0 = now
        self._rows = 0
        self._seen = {c: 0 for c, _k in cols}
        self._hz = hz
        self._period = 1.0 / hz
        self._last_row_t = None
        self._start_seq = self._seq
        self._live.clear()
        self._events.clear()
        self._ev_wot_since = self._ev_wot_last = None
        self._ev_klop = False
        self._live_id = log_id
        self._meta = {
            "id": log_id, "name": name, "role": role, "note": note[:500], "state": "bezig",
            "started": now, "ended": None, "hz": hz, "rows": 0, "duration_s": 0.0,
            "columns": {c: {"key": k, "unit": units.get(c, ""), "label": labels.get(c, c)} for c, k in cols},
            "context": context or {}, "annotations": [],
            "notes_nl": [
                "Opgenomen uit de signalen die de auto via standaard OBD meldt; wat niet vers was is leeg gelaten.",
                "Klop is indirect (ontstekingsvoorsprong die zakt); er is geen klopsensor in standaard OBD.",
                "Niet getest op een echte auto.",
            ],
        }
        self._live_cols = dict(self._meta["columns"])
        self._fh = open(self._path(log_id, "csv"), "w", encoding="utf-8", newline="")
        self._writer = csv.writer(self._fh)
        self._writer.writerow(["t"] + [c for c, _k in cols])
        self._fh.flush()
        _write_json_atomic(self._path(log_id, "json"), self._meta)
        if auto:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                self._task = loop.create_task(self._run(), name="tune-datalog")
        return log_id

    async def _run(self) -> None:
        try:
            nxt = time.monotonic()
            while self.active:
                self.sample()
                nxt += self._period
                delay = nxt - time.monotonic()
                if delay < -1.0:             # we fell behind (blocked loop): do not burst, just resync
                    nxt = time.monotonic()
                    delay = 0.0
                await asyncio.sleep(max(0.0, delay))
        except asyncio.CancelledError:
            raise
        except Exception:                   # noqa: BLE001
            _log.exception("datalog-sampler faalde")
            self._finish("onderbroken")

    def sample(self, now: float | None = None) -> bool:
        """Take one row. Returns False when no log is active. Stops itself at MAX_ROWS."""
        if not self.active or self._writer is None:
            return False
        now = self._clock() if now is None else now
        t = max(0.0, now - self._t0)
        if self._last_row_t is not None and t <= self._last_row_t:
            return True                      # same instant: no duplicate row
        row: list[str] = [_fmt(round(t, 3))]
        vals: list[float | None] = []
        for col, key in self._cols:
            v = _num(self.bus.fresh(key, FRESH_MAX_AGE, now=now))
            if v is not None:
                self._seen[col] += 1
            row.append(_fmt(v))
            vals.append(None if v is None else round(v, 4))
        self._writer.writerow(row)
        self._rows += 1
        self._last_row_t = t
        self._seq += 1
        self._live.append((self._seq, round(t, 3), vals))
        self._events_for(t, vals)
        if self._rows % 25 == 0 and self._fh is not None:
            self._fh.flush()
        if self._rows >= MAX_ROWS:
            self._finish("vol")
        return True

    def stop(self) -> str | None:
        """Close the active log and return its id (None when nothing was running)."""
        if not self.active:
            return None
        task, self._task = self._task, None
        if task is not None and not task.done() and task is not _current_task():
            task.cancel()
        return self._finish("klaar")

    def _finish(self, state: str) -> str | None:
        log_id = self._id
        if log_id is None:
            return None
        fh, self._fh, self._writer = self._fh, None, None
        self._id = None
        if fh is not None:
            try:
                fh.flush()
                os.fsync(fh.fileno())
            finally:
                fh.close()
        csv_path = self._path(log_id, "csv")
        meta = self._meta
        meta.update({
            "state": state, "ended": self._t0 + (self._last_row_t or 0.0), "rows": self._rows,
            "duration_s": round(self._last_row_t or 0.0, 3),
            "coverage": {c: (round(n / self._rows, 3) if self._rows else 0.0) for c, n in self._seen.items()},
            "missing": [c for c, n in self._seen.items() if n == 0],
            "sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
        })
        _write_json_atomic(self._path(log_id, "json"), meta)
        self._meta = {}
        cb = self.on_finish
        if cb is not None:
            try:
                cb(log_id)
            except Exception:                   # noqa: BLE001  (a hook must never break closing a log)
                _log.exception("datalog on_finish faalde")
        return log_id

    # ---- live view ----
    def _events_for(self, t: float, vals: list[float | None]) -> None:
        """Events while sampling, same heuristics as detect_wot (AutoCAN's own, not manufacturer facts): a full-throttle
        pull starting/ending, and the indirect knock indicator going from 0 to above 0 (see session/derived.py)."""
        idx = {c: i for i, (c, _k) in enumerate(self._cols)}
        get = lambda c: vals[idx[c]] if c in idx else None  # noqa: E731
        rpm = get("rpm")
        demand, source = None, "pedal"
        for c, label in (("pedal", "pedal"), ("throttle", "gasklep"), ("load", "belasting")):
            if get(c) is not None:
                demand, source = get(c), label
                break
        wot = rpm is not None and rpm >= WOT_RPM_MIN and full_throttle(source, demand, get("throttle"), get("load"))
        if wot:
            if self._ev_wot_since is None:
                self._ev_wot_since = t
                self._event(t, "wot_start", "Vol gas begint (pedaal/gasklep hoog, toerental boven "
                                            f"{WOT_RPM_MIN:g} tpm).")
            self._ev_wot_last = t
        elif self._ev_wot_since is not None and self._ev_wot_last is not None and t - self._ev_wot_last > WOT_GAP_MAX:
            dur = self._ev_wot_last - self._ev_wot_since
            self._event(self._ev_wot_last, "wot_end", f"Vol gas voorbij na {dur:.1f} s"
                        + ("" if dur >= WOT_MIN_DURATION else " (te kort om mee te tellen)") + ".")
            self._ev_wot_since = self._ev_wot_last = None
        klop = get("klop")
        if klop is not None and klop > 0 and not self._ev_klop:
            retard = get("retard")
            self._event(t, "klop_indicatie", "Klop-indicatie (indirect: ontstekingsvoorsprong zakt) gaat boven 0"
                        + (f", {retard:g}° teruggenomen" if retard is not None else "") + ".", value=klop)
        if klop is not None:
            self._ev_klop = klop > 0

    def _event(self, t: float, kind: str, text: str, value: float | None = None) -> None:
        self._events.append({"seq": self._seq, "t": round(t, 3), "kind": kind, "text": text, "value": value})

    def live_read(self, since: int = 0, max_rows: int = 200) -> dict:
        """Rows of the running log after cursor `since` (the `cursor` of the previous answer; 0 = what is in memory).
        `lost` counts rows that already left the in-memory buffer (they are still in the CSV file)."""
        since = max(0, int(since))
        max_rows = max(1, min(LIVE_MAX_ROWS, int(max_rows)))
        cols = [c for c, _k in self._cols] if self._live_id else []
        units = {c: self._live_cols.get(c, {}).get("unit", "") for c in cols}
        if since > self._seq:
            since = 0                                  # a cursor from before a restart: start over
        rows = [r for r in self._live if r[0] > since]
        first = self._live[0][0] if self._live else self._seq + 1
        lost = max(0, first - max(since, self._start_seq) - 1) if self._live_id else 0
        more = len(rows) > max_rows
        rows = rows[:max_rows]
        cursor = rows[-1][0] if rows else self._seq
        events = [e for e in self._events if since < e["seq"] <= cursor]
        return {"active": self.active, "id": self._live_id, "cursor": cursor, "more": more, "lost": lost,
                "columns": cols, "units": units, "rows": [[t, *v] for _s, t, v in rows], "row_format": ["t", *cols],
                "events": events, "hz": self._hz if self.active else None,
                "text": None if self.active else "Er loopt geen log. Start er een met tune_log_start."}

    def snapshot(self) -> dict:
        """The newest row of the running log as {column: {value, unit}} plus the latest events."""
        if not self.active or not self._live:
            return {"active": self.active, "id": self._id, "t": None, "values": {}, "events": list(self._events)[-5:],
                    "text": "Er loopt geen log." if not self.active else "Nog geen meting in deze log."}
        seq, t, vals = self._live[-1]
        meta_cols = self._live_cols
        values = {c: {"value": v, "unit": meta_cols.get(c, {}).get("unit", ""), "label": meta_cols.get(c, {}).get("label", c)}
                  for (c, _k), v in zip(self._cols, vals)}
        return {"active": True, "id": self._id, "cursor": seq, "t": t, "values": values,
                "in_wot": self._ev_wot_since is not None, "events": list(self._events)[-5:],
                "unknown": [c for c, v in values.items() if v["value"] is None]}

    @property
    def seq(self) -> int:
        return self._seq

    def annotate(self, log_id: str, t: float, text: str, author: str = "mens") -> dict:
        """A note at time t (seconds from the start of the log). Works on the running log and on stored ones."""
        tt = _num(t)
        if tt is None or tt < 0:
            raise DatalogError(_t("Geef een tijd t in seconden vanaf het begin van de log."))
        text = str(text or "").strip()[:500]
        if not text:
            raise DatalogError(_t("Een notitie mag niet leeg zijn."))
        note = {"t": round(tt, 3), "text": text, "author": str(author)[:80], "at": self._clock()}
        if log_id == self._id:
            notes = self._meta.setdefault("annotations", [])
            if len(notes) >= MAX_NOTES:
                raise DatalogError(_t("Deze log heeft al {MAX_NOTES} notities.", MAX_NOTES=MAX_NOTES))
            notes.append(note)
            _write_json_atomic(self._path(log_id, "json"), self._meta)
            return note
        p = self._path(log_id, "json")
        if not p.exists() and not self._path(log_id, "csv").exists():
            raise DatalogError(_t("Log niet gevonden."))
        try:
            m = safe_loads(p.read_text(encoding="utf-8")) if p.exists() else {"id": log_id, "name": log_id}
        except (OSError, ValueError):
            raise DatalogError(_t("De gegevens van deze log zijn niet leesbaar.")) from None
        notes = m.setdefault("annotations", [])
        if not isinstance(notes, list):
            notes = m["annotations"] = []
        if len(notes) >= MAX_NOTES:
            raise DatalogError(_t("Deze log heeft al {MAX_NOTES} notities.", MAX_NOTES=MAX_NOTES))
        notes.append(note)
        _write_json_atomic(p, m)
        return note

    # ---- reading back ----
    def list_logs(self) -> list[dict]:
        """Meta of all stored logs, newest first. A log that was left 'bezig' by a crash is shown as 'onderbroken'."""
        out: list[dict] = []
        for p in self.dir.glob("*.json"):
            if not LOG_ID_RE.match(p.stem):
                continue
            try:
                m = safe_loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(m, dict):
                continue
            if m.get("state") == "bezig" and p.stem != self._id:
                m["state"] = "onderbroken"
            out.append(m)
        out.sort(key=lambda m: m.get("started") or 0, reverse=True)
        return out

    def load(self, log_id: str) -> Log:
        return load_log(log_id, self._home)

    def set_meta(self, log_id: str, *, role: str | None = None, name: str | None = None, note: str | None = None) -> dict:
        """Change label/role/note of a stored log (e.g. mark a log as 'stock' baseline). Human-only at the route level."""
        if role is not None and role not in LOG_ROLES:
            raise DatalogError(_t("Onbekende rol; kies stock of tune."))
        if log_id == self._id:
            raise DatalogError(_t("Dit log loopt nog; stop het eerst."))
        p = self._path(log_id, "json")
        try:
            m = safe_loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise DatalogError(_t("Log niet gevonden.")) from None
        if role is not None:
            m["role"] = role
        if name is not None:
            m["name"] = name.strip()[:80] or m.get("name", log_id)
        if note is not None:
            m["note"] = note[:500]
        _write_json_atomic(p, m)
        return m

    def delete(self, log_id: str) -> bool:
        if log_id == self._id:
            raise DatalogError(_t("Dit log loopt nog; stop het eerst."))
        gone = False
        for ext in ("csv", "json"):
            p = self._path(log_id, ext)
            if p.exists():
                p.unlink()
                gone = True
        return gone


def _current_task() -> asyncio.Task | None:
    try:
        return asyncio.current_task()
    except RuntimeError:
        return None


def load_log(log_id: str, home: Path | None = None) -> Log:
    if not isinstance(log_id, str) or not LOG_ID_RE.match(log_id) or ".." in log_id:
        raise DatalogError(_t("Ongeldige log-naam."))
    d = logs_dir(home)
    cp, mp = d / f"{log_id}.csv", d / f"{log_id}.json"
    if not cp.exists():
        raise DatalogError(_t("Log niet gevonden."))
    try:
        meta = safe_loads(mp.read_text(encoding="utf-8")) if mp.exists() else {"id": log_id, "name": log_id}
    except (OSError, ValueError):
        meta = {"id": log_id, "name": log_id}
    t: list[float] = []
    cols: dict[str, list[float | None]] = {}
    try:
        with open(cp, encoding="utf-8", newline="") as fh:
            rd = csv.reader(fh)
            header = next(rd, None)
            if not header or header[0] != "t":
                raise DatalogError(_t("Dit CSV-bestand is geen AutoCAN-datalog."))
            names = header[1:]
            for n in names:
                cols[n] = []
            for row in rd:
                if len(row) != len(header):
                    continue                      # a torn last line after a crash
                try:
                    tv = float(row[0])
                except ValueError:
                    continue
                t.append(tv)
                for n, cell in zip(names, row[1:]):
                    try:
                        cols[n].append(float(cell) if cell != "" else None)
                    except ValueError:
                        cols[n].append(None)
    except OSError as e:
        raise DatalogError(_t("Log kon niet gelezen worden: {e}", e=e)) from None
    if meta.get("state") == "bezig":
        meta["state"] = "onderbroken"
    meta.setdefault("id", log_id)
    return Log(log_id, meta, t, cols)


# ---- WOT detection -------------------------------------------------------------------------------------------------------
# AutoCAN heuristics for "the driver floors it": not manufacturer facts.
WOT_PEDAL_MIN = 90.0         # % pedal (or throttle when no pedal signal)
WOT_PEDAL_CONFIRMED = 70.0   # % pedal that counts when throttle or load says the same
WOT_LOAD_MIN = 85.0          # % engine load, last resort when neither pedal nor throttle is logged
WOT_RPM_MIN = 1800.0
WOT_GAP_MAX = 0.6            # s; shorter holes in the data do not split a pull
WOT_MIN_DURATION = 1.5       # s
WOT_SETTLE = 1.0             # s skipped at the start of a pull (boost still building, lambda not at its WOT target yet)
RPM_BIN = 500.0
BIN_MIN_SAMPLES = 3


@dataclass(slots=True)
class WotWindow:
    i0: int                 # first / last sample index (inclusive)
    i1: int
    t_from: float
    t_to: float
    source: str             # "pedal" | "gasklep" | "belasting"
    gear: int | None = None

    @property
    def duration(self) -> float:
        return self.t_to - self.t_from


def full_throttle(source: str, demand: float | None, throttle: float | None, load: float | None) -> bool:
    """Does the driver floor it? Some pedals top out near 80 %; those count when the throttle or the load confirms it. A wide open
    throttle alone is not enough while a pedal value exists: diesels often run with an open plate."""
    if demand is None:
        return False
    if source == "belasting":
        return demand >= WOT_LOAD_MIN
    if demand >= WOT_PEDAL_MIN:
        return True
    return source == "pedal" and demand >= WOT_PEDAL_CONFIRMED and (
        (throttle is not None and throttle >= WOT_PEDAL_MIN) or (load is not None and load >= WOT_LOAD_MIN))


def _demand_column(log: Log) -> tuple[str, list[float | None], float] | None:
    for col, label, thr in (("pedal", "pedal", WOT_PEDAL_MIN), ("throttle", "gasklep", WOT_PEDAL_MIN),
                            ("load", "belasting", WOT_LOAD_MIN)):
        c = log.col(col)
        if c is not None:
            return label, c, thr
    return None


def detect_wot(log: Log) -> list[WotWindow]:
    """Contiguous stretches with the driver demand >= 90 % and rpm >= 1800, at least 1.5 s long (holes < 0.6 s bridged)."""
    dem = _demand_column(log)
    rpm = log.col("rpm")
    if dem is None or rpm is None or len(log) < 3:
        return []
    source, dcol, _thr = dem
    none = [None] * len(log)
    tcol, lcol = log.col("throttle") or none, log.col("load") or none
    wins: list[WotWindow] = []
    start: int | None = None
    last: int | None = None
    for i, tt in enumerate(log.t):
        d, r = dcol[i], rpm[i]
        ok = r is not None and full_throttle(source, d, tcol[i], lcol[i]) and r >= WOT_RPM_MIN
        if ok:
            if start is None:
                start = i
            elif last is not None and tt - log.t[last] > WOT_GAP_MAX:
                _close_window(log, wins, start, last, source)
                start = i
            last = i
        elif start is not None and last is not None and tt - log.t[last] > WOT_GAP_MAX:
            _close_window(log, wins, start, last, source)
            start = last = None
    if start is not None and last is not None:
        _close_window(log, wins, start, last, source)
    return wins


def _close_window(log: Log, wins: list[WotWindow], i0: int, i1: int, source: str) -> None:
    if log.t[i1] - log.t[i0] < WOT_MIN_DURATION:
        return
    g = log.col("gear")
    gear = None
    if g is not None:
        vals = [int(v) for v in g[i0:i1 + 1] if v is not None]
        if vals:
            gear = statistics.mode(vals)
    wins.append(WotWindow(i0, i1, log.t[i0], log.t[i1], source, gear))


def _wot_indices(log: Log, wins: list[WotWindow]) -> list[int]:
    """Sample indices used for statistics: inside a window, after the settle time."""
    out: list[int] = []
    for w in wins:
        out.extend(i for i in range(w.i0, w.i1 + 1) if log.t[i] - w.t_from >= WOT_SETTLE)
    return out


# ---- analysis ------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Thresholds:
    """Relative thresholds versus the baseline log. AutoCAN heuristics: there is no OEM or primary source for them
    (docs/research/tune-ecu.md section 6). Override per call when a person has a better basis."""
    lambda_lean_let_op: float = 0.03     # leaner than baseline in the same rpm bin (lambda units)
    lambda_lean_stop: float = 0.08
    lambda_rich_note: float = 0.05       # richer than baseline: reported as information
    retard_let_op: float = 2.0           # degrees more ignition retard (indirect) than baseline at the peak
    retard_stop: float = 5.0
    klop_let_op: float = 0.4             # fallback when only the 0..1 indicator is logged
    klop_stop: float = 0.8
    iat_let_op: float = 10.0             # degrees hotter intake air than baseline (ambient-corrected when both logged)
    boost_let_op_pct: float = 10.0       # more boost than baseline, percent and at least boost_let_op_kpa
    boost_let_op_kpa: float = 8.0
    torque_note_pct: float = 3.0         # percentage points of reference torque, information only
    ltft_let_op: float = 3.0             # percentage points of long-term fuel trim, whole log outside full throttle
    temp_let_op: float = 8.0             # degrees hotter coolant / oil than baseline (log maximum)
    lspi_rpm: float = 2500.0             # docs/research/tune-ecu.md 6.1: more boost/torque at low rpm and high load = LSPI area


# Forum consensus (HPA forum, tune-ecu.md 6.1, reliability L): WOT lambda quoted between 0.80 and 0.90, "not leaner than
# ~0.80". The absolute line is 0.80 and is only a floor under the relative check: a finding fires when the measured WOT
# lambda of an rpm bin is leaner than max(stock + ABS_LAMBDA_STOCK_MARGIN, ABS_LAMBDA_WOT_MAX); without a stock log the
# floor alone applies. A forum figure, never a factory limit; findings with it stay `let_op` and are labelled indicatief.
ABS_LAMBDA_WOT_MAX = 0.80
ABS_LAMBDA_STOCK_MARGIN = 0.03
BASIS_REL = "t.o.v. stock-log"
BASIS_ABS = "indicatief (forumbron)"
BASIS_MEAS = "gemeten"
_LEVEL_RANK = {"goed": 0, "let_op": 1, "stop": 2}


def _bin_of(rpm: float) -> int:
    return int(rpm // RPM_BIN)


def _bin_label(b: int) -> str:
    return f"{int(b * RPM_BIN)}-{int((b + 1) * RPM_BIN)} tpm"


@dataclass(slots=True)
class _Bin:
    vals: list[float] = field(default_factory=list)
    ts: list[float] = field(default_factory=list)

    def mean(self) -> float:
        return statistics.fmean(self.vals)

    def peak(self) -> float:
        return max(self.vals)


def _bins(log: Log, idx: list[int], col: str) -> dict[int, _Bin]:
    c, rpm = log.col(col), log.col("rpm")
    out: dict[int, _Bin] = {}
    if c is None or rpm is None:
        return out
    for i in idx:
        v, r = c[i], rpm[i]
        if v is None or r is None:
            continue
        b = out.setdefault(_bin_of(r), _Bin())
        b.vals.append(v)
        b.ts.append(log.t[i])
    return {k: b for k, b in out.items() if len(b.vals) >= BIN_MIN_SAMPLES}


def _pairs(cand: dict[int, _Bin], base: dict[int, _Bin], stat: str = "mean") -> list[tuple[int, float, float, _Bin]]:
    """(bin, candidate, baseline, candidate bin) for rpm bins that both logs have enough samples in."""
    out = []
    for b, cb in cand.items():
        bb = base.get(b)
        if bb is None:
            continue
        cv, bv = (cb.mean(), bb.mean()) if stat == "mean" else (cb.peak(), bb.peak())
        out.append((b, cv, bv, cb))
    return sorted(out, key=lambda p: p[0])


def _worst(pairs: list[tuple[int, float, float, _Bin]], sign: float = 1.0) -> tuple[int, float, float, _Bin] | None:
    """The pair with the largest signed (candidate - baseline) difference."""
    return max(pairs, key=lambda p: sign * (p[1] - p[2])) if pairs else None


def _span(b: _Bin, sign: float = 1.0) -> tuple[float, float]:
    """Evidence window of a bin: the contiguous stretch (one pull) whose mean is the most extreme in direction `sign`."""
    clusters: list[tuple[list[float], list[float]]] = []
    for t, v in zip(b.ts, b.vals):
        if clusters and t - clusters[-1][0][-1] <= WOT_GAP_MAX:
            clusters[-1][0].append(t)
            clusters[-1][1].append(v)
        else:
            clusters.append(([t], [v]))
    best = max(clusters, key=lambda c: sign * statistics.fmean(c[1]))
    return best[0][0], best[0][-1]


class _Ctx:
    def __init__(self) -> None:
        self.findings: list[Finding] = []
        self.compared: list[str] = []
        self.skipped: list[str] = []
        self.wot_compared = False        # at least one full-throttle comparison against the baseline was possible

    def add(self, level: str, text: str, signal: str = "", span: tuple[float, float] | None = None, basis: str = "") -> None:
        self.findings.append(Finding(level, text, signal, span[0] if span else None, span[1] if span else None, basis))


def analyse(log: Log, baseline: Log | None = None, thresholds: Thresholds | None = None) -> Health:
    """Judge a log. With a baseline log: relative findings ("t.o.v. stock-log"). Without: only the absolute WOT lambda
    check as `let_op` ("indicatief (forumbron)") and a verdict "onbekend" unless that check fires."""
    th = thresholds or Thresholds()
    cx = _Ctx()
    if baseline is not None and (baseline is log or (log.id and log.id == baseline.id)):
        return Health("onbekend", [], "Het log wordt met zichzelf vergeleken; kies een ander vergelijkingslog.", 0)
    if len(log) < 5:
        return Health("onbekend", [], "Te weinig meetpunten om iets te beoordelen: neem een langer log op.", 0)
    wins = detect_wot(log)
    idx = _wot_indices(log, wins)
    base_wins = detect_wot(baseline) if baseline is not None else []
    base_idx = _wot_indices(baseline, base_wins) if baseline is not None else []

    if baseline is not None:
        if not wins:
            cx.skipped.append("vol-gas-stukken (geen gevonden in dit log)")
        if not base_wins:
            cx.skipped.append("vol-gas-stukken in de stock-log")
        if wins and base_wins:
            before = len(cx.compared)
            _cmp_lambda(log, baseline, idx, base_idx, th, cx)
            _cmp_retard(log, baseline, idx, base_idx, th, cx)
            _cmp_iat(log, baseline, idx, base_idx, th, cx)
            _cmp_boost_torque(log, baseline, idx, base_idx, th, cx)
            cx.wot_compared = len(cx.compared) > before
        _cmp_trims(log, baseline, th, cx)
        _cmp_temps(log, baseline, th, cx)

    _check_lambda_abs(log, idx, cx, baseline, base_idx)       # after the relative checks: those stay primary
    worst = max((_LEVEL_RANK[f.level] for f in cx.findings), default=-1)
    if worst >= 2:
        verdict = "stop"
    elif worst == 1:
        verdict = "let_op"
    elif baseline is not None and cx.compared and cx.wot_compared:
        verdict = "goed"        # trims/temperatures alone say nothing about lean, knock or boost under load
    else:
        verdict = "onbekend"
    summary = _summary(log, baseline, wins, idx, cx, verdict)
    if baseline is not None and baseline.role != "stock":
        # Only a log the human marked as stock is called the stock-log; any other baseline is a comparison log.
        def rn(text: str) -> str:
            return text.replace("de stock-log", "het vergelijkingslog").replace("stock-log", "vergelijkingslog")
        for f in cx.findings:
            f.text, f.basis = rn(f.text), rn(f.basis)
        summary = rn(summary)
    return Health(verdict, cx.findings, summary, len(wins))


def abs_lambda_limit(stock_lambda: float | None) -> float:
    """Lean limit for one rpm bin: max(stock + margin, 0.80); just 0.80 when there is no stock value for that bin."""
    if stock_lambda is None:
        return ABS_LAMBDA_WOT_MAX
    return max(stock_lambda + ABS_LAMBDA_STOCK_MARGIN, ABS_LAMBDA_WOT_MAX)


def _check_lambda_abs(log: Log, idx: list[int], cx: _Ctx, base: Log | None = None, bidx: list[int] | None = None) -> None:
    lam = log.col("lambda_meas")
    if lam is None:
        cx.skipped.append("lambda tijdens vol gas (geen gemeten lambda in dit log)")
        return
    if not idx:
        return
    bins = _bins(log, idx, "lambda_meas")
    sbins = _bins(base, bidx or [], "lambda_meas") if base is not None else {}
    bad = []
    for b, bn in sorted(bins.items()):
        sb = sbins.get(b)
        lim = abs_lambda_limit(sb.mean() if sb is not None else None)
        if bn.mean() > lim:
            bad.append((b, bn, lim))
    if bad:
        b, bn, lim = max(bad, key=lambda p: p[1].mean() - p[2])
        cx.add("let_op",
               f"Lambda is bij vol gas rond {_bin_label(b)} gemiddeld {bn.mean():.2f}, armer dan {lim:.2f}. Die grens is de "
               f"stock-waarde plus {ABS_LAMBDA_STOCK_MARGIN:.2f}, maar nooit strakker dan {ABS_LAMBDA_WOT_MAX:.2f}: op "
               "tuning-fora wordt als doel genoemd niet armer dan ongeveer 0,80 (bereik 0,80-0,90). Dit is een indicatie uit een "
               "forumbron, geen fabrieksgrens; vergelijk met een stock-log.",
               "lambda_meas", _span(bn), BASIS_ABS)
    elif bins:
        cx.compared.append("lambda (absoluut)")


def _cmp_lambda(log: Log, base: Log, idx: list[int], bidx: list[int], th: Thresholds, cx: _Ctx) -> None:
    if log.col("lambda_meas") is None or base.col("lambda_meas") is None:
        cx.skipped.append("lambda (gemeten lambda ontbreekt in een van de logs)")
        return
    pairs = _pairs(_bins(log, idx, "lambda_meas"), _bins(base, bidx, "lambda_meas"))
    if not pairs:
        cx.skipped.append("lambda (geen gedeeld toerenbereik bij vol gas)")
        return
    cx.compared.append("lambda")
    w = _worst(pairs, 1.0)
    assert w is not None
    b, cv, bv, bn = w
    d = cv - bv
    if d >= th.lambda_lean_stop:
        cx.add("stop", f"Lambda bij vol gas is rond {_bin_label(b)} {d:.2f} armer dan in de stock-log "
                       f"({cv:.2f} tegen {bv:.2f}). Een veel armere mengselsamenstelling bij vol gas geeft meer kans op klop en "
                       "hogere uitlaattemperatuur; stop met vol gas tot dit is uitgezocht.", "lambda_meas", _span(bn), BASIS_REL)
    elif d >= th.lambda_lean_let_op:
        cx.add("let_op", f"Lambda bij vol gas is rond {_bin_label(b)} {d:.2f} armer dan in de stock-log "
                         f"({cv:.2f} tegen {bv:.2f}). Controleer of dit bedoeld is.", "lambda_meas", _span(bn), BASIS_REL)
    else:
        r = _worst(pairs, -1.0)
        assert r is not None
        if r[2] - r[1] >= th.lambda_rich_note:
            cx.add("goed", f"Lambda bij vol gas is rond {_bin_label(r[0])} rijker dan in de stock-log ({r[1]:.2f} tegen "
                           f"{r[2]:.2f}): veiliger voor de motor, wel meer brandstofverbruik.", "lambda_meas", _span(r[3], -1.0), BASIS_REL)
        else:
            cx.add("goed", "Lambda bij vol gas wijkt niet meer af van de stock-log dan de drempel "
                           f"({th.lambda_lean_let_op:.2f}).", "lambda_meas", None, BASIS_REL)


def _cmp_retard(log: Log, base: Log, idx: list[int], bidx: list[int], th: Thresholds, cx: _Ctx) -> None:
    col, unit_let, unit_stop = ("retard", th.retard_let_op, th.retard_stop)
    if log.col("retard") is None or base.col("retard") is None:
        col, unit_let, unit_stop = ("klop", th.klop_let_op, th.klop_stop)
        if log.col("klop") is None or base.col("klop") is None:
            cx.skipped.append("klop (indirect: geen ontsteking-terugname in een van de logs)")
            return
    pairs = _pairs(_bins(log, idx, col), _bins(base, bidx, col), "peak")
    if not pairs:
        cx.skipped.append("klop (indirect: geen gedeeld toerenbereik bij vol gas)")
        return
    cx.compared.append("klop (indirect)")
    w = _worst(pairs, 1.0)
    assert w is not None
    b, cv, bv, bn = w
    d = cv - bv
    what = (f"{cv:.1f} graden ontsteking teruggenomen tegen {bv:.1f} in de stock-log" if col == "retard"
            else f"klop-indicatie {cv:.2f} tegen {bv:.2f} in de stock-log")
    extra = ""
    adv = _worst(_pairs(_bins(log, idx, "advance"), _bins(base, bidx, "advance")), 1.0)
    if adv is not None and adv[1] - adv[2] > 0.5:
        extra = f" De ontstekingsvoorsprong staat ook {adv[1] - adv[2]:.1f} graden vroeger: de klopmarge is dan kleiner."
    note = " Indirect: standaard OBD heeft geen klopsensor, ook koppelingreactie van de versnellingsbak geeft dit beeld."
    if d >= unit_stop:
        cx.add("stop", f"Rond {_bin_label(b)} bij vol gas: {what}.{extra}{note} Stop met vol gas tot dit is uitgezocht.",
               col, _span(bn), BASIS_REL)
    elif d >= unit_let:
        cx.add("let_op", f"Rond {_bin_label(b)} bij vol gas: {what}.{extra}{note}", col, _span(bn), BASIS_REL)
    else:
        cx.add("goed", "Geen duidelijk extra ontsteking-terugname bij vol gas ten opzichte van de stock-log (indirecte meting).",
               col, None, BASIS_REL)


def _ambient_median(log: Log) -> float | None:
    a = log.col("ambient")
    if a is None:
        return None
    return statistics.median([v for v in a if v is not None])


def _cmp_iat(log: Log, base: Log, idx: list[int], bidx: list[int], th: Thresholds, cx: _Ctx) -> None:
    ci, bi = log.col("iat"), base.col("iat")
    if ci is None or bi is None:
        cx.skipped.append("inlaattemperatuur (ontbreekt in een van de logs)")
        return
    cv = [ci[i] for i in idx if ci[i] is not None]
    bv = [bi[i] for i in bidx if bi[i] is not None]
    if not cv or not bv:
        cx.skipped.append("inlaattemperatuur (geen meetwaarden bij vol gas)")
        return
    ca, ba = _ambient_median(log), _ambient_median(base)
    corrected = ca is not None and ba is not None
    c_peak = max(cv) - (ca if corrected else 0.0)
    b_peak = max(bv) - (ba if corrected else 0.0)
    d = c_peak - b_peak
    cx.compared.append("inlaattemperatuur")
    ts = [log.t[i] for i in idx if ci[i] is not None]
    how = "gecorrigeerd voor de buitentemperatuur" if corrected else "buitentemperatuur niet gelogd: een warmere dag geeft hetzelfde"
    if d >= th.iat_let_op:
        cx.add("let_op", f"De inlaatlucht wordt bij vol gas {d:.0f} graden heter dan in de stock-log ({how}). "
                         "Warmere inlaatlucht geeft minder klopmarge; kijk naar intercooler en omstandigheden.",
               "iat", (min(ts), max(ts)), BASIS_REL)
    else:
        cx.add("goed", f"Inlaattemperatuur bij vol gas wijkt minder dan {th.iat_let_op:.0f} graden af van de stock-log ({how}).",
               "iat", None, BASIS_REL)


def _cmp_boost_torque(log: Log, base: Log, idx: list[int], bidx: list[int], th: Thresholds, cx: _Ctx) -> None:
    for col, label in (("boost", "Turbodruk"), ("torque", "Werkelijk koppel")):
        if log.col(col) is None or base.col(col) is None:
            cx.skipped.append(f"{label.lower()} (ontbreekt in een van de logs)")
            continue
        pairs = _pairs(_bins(log, idx, col), _bins(base, bidx, col))
        if not pairs:
            cx.skipped.append(f"{label.lower()} (geen gedeeld toerenbereik bij vol gas)")
            continue
        cx.compared.append(label.lower())
        unit = "kPa" if col == "boost" else "%-punt"
        w = _worst(pairs, 1.0)
        assert w is not None
        b, cv, bv, bn = w
        d = cv - bv
        lspi = [p for p in pairs if p[0] * RPM_BIN < th.lspi_rpm and p[1] - p[2] > 0]
        if col == "boost":
            more = d >= th.boost_let_op_kpa and bv > 0 and d / bv * 100 >= th.boost_let_op_pct
            lspi_hit = [p for p in lspi if p[1] - p[2] >= th.boost_let_op_kpa and p[2] > 0
                        and (p[1] - p[2]) / p[2] * 100 >= th.boost_let_op_pct]
        else:
            more = d >= th.torque_note_pct * 2
            lspi_hit = [p for p in lspi if p[1] - p[2] >= th.torque_note_pct * 2]
        if lspi_hit:
            p = lspi_hit[0]
            cx.add("let_op", f"{label} is rond {_bin_label(p[0])} bij vol gas {p[1] - p[2]:.0f} {unit} hoger dan in de stock-log "
                             f"({p[1]:.0f} tegen {p[2]:.0f}). Onder {th.lspi_rpm:.0f} tpm bij hoge last is er kans op LSPI "
                             "(voortijdige ontsteking); meer druk of koppel daar wordt afgeraden.",
                   col, _span(p[3]), BASIS_REL)
        elif more:
            cx.add("let_op", f"{label} is rond {_bin_label(b)} bij vol gas {d:.0f} {unit} hoger dan in de stock-log "
                             f"({cv:.0f} tegen {bv:.0f}). Controleer of dit bedoeld is en houd klop en lambda in de gaten.",
                   col, _span(bn), BASIS_REL)
        elif abs(d) >= th.torque_note_pct or (col == "boost" and round(abs(d)) >= 1):
            # an identical log (delta rounds to 0) is not a finding: "0 kPa lager" said nothing
            sign = "hoger" if d > 0 else "lager"
            cx.add("goed", f"{label} bij vol gas is {abs(d):.0f} {unit} {sign} dan in de stock-log (rond {_bin_label(b)}).",
                   col, None, BASIS_REL)


def _cmp_trims(log: Log, base: Log, th: Thresholds, cx: _Ctx) -> None:
    lc, lb = log.col("ltft"), base.col("ltft")
    if lc is None or lb is None:
        cx.skipped.append("lange brandstofcorrectie (ontbreekt in een van de logs)")
        return

    def mean_running(lg: Log, c: list[float | None]) -> tuple[float, float, float] | None:
        rpm = lg.col("rpm")
        pts = [(lg.t[i], c[i]) for i in range(len(lg)) if c[i] is not None and (rpm is None or (rpm[i] or 0) > 500)]
        if len(pts) < 10:
            return None
        return statistics.fmean(v for _t, v in pts), pts[0][0], pts[-1][0]

    a, b = mean_running(log, lc), mean_running(base, lb)
    if a is None or b is None:
        cx.skipped.append("lange brandstofcorrectie (te weinig meetpunten)")
        return
    cx.compared.append("brandstofcorrectie")
    d = a[0] - b[0]
    if abs(d) >= th.ltft_let_op:
        cx.add("let_op", f"De lange brandstofcorrectie is gemiddeld {a[0]:.1f}% tegen {b[0]:.1f}% in de stock-log "
                         f"({d:+.1f} %-punt). Dat kan wijzen op een afstemming die niet past, een lek of een sensor; "
                         "meet opnieuw na een rit.", "ltft", (a[1], a[2]), BASIS_REL)
    else:
        cx.add("goed", f"Lange brandstofcorrectie ({a[0]:.1f}%) ligt dicht bij de stock-log ({b[0]:.1f}%).", "ltft", None, BASIS_REL)


def _cmp_temps(log: Log, base: Log, th: Thresholds, cx: _Ctx) -> None:
    for col, label in (("coolant", "koelvloeistof"), ("oil", "olie")):
        c, b = log.col(col), base.col(col)
        if c is None or b is None:
            cx.skipped.append(f"{label}temperatuur (ontbreekt in een van de logs)")
            continue
        cv, bv = max(v for v in c if v is not None), max(v for v in b if v is not None)
        cx.compared.append(f"{label}temperatuur")
        d = cv - bv
        if d >= th.temp_let_op:
            i = max((i for i, v in enumerate(c) if v is not None), key=lambda i: c[i] or -1e9)
            cx.add("let_op", f"De hoogste {label}temperatuur is {cv:.0f} graden tegen {bv:.0f} in de stock-log. "
                             "Een warmere dag of een langere rit geeft hetzelfde; check bij twijfel de koeling.",
                   col, (log.t[i], log.t[i]), BASIS_REL)
        else:
            cx.add("goed", f"Hoogste {label}temperatuur ({cv:.0f} graden) ligt niet duidelijk boven de stock-log ({bv:.0f}).",
                   col, None, BASIS_REL)


def _wot_measurements(log: Log, idx: list[int]) -> list[str]:
    parts: list[str] = []
    for col, label, unit, fn in (("boost", "hoogste turbodruk", "kPa", max), ("lambda_meas", "gemiddelde lambda", "", None),
                                 ("iat", "hoogste inlaattemperatuur", "°C", max), ("retard", "grootste ontsteking-terugname", "°", max)):
        c = log.col(col)
        if c is None:
            continue
        vals = [c[i] for i in idx if c[i] is not None]
        if not vals:
            continue
        v = fn(vals) if fn else statistics.fmean(vals)
        parts.append(f"{label} " + f"{v:.2f}".rstrip("0").rstrip(".") + (f" {unit}" if unit else ""))
    return parts


def _summary(log: Log, baseline: Log | None, wins: list[WotWindow], idx: list[int], cx: _Ctx, verdict: str) -> str:
    out: list[str] = []
    if wins:
        out.append(f"{len(wins)} vol-gas-stuk{'ken' if len(wins) != 1 else ''} gevonden "
                   f"({sum(w.duration for w in wins):.0f} s in totaal).")
    else:
        out.append("Geen vol-gas-stuk gevonden (gaspedaal of gasklep minstens 90% en toerental minstens 1800 voor 1,5 s). "
                   "Rij een korte, veilige trekkende acceleratie en neem die op.")
    if baseline is None:
        out.append("Er is geen stock-log om mee te vergelijken, dus er is geen oordeel over de motorgezondheid: neem eerst "
                   "een log op met de originele kalibratie en markeer die als stock.")
        if cx.skipped:
            out.append("Niet beoordeeld: " + "; ".join(dict.fromkeys(cx.skipped)) + ".")
        m = _wot_measurements(log, idx)
        if m:
            out.append("Gemeten bij vol gas: " + ", ".join(m) + ".")
    else:
        tag = "" if baseline.role == "stock" else " (die is niet als stock gemarkeerd)"
        out.append(f"Vergeleken met log '{baseline.name}'{tag}.")
        if cx.compared:
            out.append("Vergeleken: " + ", ".join(dict.fromkeys(cx.compared)) + ".")
        if cx.skipped:
            out.append("Niet te vergelijken: " + "; ".join(dict.fromkeys(cx.skipped)) + ".")
        if not cx.compared:
            out.append("Er kon niets betrouwbaar vergeleken worden.")
        elif not cx.wot_compared and verdict == "onbekend":
            out.append("Er kon niets bij vol gas vergeleken worden (lambda, klop, inlaattemperatuur en turbodruk blijven "
                       "onbeoordeeld), dus er is geen oordeel. Neem in beide logs een korte, veilige trekkende acceleratie op.")
    out.append("Drempels t.o.v. de stock-log zijn vuistregels van AutoCAN, geen fabrieksgrenzen. Niet getest op een echte auto.")
    return " ".join(out)


def health_json(h: Health) -> dict:
    """JSON-safe dict of a Health (dataclass with slots)."""
    return asdict(h)


def wot_json(log: Log) -> list[dict]:
    return [{"t_from": w.t_from, "t_to": w.t_to, "source": w.source, "gear": w.gear, "duration": round(w.duration, 2)}
            for w in detect_wot(log)]


# ---- A-B-A fuel comparison -----------------------------------------------------------------------------------------------
# docs/research/tune-ecu.md 6.3: no promised percentage; method = A-B-A on the same route, fuel from tank or measured
# injection, NOT from the OBD "verbruik" estimate (assumes lambda=stoich); gains of 1-2 % vanish in measurement noise.
ABA_MIN_EFFECT_PCT = 2.0        # smaller differences are called indistinguishable (research: 1-2 % vanishes in noise)
ABA_DIST_WARN = 0.10            # relative distance difference between runs
ABA_DIST_BAD = 0.25
ABA_SPEED_WARN = 0.15           # relative difference of average speed
ABA_AMBIENT_WARN = 8.0          # degrees C


@dataclass(slots=True)
class FuelRun:
    label: str
    distance_km: float
    fuel_l: float
    duration_s: float | None = None
    avg_speed_kmh: float | None = None
    ambient_c: float | None = None
    estimated: bool = False          # True: fuel from the OBD estimate column, not from the tank / injection

    @property
    def l100(self) -> float | None:
        if self.distance_km <= 0 or self.fuel_l <= 0:
            return None
        return self.fuel_l / self.distance_km * 100.0


def _integrate(log: Log, col: str, scale: float = 1.0, dt_max: float = 2.0) -> float | None:
    """Trapezoid of a column over time; samples further apart than dt_max or with unknown values add nothing."""
    c = log.col(col)
    if c is None:
        return None
    total = 0.0
    for i in range(1, len(log)):
        a, b = c[i - 1], c[i]
        dt = log.t[i] - log.t[i - 1]
        if a is None or b is None or dt <= 0 or dt > dt_max:
            continue
        total += (a + b) / 2.0 * dt * scale
    return total


def fuel_run_from_log(log: Log, *, fuel_l: float | None = None, distance_km: float | None = None, label: str = "") -> FuelRun:
    """Distance from the speed column (unless given) and fuel from the tank figure (unless absent: then the OBD estimate)."""
    dist = distance_km if distance_km is not None else _integrate(log, "speed", 1.0 / 3600.0)
    if dist is None:
        raise DatalogError(_t("Geen afstand bekend: geef de gereden kilometers op of log de snelheid mee."))
    estimated = fuel_l is None
    if fuel_l is None:
        fuel_l = _integrate(log, "fuel_lh", 1.0 / 3600.0)
        if fuel_l is None:
            raise DatalogError(_t("Geen brandstofhoeveelheid bekend: geef de getankte liters op."))
    dur = log.duration or None
    avg = (dist / (dur / 3600.0)) if dur else None
    return FuelRun(label or log.name, float(dist), float(fuel_l), dur, avg, _ambient_median(log), estimated)


@dataclass(slots=True)
class AbaResult:
    verdict: str                      # "lager" | "hoger" | "niet_te_onderscheiden" | "onbetrouwbaar"
    l100_a1: float | None = None
    l100_b: float | None = None
    l100_a2: float | None = None
    delta_pct: float | None = None    # B versus the mean of the two A runs; negative = B uses less
    noise_pct: float | None = None    # spread between the two A runs
    warnings: list[str] = field(default_factory=list)
    text_nl: str = ""


def compare_aba(a1: FuelRun, b: FuelRun, a2: FuelRun, min_effect_pct: float = ABA_MIN_EFFECT_PCT) -> AbaResult:
    """A (stock) - B (tune) - A (stock) fuel comparison. The two A runs show how large the run-to-run noise is; B only
    counts as different when it differs by more than that noise and more than `min_effect_pct`."""
    res = AbaResult("onbetrouwbaar")
    runs = (a1, b, a2)
    vals = [r.l100 for r in runs]
    if any(v is None for v in vals):
        res.warnings.append("Een van de ritten heeft geen geldige afstand of brandstofhoeveelheid.")
        res.text_nl = "Vergelijking niet mogelijk: " + res.warnings[0]
        return res
    la1, lb, la2 = (float(v) for v in vals if v is not None)
    res.l100_a1, res.l100_b, res.l100_a2 = round(la1, 2), round(lb, 2), round(la2, 2)
    mean_a = (la1 + la2) / 2.0
    res.delta_pct = round((lb - mean_a) / mean_a * 100.0, 2)
    res.noise_pct = round(abs(la1 - la2) / mean_a * 100.0, 2)
    dmax = max(r.distance_km for r in runs)
    dmin = min(r.distance_km for r in runs)
    spread = (dmax - dmin) / dmax
    bad = False
    if spread > ABA_DIST_BAD:
        res.warnings.append(f"De ritten verschillen {spread * 100:.0f}% in afstand: niet dezelfde route, dus niet vergelijkbaar.")
        bad = True
    elif spread > ABA_DIST_WARN:
        res.warnings.append(f"De ritten verschillen {spread * 100:.0f}% in afstand; neem dezelfde route.")
    sp = [r.avg_speed_kmh for r in runs if r.avg_speed_kmh]
    if len(sp) == 3 and (max(sp) - min(sp)) / max(sp) > ABA_SPEED_WARN:
        res.warnings.append("De gemiddelde snelheid verschilt sterk tussen de ritten (verkeer of andere rijstijl telt mee).")
    am = [r.ambient_c for r in runs if r.ambient_c is not None]
    if len(am) == 3 and max(am) - min(am) > ABA_AMBIENT_WARN:
        res.warnings.append("De buitentemperatuur verschilt meer dan 8 graden tussen de ritten; dat beinvloedt het verbruik.")
    if any(r.estimated for r in runs):
        res.warnings.append("Minstens een rit gebruikt de OBD-schatting van het verbruik; die gaat uit van lambda 1 en is "
                            "niet geschikt om kleine verschillen te bewijzen. Gebruik getankte liters of gemeten injectie.")
    if bad:
        res.text_nl = "Onbetrouwbaar: " + " ".join(res.warnings)
        return res
    threshold = max(res.noise_pct, min_effect_pct)
    if abs(res.delta_pct) <= threshold:
        res.verdict = "niet_te_onderscheiden"
        res.text_nl = (f"Verbruik tune {lb:.2f} l/100 km tegen gemiddeld {mean_a:.2f} voor stock ({res.delta_pct:+.1f}%). "
                       f"De twee stock-ritten verschillen onderling {res.noise_pct:.1f}%; een verschil van minder dan "
                       f"{threshold:.1f}% is niet van meetruis te onderscheiden. Er is dus geen verbruiksverschil aangetoond.")
    else:
        res.verdict = "lager" if res.delta_pct < 0 else "hoger"
        word = "minder" if res.delta_pct < 0 else "meer"
        res.text_nl = (f"Verbruik tune {lb:.2f} l/100 km tegen gemiddeld {mean_a:.2f} voor stock: {abs(res.delta_pct):.1f}% "
                       f"{word}, meer dan de ruis tussen de stock-ritten ({res.noise_pct:.1f}%). Het blijft een meting van "
                       "een paar ritten; herhaal bij twijfel.")
    if res.warnings:
        res.text_nl += " Let op: " + " ".join(res.warnings)
    return res


def aba_json(r: AbaResult) -> dict:
    return asdict(r)


# ---- query + compare (docs/V4.md v4.1: an agent reads a log in pieces) ---------------------------------------------------
QUERY_MAX_POINTS = 2000
COMPARE_COLUMNS = ("boost", "map", "lambda", "lambda_meas", "lambda_cmd", "iat", "advance", "retard", "klop", "torque",
                   "power_kw", "load", "throttle", "pedal", "rpm", "speed", "coolant", "oil")
_WHERE_RE = re.compile(r"^\s*([a-z][a-z0-9_]{0,23})\s*(>=|<=|==|!=|>|<)\s*(-?\d+(?:[.,]\d+)?)\s*$")
_OPS: dict[str, Callable[[float, float], bool]] = {
    ">": lambda a, b: a > b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b, "!=": lambda a, b: a != b}


def parse_where(text: str | None) -> list[tuple[str, str, float]]:
    """`pedal>90 and rpm>=3000` (also `&&` between parts; 1,5 = 1.5). Only column-operator-number; nothing is evaluated."""
    if text is None or not str(text).strip():
        return []
    parts = re.split(r"\s+and\s+|\s*&&\s*", str(text).strip()[:300], flags=re.IGNORECASE)
    out = []
    for part in parts:
        m = _WHERE_RE.match(part)
        if m is None:
            raise DatalogError(_t("Filter '{v}' begrijp ik niet. Gebruik bv. pedal>90 of rpm>=3000 and boost<150.", v=part[:40]))
        out.append((m.group(1), m.group(2), float(m.group(3).replace(",", "."))))
    if len(out) > 8:
        raise DatalogError(_t("Hoogstens 8 filtervoorwaarden."))
    return out


def _units_of(log: Log) -> dict[str, str]:
    meta_cols = log.meta.get("columns") if isinstance(log.meta.get("columns"), dict) else {}
    out = {}
    for c in log.cols:
        e = meta_cols.get(c)
        out[c] = str(e.get("unit", "")) if isinstance(e, dict) else COLUMN_UNITS.get(c, "")
    return out


def _stats(vals: list[float]) -> dict:
    if not vals:
        return {"n": 0, "min": None, "max": None, "mean": None}
    return {"n": len(vals), "min": round(min(vals), 4), "max": round(max(vals), 4),
            "mean": round(statistics.fmean(vals), 4)}


def query_log(log: Log, columns: list[str] | None = None, t_from: float | None = None, t_to: float | None = None,
              max_points: int = 500, where: str | None = None) -> dict:
    """Rows of a stored log in a time range (seconds from the first row), optionally filtered, thinned to max_points by
    taking every n-th matching row. Stats are over ALL matching rows, not only the returned ones."""
    if columns:
        bad = [c for c in columns if c not in log.cols]
        if bad:
            raise DatalogError(_t("Kolom '{v}' staat niet in deze log. Kolommen: {v2}.", v=str(bad[0])[:40], v2=', '.join(log.cols)))
        cols = list(dict.fromkeys(columns))
    else:
        cols = [c for c in log.cols if log.col(c) is not None]
    conds = parse_where(where)
    for c, _op, _v in conds:
        if c not in log.cols:
            raise DatalogError(_t("Filterkolom '{c}' staat niet in deze log.", c=c))
    max_points = max(1, min(QUERY_MAX_POINTS, int(max_points)))
    t0 = log.t[0] if log.t else 0.0
    lo = _num(t_from)
    hi = _num(t_to)
    idx: list[int] = []
    for i, tt in enumerate(log.t):
        rel = tt - t0
        if lo is not None and rel < lo:
            continue
        if hi is not None and rel > hi:
            continue
        ok = True
        for c, op, v in conds:
            x = log.cols[c][i]
            if x is None or not _OPS[op](x, v):
                ok = False
                break
        if ok:
            idx.append(i)
    step = max(1, math.ceil(len(idx) / max_points))
    picked = idx[::step]
    rows = [[round(log.t[i] - t0, 3), *[log.cols[c][i] for c in cols]] for i in picked]
    stats = {c: _stats([log.cols[c][i] for i in idx if log.cols[c][i] is not None]) for c in cols}
    notes = [n for n in (log.meta.get("annotations") or []) if isinstance(n, dict) and isinstance(n.get("t"), (int, float))
             and (lo is None or n["t"] >= lo) and (hi is None or n["t"] <= hi)]
    units = _units_of(log)
    return {"id": log.id, "name": log.name, "columns": cols, "units": {c: units.get(c, "") for c in cols},
            "row_format": ["t", *cols], "rows": rows, "matched": len(idx), "returned": len(rows), "step": step,
            "stats": stats, "annotations": notes[:100], "where": [f"{c}{op}{v:g}" for c, op, v in conds],
            "duration_s": round(log.duration, 3),
            "text": "t = seconden vanaf het begin van de log; leeg (null) = onbekend op dat moment."}


def wot_stats(log: Log) -> list[dict]:
    """Per full-throttle window: time, gear, and min/mean/max of the tuning columns that were logged."""
    out = []
    t0 = log.t[0] if log.t else 0.0
    for n, w in enumerate(detect_wot(log), 1):
        idx = [i for i in range(w.i0, w.i1 + 1) if log.t[i] - w.t_from >= WOT_SETTLE] or list(range(w.i0, w.i1 + 1))
        cols = {}
        for c in COMPARE_COLUMNS:
            col = log.col(c)
            if col is None:
                continue
            cols[c] = _stats([col[i] for i in idx if col[i] is not None])
        out.append({"n": n, "t_from": round(w.t_from - t0, 3), "t_to": round(w.t_to - t0, 3),
                    "duration": round(w.duration, 2), "gear": w.gear, "source": w.source, "stats": cols})
    return out


def compare_logs(a: Log, b: Log) -> dict:
    """Two logs side by side: per WOT window stats of each, and per rpm bin (500 tpm, WOT samples after the settle time)
    the mean of each tuning column in A and B with the difference B - A. Only what both logs measured is compared."""
    wa, wb = detect_wot(a), detect_wot(b)
    ia, ib = _wot_indices(a, wa), _wot_indices(b, wb)
    ua, ub = _units_of(a), _units_of(b)
    bins: list[dict] = []
    for c in COMPARE_COLUMNS:
        if c == "rpm":
            continue
        ba, bb = _bins(a, ia, c), _bins(b, ib, c)
        for k in sorted(set(ba) & set(bb)):
            ma, mb = ba[k].mean(), bb[k].mean()
            bins.append({"column": c, "unit": ua.get(c) or ub.get(c, ""), "rpm": _bin_label(k), "a_mean": round(ma, 4),
                         "b_mean": round(mb, 4), "delta": round(mb - ma, 4), "a_n": len(ba[k].vals), "b_n": len(bb[k].vals)})
    only_a = sorted(c for c in COMPARE_COLUMNS if a.col(c) is not None and b.col(c) is None)
    only_b = sorted(c for c in COMPARE_COLUMNS if b.col(c) is not None and a.col(c) is None)
    notes = []
    if not wa or not wb:
        notes.append("Minstens één log heeft geen vol-gas-stuk (pedaal/gasklep >= 90 % en toerental >= 1800 tpm, "
                     "minstens 1,5 s): per toerental vergelijken kan dan niet.")
    notes.append("Verschillen zijn gemeten in deze twee logs; weer, brandstof, versnelling en warmte tellen mee. "
                 "Herhaal een rit voordat je een conclusie trekt.")
    return {"a": {"id": a.id, "name": a.name, "wot": wot_stats(a)}, "b": {"id": b.id, "name": b.name, "wot": wot_stats(b)},
            "bins": bins, "only_in_a": only_a, "only_in_b": only_b, "notes_nl": notes}
