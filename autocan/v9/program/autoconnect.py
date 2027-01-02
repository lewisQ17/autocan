"""Connecting without anybody at the screen: the last adapter at start, and recording as long as it is there.

Reading only. Sending and writing start switched off and stay off (Settings.EPHEMERAL), and a raw CAN adapter is opened listen-only.
The human at the screen always wins: pressing Disconnect or Stop recording ends the automatic part until the next start.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import shutil
from pathlib import Path
from typing import Any

from ...safejson import loads as safe_loads
from ...core.model import AdapterError, ConnState
from ...i18n import t as _t
from ...session.durable import write_text_durable
from ...session.errors import BadRequest
from ...session.paths import recordings_dir
from ...session.recorder import MAX_BYTES, MIN_FREE_BYTES

log = logging.getLogger("autocan.program.connect")

FILE = "verbinding.json"
WAIT = (5, 10, 20, 40, 60)          # s between attempts: a car that is asleep for a week must not fill the log
POLL = 2.0
REMEMBER = ("elm327", "gvret", "pythoncan", "j2534", "doip", "kline", "auto")
_NO_KEEP = ("manual_library", "library")          # a driver file picked by hand runs code: a human picks it, every time


class LastConnection:
    def __init__(self, home: Path):
        self.path = Path(home) / FILE
        self.last: dict | None = None
        self.auto = False
        try:
            d = safe_loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(d, dict):
            self.auto = d.get("auto") is True
            last = d.get("last")
            if isinstance(last, dict) and last.get("kind") in REMEMBER and isinstance(last.get("address"), str):
                self.last = {"kind": last["kind"], "transport": str(last.get("transport") or ""), "address": last["address"],
                             "options": last.get("options") if isinstance(last.get("options"), dict) else {}}

    def _save(self) -> None:
        try:
            write_text_durable(self.path, json.dumps({"auto": self.auto, "last": self.last}, ensure_ascii=False))
        except (OSError, TypeError, ValueError) as e:
            log.warning("laatste verbinding niet bewaard: %s", e)

    def remember(self, params: dict | None) -> None:
        if not params or params.get("kind") not in REMEMBER or any((params.get("options") or {}).get(k) for k in _NO_KEEP):
            return
        new = {k: params.get(k) for k in ("kind", "transport", "address", "options")}
        if new != self.last:
            self.last = new
            self._save()

    def set_auto(self, value: Any) -> None:
        if not isinstance(value, bool):
            raise BadRequest(_t("Kies aan of uit."))
        self.auto = value
        self._save()

    def to_json(self) -> dict:
        return {"auto": self.auto, "last": {k: self.last[k] for k in ("kind", "transport", "address")} if self.last else None}


def connect_target(text: str) -> str | dict:
    """`last`, or `kind:address` such as gvret:/dev/ttyACM0, gvret:tcp:192.168.4.1:23, elm327:COM3 or pythoncan:socketcan:can0."""
    if text == "last":
        return text
    kind, _, address = text.partition(":")
    transport = ""
    for t in ("tcp", "ble", "bluetooth", "serial"):
        if address.startswith(t + ":"):
            transport, address = t, address[len(t) + 1:]
    options = {}
    if kind == "pythoncan":
        interface, sep, channel = address.partition(":")
        if sep:
            options, address = {"interface": interface}, channel
    elif not transport:
        transport = "tcp" if kind == "doip" or (":" in address and "/" not in address) else "serial"
    if kind not in REMEMBER or not address:
        raise argparse.ArgumentTypeError("schrijf last of soort:adres, bijvoorbeeld gvret:/dev/ttyACM0 of elm327:COM3")
    return {"kind": kind, "transport": transport, "address": address, "options": options}


class Unattended:
    """Keeps one connection, and if asked a recording, going until a human takes over."""

    def __init__(self, session: Any, target: str | dict, record: bool = False, wait: tuple = WAIT, poll: float = POLL):
        self.s, self.target, self.record = session, target, record
        self._wait, self._poll = wait, poll
        self.task: asyncio.Task | None = None
        self.busy = False                     # the loop itself is connecting or recording

    def start(self) -> None:
        self.task = asyncio.get_running_loop().create_task(self._run(), name="onbemand")

    def taken_over(self, what: str) -> None:
        """Session calls this when the human connects, disconnects ("link") or stops the recording ("record")."""
        if self.task is None or self.task.done() or asyncio.current_task() is self.task:       # the loop itself connects or records
            return
        if what == "record":
            self.record = False
            return
        log.info("Automatisch verbinden stopt: je neemt het zelf over.")
        self.task.cancel()

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.wait({self.task}, timeout=5.0)

    def _body(self) -> dict | None:
        body = self.s.last_connection.last if self.target == "last" else self.target
        if body is None:
            return None
        options = dict(body.get("options") or {})
        if self.record and body["kind"] in ("gvret", "pythoncan"):
            options["listen_only"] = True
        return {**body, "options": options}

    async def _do(self, call: Any) -> bool:
        self.busy = True
        try:
            await call
            return True
        except AdapterError as e:
            self._why(str(e))
            return False
        finally:
            self.busy = False

    def _why(self, text: str) -> None:
        if text != getattr(self, "_said", None):           # the same reason once, not every minute
            self._said = text
            log.warning("Automatisch: %s", text)

    async def _run(self) -> None:
        tries = 0
        while True:
            state = self.s.conn.state
            if state in (ConnState.DISCONNECTED, ConnState.ERROR):
                body = self._body()
                if body is None:
                    self._why(_t("Er is nog geen eerdere verbinding om te herhalen. Verbind een keer vanuit het scherm."))
                elif await self._do(self.s.connect(body)):
                    tries, self._said = 0, None
                    continue
                await asyncio.sleep(self._wait[min(tries, len(self._wait) - 1)])
                tries += 1
                continue
            if self.record and state == ConnState.CONNECTED and not self.s.recorder.running:
                # the recorder stops by itself at its size limit: the next turn starts a new file, as long as the disk has room for one
                if shutil.disk_usage(recordings_dir()).free < MAX_BYTES + 2 * MIN_FREE_BYTES:
                    self._why(_t("De schijf is bijna vol: er wordt niet meer opgenomen."))
                    await asyncio.sleep(self._wait[-1])
                    continue
                await self._do(self.s.record_start({"note": "automatisch gestart"}))
            await asyncio.sleep(self._poll)
