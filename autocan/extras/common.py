"""Shared helpers of the extras package: Dutch number text, a tiny durable JSON store, id and range validation.

Everything here is pure (no adapter, no network). Stores write with fsync + rename (session.durable) because the car cuts the
power without warning; an unreadable file is moved aside as `<name>.corrupt` and never silently overwritten.
"""
from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from ..session.durable import quarantine, write_text_durable
from ..session.errors import BadRequest, NotFound

log = logging.getLogger("autocan.extras")

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")


def nl(v: Any, dec: int = 1, unit: str = "") -> str:
    """Dutch number text (decimal comma). Unknown (None / not a number) gives a dash: never an invented number."""
    if v is None or isinstance(v, bool):
        return "–"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "–"
    if not math.isfinite(f):
        return "–"
    s = str(int(round(f))) if dec <= 0 else f"{f:.{dec}f}".replace(".", ",")
    return f"{s} {unit}".rstrip() if unit else s


def new_id() -> str:
    return uuid.uuid4().hex[:10]


def check_id(value: Any, what: str = "id") -> str:
    if not isinstance(value, str) or not ID_RE.match(value):
        raise BadRequest(f"Ongeldige {what}.")
    return value


def num(value: Any, what: str, lo: float, hi: float, *, required: bool = False, integer: bool = False) -> float | int | None:
    """A finite number in [lo, hi] (bools and strings refused) or None when absent and not required."""
    if value is None or value == "":
        if required:
            raise BadRequest(f"{what} is verplicht.")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BadRequest(f"{what} moet een getal zijn.")
    f = float(value)
    if not math.isfinite(f) or not lo <= f <= hi:
        raise BadRequest(f"{what} moet tussen {lo:g} en {hi:g} liggen.")
    return int(round(f)) if integer else f


def text(value: Any, what: str, maxlen: int = 120, *, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise BadRequest(f"{what} is verplicht.")
        return None
    if not isinstance(value, str):
        raise BadRequest(f"{what} moet tekst zijn.")
    v = " ".join(value.split())
    if required and not v:
        raise BadRequest(f"{what} is verplicht.")
    if len(v) > maxlen:
        raise BadRequest(f"{what} mag hoogstens {maxlen} tekens zijn.")
    return v or None


def iso_date(value: Any, what: str) -> str | None:
    """YYYY-MM-DD or None."""
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", value):
        raise BadRequest(f"{what} moet een datum zijn in de vorm JJJJ-MM-DD.")
    try:
        time.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise BadRequest(f"{what} is geen echte datum.") from None
    return value


class JsonStore:
    """One JSON document on disk. Thread-safe; load failures give `default()` and quarantine the damaged file."""

    def __init__(self, path: Path, default: Callable[[], Any]):
        self.path = Path(path)
        self._default = default
        self._lock = threading.Lock()
        self.load_error: str | None = None
        self.data: Any = self._load()

    def _load(self) -> Any:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return self._default()
        except OSError as e:
            log.warning("%s niet leesbaar: %s", self.path.name, e)
            self.load_error = str(e)
            return self._default()
        try:
            data = json.loads(raw)
        except ValueError as e:
            log.warning("%s is beschadigd (%s); bestand apart gezet", self.path.name, e)
            self.load_error = "Het bestand was beschadigd en is apart gezet (.corrupt)."
            quarantine(self.path)
            return self._default()
        return data

    def save(self) -> None:
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                write_text_durable(self.path, json.dumps(self.data, ensure_ascii=False, indent=1))
            except OSError as e:
                log.error("%s bewaren mislukt: %s", self.path.name, e)
                raise BadRequest(f"Bewaren mislukt: {e.strerror or e}") from None


def find(items: list[dict], ident: str, what: str = "Item") -> dict:
    for it in items:
        if it.get("id") == ident:
            return it
    raise NotFound(f"{what} bestaat niet (meer).")
