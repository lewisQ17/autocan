"""Log bookmark: one tap while driving to mark "this just happened" (a sporadic fault, a noise, a hesitation).

Torque users asked for exactly this (docs/research/wishes.md 4.1, torque-bhp.com feature request): a marker in the log for faults that
come and go. The bookmark is written to the running CAN recording (when there is one, via the recorder's own mark) AND to
<home>/bookmarks.jsonl together with a few readings (speed, rpm, coolant, voltage, load) and the trip id, so it is useful without a
recording too. No position is stored. Read-only toward the car.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Callable

from ..session.errors import BadRequest
from .common import text

log = logging.getLogger("autocan.extras.bookmarks")

KEYS = ("speed", "rpm", "coolant_temp", "engine_load", "ecu_voltage", "systeem.accu", "throttle", "pedal_d", "afgeleid.versnelling")
MAX_KEEP = 2000


class Bookmarks:
    def __init__(self, home: Path, bus: Any, mark_recording: Callable[[str], Any] | None = None,
                 trip_status: Callable[[], dict] | None = None, clock: Callable[[], float] = time.time):
        self.path = Path(home) / "bookmarks.jsonl"
        self._bus = bus
        self._mark = mark_recording
        self._trip = trip_status or (lambda: {"running": False})
        self._clock = clock

    def add(self, note: Any = None) -> dict:
        n = text(note, "De notitie", 200) if note is not None else None
        now = self._clock()
        values = {}
        for k in KEYS:
            v = self._bus.fresh(k, 5.0, now) if self._bus is not None else None
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                values[k] = round(float(v), 2)
        try:
            st = self._trip() or {}
        except Exception:  # noqa: BLE001
            st = {}
        rec = {"t": round(now, 3), "note": n or "markering", "trip_id": st.get("id") if st.get("running") else None, "values": values}
        where = []
        if self._mark is not None:
            try:
                self._mark(f"Markering: {rec['note']}")
                where.append("opname")
            except BadRequest:
                pass                                   # no recording is running: the bookmark list still has it
            except Exception:  # noqa: BLE001
                log.exception("markering in opname faalde")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
            where.append("markeringen")
        except OSError as e:
            log.error("markering bewaren mislukt: %s", e)
            if not where:
                raise BadRequest("De markering kon niet bewaard worden: " + (e.strerror or str(e))) from None
        return {"ok": True, **rec, "saved_in": where,
                "text_nl": "Markering bewaard" + (" in de opname en de lijst." if len(where) == 2 else " in de lijst (er loopt geen opname).")}

    def list(self, limit: int = 200) -> list[dict]:
        out: list[dict] = []
        try:
            with open(self.path, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        o = json.loads(line)
                        if isinstance(o, dict) and "t" in o:
                            out.append(o)
                    except ValueError:
                        continue
        except FileNotFoundError:
            return []
        except OSError as e:
            log.error("markeringen lezen mislukt: %s", e)
            return []
        if len(out) > MAX_KEEP:
            self._trim(out[-MAX_KEEP:])
        return out[-max(1, min(int(limit), MAX_KEEP)):][::-1]

    def _trim(self, keep: list[dict]) -> None:
        try:
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text("".join(json.dumps(o, ensure_ascii=False, separators=(",", ":")) + "\n" for o in keep), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            log.exception("markeringen inkorten faalde")
