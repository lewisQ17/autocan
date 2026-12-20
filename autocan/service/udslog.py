"""UDS log for the dockable log panel (docs/V6.md §7): ring buffer of 2000 entries, pushed as WS event 'uds'.

SecurityAccess data never lands here: a 0x27 request or 0x67 answer keeps only service + sub-function, the rest is 'xx'."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Callable

SIZE = 2000
SOURCES = ("console", "service", "scan", "module", "display", "replace")


def mask_hex(hex_str: str) -> str:
    h = str(hex_str or "").replace(" ", "").lower()
    if h[:2] in ("27", "67") and len(h) > 4:
        return h[:4] + "xx"
    return h


def service_nl(hex_str: str) -> str:
    h = str(hex_str or "")
    try:
        sid = int(h[:2], 16)
    except ValueError:
        return ""
    try:
        from ..kb import uds_info
        if sid == 0x7F and len(h) >= 4:
            return "Geweigerd: " + uds_info.service_name(int(h[2:4], 16))
        if 0x40 <= sid < 0x80 and sid != 0x7F:
            return "Antwoord: " + uds_info.service_name(sid - 0x40)
        return uds_info.service_name(sid)
    except Exception:  # noqa: BLE001 - a label only
        return f"Dienst {sid:02X}"


class UdsLog:
    def __init__(self, emit: Callable[[str, Any], None] | None = None, size: int = SIZE, clock=time.time):
        self._emit = emit
        self._ring: deque[dict] = deque(maxlen=size)
        self._seq = 0
        self._clock = clock
        self._lock = threading.Lock()

    def add(self, entry: dict) -> int:
        hx = mask_hex(entry.get("hex") or "")
        e = {"seq": 0, "t": entry.get("t") or self._clock(), "dir": entry.get("dir") if entry.get("dir") in ("tx", "rx", "nrc", "info") else "info",
             "tx_id": entry.get("tx_id"), "rx_id": entry.get("rx_id"), "ext": bool(entry.get("ext")), "bus": entry.get("bus") or 0,
             "hex": hx, "service_nl": entry.get("service_nl") or service_nl(hx), "note_nl": entry.get("note_nl"),
             "source": entry.get("source") if entry.get("source") in SOURCES else "console", "ecu_key": entry.get("ecu_key")}
        with self._lock:
            self._seq += 1
            e["seq"] = self._seq
            self._ring.append(e)
        if self._emit is not None:
            try:
                self._emit("uds", dict(e))
            except Exception:  # noqa: BLE001 - the log never breaks a request
                pass
        return e["seq"]

    def since(self, seq: int = 0) -> dict:
        with self._lock:
            return {"entries": [dict(e) for e in self._ring if e["seq"] > seq], "seq": self._seq}


def log_of(session: Any) -> UdsLog | None:
    v6 = getattr(session, "v6", None)
    return getattr(v6, "udslog", None) if v6 is not None else None
