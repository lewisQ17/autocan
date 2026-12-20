"""Scripted fake ELM327 that implements the Transport contract (no hardware, no network).

It models the parts of the chip the adapter relies on: echo/linefeed/space/header settings, prompt, AT command
replies, ISO-TP segmentation of ECU answers (headers on/off, 11/29-bit), flow-control bookkeeping, ATMA/STMA
monitor with interrupt-by-any-char, BUFFER FULL, garbled/hung output and link loss.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Callable

from autocan.core.transport import _BufferedTransport


@dataclass
class FakeEcu:
    tx_id: int                      # request id the ECU listens on (physical)
    rx_id: int                      # id the ECU answers with
    ext: bool = False
    answers: dict[bytes, bytes | list[bytes]] = field(default_factory=dict)  # request -> reply / replies
    functional: bool = True         # answers 0x7DF / 0x18DB33F1


class FakeElm(_BufferedTransport):
    def __init__(self, banner: str = "ELM327 v1.5", kind: str = "tcp", baud: int = 38400,
                 sti: str | None = None, stdi: str | None = None, known_extra: set[str] | None = None,
                 unknown: set[str] | None = None):
        super().__init__("fake", {})
        self.kind = kind
        self.supports_baud = kind == "serial"
        self.true_baud = baud
        self.cur_baud = 38400
        self.banner = banner
        self.sti, self.stdi = sti, stdi
        self.unknown = set(unknown or ())            # AT commands answered with '?'
        self.ecus: list[FakeEcu] = []
        self.proto = 6                               # protocol the car speaks; 0 = no car
        self.legacy_lines: dict[str, list[str]] = {} # non-CAN: request hex -> raw lines (headers on)
        self.script: dict[str, list[str]] = {}       # exact command -> raw reply (one shot each, FIFO)
        self.sent: list[str] = []                    # every command received
        self.hang_next = 0                           # next N commands produce junk and no prompt
        self.monitor_frames: list[str] = []          # lines (headers on) emitted during ATMA
        self.buffer_full_after: int | None = None
        self.opened = 0
        self._reset_state()
        self._inbuf = bytearray()
        self._busy: str | None = None                # "hang" | "monitor"
        self._mon_task: asyncio.Task | None = None

    # ---- chip state ------------------------------------------------------------------------
    def _reset_state(self) -> None:
        self.echo = True
        self.lf = True
        self.spaces = True
        self.headers = False
        self.caf = True
        self.cur_proto = 0                           # 0 = auto, not yet searched
        self.auto = True
        self.sh: str | None = None
        self.cp = 0x18
        self.cra: str | None = None
        self.fc_mode = 0
        self.fc_sh: str | None = None
        self.st = 0x32

    # ---- Transport -------------------------------------------------------------------------
    async def open(self) -> None:
        self._prepare_open()
        self._open = True
        self.opened += 1

    async def close(self) -> None:
        self._closing = True
        self._open = False
        if self._mon_task:
            self._mon_task.cancel()
        if self._event is not None:
            self._event.set()

    async def set_baud(self, baud: int) -> None:
        self.cur_baud = baud
        self.flush_input()

    def drop(self, reason: str = "kabel uitgetrokken") -> None:
        if self._mon_task:
            self._mon_task.cancel()
        self._fire_lost(reason)

    async def write(self, data: bytes) -> None:
        from autocan.core.model import NotConnected
        if not self._open:
            raise NotConnected("Verbinding met de adapter is verbroken.")
        if self.supports_baud and self.cur_baud != self.true_baud:
            self._out(bytes((b * 7 + 0x85) & 0xFF for b in data))   # line noise at the wrong baud
            return
        for b in data:
            if self._busy is not None:
                self._interrupt()
                continue
            ch = chr(b)
            if ch == "\r":
                cmd = self._inbuf.decode()
                self._inbuf.clear()
                self._handle(cmd)
            elif ch in " \t\n":
                continue
            else:
                self._inbuf.append(b)

    # ---- output helpers --------------------------------------------------------------------
    def _out(self, data: bytes | str) -> None:
        if isinstance(data, str):
            data = data.encode()
        asyncio.get_running_loop().call_soon(self._feed, data)

    def _eol(self) -> str:
        return "\r\n" if self.lf else "\r"

    def _reply(self, cmd_raw: str, lines: list[str]) -> None:
        eol = self._eol()
        text = (cmd_raw + eol) if self.echo else ""
        text += "".join(ln + eol for ln in lines) + eol + ">"
        self._out(text)

    def _interrupt(self) -> None:
        busy, self._busy = self._busy, None
        if self._mon_task:
            self._mon_task.cancel()
            self._mon_task = None
        if busy == "monitor" or busy == "hang":
            self._out(self._eol() + "STOPPED" + self._eol() + self._eol() + ">")

    # ---- command handling ------------------------------------------------------------------
    def _handle(self, raw: str) -> None:
        cmd = raw.upper()
        self.sent.append(cmd)
        if cmd == "":
            return
        if cmd in self.script and self.script[cmd]:
            lines = self.script[cmd].pop(0)
            if lines == "__HANG__":
                self._busy = "hang"
                self._out("\x13#~junk\x7f@@")
                return
            self._reply(raw, lines if isinstance(lines, list) else [lines])
            return
        if self.hang_next > 0:
            self.hang_next -= 1
            self._busy = "hang"
            self._out("#~\x01garb%%le")
            return
        if cmd.startswith("AT") or cmd.startswith("ST"):
            self._at(raw, cmd)
        else:
            self._obd(raw, cmd)

    def _at(self, raw: str, cmd: str) -> None:
        a = cmd[2:]
        if cmd in self.unknown or (cmd.startswith("ST") and self.sti is None):
            return self._reply(raw, ["?"])
        r: list[str] = ["OK"]
        if cmd == "ATZ" or cmd == "ATWS":
            self._reset_state()
            # ATZ echoes with echo still on; banner follows
            return self._reply(raw, ["", self.banner])
        if cmd == "STI":
            r = [self.sti or "?"]
        elif cmd == "STDI":
            r = [self.stdi or "?"]
        elif cmd == "STMA":
            return self._start_monitor(raw)
        elif cmd.startswith("STP"):
            self.cur_proto = 6 if int(cmd[3:] or 0) in (53, 51) else 7
            self.auto = False
        elif cmd.startswith("ST"):
            r = ["?"]
        elif a == "I":
            r = [self.banner]
        elif a == "@1":
            r = ["OBDII to RS232 Interpreter"]
        elif a in ("E0", "E1"):
            self.echo = a == "E1"
        elif a in ("L0", "L1"):
            self.lf = a == "L1"
        elif a in ("S0", "S1"):
            self.spaces = a == "S1"
        elif a in ("H0", "H1"):
            self.headers = a == "H1"
        elif a in ("CAF0", "CAF1"):
            self.caf = a == "CAF1"
        elif a.startswith("SP") or a.startswith("TP"):
            p = a[2:].lstrip("A")
            self.auto = p in ("0", "")
            self.cur_proto = 0 if self.auto else int(p, 16)
        elif a == "DPN":
            r = [("A" if self.auto else "") + f"{self.cur_proto:X}"]
        elif a == "DP":
            names = {6: "ISO 15765-4 (CAN 11/500)", 7: "ISO 15765-4 (CAN 29/500)", 3: "ISO 9141-2",
                     0: "AUTO"}
            r = [("AUTO, " if self.auto and self.cur_proto else "") + names.get(self.cur_proto, "?")]
        elif a == "RV":
            r = ["12.6V"]
        elif a.startswith("SH"):
            self.sh = a[2:]
        elif a.startswith("CP"):
            self.cp = int(a[2:], 16)
        elif a == "CRA":
            self.cra = None
        elif a.startswith("CRA"):
            self.cra = a[3:]
        elif a.startswith("FCSH"):
            self.fc_sh = a[4:]
        elif a.startswith("FCSM"):
            mode = int(a[4:])
            if mode == 1 and not self.fc_sh:
                r = ["?"]
            else:
                self.fc_mode = mode
        elif a.startswith("ST") and len(a) == 4:
            self.st = int(a[2:], 16)
        elif a == "MA":
            return self._start_monitor(raw)
        elif a == "AMC":
            r = ["00"]
        elif a == "IGN":
            r = ["ON"]
        self._reply(raw, r)

    def _search(self) -> bool:
        if self.cur_proto == 0:
            if self.proto == 0:
                return False
            self.cur_proto = self.proto
        return self.cur_proto == self.proto

    def _obd(self, raw: str, cmd: str) -> None:
        searching = self.auto and self.cur_proto == 0
        if not all(c in "0123456789ABCDEF" for c in cmd):
            return self._reply(raw, ["?"])
        if not self._search():
            lines = ["SEARCHING..."] if searching else []
            return self._reply(raw, lines + ["UNABLE TO CONNECT" if searching else "CAN ERROR"])
        pre = ["SEARCHING..."] if searching else []
        req = bytes.fromhex(cmd)
        if self.cur_proto not in (6, 7, 8, 9):
            lines = self.legacy_lines.get(cmd)
            if not lines:
                return self._reply(raw, pre + ["NO DATA"])
            if not self.headers:
                lines = [" ".join(ln.split()[3:-1]) for ln in lines]
            return self._reply(raw, pre + [self._sp(ln) for ln in lines])
        ext = self.cur_proto in (7, 9)
        tx = self._tx_id(ext)
        out: list[str] = []
        for ecu in self.ecus:
            if ecu.ext != ext:
                continue
            functional = tx in (0x7DF, 0x18DB33F1)
            if functional and not ecu.functional:
                continue
            if not functional and tx != ecu.tx_id:
                continue
            if self.cra is not None and int(self.cra, 16) != ecu.rx_id:
                continue
            ans = ecu.answers.get(req)
            if ans is None:
                continue
            for a in (ans if isinstance(ans, list) else [ans]):
                out += self._format(ecu.rx_id, ext, a)
        if not out:
            return self._reply(raw, pre + ["NO DATA"])
        self._reply(raw, pre + out)

    def _tx_id(self, ext: bool) -> int:
        if ext:
            sh = self.sh or "DB33F1"
            return (self.cp << 24) | int(sh[-6:], 16)
        return int(self.sh, 16) & 0x7FF if self.sh else 0x7DF

    def _sp(self, line: str) -> str:
        toks = line.split()
        return " ".join(toks) if self.spaces else "".join(toks)

    def _format(self, rx_id: int, ext: bool, payload: bytes) -> list[str]:
        frames: list[bytes] = []
        if len(payload) <= 7:
            frames.append(bytes([len(payload)]) + payload)
        else:
            n = len(payload)
            frames.append(bytes([0x10 | (n >> 8), n & 0xFF]) + payload[:6])
            rest, seq = payload[6:], 1
            while rest:
                frames.append(bytes([0x20 | (seq & 0xF)]) + rest[:7])
                rest, seq = rest[7:], seq + 1
        if self.headers:
            idt = (" ".join(f"{b:02X}" for b in rx_id.to_bytes(4, "big")) if ext else f"{rx_id:03X}")
            return [self._sp(idt + " " + " ".join(f"{b:02X}" for b in f)) for f in frames]
        if len(frames) == 1:
            return [self._sp(" ".join(f"{b:02X}" for b in payload))]
        lines = [f"{len(payload):03X}"]
        segs = [payload[:6]] + [payload[i:i + 7] for i in range(6, len(payload), 7)]
        for i, body in enumerate(segs):
            lines.append(f"{i & 0xF:X}: " + self._sp(" ".join(f"{b:02X}" for b in body)))
        return lines

    # ---- monitor ---------------------------------------------------------------------------
    def _start_monitor(self, raw: str) -> None:
        if self.echo:
            self._out(raw + self._eol())
        self._busy = "monitor"
        self._mon_task = asyncio.get_running_loop().create_task(self._mon_run())

    async def _mon_run(self) -> None:
        n = 0
        try:
            while self._busy == "monitor":
                for ln in self.monitor_frames:
                    if self._busy != "monitor":
                        return
                    self._out(self._sp(ln) + self._eol())
                    n += 1
                    if self.buffer_full_after is not None and n >= self.buffer_full_after:
                        n = 0
                        self._busy = None
                        self._out("BUFFER FULL" + self._eol() + self._eol() + ">")
                        self._mon_task = None
                        return
                    await asyncio.sleep(0.005)
                await asyncio.sleep(0.01)
        except asyncio.CancelledError:
            pass


def make_on_lost_counter() -> tuple[list[str], Callable[[str], None]]:
    calls: list[str] = []
    return calls, calls.append
