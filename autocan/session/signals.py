"""SignalBus: one namespace of named live values for meters, trips, scripts and AI (lead-owned contract).

Producers: LivePoller (OBD PIDs), DerivedSignals (gear, boost, ...), MonitorAggregator (DBC signals), learned signals.
Consumers subscribe or read `get()`. Publishing is synchronous and must stay cheap; a consumer that raises is logged
and never breaks the producer. Runs on the event loop only.

Key rules: lowercase ASCII, PID keys come from kb.pids (`PidDef.key`), DBC signals are `dbc.<MESSAGE>.<SIGNAL>`,
learned signals `geleerd.<naam>`, derived values `afgeleid.<naam>`. Dutch script aliases live in ALIASES.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

log = logging.getLogger("autocan.session.signals")

STALE_AFTER = 3.0   # seconds; a value older than this is treated as unknown by fresh()


@dataclass(slots=True)
class Signal:
    key: str
    value: Any                # float | int | str | bool
    unit: str = ""
    source: str = ""          # "obd" | "dbc" | "afgeleid" | "geleerd" | "systeem"
    label: str = ""           # Dutch label for the UI
    t: float = 0.0

    def to_json(self) -> dict:
        return {"key": self.key, "v": self.value, "u": self.unit, "src": self.source, "label": self.label,
                "t": round(self.t, 3)}


Listener = Callable[[Signal], None]


class SignalBus:
    def __init__(self) -> None:
        self._values: dict[str, Signal] = {}
        self._subs: list[Listener] = []
        self._ttl: dict[str, float] = {}      # key -> seconds a value stays current (slowly polled values)

    def publish(self, key: str, value: Any, unit: str = "", source: str = "", label: str = "",
                t: float | None = None) -> None:
        sig = Signal(key, value, unit, source, label, time.time() if t is None else t)
        self._values[key] = sig
        for fn in list(self._subs):
            try:
                fn(sig)
            except Exception:
                log.exception("signaal-luisteraar faalde (%s)", key)

    def subscribe(self, fn: Listener) -> Callable[[], None]:
        self._subs.append(fn)

        def off() -> None:
            if fn in self._subs:
                self._subs.remove(fn)
        return off

    def get(self, key: str) -> Signal | None:
        return self._values.get(ALIASES.get(key, key))

    def items(self) -> list[tuple[str, Signal]]:
        return list(self._values.items())

    def set_ttl(self, key: str, seconds: float) -> None:
        """A value that is only read every so often (an OBDb odometer: every 30 s or 10 min) stays current for at least this long."""
        self._ttl[ALIASES.get(key, key)] = float(seconds)

    def ttl(self, key: str) -> float:
        return self._ttl.get(ALIASES.get(key, key), 0.0)

    def fresh(self, key: str, max_age: float = STALE_AFTER, now: float | None = None) -> Any | None:
        """The value if it was updated within max_age seconds, else None (unknown is never a guess)."""
        s = self.get(key)
        if s is None or (now if now is not None else time.time()) - s.t > max(max_age, self.ttl(key)):
            return None
        return s.value

    def unpublish(self, key: str) -> None:
        """Forget a value (a source that stopped measuring must not leave its last number as current)."""
        self._values.pop(ALIASES.get(key, key), None)

    def snapshot(self) -> dict[str, dict]:
        return {k: s.to_json() for k, s in self._values.items()}

    def clear(self) -> None:
        self._values.clear()
        self._ttl.clear()


# Dutch names usable in scripts -> canonical keys. The DRIVE owner verifies these against kb.pids keys in a test.
ALIASES: dict[str, str] = {}
