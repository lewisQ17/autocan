"""The bundled script library: `.script` files in `scripts/` next to this module, read once, validated with the real parser.

A bundled file that does not parse (strict, with the real signal names) is logged and left out: a broken library entry must
never reach a user. tests/scriptlib checks that none is left out.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from ..errors import ScriptError
from ..parser import parse
from .compat import Needs, analyze
from .header import CATEGORIES, Header, category_label, parse_header

log = logging.getLogger("autocan.script.library")

SCRIPTS_DIR = Path(__file__).parent / "scripts"
SUFFIX = ".script"
MARKER = "bibliotheek"          # `# bibliotheek: <id>` is added to an installed copy so "installed" can be recognised
_MARKER_RE = re.compile(r"^\s*#\s*bibliotheek\s*:\s*([a-z0-9][a-z0-9-]{0,62})\s*$", re.MULTILINE)
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


@dataclass(frozen=True, slots=True)
class LibraryScript:
    id: str
    name: str
    text: str
    header: Header
    needs: Needs

    @property
    def description(self) -> str:
        return self.header.beschrijving

    @property
    def category(self) -> str:
        return self.header.categorie

    @property
    def difficulty(self) -> str:
        return self.header.moeilijkheid


def marker_id(text: str) -> str | None:
    """The library id an installed copy was made from, if its marker line is still there."""
    m = _MARKER_RE.search(text or "")
    return m.group(1) if m else None


def with_marker(text: str, library_id: str) -> str:
    """Text with a `# bibliotheek: <id>` line at the top (replaces an earlier marker). Comments do not change the script."""
    body = _MARKER_RE.sub("", text or "").lstrip("\n")
    return f"# {MARKER}: {library_id}\n{body}"


class Library:
    def __init__(self, directory: Path | None = None):
        self.directory = Path(directory) if directory is not None else SCRIPTS_DIR
        self._items: dict[str, LibraryScript] = {}
        self.skipped: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        for path in sorted(self.directory.glob(f"*{SUFFIX}")):
            sid = path.stem
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as e:
                self.skipped[sid] = f"onleesbaar: {e}"
                log.warning("Bibliotheekscript %s overgeslagen: %s", path.name, e)
                continue
            if not _ID_RE.match(sid):
                self.skipped[sid] = "ongeldige bestandsnaam"
                continue
            try:
                script = parse(text)
            except ScriptError as e:
                first = e.errors[0] if e.errors else None
                self.skipped[sid] = f"regel {first.line}: {first.msg}" if first else "ongeldig script"
                log.error("Bibliotheekscript %s is ongeldig en blijft weg: %s", path.name, self.skipped[sid])
                continue
            header = parse_header(text)
            self._items[sid] = LibraryScript(sid, script.name or sid, text, header, analyze(script))

    def all(self) -> list[LibraryScript]:
        return sorted(self._items.values(), key=lambda s: (_order(s.category), s.name.lower()))

    def get(self, sid: str) -> LibraryScript | None:
        return self._items.get(sid) if isinstance(sid, str) else None

    def categories(self) -> list[dict]:
        counts: dict[str, int] = {}
        for s in self._items.values():
            counts[s.category] = counts.get(s.category, 0) + 1
        out = [{"id": cid, "label_nl": label, "count": counts.get(cid, 0)} for cid, label in CATEGORIES if counts.get(cid)]
        for cid, n in counts.items():
            if cid not in dict(CATEGORIES):
                out.append({"id": cid, "label_nl": category_label(cid), "count": n})
        return out


def _order(cid: str) -> int:
    ids = [c for c, _ in CATEGORIES]
    return ids.index(cid) if cid in ids else len(ids)
