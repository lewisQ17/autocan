"""Export of the user's own values (custom PIDs): AutoCAN JSON (loses nothing, can be imported again) and Torque CSV (only what
Torque can express). Pure functions; nothing is sent anywhere.

Torque CSV columns (docs/research/datasources.md section 4): `"Name","ShortName","ModeAndPID","Equation","Min Value","Max Value",
"Units","Header"`. Torque knows `A`..`Z`, numbers, `+ - * / ( )`; a value whose formula uses anything else (ranges `[A:B]`, `B4`, functions,
shifts, bit operations), whose reply id is not "request + 8", whose header Torque cannot write, or that comes from an OBDb signal
(no formula) is left out and named in `skipped` with a Dutch reason, never exported as something it is not.
"""
from __future__ import annotations

import csv
import io
import json
import re
import time

from ..session.errors import BadRequest
from .addressing import Address, AddressError, resolve_text
from .commands import parse_command_id
from .custom_pids import entry_to_command

FORMAT_ID = "autocan-custom-pids"
_KEYS = ("name", "header", "rax", "init", "command", "expression", "unit", "min", "max", "source", "confidence", "note", "obdb",
         "condition")
_TORQUE_OK = re.compile(r"^[A-Z0-9.+\-*/() ]+$")
_FORMULA_START = ("=", "+", "-", "@")


def to_autocan_json(entries: list[dict]) -> str:
    pids = [{k: e[k] for k in _KEYS if k in e and e[k] not in (None, "")} for e in entries]
    return json.dumps({"format": FORMAT_ID, "version": 1, "exported": time.strftime("%Y-%m-%d"), "pids": pids}, ensure_ascii=False, indent=1) + "\n"


def _default_rx(a: Address) -> int | None:
    if a.functional:
        return None
    if not a.extended:
        return a.tx_id + 8
    return resolve_text(f"{a.tx_id:08X}").rx_id


def _torque_header(a: Address) -> str:
    if not a.extended:
        return "" if a.tx_id == 0x7DF else f"{a.tx_id:03X}"
    if (a.tx_id >> 24) & 0x1F != 0x18:
        raise AddressError("Torque kent alleen 29-bit adressen met prioriteit 18.")
    return f"{a.tx_id & 0xFFFFFF:06X}"


def _num(v: object) -> object:
    if v in (None, ""):
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return ""
    return int(f) if f == int(f) else f


def _safe(text: str) -> str:
    """A name that starts like a spreadsheet formula gets a leading apostrophe, so opening the file never runs it."""
    return "'" + text if text.startswith(_FORMULA_START) else text


def torque_row(e: dict) -> list:
    """One Torque row, or raises BadRequest / AddressError with the Dutch reason this value cannot be expressed."""
    if isinstance(e.get("obdb"), dict):
        raise BadRequest("Dit komt uit een OBDb-bestand en heeft geen formule in A, B, C; Torque kan het niet lezen.")
    cmd = entry_to_command(e)
    if e.get("condition"):
        raise BadRequest("Torque kent geen voorwaarden (\"alleen als ...\"); in het AutoCAN-bestand blijft de voorwaarde bewaard.")
    expr = str(e.get("expression") or "").strip()
    letters = re.findall(r"[A-Za-z]+", expr)
    # `B0` is a byte index in AutoCAN / WiCAN; Torque only has A..Z, so a letter stuck to a digit is not something Torque can read
    if (not _TORQUE_OK.match(expr) or any(len(w) != 1 or not w.isupper() for w in letters)
            or re.search(r"[A-Z][0-9.]|[0-9.][A-Z]", expr)):
        raise BadRequest("De formule gebruikt meer dan Torque kent (alleen A tot Z, getallen en + - * / ( )).")
    a = cmd.address
    assert a is not None
    if a.rx_id != _default_rx(a):
        raise BadRequest("Het antwoord-adres wijkt af van het gewone (adres + 8); Torque kan dat niet opslaan.")
    return [_safe(str(e["name"])), _safe(str(e["name"]))[:10], f"{cmd.service:02X}{cmd.pid.hex().upper()}", expr,
            _num(e.get("min")), _num(e.get("max")), _safe(str(e.get("unit") or "")), _torque_header(a)]


def to_torque_csv(entries: list[dict]) -> tuple[str, list[dict]]:
    out = io.StringIO()
    w = csv.writer(out, quoting=csv.QUOTE_NONNUMERIC, lineterminator="\r\n")
    w.writerow(["Name", "ShortName", "ModeAndPID", "Equation", "Min Value", "Max Value", "Units", "Header"])
    skipped: list[dict] = []
    for e in entries:
        try:
            row = torque_row(e)
        except (BadRequest, AddressError) as err:
            skipped.append({"name": str(e.get("name", "?")), "reason": str(err)})
            continue
        w.writerow(row)
    return out.getvalue(), skipped
