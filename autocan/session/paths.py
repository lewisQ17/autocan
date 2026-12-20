"""Where AutoCAN keeps its files: ~/.autocan (override with the AUTOCAN_HOME environment variable).

Layout: settings.json, dbc/ (uploaded DBC files + loaded.json), recordings/ (CAN recordings).
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path

log = logging.getLogger("autocan.session.paths")

RECORDING_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,120}\.(jsonl|asc|csv)$")


def home() -> Path:
    base = os.environ.get("AUTOCAN_HOME")
    p = Path(base).expanduser() if base else Path.home() / ".autocan"
    p.mkdir(parents=True, exist_ok=True)
    return p


def recordings_dir() -> Path:
    p = home() / "recordings"
    p.mkdir(parents=True, exist_ok=True)
    return p


def dbc_dir() -> Path:
    p = home() / "dbc"
    p.mkdir(parents=True, exist_ok=True)
    return p


def recording_path(name: str) -> Path | None:
    """Safe path of a recording by file name (no directories, known extension). None when the name is invalid."""
    if not isinstance(name, str) or not RECORDING_RE.match(name) or ".." in name:
        return None
    d = recordings_dir().resolve()
    p = (d / name).resolve()
    if p.parent != d:
        return None
    return p
