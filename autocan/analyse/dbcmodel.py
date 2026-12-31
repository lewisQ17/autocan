"""The DBC editor's data: a plain JSON model of a DBC, checked in words and written with cantools.

model = {name, base?, messages: [{id, x, name, length, comment, signals: [{name, start, length, order "little"|"big", signed,
float, factor, offset, min, max, unit, comment, choices: [[value, label]], selector, mux: [values]|null, mux_by}]}]}
"""
from __future__ import annotations

import math
import re
from typing import Any

from ..decode.bits import make_run
from ..i18n import t as _t
from ..session.errors import BadRequest

MAX_MESSAGES = 3000
MAX_SIGNALS = 512
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def model_of(db: Any, name: str) -> dict:
    messages = []
    for m in db.messages:
        signals = []
        for s in m.signals:
            signals.append({"name": s.name, "start": s.start, "length": s.length,
                            "order": "little" if s.byte_order == "little_endian" else "big", "signed": bool(s.is_signed),
                            "float": bool(s.is_float), "factor": s.scale, "offset": s.offset, "min": s.minimum, "max": s.maximum,
                            "unit": s.unit or "", "comment": s.comment or "",
                            "choices": [[int(k), str(v)] for k, v in (s.choices or {}).items()],
                            "selector": bool(s.is_multiplexer), "mux": list(s.multiplexer_ids) if s.multiplexer_ids else None,
                            "mux_by": s.multiplexer_signal})
        signals.sort(key=lambda s: (s["start"], s["name"]))
        messages.append({"id": m.frame_id, "x": bool(m.is_extended_frame), "name": m.name, "length": m.length,
                         "comment": m.comment or "", "signals": signals})
    messages.sort(key=lambda m: (m["x"], m["id"]))
    return {"name": name, "base": name, "messages": messages}


def _number(v: Any, fallback: float | None = None) -> float | int | None:
    if v is None or v == "":
        return fallback
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError
    return v


def check(model: Any) -> tuple[list[str], list[str]]:
    """(errors that stop saving, warnings), in words. A model that is not even shaped like one raises BadRequest."""
    errors: list[str] = []
    warnings: list[str] = []
    try:
        messages = model["messages"]
        if not isinstance(messages, list) or len(messages) > MAX_MESSAGES:
            raise ValueError
        ids: set = set()
        names: set = set()
        for m in messages:
            name, ident, x, length = str(m["name"]), m["id"], bool(m["x"]), m["length"]
            where = name or "?"
            if not _NAME.match(name):
                errors.append(_t("Bericht {name}: een naam mag alleen letters, cijfers en _ bevatten en niet met een cijfer beginnen.", name=where))
            if name in names:
                errors.append(_t("De berichtnaam {name} komt twee keer voor.", name=where))
            names.add(name)
            if not isinstance(ident, int) or not 0 <= ident <= (0x1FFFFFFF if x else 0x7FF):
                errors.append(_t("Bericht {name}: het ID past niet ({bits} bits).", name=where, bits=29 if x else 11))
                continue
            if (ident, x) in ids:
                errors.append(_t("Bericht {name}: dit ID is al gebruikt.", name=where))
            ids.add((ident, x))
            if not isinstance(length, int) or not 0 <= length <= 64:
                errors.append(_t("Bericht {name}: de lengte is 0 tot 64 bytes.", name=where))
                continue
            _check_signals(where, length, m["signals"], errors, warnings)
            if len(errors) > 100:
                break
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BadRequest(_t("Dit DBC-model is niet volledig.")) from None
    return errors, warnings


def _check_signals(where: str, length: int, signals: list, errors: list[str], warnings: list[str]) -> None:
    if len(signals) > MAX_SIGNALS:
        raise ValueError
    seen: set = set()
    placed: list[tuple[dict, int]] = []
    selectors = {str(s["name"]): s for s in signals if s.get("selector")}
    for s in signals:
        name = str(s["name"])
        label = f"{where}.{name}"
        if not _NAME.match(name):
            errors.append(_t("Signaal {name}: een naam mag alleen letters, cijfers en _ bevatten en niet met een cijfer beginnen.", name=label))
        if name in seen:
            errors.append(_t("Signaal {name} komt twee keer voor.", name=label))
        seen.add(name)
        start, n = s["start"], s["length"]
        if not isinstance(start, int) or not isinstance(n, int) or not 1 <= n <= 64:
            errors.append(_t("Signaal {name}: de lengte is 1 tot 64 bits.", name=label))
            continue
        run = make_run(start, n, s["order"], length)
        if run is None:
            errors.append(_t("Signaal {name} steekt buiten het bericht van {n} bytes.", name=label, n=length))
            continue
        if s.get("float") and n not in (32, 64):
            errors.append(_t("Signaal {name}: een kommagetal is 32 of 64 bits.", name=label))
        try:
            factor, offset = _number(s.get("factor"), 1), _number(s.get("offset"), 0)
            low, high = _number(s.get("min")), _number(s.get("max"))
        except ValueError:
            errors.append(_t("Signaal {name}: factor, offset en grenzen moeten getallen zijn.", name=label))
            continue
        if factor == 0:
            errors.append(_t("Signaal {name}: de factor mag niet 0 zijn.", name=label))
            continue
        if low is not None and high is not None and low > high:
            errors.append(_t("Signaal {name}: het minimum is groter dan het maximum.", name=label))
        raw_low, raw_high = (-(1 << (n - 1)), (1 << (n - 1)) - 1) if s.get("signed") else (0, (1 << n) - 1)
        if not s.get("float") and not (low == high == 0):
            a, b = sorted((raw_low * factor + offset, raw_high * factor + offset))
            if (low is not None and low < a - 1e-9) or (high is not None and high > b + 1e-9):
                warnings.append(_t("Signaal {name}: de grenzen liggen buiten wat {n} bits kunnen zijn ({a} tot {b}).",
                                   name=label, n=n, a=f"{a:g}", b=f"{b:g}"))
        for value, _text in s.get("choices") or []:
            if not isinstance(value, int) or not raw_low <= value <= raw_high:
                errors.append(_t("Signaal {name}: waarde {v} in de waardetabel past niet in {n} bits.", name=label, v=value, n=n))
        if s.get("mux"):
            by = selectors.get(str(s.get("mux_by"))) or (next(iter(selectors.values())) if len(selectors) == 1 else None)
            if by is None:
                errors.append(_t("Signaal {name} hangt af van een keuzesignaal, maar dat is er niet.", name=label))
            elif any(not isinstance(v, int) or not 0 <= v < 1 << min(int(by["length"]), 32) for v in s["mux"]):
                errors.append(_t("Signaal {name}: de keuzewaarde past niet in het keuzesignaal.", name=label))
        for other, mask in placed:
            apart = s.get("mux") and other.get("mux") and s.get("mux_by") == other.get("mux_by") \
                and not set(s["mux"]) & set(other["mux"])
            if run.mask & mask and not apart:
                errors.append(_t("Signalen {a} en {b} gebruiken dezelfde bits.", a=f"{where}.{other['name']}", b=label))
        placed.append((s, run.mask))


def render(model: dict, base: Any = None) -> str:
    """The DBC text of a checked model. `base` = the cantools database it was copied from: what the editor does not show
    (nodes, senders, attributes) is taken over from it."""
    from cantools.database import Database
    from cantools.database.can import Message, Signal
    from cantools.database.conversion import BaseConversion

    old = {(m.frame_id, bool(m.is_extended_frame)): m for m in base.messages} if base is not None else {}
    messages = []
    for m in model["messages"]:
        prev = old.get((m["id"], bool(m["x"])))
        before = {s.name: s for s in prev.signals} if prev is not None else {}
        selectors = [s["name"] for s in m["signals"] if s.get("selector")]
        signals = []
        for s in m["signals"]:
            was = before.get(s["name"])
            choices = {int(k): str(v).replace('"', "'") for k, v in s.get("choices") or []}
            signals.append(Signal(
                name=s["name"], start=s["start"], length=s["length"],
                byte_order="little_endian" if s["order"] == "little" else "big_endian", is_signed=bool(s.get("signed")),
                conversion=BaseConversion.factory(scale=_number(s.get("factor"), 1), offset=_number(s.get("offset"), 0),
                                                  choices=choices or None, is_float=bool(s.get("float"))),
                minimum=_number(s.get("min")), maximum=_number(s.get("max")),
                unit=str(s.get("unit") or "").replace('"', "'") or None,
                comment=str(s.get("comment") or "").replace('"', "'") or None,
                receivers=was.receivers if was else None, dbc_specifics=was.dbc if was else None,
                is_multiplexer=bool(s.get("selector")), multiplexer_ids=list(s["mux"]) if s.get("mux") else None,
                multiplexer_signal=(s.get("mux_by") if s.get("mux_by") in selectors else selectors[0]) if s.get("mux") else None))
        messages.append(Message(
            frame_id=m["id"], name=m["name"], length=m["length"], signals=signals,
            comment=str(m.get("comment") or "").replace('"', "'") or None, is_extended_frame=bool(m["x"]),
            is_fd=m["length"] > 8 or bool(prev is not None and prev.is_fd), strict=False,
            senders=prev.senders if prev else None, cycle_time=prev.cycle_time if prev else None,
            dbc_specifics=prev.dbc if prev else None))
    db = Database(messages=messages, nodes=list(base.nodes) if base is not None else None,
                  dbc_specifics=base.dbc if base is not None else None, strict=False)
    return db.as_dbc_string()
