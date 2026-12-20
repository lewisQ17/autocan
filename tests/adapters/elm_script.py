"""Literal-transcript ELM327/STN personality for ScriptedWire.

Only the rules of the wire are modelled (ELM327DS "AT Commands" + "Error Messages and Alerts"):
  * a reply is: [echo of the command + CR] + lines each ending in CR [+ LF when L1] + one extra CR + '>'
  * ATE0/ATE1, ATL0/ATL1 switch echo / linefeed; ATZ/ATWS switch both back on and print the banner
  * an unknown AT command answers '?', every other AT command answers 'OK'
Everything else (what an ECU says) comes from the transcript table of the test, not from a car model.
"""
from __future__ import annotations

from typing import Callable

from hw_wire import Item, split


def norm(cmd: bytes) -> str:
    return cmd.decode("ascii", "replace").replace(" ", "").upper()


class ElmScript:
    def __init__(self, replies: dict[str, object] | None = None, banner: str = "ELM327 v1.5",
                 unknown: set[str] | None = None, sticky_echo: bool = False, chunk: int | None = None,
                 gap: float = 0.0, ati: str | None = None, default_data: str | None = "NO DATA",
                 power_up_noise: bytes = b""):
        self.replies = {k.replace(" ", "").upper(): v for k, v in (replies or {}).items()}
        self.banner = banner
        self.ati = ati if ati is not None else banner
        self.unknown = {u.upper() for u in (unknown or set())}
        self.sticky_echo = sticky_echo      # a clone that answers OK to ATE0 but keeps echoing
        self.chunk = chunk
        self.gap = gap
        self.default_data = default_data
        self.echo = True
        self.lf = True
        self.log: list[str] = []
        self.power_up_noise = power_up_noise

    # ---- helpers ------------------------------------------------------------------------------
    def frame(self, cmd: bytes, lines: list[str]) -> bytes:
        eol = "\r\n" if self.lf else "\r"
        text = (cmd.decode("ascii", "replace") + eol) if self.echo else ""
        text += "".join(ln + eol for ln in lines) + eol + ">"
        return text.encode("latin-1")

    def emit(self, data: bytes) -> list[Item]:
        if self.chunk:
            return split(data, self.chunk, self.gap)
        return [data]

    def __call__(self, cmd: bytes, wire) -> list[Item] | None:
        n = norm(cmd)
        self.log.append(n)
        if cmd == b" " or n == "":
            return None
        if n in self.replies:
            val = self.replies[n]
            if callable(val):
                val = val(self, cmd)
            if isinstance(val, list):                     # raw items (own timing / bytes)
                return val
            if isinstance(val, bytes):
                return self.emit(val)
            return self.emit(self.frame(cmd, str(val).split("\n") if val != "" else []))
        if n in ("ATZ", "ATWS"):
            echo = cmd + b"\r" if self.echo else b""
            self.echo = self.lf = True
            return self.emit(echo + b"\r\r" + self.banner.encode() + b"\r\r>")
        if n.startswith("AT") or n.startswith("ST"):
            if n in self.unknown or (n.startswith("ST") and n not in self.replies):
                return self.emit(self.frame(cmd, ["?"]))
            if n == "ATI":
                return self.emit(self.frame(cmd, [self.ati]))
            data = self.frame(cmd, ["OK"])                # built before the setting changes: ATE0 still echoes
            if n == "ATE0":
                self.echo = self.sticky_echo
            elif n == "ATE1":
                self.echo = True
            elif n == "ATL0":
                self.lf = False
            elif n == "ATL1":
                self.lf = True
            return self.emit(data)
        if self.default_data is None:
            return None
        return self.emit(self.frame(cmd, [self.default_data]))


def lines(*ls: str) -> str:
    return "\n".join(ls)
