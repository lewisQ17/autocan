"""`python -m autocan` / `autocan`: start the local server and open the UI in the browser.

Options: --port 8742, --host 127.0.0.1, --lan (also reachable from your own network, behind a pairing code), --no-browser,
--sim (connect the built-in simulator at start), --sim-auto NAME (which simulated car: giulia (default), golf, corolla, focus, ev, oude,
x29; implies --sim), --sim-sgw (simulated Security Gateway), --debug (verbose log).
Ctrl+C stops cleanly (the adapter is closed properly).

--script NAAM (may be repeated) switches that saved script on after every new connection.

`python -m autocan opnames|omzetten|controleer|droogtest|dump|lees` are command line tools (autocan/scripttools/cli.py).

`python -m autocan mcp [--port 8742] [--token T]` runs the MCP bridge to an already running app instead (see autocan/agent/mcp.py).
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal
import sys
import webbrowser

log = logging.getLogger("autocan")


def _sim_car(text: str) -> str:
    from .sim.registry import names
    key = text.strip().lower()
    if key not in names():
        raise argparse.ArgumentTypeError(f"onbekende auto {text!r}; kies uit {', '.join(names())}")
    return key


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="autocan",
                                description="AutoCAN: lees, decodeer en verklaar alles van je auto via OBD/CAN.")
    p.add_argument("--port", type=int, default=8742, help="poort van de webinterface (standaard 8742)")
    p.add_argument("--host", default="127.0.0.1",
                   help="adres om op te luisteren (standaard 127.0.0.1 = alleen deze computer)")
    p.add_argument("--lan", action="store_true",
                   help="ook bereikbaar op je eigen netwerk (telefoon); elk toestel koppelt met een code")
    p.add_argument("--lan-name", action="append", default=[], metavar="NAAM",
                   help="extra hostnaam voor --lan, bv. autocan.local (mag meermaals)")
    p.add_argument("--no-browser", action="store_true", help="de browser niet automatisch openen")
    p.add_argument("--sim", action="store_true", help="meteen verbinden met de ingebouwde simulator (demo-auto)")
    p.add_argument("--sim-auto", type=_sim_car, default=None, metavar="NAAM",
                   help="welke gesimuleerde auto: giulia (standaard), golf, corolla, focus, ev, oude of x29; zet --sim aan")
    p.add_argument("--sim-sgw", choices=("absent", "present", "bypass"), default="absent",
                   help="gedraging van de gesimuleerde Security Gateway (alleen met --sim)")
    p.add_argument("--sim-parked", action="store_true", help="de simulator-auto blijft stilstaan met contact aan en motor uit (om functies aanzetten te proberen; alleen met --sim)")
    p.add_argument("--script", action="append", default=[], metavar="NAAM",
                   help="dit bewaarde script aanzetten na het verbinden (mag meermaals)")
    p.add_argument("--debug", action="store_true", help="uitgebreide logging")
    return p.parse_args(argv)


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def sim_connect_body(args: argparse.Namespace) -> dict:
    """The connect request of --sim / --sim-auto: the demo Giulia unless a simulated car was named."""
    car = args.sim_auto or "giulia"
    options = {"alles": True, "v3": True, "sgw": args.sim_sgw, "parked": args.sim_parked,
               "tune_ecu": args.sim_parked, "charger": args.sim_parked}
    if car != "giulia":
        options["car"] = car
    return {"kind": "simulator", "transport": "virtual", "address": car, "options": options}


def listen_plan(args: argparse.Namespace) -> tuple[str, bool]:
    """(address to bind, LAN mode). Any address other than loopback goes behind pairing: a car must never be reachable without it."""
    lan = bool(args.lan) or args.host not in LOOPBACK_HOSTS
    return ("0.0.0.0" if args.lan and args.host in LOOPBACK_HOSTS else args.host), lan


def show_pairing_code(code: str) -> None:
    """Straight to the terminal (and the journal on a Pi): the log ring is readable by paired phones and by agents."""
    print(f"AutoCAN koppelcode voor je telefoon: {code}", file=sys.stderr, flush=True)


def setup_logging(debug: bool):
    from .session.logbuf import LogRing

    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S"))
    console.setLevel(logging.DEBUG if debug else logging.INFO)
    root.addHandler(console)
    ring = LogRing(level=logging.DEBUG if debug else logging.INFO)
    root.addHandler(ring)
    # third-party chatter (python-can probes optional backends, aiohttp access log)
    for name in ("can", "bleak", "aiohttp.access", "asyncio"):
        logging.getLogger(name).setLevel(logging.DEBUG if debug and name != "aiohttp.access" else logging.WARNING)
    return ring


async def serve(args: argparse.Namespace, ring) -> int:
    from aiohttp import web

    from .server.app import SESSION_KEY, make_app
    from .session import Session

    session = Session()
    session.logring = ring
    session.autostart_scripts = list(args.script)
    host, lan = listen_plan(args)
    app = make_app(session, host=host, port=args.port, lan=lan, lan_names=tuple(args.lan_name),
                   announce_code=show_pairing_code if lan else None)
    runner = web.AppRunner(app, access_log=None, handle_signals=False)
    await runner.setup()
    site = web.TCPSite(runner, host, args.port, shutdown_timeout=3.0)
    try:
        await site.start()
    except OSError as e:
        log.error("Poort %d is niet beschikbaar (%s). Draait AutoCAN al? Probeer --port %d.",
                  args.port, e.strerror or e, args.port + 1)
        await runner.cleanup()
        return 1
    shown_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{shown_host}:{args.port}/"
    log.info("AutoCAN draait op %s — stoppen met Ctrl+C", url)
    if lan:
        log.warning("AutoCAN is bereikbaar op je netwerk: %s. Elk toestel moet eerst koppelen met de code op het hoofdscherm "
                    "van AutoCAN. Gebruik dit alleen op een netwerk dat je vertrouwt: het verkeer is niet versleuteld.",
                    (session.lan_status() or {}).get("url") or host)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):   # Windows: no handlers
            loop.add_signal_handler(sig, stop.set)

    if args.sim or args.sim_auto:
        session.dev_tools = True              # the simulated car is a developer tool: --sim switches the tools on
        try:
            await app[SESSION_KEY].connect(sim_connect_body(args))
        except Exception as e:  # noqa: BLE001 - the server keeps running; the UI shows the error
            log.error("Simulator verbinden mislukt: %s", e)
    if not args.no_browser:
        try:
            await asyncio.to_thread(webbrowser.open, url)
        except Exception as e:  # noqa: BLE001 - no browser available (server, Pi without desktop)
            log.info("Browser niet geopend (%s); open zelf %s", e, url)
    try:
        await stop.wait()
    finally:
        log.info("Afsluiten…")
        try:
            await asyncio.wait_for(runner.cleanup(), 100.0)      # longer than the 90 s a running write gets (Session.shutdown)
        except asyncio.TimeoutError:
            log.warning("Afsluiten duurde te lang; geforceerd gestopt.")
    return 0


def main(argv: list[str] | None = None) -> int:
    rest = list(sys.argv[1:] if argv is None else argv)
    if rest[:1] == ["mcp"]:
        from .agent.mcp import main as mcp_main   # imports only what the bridge needs, not the whole app
        return mcp_main(rest[1:])
    from .scripttools.cli import COMMANDS, main as cli_main
    if rest[:1] and rest[0] in COMMANDS:
        return cli_main(rest)
    args = parse_args(argv)
    ring = setup_logging(args.debug)
    try:
        return asyncio.run(serve(args, ring))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
