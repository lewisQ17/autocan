"""Small JSON files of the CAN screen in <home>/can/: written durably, a damaged file is set aside and never crashes a screen."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from ..safejson import loads as safe_loads
from ..i18n import t as _t
from ..session.durable import quarantine, write_text_durable
from ..session.errors import BadRequest

log = logging.getLogger("autocan.can.store")

MAX_FILE = 8 * 1024 * 1024


class JsonFile:
    def __init__(self, path: Path, what: str):
        self.path = Path(path)
        self.what = what

    def read(self) -> Any:
        try:
            if self.path.stat().st_size > MAX_FILE:
                raise ValueError("te groot")
            return safe_loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            log.warning("%s niet leesbaar: %s", self.path.name, e)
            quarantine(self.path)
            return None

    def items(self) -> list[dict]:
        raw = self.read()
        got = raw.get("items") if isinstance(raw, dict) else None
        return [x for x in got if isinstance(x, dict)] if isinstance(got, list) else []

    def write(self, items: list[dict]) -> None:
        self.write_raw({"version": 1, "kind": self.what, "items": items})

    def write_raw(self, data: Any) -> None:
        text = json.dumps(data, ensure_ascii=False, indent=1)
        if len(text) > MAX_FILE:
            raise BadRequest(_t("Dit is te groot om te bewaren."))
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_text_durable(self.path, text)
        except OSError as e:
            raise BadRequest(_t("Bewaren mislukte: {e}", e=e.strerror or e)) from e
