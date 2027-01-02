"""The log on disk, and what happened when AutoCAN stopped unexpectedly (docs/V9.md, area program).

`<home>/logs/autocan.log` (size capped, three older ones kept). Chassis numbers, serial numbers, tokens and the user's own folder name are
blanked before a line reaches the disk, because this is the file people send when something breaks. `<home>/logs/bezig.json` exists while
AutoCAN runs: still there at the next start means it did not stop properly.
"""
from __future__ import annotations

import asyncio
import faulthandler
import json
import logging
import logging.handlers
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

from ...safejson import loads as safe_loads
from ...agent.untrusted import VIN_RE, mask_vin
from ...session.durable import write_text_durable

log = logging.getLogger("autocan.program.crash")

MAX_BYTES, KEEP = 2 * 1024 * 1024, 3
LAST_LINES = 12
_SERIAL = re.compile(r"(?i)\b(serienummer|serial(?: number)?|s/n|kenteken|nummerplaat)(\s*[:=]?\s*)([A-Z0-9][A-Z0-9 .\-]{2,40})")
_TOKEN = re.compile(r"acan_[0-9a-f]{8}_[A-Za-z0-9_\-]+")
_AUTH = re.compile(r"(?i)\b(bearer|token|wachtwoord|password)(\s*[:=]?\s+)(\S{6,})")
_URL_PW = re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)")


def scrub(text: str) -> str:
    text = _TOKEN.sub("acan_***", _URL_PW.sub("***", text))
    text = VIN_RE.sub(lambda m: mask_vin(m.group(0)) if not m.group(0).isalpha() and not m.group(0).isdigit() else m.group(0), text)
    text = _SERIAL.sub(r"\1\2***", _AUTH.sub(r"\1\2***", text))
    home = str(Path.home())
    return text.replace(home, "~") if len(home) > 3 else text


class _Scrubbed(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return scrub(super().format(record))


class CrashLog:
    """Open once per data folder, after the instance lock: two programs writing one rotating file would lose lines."""

    def __init__(self, home: Path, version: str = ""):
        self.dir = Path(home) / "logs"
        self.file, self.mark = self.dir / "autocan.log", self.dir / "bezig.json"
        self.version = version
        self.last: dict | None = None                        # the unclean stop before this start
        self._handler: logging.Handler | None = None
        self._native: Any = None
        self._hooks: tuple | None = None

    # ---- life ----
    def open(self) -> dict | None:
        self.last = self._unclean()
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._handler = logging.handlers.RotatingFileHandler(self.file, maxBytes=MAX_BYTES, backupCount=KEEP, encoding="utf-8", delay=True)
        except OSError as e:
            log.warning("logbestand niet beschikbaar: %s", e)
            return self.last
        self._handler.setFormatter(_Scrubbed("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
        self._handler.setLevel(logging.INFO)
        logging.getLogger().addHandler(self._handler)
        self._install_hooks()
        if self.last:
            log.warning("AutoCAN is de vorige keer niet netjes afgesloten (versie %s).", self.last.get("version") or "onbekend")
        try:
            write_text_durable(self.mark, json.dumps({"pid": os.getpid(), "started": time.time(), "version": self.version}))
        except OSError as e:
            log.warning("startmarkering niet bewaard: %s", e)
        return self.last

    def close(self) -> None:
        """A normal stop. Skipped by a crash, which is the point."""
        if self._hooks:
            sys.excepthook, threading.excepthook = self._hooks
            self._hooks = None
        if self._native is not None:
            faulthandler.disable()
            self._native.close()
            self._native = None
        if self._handler is not None:
            logging.getLogger().removeHandler(self._handler)
            self._handler.close()
            self._handler = None
            self.mark.unlink(missing_ok=True)

    def _unclean(self) -> dict | None:
        try:
            d = safe_loads(self.mark.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}
        return {"version": str(d.get("version") or ""), "started": d.get("started"), "lines": self._errors(), "native": self._native_text()}

    def _errors(self) -> list[str]:
        """The last error lines of the log, newest last; only the lines themselves, no long trace."""
        try:
            with open(self.file, "rb") as fh:
                fh.seek(max(0, self.file.stat().st_size - 256 * 1024))
                text = fh.read().decode("utf-8", "replace")
        except OSError:
            return []
        return [ln[:300] for ln in text.splitlines() if " ERROR " in ln or " CRITICAL " in ln][-LAST_LINES:]

    def _native_text(self) -> str | None:
        try:
            return scrub((self.dir / "hard.txt").read_text(encoding="utf-8", errors="replace")[-4000:]) or None
        except OSError:
            return None

    # ---- catching ----
    def _install_hooks(self) -> None:
        self._hooks = (sys.excepthook, threading.excepthook)
        before, before_thread = self._hooks

        def main_hook(kind, exc, tb):
            if not issubclass(kind, KeyboardInterrupt):
                log.critical("AutoCAN stopt door een fout", exc_info=(kind, exc, tb))
            before(kind, exc, tb)

        def thread_hook(args):
            if args.exc_type is not SystemExit:
                log.critical("een achtergrondtaak stopte door een fout", exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
            before_thread(args)

        sys.excepthook, threading.excepthook = main_hook, thread_hook
        try:
            self._native = open(self.dir / "hard.txt", "w", encoding="utf-8")        # a crash in a driver kills Python itself: only this still writes
            faulthandler.enable(self._native)
        except (OSError, RuntimeError, ValueError):
            log.debug("faulthandler niet beschikbaar", exc_info=True)

    @staticmethod
    def watch_loop(loop: asyncio.AbstractEventLoop) -> None:
        def handler(_loop: asyncio.AbstractEventLoop, ctx: dict) -> None:
            exc = ctx.get("exception")
            log.error("fout in een achtergrondtaak: %s", ctx.get("message"), exc_info=(type(exc), exc, exc.__traceback__) if exc else None)
        loop.set_exception_handler(handler)

    # ---- for the screen ----
    def status(self) -> dict:
        try:
            size = sum(p.stat().st_size for p in self.dir.glob("autocan.log*"))
        except OSError:
            size = 0
        return {"bytes": size, "unclean": self.last, "where": scrub(str(self.file))}

    def text(self) -> str:
        """Everything in one file, oldest first, scrubbed once more: an older version may have written it."""
        parts = []
        for p in [*sorted(self.dir.glob("autocan.log.*"), reverse=True), self.file, self.dir / "hard.txt"]:
            try:
                parts.append(p.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
        return scrub(f"AutoCAN {self.version}, Python {sys.version.split()[0]}, {sys.platform}\n" + "\n".join(x for x in parts if x))
