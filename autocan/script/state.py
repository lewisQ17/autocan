"""What a script leaves on disk besides its text: kept values (`onthoud`, switches and sliders), the human's approval to
send raw frames, and its own CSV files. With dir=None everything stays in memory (tests)."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from ..safejson import loads as safe_loads
from . import limits as L
from .builtins import format_value
from .store import _atomic_write, valid_id
from ..session.errors import BadRequest, NotFound

log = logging.getLogger("autocan.script.state")

FILE_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}\.csv")


def script_hash(script: Any) -> str:
    """What a human approves: this text, and the text of every script it takes functions from."""
    return text_hash(script.text + "".join(f"\n#gebruik {name}\n{text}" for name, text in script.libs))


def text_hash(text: str) -> str:
    """The exact text a human approved: any change, one space included, is another hash."""
    return hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()


class _JsonMap:
    """{script id: ...} in one file; unreadable = empty (nothing is assumed approved or remembered)."""

    def __init__(self, path: Path | None):
        self.path = path
        self.data: dict[str, Any] = {}
        if path is None:
            return
        try:
            raw = safe_loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("%s onleesbaar (%s); begin leeg.", path.name, e)
            return
        if isinstance(raw, dict):
            self.data = {k: v for k, v in raw.items() if valid_id(k)}

    def save(self) -> None:
        if self.path is None:
            return
        try:
            _atomic_write(self.path, json.dumps(self.data, indent=1, sort_keys=True))
        except (OSError, ValueError) as e:
            raise BadRequest(f"De scriptgegevens konden niet bewaard worden ({type(e).__name__}).") from e


def _thaw(v: Any) -> Any:
    """JSON -> script value (lists are tuples, numbers are floats); None for anything else."""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        return v[:L.MAX_STRING_LEN]
    if isinstance(v, list):
        items = [_thaw(x) for x in v[:L.MAX_LIST]]
        return None if any(x is None for x in items) else tuple(items)
    return None


class ValueStore:
    def __init__(self, directory: Path | None):
        self.map = _JsonMap(None if directory is None else Path(directory) / "_values.json")

    def _entry(self, sid: str, part: str) -> dict:
        entry = self.map.data.get(sid)
        got = entry.get(part) if isinstance(entry, dict) else None
        return got if isinstance(got, dict) else {}

    def values(self, sid: str) -> dict[str, Any]:
        return {k: t for k, v in self._entry(sid, "v").items() if (t := _thaw(v)) is not None}

    def tiles(self, sid: str) -> dict[str, Any]:
        return {k: t for k, v in self._entry(sid, "tiles").items() if (t := _thaw(v)) is not None}

    def put(self, sid: str, part: str, data: dict[str, Any]) -> None:
        if not valid_id(sid):
            return
        entry = self.map.data.get(sid)
        entry = dict(entry) if isinstance(entry, dict) else {}
        entry[part] = data
        self.map.data[sid] = entry
        self.map.save()

    def drop(self, sid: str, part: str | None = None) -> None:
        entry = self.map.data.get(sid)
        if entry is None:
            return
        if part is None or not isinstance(entry, dict):
            del self.map.data[sid]
        else:
            entry.pop(part, None)
        self.map.save()


class Approvals:
    def __init__(self, directory: Path | None):
        self.map = _JsonMap(None if directory is None else Path(directory) / "_approved.json")

    def get(self, sid: str) -> str | None:
        v = self.map.data.get(sid)
        return v if isinstance(v, str) else None

    def set(self, sid: str, digest: str) -> None:
        self.map.data[sid] = digest
        self.map.save()

    def drop(self, sid: str) -> None:
        if self.map.data.pop(sid, None) is not None:
            self.map.save()


def _cell(v: Any) -> str:
    """A spreadsheet must never read a text as a formula."""
    if isinstance(v, (bool, tuple, int, float)):
        return format_value(v)
    s = str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


class Outputs:
    """Capped CSV files per script: <home>/scripts/output/<id>/<name>.csv."""

    def __init__(self, directory: Path | None):
        self.dir = None if directory is None else Path(directory) / "output"
        self._mem: dict[tuple[str, str], str] = {}

    def _path(self, sid: str, name: str) -> Path:
        if not valid_id(sid) or not FILE_NAME.fullmatch(name):
            raise NotFound("Dit bestand bestaat niet.")
        return self.dir / sid / name

    def files(self, sid: str) -> list[dict]:
        if not valid_id(sid):
            return []
        if self.dir is None:
            return [{"name": n, "bytes": len(t.encode())} for (s, n), t in sorted(self._mem.items()) if s == sid]
        folder = self.dir / sid
        if not folder.is_dir():
            return []
        return [{"name": p.name, "bytes": p.stat().st_size} for p in sorted(folder.glob("*.csv")) if FILE_NAME.fullmatch(p.name)]

    def append(self, sid: str, name: str, values: tuple, now: float) -> None:
        file = f"{name}.csv"
        path = None if self.dir is None else self._path(sid, file)
        known = {f["name"]: f["bytes"] for f in self.files(sid)}
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerow(
            [time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), *(_cell(v) for v in values)])
        row = buf.getvalue()
        if file not in known and len(known) >= L.MAX_CSV_FILES:
            raise BadRequest(f"Dit script heeft al {L.MAX_CSV_FILES} bestanden. Verwijder er eerst een.")
        if known.get(file, 0) + len(row.encode()) > L.MAX_CSV_BYTES:
            raise BadRequest(f"Het bestand {file} is vol ({L.MAX_CSV_BYTES // 1024} kB). Download en wis het.")
        if path is None:
            self._mem[(sid, file)] = self._mem.get((sid, file), "") + row
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8", newline="") as f:
                f.write(row)
        except OSError as e:
            raise BadRequest(f"Het bestand kon niet geschreven worden ({e.strerror or 'schijffout'}).") from e

    def read(self, sid: str, name: str) -> str:
        if self.dir is None:
            if (sid, name) not in self._mem:
                raise NotFound("Dit bestand bestaat niet.")
            return self._mem[(sid, name)]
        try:
            return self._path(sid, name).read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            raise NotFound("Dit bestand bestaat niet.") from None

    def clear(self, sid: str) -> None:
        for f in self.files(sid):
            if self.dir is None:
                self._mem.pop((sid, f["name"]), None)
            else:
                try:
                    os.unlink(self._path(sid, f["name"]))
                except OSError as e:
                    raise BadRequest(f"Het bestand kon niet gewist worden ({e.strerror or 'schijffout'}).") from e
