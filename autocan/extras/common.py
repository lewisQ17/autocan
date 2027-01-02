"""Shared helpers of the extras package: Dutch number text, a tiny durable JSON store, id and range validation.

Everything here is pure (no adapter, no network). Stores write with fsync + rename (session.durable) because the car cuts the
power without warning; an unreadable file is moved aside as `<name>.corrupt` and never silently overwritten.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from ..safejson import loads as safe_loads
from ..i18n import t as _t
from ..session.durable import UNREAD, quarantine, write_text_durable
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


def _fits(data: Any, model: Any) -> bool:
    """The kind of document and of its named lists and dicts; a part that is missing is filled from the model."""
    if isinstance(model, dict):
        return isinstance(data, dict) and all(k not in data or isinstance(data[k], type(v)) for k, v in model.items() if isinstance(v, (dict, list)))
    return isinstance(data, type(model))


class JsonStore:
    """One JSON document on disk. Thread-safe. A damaged file (not JSON, or not this kind of document) is set aside and gives `default()`;
    one that could not be read, or not set aside, is never overwritten; a save that fails puts `data` back to what was last saved."""

    def __init__(self, path: Path, default: Callable[[], Any]):
        self.path = Path(path)
        self._default = default
        self._lock = threading.Lock()
        self.load_error: str | None = None
        self._unread = False
        self._good: str | None = None            # what is on disk, as far as this program knows
        self.data: Any = self._load()

    def _parse(self, raw: str) -> Any:
        data, model = safe_loads(raw), self._default()
        if not _fits(data, model):
            raise ValueError("een andere vorm dan verwacht")
        return {**model, **data} if isinstance(model, dict) else data

    def _load(self) -> Any:
        try:
            raw = self.path.read_text(encoding="utf-8")
            data = self._parse(raw)
        except FileNotFoundError:
            return self._default()
        except OSError as e:
            log.warning("%s niet leesbaar: %s", self.path.name, e)
            self.load_error, self._unread = str(e), True
            UNREAD.append(self.path.name)
            return self._default()
        except ValueError as e:                  # also bytes that are no text
            log.warning("%s is beschadigd (%s); bestand apart gezet", self.path.name, e)
            self.load_error = "Het bestand was beschadigd en is apart gezet (.corrupt)."
            if quarantine(self.path) is None:
                self._unread = True
                UNREAD.append(self.path.name)
            return self._default()
        self._good = raw
        return data

    def settle(self) -> None:
        """Call after the owner completed `data` in its constructor: a failed save then goes back to the completed form."""
        self._good = json.dumps(self.data, ensure_ascii=False)

    def _back(self) -> None:
        self.data = self._parse(self._good) if self._good is not None else self._default()

    def _text(self) -> str:
        if self._unread:
            self._back()
            raise BadRequest(_t("{naam} kon bij het starten niet gelezen worden en wordt daarom niet overschreven. Sluit AutoCAN en start opnieuw.", naam=self.path.name))
        try:
            text = json.dumps(self.data, ensure_ascii=False, indent=1)
            text.encode("utf-8")
            return text
        except (ValueError, TypeError) as e:     # half of an emoji, a number that is no number: nothing was written
            log.error("%s bewaren mislukt: %s", self.path.name, e)
            self._back()
            raise BadRequest(_t("Bewaren mislukt: {fout}", fout=_t("er staat een teken in dat niet bewaard kan worden"))) from None

    def _write(self, text: str) -> None:
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                write_text_durable(self.path, text)
                self._good = text
            except OSError as e:
                log.error("%s bewaren mislukt: %s", self.path.name, e)
                raise BadRequest(_t("Bewaren mislukt: {fout}", fout=e.strerror or str(e))) from None

    def save(self) -> None:
        text = self._text()
        try:
            self._write(text)
        except BadRequest:
            self._back()
            raise

    async def asave(self) -> None:
        """Save without holding up the program. Somebody else may change `data` meanwhile: then only their own save decides about it."""
        text = self._text()
        try:
            await asyncio.to_thread(self._write, text)
        except BadRequest:
            if json.dumps(self.data, ensure_ascii=False, indent=1) == text:
                self._back()
            raise


def find(items: list[dict], ident: str, what: str = "Item") -> dict:
    for it in items:
        if it.get("id") == ident:
            return it
    raise NotFound(f"{what} bestaat niet (meer).")
