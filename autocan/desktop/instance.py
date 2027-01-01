"""One AutoCAN per data folder: a second one, in a window or in a terminal, would fight over the files and the adapter."""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path

LOCK_NAME = "desktop.lock"
_WIN_BYTE = 0x40000000         # Windows locks a byte also against reading: take one far behind the text, so the port stays readable


class AlreadyRunning(RuntimeError):
    """Another AutoCAN window holds the lock. `info` is what it wrote (port, pid), possibly empty."""

    def __init__(self, info: dict | None = None):
        super().__init__("AutoCAN draait al")
        self.info = info or {}


def _lock_exclusive(fh) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(_WIN_BYTE)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fh) -> None:
    with contextlib.suppress(OSError):
        if os.name == "nt":
            import msvcrt
            fh.seek(_WIN_BYTE)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


class InstanceLock:
    """OS-level advisory lock on a file. The OS drops it when the process dies, so a crash never leaves a stale lock."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._fh = None

    def acquire(self) -> "InstanceLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")      # never truncate before we own the lock: the owner's info stays readable
        if not _lock_exclusive(fh):
            fh.close()
            raise AlreadyRunning(self.read_info())
        self._fh = fh
        return self

    def publish(self, **info) -> None:
        """Write port/pid so a second start can tell the owner where the first one lives."""
        if self._fh is None:
            return
        data = json.dumps({"pid": os.getpid(), **info}).encode()
        self._fh.seek(0)
        self._fh.truncate()
        self._fh.write(data)
        self._fh.flush()

    def read_info(self) -> dict:
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
            data = json.loads(raw) if raw else {}
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        _unlock(fh)
        fh.close()
        with contextlib.suppress(OSError):
            self.path.unlink()

    def __enter__(self) -> "InstanceLock":
        return self.acquire()

    def __exit__(self, *exc) -> None:
        self.release()


def default_lock_path() -> Path:
    from ..session.paths import home
    return home() / LOCK_NAME
