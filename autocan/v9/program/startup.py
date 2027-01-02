"""What every way of starting AutoCAN does with the data folder, before anything reads it: one owner, the log on disk, a waiting restore."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from ...desktop.instance import InstanceLock, default_lock_path
from . import backup
from .crashlog import CrashLog

log = logging.getLogger("autocan.program")


def no_folder(e: OSError) -> str:
    """Why AutoCAN cannot start without its data folder, and the way out."""
    home = os.environ.get("AUTOCAN_HOME") or Path.home() / ".autocan"
    return (f"AutoCAN kan niet schrijven in de map met je gegevens: {home} ({e.strerror or e}). Controleer of de schijf vol is en of die map van jou is. "
            "Een andere map kan ook: zet AUTOCAN_HOME op een map waar je mag schrijven.")


class DataFolder:
    """`with DataFolder(home, version) as d:` raises instance.AlreadyRunning when another AutoCAN owns the folder."""

    current: "DataFolder | None" = None                       # this process; the routes read the log and the restore outcome from it

    def __init__(self, home: Path, version: str = "", lock: InstanceLock | None = None):
        self.home = Path(home)
        self.lock = lock or InstanceLock(default_lock_path())
        self.log = CrashLog(self.home, version)
        self.restored: dict | None = None
        self.version = version

    def open(self) -> "DataFolder":
        self.lock.acquire()
        try:
            self.log.open()
        except OSError:
            self.lock.release()
            raise
        try:
            self.restored = backup.apply_pending(self.home, self.version)
        except Exception as e:  # noqa: BLE001 - a restore that fails must not keep AutoCAN from starting
            log.exception("terugzetten lukte niet")
            self.restored = {"ok": False, "error": type(e).__name__}
        DataFolder.current = self
        return self

    def close(self) -> None:
        if DataFolder.current is self:
            DataFolder.current = None
        self.log.close()
        self.lock.release()

    __enter__ = open

    def __exit__(self, *exc) -> None:
        self.close()
