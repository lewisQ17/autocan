"""python -m autocan.sim --elm-tcp 35000 --gvret-tcp 2323 [--extended] [--host 127.0.0.1]

Starts the virtual Giulia and exposes it as a WiFi-style ELM327 (TCP) and as a GVRET device (TCP), so any
OBD app or SavvyCAN can connect to it. Stop with Ctrl+C.

Extra scenarios (all off by default): --reverse --style hard|eco|mix --knock --gear-pid --torque-pids --proxi
--bcm-lock --sgw absent|present|bypass --sgw-block nrc|stil, or --alles for every feature except the gateway.
Other cars: --auto golf|corolla|focus|ev|oude|x29 (default giulia; see autocan/sim/registry.py): own VIN, modules, addressing,
PIDs, codes and drive behaviour; --extended, --buses and the Alfa-only scenarios (--proxi, --obdb ...) are ignored for them.
v3 test features: --v3 (= --obdb --variety: answers a subset of OBDb's Alfa-Romeo commands and sends extra broadcast
messages with an exact truth table), --elm-clone kloon_halve_set|kloon_tda99|kloon_bevriest|kloon_valt_weg (ELM327
clone behaviour for the adapter doctor), --truth (print the truth table of the broadcast messages and stop).
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal
import sys

from .bus import SimBus
from . import elm_clones
from .car import ALL_FEATURES, SGW_BLOCK_MODES, SGW_MODES, VirtualCar, normalize_sgw
from .drive import STYLES
from .registry import DEFAULT_CAR, names as car_names
from .elm_emulator import ElmEmulator
from .gvret_emulator import GvretEmulator

log = logging.getLogger("autocan.sim")


def _port(text: str) -> int:
    v = int(text)
    if not 0 <= v <= 65535:
        raise argparse.ArgumentTypeError("poort moet tussen 0 en 65535 liggen (0 = uit)")
    return v


def _sgw(text: str) -> str:
    try:
        return normalize_sgw(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def _did(text: str) -> int:
    try:
        v = int(text, 0)
    except ValueError as e:
        raise argparse.ArgumentTypeError("geef een getal, bijvoorbeeld 0x5123") from e
    if not 0x0100 <= v <= 0xEFFF:
        raise argparse.ArgumentTypeError("moet tussen 0x0100 en 0xEFFF liggen")
    return v


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m autocan.sim",
                                description="Virtuele Alfa Romeo Giulia (simulatie) als ELM327- en GVRET-adapter.")
    p.add_argument("--elm-tcp", type=_port, default=35000, metavar="POORT",
                   help="TCP-poort van de ELM327-emulator (standaard 35000, 0 = uit)")
    p.add_argument("--gvret-tcp", type=_port, default=2323, metavar="POORT",
                   help="TCP-poort van de GVRET-emulator (standaard 2323; poort 23 vraagt root; 0 = uit)")
    p.add_argument("--host", default="127.0.0.1",
                   help="adres om op te luisteren (standaard 127.0.0.1; 0.0.0.0 = hele netwerk)")
    p.add_argument("--auto", choices=car_names(), default=DEFAULT_CAR, metavar="NAAM",
                   help="welke gesimuleerde auto: " + ", ".join(car_names()) + f" (standaard {DEFAULT_CAR})")
    p.add_argument("--extended", action="store_true", help="OBD met 29-bit CAN-id's (zoals FCA Giorgio)")
    p.add_argument("--seed", type=int, default=1, help="startwaarde van de simulatie (standaard 1)")
    p.add_argument("--buses", type=int, default=3, choices=(1, 2, 3), help="aantal CAN-bussen (standaard 3)")
    p.add_argument("--no-traffic", action="store_true", help="geen periodieke CAN-berichten, enkel diagnose")
    g = p.add_argument_group("scenario's (standaard uit)")
    g.add_argument("--alles", action="store_true",
                   help="zet alle onderdelen aan: " + ", ".join(f"{k}={v}" for k, v in ALL_FEATURES.items()))
    g.add_argument("--reverse", action="store_true", help="elke ronde een stukje achteruit (stand R)")
    g.add_argument("--style", choices=STYLES, default=None,
                   help="rijstijl: standaard, hard, eco of mix (om de ronde standaard/eco/hard)")
    g.add_argument("--diesel", action="store_true",
                   help="dieselauto: brandstoftype diesel (PID 51) en roetfilter-temperaturen (PID 7C), door de simulatie verzonnen")
    g.add_argument("--knock", action="store_true", help="ontstekingsterugname-momenten onder belasting")
    g.add_argument("--gear-pid", action="store_true", help="de automaat beantwoordt OBD PID A4 (versnelling)")
    g.add_argument("--torque-pids", action="store_true", help="ook PID 64 en 8E (koppel) beantwoorden")
    g.add_argument("--proxi", action="store_true", help="bodycomputer heeft een leesbaar/schrijfbaar Proxi-blok")
    g.add_argument("--proxi-did", type=_did, default=None, metavar="DID",
                   help="kies zelf de DID van het Proxi-blok (standaard door de simulatie gekozen)")
    g.add_argument("--bcm-lock", action="store_true", help="Proxi schrijven vraagt SecurityAccess (lukt nooit)")
    g.add_argument("--sgw", type=_sgw, default="absent", metavar="|".join(SGW_MODES),
                   help="Security Gateway: absent (standaard), present (alleen lezen, geen verkeer) of bypass")
    g.add_argument("--sgw-block", choices=SGW_BLOCK_MODES, default="nrc",
                   help="hoe de gateway weigert: nrc (NRC 0x33, standaard) of stil (geen antwoord)")
    g3 = p.add_argument_group("v3-testfuncties (standaard uit)")
    g3.add_argument("--v3", action="store_true", help="zet --obdb en --variety aan")
    g3.add_argument("--obdb", action="store_true",
                    help="beantwoord een deel van OBDb's Alfa-Romeo-commando's (ATF, banden, deuren, wielsnelheden...)")
    g3.add_argument("--variety", action="store_true",
                    help="extra broadcast-berichten (SYN_*) met een exacte waarheidstabel")
    g3.add_argument("--elm-clone", choices=tuple(elm_clones.PROFILES), default="echt", metavar="PROFIEL",
                    help="gedrag van een goedkope ELM327-kloon: " + ", ".join(elm_clones.PROFILES))
    g3.add_argument("--truth", action="store_true",
                    help="druk de waarheidstabel van de broadcast-berichten af (Markdown) en stop")
    p.add_argument("--linefeeds", action="store_true", help="ELM327 start met AT L1 (CR LF)")
    p.add_argument("-v", "--verbose", action="store_true", help="meer logging")
    return p.parse_args(argv)


def car_options(args: argparse.Namespace) -> dict:
    """The VirtualCar options the command line asks for (see VirtualCar.from_options)."""
    o: dict = {"seed": args.seed, "extended": args.extended, "buses": args.buses,
               "broadcast": not args.no_traffic, "sgw": args.sgw, "sgw_block": args.sgw_block,
               "alles": args.alles}
    for flag in ("reverse", "knock", "gear_pid", "torque_pids", "proxi", "bcm_lock", "obdb", "variety", "diesel"):
        if getattr(args, flag):
            o[flag] = True
    if args.auto != DEFAULT_CAR:
        o["car"] = args.auto
    if args.v3:
        o.update({"v3": True})
    if args.style:
        o["style"] = args.style
    if args.proxi_did is not None:
        o["proxi_did"] = args.proxi_did
        o["proxi"] = True
    return o


async def serve(args: argparse.Namespace, stop: asyncio.Event) -> int:
    car = VirtualCar.from_options(car_options(args))
    bus = SimBus(car)
    elm = ElmEmulator(bus, host=args.host, port=args.elm_tcp, linefeeds=args.linefeeds,
                      clone=args.elm_clone) if args.elm_tcp else None
    gvret = GvretEmulator(bus, host=args.host, port=args.gvret_tcp) if args.gvret_tcp else None
    await car.start()
    try:
        if elm:
            await elm.start()
        if gvret:
            await gvret.start()
        if not elm and not gvret:
            log.error("Niets te doen: zowel --elm-tcp als --gvret-tcp staan op 0.")
            return 2
        log.info("Simulatie klaar: %s, VIN %s. Stoppen met Ctrl+C.", car.name, car.vin)
        if car.profile.name != DEFAULT_CAR:
            log.info("Gesimuleerde auto %s: %s-bit OBD, %d module(s), %s. %s", car.profile.name, car.profile.addressing,
                     len(car.ecus), "met verkeer op de bus" if car.broadcast_enabled else "zonder verkeer op de bus",
                     car.profile.notes[0])
        log.info("Scenario: stijl=%s achteruit=%s klop=%s PID-A4=%s koppel-PIDs=%s gateway=%s", car.style,
                 car.reverse_enabled, car.knock_enabled, car.gear_pid_enabled, car.torque_pids_enabled, car.sgw)
        if car.obdb_enabled or car.variety_enabled or (elm and elm.clone.key != "echt"):
            log.info("v3-testfuncties: OBDb-antwoorden=%s extra broadcast=%s ELM-profiel=%s", car.obdb_enabled,
                     car.variety_enabled, elm.clone.key if elm else "-")
        if car.proxi_enabled:
            log.info("Proxi-blok op de bodycomputer: DID 0x%04X, %d bytes%s (alleen voor tests: de simulatie koos dit)",
                     car.proxi_did, car.proxi_len, ", vergrendeld" if car.bcm_lock else "")
        await stop.wait()
        return 0
    except OSError as e:
        log.error("%s", e)
        return 1
    finally:
        for server in (elm, gvret):
            if server:
                await server.stop()
        await car.stop()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.truth:
        from .variety import truth_markdown
        print(truth_markdown())
        return 0
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    async def runner() -> int:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError, RuntimeError):   # Windows: no signal handlers
                loop.add_signal_handler(sig, stop.set)
        return await serve(args, stop)

    try:
        return asyncio.run(runner())
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
