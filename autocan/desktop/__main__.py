"""`autocan-desktop` / `python -m autocan.desktop`: AutoCAN in its own window (no browser).

Flags: --sim, --sim-auto NAAM, --sim-sgw, --sim-parked, --debug (as `autocan`), --port N (default: free port),
--smoke (start headless, check that the start page answers 200, quit; exit 0 = fine), --no-single (skip the single-instance lock).
"""
from __future__ import annotations

import argparse
import logging
import sys

from . import message
from .instance import AlreadyRunning, InstanceLock, default_lock_path
from .runner import ServerThread, smoke_check

log = logging.getLogger("autocan.desktop")

TITLE = "AutoCAN"
WINDOW_SIZE = (1280, 860)
MIN_SIZE = (900, 600)

EXIT_OK, EXIT_ERROR, EXIT_NO_WINDOW, EXIT_ALREADY = 0, 1, 2, 3


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    from ..__main__ import _sim_car
    p = argparse.ArgumentParser(prog="autocan-desktop", description="AutoCAN in een eigen venster.")
    p.add_argument("--port", type=int, default=0, help="vaste poort (standaard: een vrije poort kiezen)")
    p.add_argument("--sim", action="store_true", help="meteen verbinden met de ingebouwde simulator")
    p.add_argument("--sim-auto", type=_sim_car, default=None, metavar="NAAM", help="welke gesimuleerde auto; zet --sim aan")
    p.add_argument("--sim-sgw", choices=("absent", "present", "bypass"), default="absent")
    p.add_argument("--sim-parked", action="store_true")
    p.add_argument("--debug", action="store_true", help="uitgebreide logging")
    p.add_argument("--smoke", action="store_true", help="zonder venster starten, de startpagina controleren en stoppen")
    p.add_argument("--no-single", action="store_true", help="geen enkele-instantie-slot (alleen voor tests)")
    args = p.parse_args(argv)
    if not 0 <= args.port <= 65535:
        p.error("--port moet tussen 0 en 65535 liggen")
    return args


def open_window(url: str, webview_module) -> None:
    """Blocks until the window is closed. webview_module is injected so tests never open a real window."""
    try:
        webview_module.settings["ALLOW_DOWNLOADS"] = True      # recordings / reports are saved from the UI
    except (AttributeError, TypeError, KeyError):
        pass
    webview_module.create_window(TITLE, url, width=WINDOW_SIZE[0], height=WINDOW_SIZE[1], min_size=MIN_SIZE)
    webview_module.start()


def _import_webview(tell=None):
    try:
        import webview
        return webview
    except Exception as e:  # noqa: BLE001 - ImportError, or a missing system web engine on Linux
        text = f"Het venster kan niet openen: onderdeel pywebview ontbreekt of werkt niet ({e}). Gebruik de AutoCAN-app, of installeer met: pip install 'autocan[desktop]'."
        tell(text) if tell else print(text, file=sys.stderr)
        return None


def main(argv: list[str] | None = None, *, webview_module=None, lock_path=None) -> int:
    args = parse_args(argv)

    def tell(text: str) -> None:            # the packaged program has no terminal: without a dialog a failed start looks like nothing at all
        message.tell(text, dialog=bool(getattr(sys, "frozen", False)) and not args.smoke)

    from ..__main__ import setup_logging
    ring = setup_logging(args.debug)
    folder = None
    if not args.no_single:
        from ..session.core import _version
        from ..session.paths import home
        from ..v9.program.startup import DataFolder, no_folder
        try:
            folder = DataFolder(home(), _version(), InstanceLock(lock_path or default_lock_path())).open()
        except AlreadyRunning as e:
            port = e.info.get("port")
            tell("AutoCAN draait al. Zoek het AutoCAN-venster" + (f" (poort {port})." if port else "."))
            return EXIT_ALREADY
        except OSError as e:
            tell(no_folder(e))
            return EXIT_ERROR
    server = ServerThread(port=args.port, sim_args=args, ring=ring)
    try:
        try:
            url = server.start()
        except RuntimeError as e:
            tell(f"{e}" + (f" Meer in het logboek: {folder.home / 'logs'}" if folder is not None else ""))
            return EXIT_ERROR
        if folder is not None:
            folder.lock.publish(port=server.port)
        if args.smoke:
            problems = smoke_check(url)
            for line in problems:
                print(line, file=sys.stderr)
            print("smoke: ok" if not problems else "smoke: mislukt")
            return EXIT_OK if not problems else EXIT_ERROR
        wv = webview_module or _import_webview(tell)
        if wv is None:
            return EXIT_NO_WINDOW
        try:
            open_window(url, wv)
        except Exception as e:  # noqa: BLE001 - a broken or missing system web engine; the browser can still show the same screens
            log.exception("venster openen mislukte")
            tell(f"Het venster van AutoCAN kan niet openen ({type(e).__name__}: {e}). Installeer de nieuwste systeemupdates en probeer opnieuw.")
            return EXIT_NO_WINDOW
        return EXIT_OK
    finally:
        server.stop()
        if folder is not None:
            folder.close()


if __name__ == "__main__":
    sys.exit(main())
