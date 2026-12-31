"""`autocan opnames | omzetten | controleer | droogtest | dump | lees`.

The first four work on files in the data folder, without a car. `dump` and `lees` talk to the AutoCAN that is already
running on this computer, so there is one owner of the adapter and every rule of the app applies. `lees` reads only.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from ..session.errors import BadRequest, NotFound

COMMANDS = ("opnames", "omzetten", "controleer", "droogtest", "dump", "lees")


def _hex_id(text: str) -> int:
    try:
        return int(text, 16)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is geen hexadecimaal ID") from None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="autocan", description="AutoCAN vanaf de opdrachtregel.")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("opnames", help="de opnames opsommen")
    c = sub.add_parser("omzetten", help="een opname naar een ander formaat omzetten")
    c.add_argument("opname", help="naam van een opname, of een bestand")
    c.add_argument("formaat", help="asc, candump, savvycan, crtd, blf, jsonl, csv of trc")
    c.add_argument("-o", "--uit", help="uitvoerbestand (standaard naast het bronbestand, in de huidige map)")
    k = sub.add_parser("controleer", help="een script nakijken zonder iets uit te voeren")
    k.add_argument("bestand")
    d = sub.add_parser("droogtest", help="een script op een opname of rit uitvoeren; er wordt niets verzonden")
    d.add_argument("bestand")
    d.add_argument("--opname", required=True, help="naam van een opname of rit")
    m = sub.add_parser("dump", help="berichten van de draaiende app naar het scherm")
    m.add_argument("--port", type=int, default=8742)
    m.add_argument("--seconden", type=float, default=0, help="stoppen na zoveel seconden (0 = tot Ctrl+C)")
    m.add_argument("--aantal", type=int, default=0, help="stoppen na zoveel berichten (0 = geen grens)")
    r = sub.add_parser("lees", help="een UDS-waarde lezen via de draaiende app, bv. autocan lees 7E0 F190")
    r.add_argument("tx", type=_hex_id, help="zend-ID van de module, hex")
    r.add_argument("did", help="identifier van 2 bytes, hex")
    r.add_argument("--rx", type=_hex_id, help="antwoord-ID, hex")
    r.add_argument("--port", type=int, default=8742)
    return p


def _say(text: str) -> None:
    print(text, flush=True)


def _fail(text: str) -> int:
    print(text, file=sys.stderr, flush=True)
    return 1


def _source(name: str) -> Path:
    from ..session import recorder
    p = Path(name)
    return p if p.is_file() else recorder.resolve(name)


def cmd_recordings(args) -> int:
    from ..session import recorder
    items = recorder.list_recordings()
    if not items:
        _say("Er zijn nog geen opnames.")
    for r in items:
        frames = "?" if r.get("frames") is None else r["frames"]
        _say(f"{r['name']}\t{r['size']} bytes\t{frames} berichten")
    return 0


def cmd_convert(args) -> int:
    from ..extras import logfmt
    src = _source(args.opname)
    if args.formaat not in logfmt.FORMATS:
        return _fail("Kies een uitvoerformaat: " + ", ".join(logfmt.FORMATS) + ".")
    dst = Path(args.uit) if args.uit else Path.cwd() / f"{src.stem}.{logfmt.FORMATS[args.formaat]['ext']}"
    if dst.exists():
        return _fail(f"{dst} bestaat al; kies met --uit een andere naam.")
    report = logfmt.convert(src, dst, args.formaat)
    _say(f"{report['frames']} berichten naar {dst}")
    for w in report["warnings"]:
        _say(w)
    return 0


def _read_script(path: str) -> str:
    from ..script import limits
    p = Path(path)
    try:
        if p.stat().st_size > limits.MAX_SOURCE_CHARS * 4:
            raise BadRequest("Dit scriptbestand is te groot.")
        return p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise BadRequest(f"Kan {path} niet lezen ({type(e).__name__}).") from e


def cmd_check(args) -> int:
    from ..script.lint import lint
    from ..script.parser import parse
    script = parse(_read_script(args.bestand))
    notes = lint(script)
    for n in notes:
        _say(f"regel {n.line}: {n.level}: {n.msg}")
    _say("In orde.")
    return 0


async def _dry(args) -> dict:
    from ..script.dryrun import dry_run
    from ..script.parser import parse
    from ..session import Session
    session = Session()                       # not started: no adapter, no scripts running
    await session.dbc.restore()
    script = parse(_read_script(args.bestand), names=None)
    watched = frozenset(t.ident for t in script.triggers if hasattr(t, "ident"))
    try:
        trip = await asyncio.to_thread(session.trips.get, args.opname)
    except (NotFound, BadRequest):
        timeline = await asyncio.to_thread(session._recording_timeline, args.opname, watched)
    else:
        from ..script.dryrun import timeline_from_trip
        timeline = timeline_from_trip(trip)
    return dry_run(script, timeline, lookup=session.learned.lookup)


def cmd_dry(args) -> int:
    report = asyncio.run(_dry(args))
    for e in report["entries"]:
        _say(f"+{e['offset_s']:.1f}s\t{e['kind']}\t{e['text']}" + (f"\t({e['note']})" if e.get("note") else ""))
    for w in report["warnings"]:
        _say(f"let op: {w}")
    _say(f"{report['note']} Bekeken: {report['duration_s']} s.")
    return 0 if report["ok"] else 1


def _base(port: int) -> str:
    return f"http://127.0.0.1:{port}"


async def _json(http, method: str, url: str, body: dict | None = None) -> dict:
    async with http.request(method, url, json=body) as r:
        data = await r.json(content_type=None)
        if r.status >= 400:
            raise BadRequest((data or {}).get("error") or f"HTTP {r.status}")
        return data


def frame_line(f: dict) -> str:
    """One raw frame of the monitor in candump style."""
    ident = f"{f['id']:08X}" if f.get("x") else f"{f['id']:03X}"
    data = str(f.get("d") or "")
    spaced = " ".join(data[i:i + 2] for i in range(0, len(data), 2)).upper()
    return f"({f.get('t', 0):.6f}) can{f.get('bus', 0)}  {ident}  [{len(data) // 2}]  {spaced}".rstrip()


async def _dump(args) -> int:
    import aiohttp
    base, count = _base(args.port), 0
    async with aiohttp.ClientSession() as http:
        state = await _json(http, "GET", f"{base}/api/state")
        started = not (state.get("monitor") or {}).get("running")
        async with http.ws_connect(f"{base}/api/ws") as ws:
            if started:
                await _json(http, "POST", f"{base}/api/monitor/start", {})
            loop = asyncio.get_running_loop()
            end = loop.time() + args.seconden if args.seconden > 0 else None
            try:
                while end is None or loop.time() < end:
                    try:
                        msg = await ws.receive(timeout=1.0 if end is None else max(0.05, min(1.0, end - loop.time())))
                    except asyncio.TimeoutError:
                        continue
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        break
                    data = json.loads(msg.data)
                    if data.get("type") != "monitor":
                        continue
                    for frame in data["data"].get("raw") or []:
                        _say(frame_line(frame))
                        count += 1
                        if args.aantal and count >= args.aantal:
                            return 0
            finally:
                if started:          # leave the app as we found it
                    await _json(http, "POST", f"{base}/api/monitor/stop", {})
    return 0


async def _read(args) -> int:
    import aiohttp
    did = args.did.lower().removeprefix("0x")
    if len(did) != 4 or any(c not in "0123456789abcdef" for c in did):
        return _fail("De identifier is 4 hex-tekens, bijvoorbeeld F190.")
    body = {"tx_id": args.tx, "data": "22" + did}
    if args.rx is not None:
        body["rx_id"] = args.rx
    async with aiohttp.ClientSession() as http:
        out = await _json(http, "POST", f"{_base(args.port)}/api/uds", body)
    if not out.get("ok"):
        return _fail(f"De module weigert: {out.get('nrc_text') or out.get('nrc')}")
    _say(out["data"].upper())
    if out.get("decoded"):
        _say(out["decoded"])
    return 0


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "dump":
            return asyncio.run(_dump(args))
        if args.command == "lees":
            return asyncio.run(_read(args))
        return {"opnames": cmd_recordings, "omzetten": cmd_convert, "controleer": cmd_check, "droogtest": cmd_dry}[args.command](args)
    except KeyboardInterrupt:
        return 0
    except BadRequest as e:
        for d in getattr(e, "errors", None) or []:
            print(f"regel {d.line}, teken {d.col}: {d.msg}", file=sys.stderr)
        return _fail(str(e))
    except NotFound as e:
        return _fail(str(e))
    except OSError as e:             # no app running on that port, or a file problem
        return _fail(f"Lukt niet: {e}. Draait AutoCAN op deze poort?")
