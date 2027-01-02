"""Scripts as plain text files in <home>/scripts/<id>.script plus _state.json for the on/off switches.

Writes are atomic (tmp + fsync + rename): a car loses power without warning. With dir=None everything stays in memory
(tests). An id is always `[a-z0-9-]{1,64}`, so an id from a URL can never leave the directory.
"""
from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from ..safejson import loads as safe_loads
from . import limits as L
from .errors import ScriptNotFound
from ..session.errors import BadRequest

log = logging.getLogger("autocan.script.store")

SUFFIX = ".script"
STATE_FILE = "_state.json"
MAX_SCRIPTS = 200
_ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")
_HEADER = re.compile(r'^\s*script\s+"([^"]{1,128})"', re.M | re.I)
EXAMPLES_DIR = Path(__file__).parent / "examples"


def slugify(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:48].strip("-")
    return slug or "script"


def valid_id(script_id: object) -> bool:
    return isinstance(script_id, str) and _ID.fullmatch(script_id) is not None


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


@dataclass(slots=True)
class Stored:
    id: str
    text: str
    enabled: bool


class ScriptStore:
    def __init__(self, directory: Path | None):
        self.dir = Path(directory) if directory is not None else None
        self._mem: dict[str, str] = {}
        self._enabled: dict[str, bool] = {}
        if self.dir is not None:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._enabled = self._load_state()

    def _load_state(self) -> dict[str, bool]:
        path = self.dir / STATE_FILE
        try:
            raw = safe_loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            log.warning("Scriptstatus onleesbaar (%s): alle scripts blijven uit.", e)
            return {}
        enabled = raw.get("enabled") if isinstance(raw, dict) else None
        if not isinstance(enabled, dict):
            log.warning("Scriptstatus heeft een onverwachte vorm: alle scripts blijven uit.")
            return {}
        return {k: v is True for k, v in enabled.items() if valid_id(k)}

    def _save_state(self) -> None:
        if self.dir is not None:
            try:
                _atomic_write(self.dir / STATE_FILE, json.dumps({"enabled": self._enabled}, indent=1, sort_keys=True))
            except OSError as e:
                raise BadRequest(f"De scriptinstellingen konden niet bewaard worden ({e.strerror or 'schijffout'}).") from e

    def _path(self, script_id: str) -> Path:
        if not valid_id(script_id):
            raise ScriptNotFound("Dit script bestaat niet.")
        return self.dir / f"{script_id}{SUFFIX}"

    def ids(self) -> list[str]:
        if self.dir is None:
            return sorted(self._mem)
        return sorted(p.stem for p in self.dir.glob(f"*{SUFFIX}") if valid_id(p.stem))

    def exists(self, script_id: str) -> bool:
        if not valid_id(script_id):
            return False
        return script_id in self._mem if self.dir is None else self._path(script_id).is_file()

    def get(self, script_id: str) -> Stored:
        if self.dir is None:
            if not valid_id(script_id) or script_id not in self._mem:
                raise ScriptNotFound("Dit script bestaat niet.")
            text = self._mem[script_id]
        else:
            path = self._path(script_id)
            try:
                if path.stat().st_size > L.MAX_SOURCE_CHARS * 4:
                    raise BadRequest("Dit scriptbestand is te groot om te openen.")
                text = path.read_text(encoding="utf-8", errors="replace")
            except FileNotFoundError:
                raise ScriptNotFound("Dit script bestaat niet.") from None
            except OSError as e:
                raise BadRequest(f"Dit script kon niet gelezen worden ({e.strerror or 'schijffout'}).") from e
        return Stored(script_id, text, self._enabled.get(script_id, False))

    def all(self) -> list[Stored]:
        out = []
        for i in self.ids():
            try:
                out.append(self.get(i))
            except (ScriptNotFound, BadRequest) as e:
                log.warning("Script %s overgeslagen: %s", i, e)
        return out

    def library(self, name: str) -> tuple[str, str] | None:
        """(id, text) of the kept script that `gebruik "name"` means: its own name first, else its id."""
        wanted, by_id = name.strip().lower(), None
        for s in self.all():
            m = _HEADER.search(s.text)
            if m and m.group(1).strip().lower() == wanted:
                return s.id, s.text
            if s.id == wanted:
                by_id = s.id, s.text
        return by_id

    def new_id(self, name: str) -> str:
        base = slugify(name)
        candidate = base
        n = 2
        while self.exists(candidate):
            candidate = f"{base}-{n}"
            n += 1
        return candidate

    def save(self, script_id: str, text: str) -> None:
        if not valid_id(script_id):
            raise BadRequest("Ongeldige scriptnaam.")
        if not self.exists(script_id) and len(self.ids()) >= MAX_SCRIPTS:
            raise BadRequest(f"Je hebt al {MAX_SCRIPTS} scripts. Verwijder er eerst één.")
        if self.dir is None:
            self._mem[script_id] = text
            return
        try:
            _atomic_write(self._path(script_id), text)
        except OSError as e:
            raise BadRequest(f"Script kon niet bewaard worden ({e.strerror or 'schijffout'}).") from e

    def delete(self, script_id: str) -> None:
        if not self.exists(script_id):
            raise ScriptNotFound("Dit script bestaat niet.")
        if self.dir is None:
            self._mem.pop(script_id, None)
        else:
            try:
                self._path(script_id).unlink()
            except OSError as e:
                raise BadRequest(f"Script kon niet verwijderd worden ({e.strerror or 'schijffout'}).") from e
        self._enabled.pop(script_id, None)
        self._save_state()

    def set_enabled(self, script_id: str, enabled: bool) -> None:
        if not self.exists(script_id):
            raise ScriptNotFound("Dit script bestaat niet.")
        self._enabled[script_id] = bool(enabled)
        self._save_state()


def list_examples() -> list[dict]:
    """Bundled example scripts: [{id, name, description, needs_actions, text}]."""
    out = []
    for p in sorted(EXAMPLES_DIR.glob(f"*{SUFFIX}")):
        try:
            text = p.read_text(encoding="utf-8")
        except OSError as e:
            log.warning("Voorbeeld %s onleesbaar: %s", p.name, e)
            continue
        name = None
        desc = ""
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("script ") and name is None:
                name = stripped[len("script "):].strip().strip('"')
            elif stripped.startswith("#") and not desc:
                desc = stripped.lstrip("# ").strip()
        needs = sorted({m.group(1) for m in re.finditer(r"^\s*doe\s+([A-Za-z0-9_]+)", text, re.MULTILINE)})
        out.append({"id": p.stem, "name": name or p.stem, "description": desc, "needs_actions": needs, "text": text})
    return out
