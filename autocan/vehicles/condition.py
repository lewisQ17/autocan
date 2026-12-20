"""Plain conditions for custom values: "alleen als het toerental boven 500 is".

A condition is `{"signal": <SignalBus key>, "op": ">"|">="|"<"|"<="|"=="|"!=", "value": <number>}` and looks at ONE value that
is already known on the SignalBus (a standard OBD value such as `rpm`, a manufacturer value `mfr.<id>`, another custom value
`mfr.cp_<id>`, a DBC or learned signal). It answers:

    True   the value is known and fresh and the comparison holds
    False  the value is known and fresh and the comparison does not hold
    None   unknown: no such value, too old, or not a number. Unknown is never turned into a guess.

The poller (poller.py) and the probe (probe.py) only send a request when at least one of its values is allowed, which means its
condition is True (or it has none). False and unknown both hold the request back; nothing is sent to the car for a value whose
condition we cannot confirm. Nothing here talks to the car.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from typing import Any

from ..session.errors import BadRequest

log = logging.getLogger("autocan.vehicles.condition")

OPS = (">", ">=", "<", "<=", "==", "!=")
_KEY = re.compile(r"^[A-Za-z0-9_.\-]{1,100}$")
_PHRASE = {">": "boven {v} is", ">=": "minstens {v} is", "<": "onder {v} is", "<=": "hoogstens {v} is",
           "==": "precies {v} is", "!=": "niet {v} is"}
_CMP = {">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
        "==": lambda a, b: a == b, "!=": lambda a, b: a != b}


def _label_of(key: str) -> str:
    """A plain word for the value: the Dutch name of a standard OBD value, else the key itself."""
    try:
        from ..kb import pids
        for d in pids.all():
            if d.key == key:
                return str(getattr(d, "name_nl", None) or key)
    except Exception:  # noqa: BLE001 - a label is a nicety
        log.debug("label niet gevonden", exc_info=True)
    return key


def _fmt(v: float) -> str:
    return str(int(v)) if v == int(v) else f"{v:g}".replace(".", ",")


@dataclass(frozen=True, slots=True)
class Condition:
    signal: str
    op: str
    value: float

    def evaluate(self, bus: Any) -> bool | None:
        raw = bus.fresh(self.signal)
        if isinstance(raw, bool):
            raw = float(raw)
        if not isinstance(raw, (int, float)) or not math.isfinite(raw):
            return None
        return bool(_CMP[self.op](float(raw), self.value))

    def core_nl(self, label: str | None = None) -> str:
        return f"{label or _label_of(self.signal)} " + _PHRASE[self.op].format(v=_fmt(self.value))

    def text_nl(self, label: str | None = None) -> str:
        return "alleen als " + self.core_nl(label)

    def unknown_nl(self, label: str | None = None) -> str:
        return f"{label or _label_of(self.signal)} is nog niet bekend"

    def to_json(self) -> dict:
        v = int(self.value) if self.value == int(self.value) and abs(self.value) < 1e15 else self.value
        return {"signal": self.signal, "op": self.op, "value": v}


def parse_condition(obj: Any) -> Condition | None:
    """None / {} / "" = no condition. Raises BadRequest (Dutch) for anything that is not a usable condition."""
    if obj is None or obj == "" or obj == {}:
        return None
    if not isinstance(obj, dict):
        raise BadRequest("Een voorwaarde moet bestaan uit een waarde, een vergelijking en een getal.")
    key = obj.get("signal")
    if not isinstance(key, str) or not _KEY.match(key.strip()):
        raise BadRequest("Kies de waarde waar de voorwaarde naar kijkt (bijvoorbeeld het toerental).")
    op = obj.get("op")
    if op not in OPS:
        raise BadRequest("Kies een vergelijking: boven, onder, minstens, hoogstens, precies of niet.")
    raw = obj.get("value")
    if isinstance(raw, bool) or raw is None or raw == "":
        raise BadRequest("Geef het getal waarmee vergeleken wordt.")
    try:
        val = float(str(raw).replace(",", ".")) if isinstance(raw, str) else float(raw)
    except (TypeError, ValueError) as e:
        raise BadRequest("Het getal van de voorwaarde is geen getal.") from e
    if not math.isfinite(val):
        raise BadRequest("Het getal van de voorwaarde moet een eindig getal zijn.")
    return Condition(key.strip(), op, val)


def allowed_signals(signals: list, bus: Any) -> tuple[list, str | None]:
    """(signals whose condition holds, reason in Dutch when none does). A signal without a condition always counts."""
    ok, reason = [], None
    for s in signals:
        w = getattr(s, "when", None)
        if w is None:
            ok.append(s)
            continue
        state = w.evaluate(bus)
        if state is True:
            ok.append(s)
        elif reason is None:
            reason = f"Wacht: {w.unknown_nl()}." if state is None else f"Wacht tot {w.core_nl()}."
    return ok, (None if ok else reason or "Wacht op een voorwaarde.")


def hold_reason(cmd: Any, bus: Any) -> str | None:
    """Why this request must not be sent now (Dutch), or None when it may go."""
    if bus is None or not any(getattr(s, "when", None) for s in cmd.signals):
        return None
    return allowed_signals(cmd.signals, bus)[1]
