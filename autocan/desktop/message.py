"""One sentence for somebody who double-clicked the program and would otherwise see nothing: the system's own dialog, no window engine needed."""
from __future__ import annotations

import logging
import subprocess
import sys

log = logging.getLogger("autocan.desktop")


def show(text: str) -> bool:
    """Blocks until it is closed. False when this system has no dialog (then the text on stderr is all there is)."""
    try:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, "AutoCAN", 0x30 | 0x10000)           # warning sign, in front
            return True
        if sys.platform == "darwin":                                                          # the text is an argument, never part of the script
            cmd = ["/usr/bin/osascript", "-e", "on run a", "-e", 'display alert "AutoCAN" message (item 1 of a)', "-e", "end run", "--", text]
        else:
            cmd = ["zenity", "--error", "--no-markup", "--title=AutoCAN", f"--text={text}"]
        return subprocess.run(cmd, capture_output=True, timeout=600).returncode == 0
    except (OSError, AttributeError, subprocess.SubprocessError):
        log.debug("geen dialoogvenster", exc_info=True)
        return False


def tell(text: str, *, dialog: bool) -> None:
    if sys.stderr is not None:
        print(text, file=sys.stderr)
    if dialog:
        show(text)
