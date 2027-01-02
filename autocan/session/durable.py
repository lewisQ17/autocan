"""One durable-write helper: the car cuts the power without warning, so a file is only "saved" once its bytes and the
rename that publishes them have reached the disk (write tmp, flush, fsync, rename, fsync the directory)."""
from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("autocan.session.durable")


def write_text_durable(path: Path, text: str, *, tmp_suffix: str = ".tmp") -> None:
    """Replace `path` atomically with `text`; raises OSError when the disk refuses. Never leaves a half or empty file."""
    path = Path(path)
    tmp = path.with_name(path.name + tmp_suffix)
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def _fsync_dir(d: Path) -> None:
    """Make the rename itself durable (POSIX). Not possible on Windows: skipped quietly."""
    try:
        fd = os.open(d, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


SET_ASIDE: list[str] = []            # what this process moved aside; the home screen names it
UNREAD: list[str] = []               # what it could not read, and therefore will not overwrite


def quarantine(path: Path) -> Path | None:
    """Move an unreadable file aside as `<name>.corrupt` (then .corrupt2 ...), so it is never retried or silently overwritten."""
    path = Path(path)
    dest = path.with_name(path.name + ".corrupt")
    for n in range(2, 10):
        if not dest.exists():
            break
        dest = path.with_name(f"{path.name}.corrupt{n}")
    try:
        os.replace(path, dest)
        if len(SET_ASIDE) < 20:
            SET_ASIDE.append(dest.name)
        return dest
    except OSError:
        log.exception("onleesbaar bestand %s kon niet apart gezet worden", path)
        return None
