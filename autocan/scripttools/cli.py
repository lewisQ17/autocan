"""The command line (docs/CLI.md). `COMMANDS` is the list, also shown by `autocan --help`.

`opnames`, `omzetten`, `controleer`, `droogtest`, `backup` and `herstel` work on files in the data folder, without a car. The others talk
to the AutoCAN that is already running on this computer, so there is one owner of the adapter and every rule of the app applies. None
of them writes to a car. `--json` gives one JSON document on stdout; messages go to stderr; exit code 0 = done, 1 = not done.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from ..session.errors import BadRequest, NotFound

COMMANDS = {
    "status": "verbinding, auto en opname van de draaiende app",
    "scan": "de auto scannen via de draaiende app",
    "codes": "foutcodes tonen of opnieuw lezen (wissen kan hier niet)",
    "opnemen": "CAN-verkeer opnemen via de draaiende app",
    "rapport": "het rapport voor de garage als HTML-bestand",
    "export": "gegevens als zip wegschrijven",
    "dump": "berichten van de draaiende app naar het scherm",
    "lees": "een UDS-waarde lezen via de draaiende app",
    "opnames": "de opnames opsommen",
    "omzetten": "een opname naar een ander formaat omzetten",
    "controleer": "een script nakijken zonder iets uit te voeren",
    "droogtest": "een script op een opname of rit uitvoeren; er wordt niets verzonden",
    "backup": "een reservekopie van al je gegevens maken",
    "herstel": "een reservekopie nakijken en klaarzetten om terug te zetten",
    "talen": "welke talen er zijn en wat er nog te vertalen is",
    "mcp": "de brug voor een AI-agent naar de draaiende app",
}
SCAN_TIMEOUT = 15 * 60


def _hex_id(text: str) -> int:
    try:
        return int(text, 16)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is geen hexadecimaal ID") from None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="autocan", description="AutoCAN vanaf de opdrachtregel.")
    sub = p.add_subparsers(dest="command", required=True)


    def add(name: str, app: bool = False, as_json: bool = False) -> argparse.ArgumentParser:
        x = sub.add_parser(name, help=COMMANDS[name], description=COMMANDS[name].capitalize() + ".")
        if app:
            x.add_argument("--port", type=int, default=8742)
        if as_json:
            x.add_argument("--json", action="store_true", help="als JSON")
        return x

    add("opnames", as_json=True)
    add("status", app=True, as_json=True)
    s = add("scan", app=True, as_json=True)
    s.add_argument("--diep", action="store_true", help="ook alle modules zoeken (duurt langer)")
    f = add("codes", app=True, as_json=True)
    f.add_argument("--opnieuw", action="store_true", help="eerst opnieuw uit de auto lezen")
    n = add("opnemen", app=True, as_json=True)
    n.add_argument("--seconden", type=float, default=0, help="stoppen na zoveel seconden (0 = tot Ctrl+C)")
    n.add_argument("--formaat", choices=("jsonl", "asc", "csv"), default="jsonl")
    n.add_argument("--notitie", default=None)
    o = add("rapport", app=True)
    o.add_argument("-o", "--uit", help="uitvoerbestand (standaard autocan-rapport.html in de huidige map)")
    e = add("export", app=True, as_json=True)
    e.add_argument("wat", nargs="*", help="onderdelen, bv. ritten foutcodes; niets ingevuld = een lijst van wat er kan")
    e.add_argument("-o", "--uit", help="uitvoerbestand (standaard autocan-export.zip in de huidige map)")
    b = add("backup", as_json=True)
    b.add_argument("-o", "--uit", help="uitvoerbestand (standaard in de map reservekopie van je gegevens)")
    b.add_argument("--zonder-opnames", action="store_true", help="opnames van CAN-verkeer overslaan")
    h = add("herstel", as_json=True)
    h.add_argument("bestand")
    h.add_argument("--code", help="herstelcode; alleen nodig op een andere computer, voor bestanden die in een auto teruggezet mogen worden")
    h.add_argument("--nakijken", action="store_true", help="alleen controleren, niets klaarzetten")
    v = add("talen", as_json=True)
    v.add_argument("code", nargs="?", help="map onder web/i18n, bv. de; toont elke tekst die nog ontbreekt of niet klopt")
    c = add("omzetten")
    c.add_argument("opname", help="naam van een opname, of een bestand")
    c.add_argument("formaat", help="asc, candump, savvycan, crtd, blf, jsonl, csv of trc")
    c.add_argument("-o", "--uit", help="uitvoerbestand (standaard naast het bronbestand, in de huidige map)")
    k = add("controleer")
    k.add_argument("bestand")
    d = add("droogtest")
    d.add_argument("bestand")
    d.add_argument("--opname", required=True, help="naam van een opname of rit")
    m = add("dump", app=True)
    m.add_argument("--seconden", type=float, default=0, help="stoppen na zoveel seconden (0 = tot Ctrl+C)")
    m.add_argument("--aantal", type=int, default=0, help="stoppen na zoveel berichten (0 = geen grens)")
    r = add("lees", app=True)
    r.add_argument("tx", type=_hex_id, help="zend-ID van de module, hex")
    r.add_argument("did", help="identifier van 2 bytes, hex")
    r.add_argument("--rx", type=_hex_id, help="antwoord-ID, hex")
    return p


def _say(text: str) -> None:
    print(text, flush=True)


def _fail(text: str) -> int:
    print(text, file=sys.stderr, flush=True)
    return 1


def _out(args, data, lines) -> int:
    """One answer: JSON for a program, lines for a person."""
    for x in [json.dumps(data, ensure_ascii=False)] if args.json else lines:
        _say(x)
    return 0


def _source(name: str) -> Path:
    from ..session import recorder
    p = Path(name)
    return p if p.is_file() else recorder.resolve(name)


def cmd_recordings(args) -> int:
    from ..session import recorder
    items = recorder.list_recordings()
    return _out(args, items, [f"{r['name']}\t{r['size']} bytes\t{'?' if r.get('frames') is None else r['frames']} berichten" for r in items]
                or ["Er zijn nog geen opnames."])


def cmd_languages(args) -> int:
    from ..i18n import coverage, languages
    if args.code and args.code not in languages():
        raise NotFound(f"Geen map {args.code!r} met een index.json onder web/i18n.")
    rows = {c: {**x, **coverage(c)} for c, x in languages().items() if c != "nl" and args.code in (None, c)}
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    elif args.code:
        r = rows[args.code]
        for kind in ("missing", "wrong"):
            for nl in r[kind]:
                print(f"{'ontbreekt' if kind == 'missing' else 'klopt niet'}\t{nl!r}")
        print(f"{r['name']}: {r['done']} van {r['total']} teksten ({r['percent']}%)", file=sys.stderr)
    else:
        for c, r in rows.items():
            print(f"{c}\t{r['name']}\t{r['percent']}%\t{len(r['wrong'])} niet in orde{'\tautomatisch vertaald' if r['machine'] else ''}")
    return 1 if args.code and rows[args.code]["wrong"] else 0


def cmd_backup(args) -> int:
    from ..session.core import _version
    from ..session.paths import home
    from ..v9.program import backup
    out = Path(args.uit).absolute() if args.uit else None
    if out is not None and out.exists():
        return _fail(f"{out} bestaat al; kies met --uit een andere naam.")
    res = backup.create(home(), version=_version(), recordings=not args.zonder_opnames, out=out)
    left = sum(len(v) for k, v in res["left_out"].items() if k in ("geheim", "toestemming"))
    return _out(args, res, [f"{res['files']} bestanden naar {res['path']}", f"Herstelcode: {res['code']} (bewaar die apart; hij staat niet in het bestand)",
                            f"Niet meegenomen: {left} bestanden met wachtwoorden, sleutels en toestemmingen."])


def cmd_restore(args) -> int:
    from ..session.paths import home
    from ..v9.program import backup
    src = Path(args.bestand)
    if args.nakijken:
        m, _raw, files = backup.check(src)
        return _out(args, {"ok": True, "files": len(files), "created": m.get("created"), "autocan": m.get("autocan")}, [f"In orde: {len(files)} bestanden."])
    res = backup.stage(home(), src, args.code)
    lines = [f"{res['files']} bestanden staan klaar. Sluit AutoCAN en start het opnieuw: dan worden ze teruggezet.", "Wat er nu staat wordt dan eerst zelf bewaard."]
    if res["needs_code"]:
        lines.append(f"Zonder herstelcode mag AutoCAN {res['needs_code']} bestanden (ECU-beelden, coderingen) lezen, maar niet in een auto zetten.")
    return _out(args, res, lines)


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
    from ..script.store import ScriptStore
    from ..session.paths import home
    script = parse(_read_script(args.bestand), libs=ScriptStore(home() / "scripts").library)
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
    script = parse(_read_script(args.bestand), names=None, libs=session.scripts.store.library)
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


# ---- through the running app --------------------------------------------------------------------------------------------------
def _car_lines(v: dict | None) -> list[str]:
    if not v:
        return ["Nog geen scan."]
    info = v.get("vin_info") or {}
    name = " ".join(str(x) for x in (info.get("manufacturer"), info.get("model"), info.get("year")) if x)
    return [f"Auto: {name or 'onbekend'}", f"Chassisnummer: {v.get('vin') or 'onbekend'}", f"Modules: {len(v.get('ecus') or [])}"]


def _code_lines(d: dict) -> list[str]:
    if not d.get("read_at"):
        return ["Foutcodes zijn nog niet gelezen."]
    return [f"{x.get('code')}\t{x.get('status') or ''}\t{x.get('title_nl') or x.get('title') or x.get('desc') or ''}".rstrip() for x in d.get("dtcs") or []] or ["Geen foutcodes."]


async def _status(http, args) -> int:
    s = await _json(http, "GET", "/api/state")
    con, rec = s.get("conn") or {}, s.get("recording") or {}
    data = {"version": s.get("version"), "connection": con, "recording": rec, "demo": bool(s.get("demo")), "vehicle": s.get("vehicle")}
    adapter = (con.get("adapter") or {}).get("name")
    return _out(args, data, [f"AutoCAN {s.get('version')}", f"Verbinding: {con.get('state')}" + (f", {adapter}" if adapter else ""),
                             f"Opname: {rec.get('name') if rec.get('running') else 'uit'}", *_car_lines(data["vehicle"])])


async def _scan(http, args) -> int:
    job = await _json(http, "POST", "/api/scan", {"deep": args.diep})
    step, end = None, asyncio.get_running_loop().time() + SCAN_TIMEOUT
    while job.get("state") == "running":
        if asyncio.get_running_loop().time() > end:
            return _fail("De scan duurt te lang.")
        if job.get("step") != step:
            step = job.get("step")
            print(step, file=sys.stderr, flush=True)
        await asyncio.sleep(0.5)
        job = await _json(http, "GET", f"/api/jobs/{job['id']}")
    if job.get("state") != "done":
        return _fail(job.get("error") or "De scan is gestopt.")
    v = await _json(http, "GET", "/api/vehicle")
    codes = await _json(http, "GET", "/api/dtc")
    return _out(args, {"vehicle": v, **codes}, [*_car_lines(v), *_code_lines(codes)])


async def _codes(http, args) -> int:
    d = await _json(http, "POST" if args.opnieuw else "GET", "/api/dtc/read" if args.opnieuw else "/api/dtc", {} if args.opnieuw else None)
    return _out(args, d, _code_lines(d))


async def _record(http, args) -> int:
    got = await _json(http, "POST", "/api/record/start", {"format": args.formaat, "note": args.notitie})
    print(f"Opname {got['name']} loopt" + (f" {args.seconden:g} s." if args.seconden > 0 else "; stop met Ctrl+C."), file=sys.stderr, flush=True)
    res = None
    try:
        end = asyncio.get_running_loop().time() + args.seconden if args.seconden > 0 else None
        while end is None or asyncio.get_running_loop().time() < end:
            await asyncio.sleep(1.0 if end is None else max(0.01, min(1.0, end - asyncio.get_running_loop().time())))
    finally:                                      # also on Ctrl+C: never leave a recording running that nobody asked to keep
        res = await asyncio.shield(_json(http, "POST", "/api/record/stop", {}))
    return _out(args, res, [f"{res.get('name')}\t{res.get('frames')} berichten"])


async def _save(http, path: str, out: Path) -> int:
    async with http.get(path) as r:
        if r.status >= 400:
            data = await r.json(content_type=None)
            raise BadRequest((data or {}).get("error") or f"HTTP {r.status}")
        n = 0
        with open(out, "xb") as fh:
            async for chunk in r.content.iter_chunked(1 << 16):
                fh.write(chunk)
                n += len(chunk)
    return n


def _target(args, name: str) -> Path:
    out = Path(args.uit) if args.uit else Path.cwd() / name
    if out.exists():
        raise BadRequest(f"{out} bestaat al; kies met --uit een andere naam.")
    return out


async def _report(http, args) -> int:
    out = _target(args, "autocan-rapport.html")
    _say(f"{await _save(http, '/api/report', out)} bytes naar {out}")
    return 0


async def _export(http, args) -> int:
    if not args.wat:
        items = (await _json(http, "GET", "/api/export/catalog")).get("items") or []
        return _out(args, items, [f"{i['id']}\t{i.get('label_nl')}" + (f"\t{i['count']}" if i.get("count") is not None else "") for i in items])
    out = _target(args, "autocan-export.zip")
    res = await _json(http, "POST", "/api/export", {"what": args.wat})
    n = await _save(http, res["download"], out)
    return _out(args, {**res, "saved": str(out), "bytes": n}, [f"{n} bytes naar {out}"])


async def _with_app(fn, args) -> int:
    import aiohttp
    async with aiohttp.ClientSession(_base(args.port), timeout=aiohttp.ClientTimeout(total=300)) as http:
        return await fn(http, args)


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
        through_app = {"status": _status, "scan": _scan, "codes": _codes, "opnemen": _record, "rapport": _report, "export": _export}
        if args.command in through_app:
            return asyncio.run(_with_app(through_app[args.command], args))
        return {"opnames": cmd_recordings, "omzetten": cmd_convert, "controleer": cmd_check, "droogtest": cmd_dry,
                "talen": cmd_languages, "backup": cmd_backup, "herstel": cmd_restore}[args.command](args)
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
