"""Record every live value of the SignalBus to one CSV file, play it back in the browser, export it as a table.

File: t,key,value,unit,label (one change per line). Playback never publishes into the SignalBus: a recorded speed must never
reach the guard as if it were the car's."""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import math
import re
import time
from pathlib import Path
from typing import Any

from ..core.model import NotConnected
from ..i18n import t as _t
from ..session.errors import BadRequest, NotFound

log = logging.getLogger("autocan.obdx.record")

MAX_ROWS = 1_000_000
MAX_BYTES = 80 * 1024 * 1024
FLUSH_EVERY = 1.0
NAME_RE = re.compile(r"^\d{8}-\d{6}\.csv$")
HEADER = ["t", "key", "value", "unit", "label"]


def _safe(cell: str) -> str:
    """A text that a spreadsheet would run as a formula gets a quote in front."""
    return "'" + cell if cell[:1] in ("=", "+", "-", "@", "\t", "\r") else cell


class Recorder:
    def __init__(self, session: Any, home: Path | None = None):
        self.s = session
        self.dir = (home or session.home) / "waarden"
        self.name: str | None = None
        self.rows = 0
        self.started = 0.0
        self._buf: list[list] = []
        self._off = None
        self._task: asyncio.Task | None = None

    def status(self) -> dict:
        return {"running": self.name is not None, "name": self.name, "rows": self.rows, "since": self.started or None}

    def _on_signal(self, sig: Any) -> None:       # O(1), no disk here
        if self.rows >= MAX_ROWS or not isinstance(sig.value, (int, float, str, bool)):
            return
        self.rows += 1
        v = int(sig.value) if isinstance(sig.value, bool) else sig.value
        self._buf.append([round(sig.t, 3), _safe(sig.key), _safe(v) if isinstance(v, str) else v, sig.unit, _safe(sig.label or "")])

    async def start(self) -> dict:
        if self.name is None:
            if self.s.conn.connected_adapter() is None:
                raise NotConnected(_t("Geen adapter verbonden."))
            self.name = time.strftime("%Y%m%d-%H%M%S") + ".csv"
            self.rows, self.started, self._buf = 0, time.time(), []
            await asyncio.to_thread(self._write, self.dir / self.name, [HEADER], "w")
            self._off = self.s.bus.subscribe(self._on_signal)
            self._task = asyncio.create_task(self._run(), name="obdx-record")
        return self.status()

    @staticmethod
    def _write(path: Path, rows: list[list], mode: str = "a") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open(mode, encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerows(rows)

    async def _flush(self) -> None:
        if self.name and self._buf:
            rows, self._buf = self._buf, []
            await asyncio.to_thread(self._write, self.dir / self.name, rows)

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(FLUSH_EVERY)
            try:
                await self._flush()
                if self.rows >= MAX_ROWS or (self.dir / self.name).stat().st_size > MAX_BYTES:
                    log.warning("Opname van waarden is vol; gestopt")
                    self._task = None
                    await self.stop()
                    return
            except OSError:
                log.exception("waarden opnemen mislukt")

    async def stop(self) -> dict:
        if self._off:
            self._off()
            self._off = None
        task, self._task = self._task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._flush()
        out = {**self.status(), "running": False}
        self.name = None
        return out

    # ---- reading back -------------------------------------------------------------------------------
    def list(self) -> list[dict]:
        if not self.dir.is_dir():
            return []
        return [{"name": p.name, "size": p.stat().st_size} for p in sorted(self.dir.glob("*.csv"), reverse=True)
                if NAME_RE.match(p.name)]

    def path(self, name: str) -> Path:
        if not NAME_RE.match(name or "") or not (self.dir / name).is_file():
            raise NotFound(_t("Deze opname is niet gevonden."))
        return self.dir / name

    def delete(self, name: str) -> None:
        if name == self.name:
            raise BadRequest(_t("Stop eerst de opname."))
        self.path(name).unlink()


def load(path: Path) -> dict[str, dict]:
    """{key: {unit, label, pts: [[t, v]]}}; damaged lines are skipped."""
    out: dict[str, dict] = {}
    with path.open(encoding="utf-8", errors="replace", newline="") as fh:
        for i, row in enumerate(csv.reader(fh)):
            if i > MAX_ROWS:
                break
            if len(row) != 5 or row[0] == "t":
                continue
            try:
                t = float(row[0])
            except ValueError:
                continue
            try:
                v: Any = float(row[2])
                if not math.isfinite(v):
                    continue
            except ValueError:
                v = row[2]
            s = out.setdefault(row[1], {"unit": row[3], "label": row[4], "pts": []})
            s["pts"].append([t, v])
    return out


def thin(series: dict[str, dict], points: int = 2000) -> dict:
    """At most `points` samples per value, plus the time span."""
    ts = [p[0] for s in series.values() for p in (s["pts"][:1] + s["pts"][-1:])]
    for s in series.values():
        n = len(s["pts"])
        if n > points:
            step = n / points
            s["pts"] = [s["pts"][int(i * step)] for i in range(points - 1)] + [s["pts"][-1]]
    return {"t0": min(ts) if ts else None, "t1": max(ts) if ts else None, "series": series}


def wide_csv(series: dict[str, dict]) -> str:
    """One column per value, one row per moment (steps of 0.1 s), empty until a value was first seen."""
    keys = sorted(series)
    rows: dict[float, dict] = {}
    for k in keys:
        for t, v in series[k]["pts"]:
            rows.setdefault(round(t, 1), {})[k] = v
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["t"] + [f"{k} ({series[k]['unit']})" if series[k]["unit"] else k for k in keys])
    last: dict = {}
    for t in sorted(rows):
        last.update(rows[t])
        w.writerow([t] + [last.get(k, "") for k in keys])
    return buf.getvalue()
