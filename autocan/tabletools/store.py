"""Small JSON files of the tabletools area under <home>/tune/ (names, notes, own definitions, calculated channels)."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from ..safejson import loads as safe_loads
from ..session.durable import write_text_durable

LOCK = threading.RLock()


def load(home: Path, name: str, default: Any) -> Any:
    try:
        doc = safe_loads((Path(home) / "tune" / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return doc if isinstance(doc, type(default)) else default


def save(home: Path, name: str, doc: Any) -> None:
    p = Path(home) / "tune" / f"{name}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    write_text_durable(p, json.dumps(doc, ensure_ascii=False, indent=1))


def clean(s: Any, n: int) -> str:
    return "".join(c for c in s if c.isprintable() or c == "\n").strip()[:n] if isinstance(s, str) else ""
