"""Data that somebody adds to AutoCAN on this computer only: <home>/eigen/<same path as inside the autocan folder>.

A file there wins from the bundled file with the same path, and a new name is read next to the bundled ones. So a person can keep facts,
value lists and messages of one own car without changing the program and without publishing them. Only data is looked at, never code, and the
readers apply exactly the same checks as to the bundled files. Recipes that change something in a car are not read from here: they go through
the import with its own checks. AUTOCAN_EIGEN=0 leaves the folder out, AUTOCAN_EIGEN=<folder> uses another one.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("autocan.ownfiles")
ROOT = Path(__file__).resolve().parent
KINDS = (".json", ".json.gz", ".dbc", ".dbc.gz")
MAX_BYTES = 32 * 1024 * 1024


def off() -> bool:
    return os.environ.get("AUTOCAN_EIGEN") == "0"


def folder() -> Path:
    """<home>/eigen (or what AUTOCAN_EIGEN says); it need not exist."""
    if other := os.environ.get("AUTOCAN_EIGEN"):
        return Path(other).expanduser()
    from .session import paths                                        # here: the session imports the readers that import this module

    return paths.home() / "eigen"


def _usable(p: Path, base: Path) -> bool:
    try:
        ok = p.is_file() and p.name.endswith(KINDS) and p.resolve().is_relative_to(base.resolve()) and p.stat().st_size <= MAX_BYTES
    except OSError:
        return False
    if not ok and p.exists():
        log.warning("eigen bestand overgeslagen: %s", p.name)
    return ok


def _own(bundled: Path) -> Path | None:
    if off() or not bundled.is_relative_to(ROOT):                     # a folder given by a test or a caller has no own counterpart
        return None
    return folder() / bundled.relative_to(ROOT)


def path(bundled: Path) -> Path:
    """The own file with the same place as this bundled one, else the bundled one."""
    own = _own(bundled)
    return own if own is not None and _usable(own, folder()) else bundled


def files(directory: Path, pattern: str) -> list[Path]:
    """Like sorted(directory.glob(pattern)), with own files in place of bundled ones of the same name and new own files added."""
    found = {p.name: p for p in directory.glob(pattern)}
    own = _own(directory)
    if own is not None and own.is_dir():
        found |= {p.name: p for p in own.glob(pattern) if _usable(p, folder())}
    return [found[n] for n in sorted(found)]


def listing() -> list[str]:
    """Which own files are in use, as paths inside the folder; for the settings screen and the log."""
    base = folder()
    if off() or not base.is_dir():
        return []
    return sorted(str(p.relative_to(base)) for p in base.rglob("*") if p.is_file() and _usable(p, base))
