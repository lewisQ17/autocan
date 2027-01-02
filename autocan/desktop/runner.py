"""The local server in a background thread, on a free 127.0.0.1 port, stoppable from the window thread.

The window loads the page from this server like a browser would, so the UI token (a <meta> tag in index.html) and the
Host/Origin checks of autocan/server/app.py work unchanged: the window IS the human UI, nothing is loosened here.
"""
from __future__ import annotations

import asyncio
import gc
import logging
import socket
import threading
import urllib.error
import urllib.request

log = logging.getLogger("autocan.desktop")

HOST = "127.0.0.1"          # the desktop app never listens on the network
BIND_RETRIES = 5


def pick_free_port(host: str = HOST) -> int:
    """A port that is free right now (the OS picks it). The tiny window until we bind it is covered by the retry."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


# Closing may not cut off a write: settle() waits up to 90 s for it, so the cleanup gets longer, and the caller longer still.
CLEANUP_TIMEOUT = 100.0
STOP_TIMEOUT = 110.0


class ServerThread:
    def __init__(self, *, port: int = 0, sim_args=None, ring=None):
        self.requested_port = port
        self.sim_args = sim_args            # argparse-like namespace with sim/sim_auto/sim_sgw/sim_parked, or None
        self.ring = ring
        self.port = 0
        self.url = ""
        self.error: BaseException | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None

    def start(self, timeout: float = 30.0) -> str:
        self._thread = threading.Thread(target=self._run, name="autocan-server", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("De server startte niet op tijd.")
        if self.error is not None:
            raise RuntimeError(f"De server kon niet starten: {self.error}") from self.error
        return self.url

    def stop(self, timeout: float = STOP_TIMEOUT) -> None:
        loop, stop = self._loop, self._stop
        if loop is not None and stop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(stop.set)
            except RuntimeError:            # loop already gone
                pass
        if self._thread is not None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                log.warning("Afsluiten duurde te lang; de server wordt met het programma gestopt.")

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        try:
            asyncio.run(self._main())
        except BaseException as e:  # noqa: BLE001 - reported to start()
            self.error = self.error or e
            log.exception("Server stopte met een fout")
        finally:
            self._ready.set()

    async def _main(self) -> None:
        from aiohttp import web

        from ..server.app import SESSION_KEY, make_app
        from ..session import Session

        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        session = Session()
        if self.ring is not None:
            session.logring = self.ring
        runner = None
        last: OSError | None = None
        for _ in range(BIND_RETRIES):
            port = self.requested_port or pick_free_port()
            app = make_app(session, host=HOST, port=port, lan=False)
            runner = web.AppRunner(app, access_log=None, handle_signals=False)
            await runner.setup()
            try:
                await web.TCPSite(runner, HOST, port, shutdown_timeout=3.0).start()
            except OSError as e:
                last = e
                await runner.cleanup()
                runner = None
                if self.requested_port:     # an explicit port is not silently replaced
                    break
                continue
            self.port, self.url = port, f"http://{HOST}:{port}/"
            gc.freeze()                         # see __main__.py
            break
        if runner is None:
            self.error = last or OSError("geen vrije poort")
            return
        try:
            if self.sim_args is not None and (self.sim_args.sim or self.sim_args.sim_auto):
                from ..__main__ import sim_connect_body
                session.dev_tools = True
                try:
                    await app[SESSION_KEY].connect(sim_connect_body(self.sim_args))
                except Exception as e:  # noqa: BLE001 - the window still opens; the UI shows the error
                    log.error("Simulator verbinden mislukt: %s", e)
            elif session.last_connection.auto:
                from ..v9.program.autoconnect import Unattended
                session.unattended = Unattended(session, "last")
                session.unattended.start()
            from ..v9.program.crashlog import CrashLog
            CrashLog.watch_loop(self._loop)
            log.info("AutoCAN-server draait op %s", self.url)
            self._ready.set()
            await self._stop.wait()
        finally:
            try:
                await asyncio.wait_for(runner.cleanup(), CLEANUP_TIMEOUT)
            except asyncio.TimeoutError:
                log.warning("Afsluiten duurde te lang; geforceerd gestopt.")


def smoke_check(url: str, timeout: float = 10.0) -> list[str]:
    """Problems found when fetching the start page like the window does; empty list = fine."""
    problems: list[str] = []
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:      # noqa: S310 - our own loopback URL
            body = r.read().decode("utf-8", "replace")
            if r.status != 200:
                problems.append(f"GET / gaf status {r.status}")
            if "AutoCAN" not in body:
                problems.append("de startpagina bevat geen AutoCAN")
            if 'name="autocan-ui-token"' not in body:
                problems.append("de startpagina mist het UI-token (het venster zou niet als mens tellen)")
    except (urllib.error.URLError, OSError) as e:
        problems.append(f"GET / mislukt: {e}")
    return problems
