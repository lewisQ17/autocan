"""In-flight journal of a service run (docs/V6.md §3.13): what must be put back if the connection drops mid-run.

Written (fsync) before the first changing step and after every IO-DID / routine the run touches; removed after a clean
cleanup. On the next connect the engine replays the cleanup first and tells the user."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from ..safejson import loads as safe_loads

log = logging.getLogger("autocan.service.journal")


class Journal:
    def __init__(self, path: Path):
        self.path = Path(path)

    def write(self, entry: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(entry, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    def read(self) -> dict | None:
        try:
            data = safe_loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            log.error("journaal %s onleesbaar; het blijft staan tot een geslaagde opruiming", self.path)
            return {"unreadable": True}
        return data if isinstance(data, dict) else {"unreadable": True}

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
