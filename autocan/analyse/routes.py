"""HTTP routes of the v8 area analyse: everything under /api/v8/analyse/ (docs/V8.md).

GET  replay                          playback state of the recording that is being replayed ({active: false} otherwise)
POST replay {action, value?, to?}    pause | play | step | seek | range | speed | loop
GET  formats                         what can be imported
POST import (multipart "file")       a log file of another format becomes a recording
POST open {name}  / GET open?name=   build the index of a recording (in the background) / how far it is
GET  rec/{name}/table|at|signals|talks     views on an opened recording
POST rec/{name}/series|xy|search|crc       graphs; two graphs against each other; search over all bit ranges; checksum of one id
POST compare {a: {name, t0, t1}, b: {...}}
GET/POST/DELETE talks                conversations in the live traffic
GET  dbc?name=  POST dbc/check  POST dbc/save      the DBC editor
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from aiohttp import web

from ..extras import logfmt
from ..i18n import t as _t
from ..server.human import need_human
from ..session import recorder
from ..session.errors import BadRequest, NotFound
from ..session.paths import dbc_dir
from ..v9.files import crcfind
from . import dbcmodel, index, views
from .talks import Talks, localized

log = logging.getLogger("autocan.analyse")

MAX_IMPORT = 1024 ** 3
TALKS_IN_FILE = 20_000
P = "/api/v8/analyse/"


def _ok(data: Any) -> web.Response:
    from ..server.app import ok
    return ok(data)


async def _body(request: web.Request) -> dict:
    from ..server.app import body_json
    need_human(request)
    return await body_json(request)


def _num(value: Any, fallback: float | None = None) -> float | None:
    if value is None or value == "":
        return fallback
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise BadRequest(_t("Verwacht een getal.")) from None
    if out != out or out in (float("inf"), float("-inf")):
        raise BadRequest(_t("Verwacht een getal."))
    return out


def _ids(text: Any) -> set[int]:
    try:
        return {int(x, 16) for x in re.split(r"[\s,;]+", str(text or "")) if x}
    except ValueError:
        raise BadRequest(_t("ID's zijn hexadecimaal, bv. 640, 648.")) from None


OPEN_KEY = web.AppKey("analyse", object)          # v9/files reads opened recordings through this


class Analyse:
    def __init__(self, session: Any):
        self.session = session
        self.live = Talks()
        self.open: dict[str, tuple[dict, index.Index]] = {}
        self.jobs: dict[str, dict] = {}
        self.tasks: set[asyncio.Task] = set()
        self.cancel = threading.Event()
        self.lock = asyncio.Lock()
        self.talks_cache: dict[tuple, list] = {}

    # ---- lifecycle ----------------------------------------------------------------------------
    def on_frame(self, f: Any) -> None:
        self.live.on_frame(f)

    async def start(self, _app: web.Application) -> None:
        self.cancel.clear()
        self.session.agg.observers.append(self.on_frame)

    async def stop(self, _app: web.Application) -> None:
        self.cancel.set()
        if self.on_frame in self.session.agg.observers:
            self.session.agg.observers.remove(self.on_frame)
        if self.tasks:
            await asyncio.wait(self.tasks, timeout=10)
        for _src, idx in self.open.values():
            idx.close()
        self.open.clear()

    # ---- opening ------------------------------------------------------------------------------
    def _path(self, name: str) -> Path:
        p = recorder.resolve(name)
        if self.session.recorder.running and self.session.recorder.name == name:
            raise BadRequest(_t("Deze opname loopt nog. Stop ze eerst."))
        return p

    async def index(self, name: str) -> index.Index:
        p = self._path(name)
        held = self.open.get(name)
        if held and held[0] == index._source(p):
            return held[1]
        idx = await asyncio.to_thread(index.load, p)
        if idx is None:
            raise BadRequest(_t("Open de opname eerst (knop Bekijken)."))
        self._hold(name, p, idx)
        return idx

    def _hold(self, name: str, p: Path, idx: index.Index) -> None:
        self.open.pop(name, None)
        while len(self.open) >= 3:
            self.open.pop(next(iter(self.open)))[1].close()
        self.open[name] = (index._source(p), idx)
        self.talks_cache.clear()

    async def _build(self, name: str, p: Path) -> None:
        job = self.jobs[name]
        try:
            async with self.lock:
                idx = await asyncio.to_thread(index.build, p, progress=lambda n: job.update(frames=n), cancel=self.cancel)
            self._hold(name, p, idx)
            job.update(state="ready", frames=idx.meta["frames"])
        except index.Cancelled:
            job.update(state="error", error=_t("Gestopt."))
        except BadRequest as e:
            job.update(state="error", error=str(e))
        except Exception:  # noqa: BLE001 - a damaged file must end in a sentence, not in a job that stays busy
            log.exception("Opname openen mislukt: %s", name)
            job.update(state="error", error=_t("Deze opname kan niet geopend worden. Bekijk het logboek."))

    async def open_recording(self, name: str) -> dict:
        p = self._path(name)
        job = self.jobs.get(name)
        if job and job["state"] == "busy":
            return job
        if await asyncio.to_thread(index.load, p) is not None:
            return {"state": "ready", "name": name}
        stale = self.open.pop(name, None)
        if stale:                                  # an older version of the file: let go of its maps before rebuilding
            stale[1].close()
        self.jobs[name] = {"state": "busy", "name": name, "frames": 0, "error": None}
        task = asyncio.create_task(self._build(name, p), name="analyse-open")
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        await asyncio.wait({task}, timeout=0.5)      # a short recording is ready at once: no progress bar, no second question
        return self.jobs[name]

    # ---- conversations in a recording ----------------------------------------------------------
    def file_talks(self, name: str, idx: index.Index, extra: set[int], mode: str) -> list[dict]:
        key = (name, tuple(sorted(extra)), mode)
        if key not in self.talks_cache:
            from .talks import is_diag
            keys = [n for n, e in enumerate(idx.ids) if is_diag(e["id"], e["x"]) or e["id"] in extra]
            talks = Talks(keep=TALKS_IN_FILE, extra=extra, mode=mode)
            for t, n, _flags, data in idx.frames(keys):
                e = idx.ids[n]
                talks.feed(e["bus"], e["id"], e["x"], data, t - idx.start)
                if talks.seq >= TALKS_IN_FILE:
                    break
            self.talks_cache.clear()
            self.talks_cache[key] = list(talks.messages)
        return self.talks_cache[key]

    # ---- import ---------------------------------------------------------------------------------
    def convert_import(self, tmp: Path, filename: str) -> dict:
        fmt = logfmt.detect(tmp)
        stem = re.sub(r"[^A-Za-z0-9_\-]+", "_", Path(filename).stem).strip("_")[:60] or "opname"
        folder = recorder.recordings_dir()
        name, i = f"import-{stem}.jsonl", 1
        while (folder / name).exists():
            i += 1
            name = f"import-{stem}-{i}.jsonl"
        part = folder / f".{name}.part"
        try:
            if fmt == "jsonl":                         # already ours: keep the header and the markers
                if next(iter(logfmt.read_frames(tmp, fmt)), None) is None:
                    raise BadRequest(_t("In dit bestand zijn geen berichten gevonden die we kunnen lezen."))
                os.replace(tmp, folder / name)
                return {"name": name, "from": fmt, "warnings": []}
            res = logfmt.convert(tmp, part, "jsonl", from_fmt=fmt)
            os.replace(part, folder / name)
        finally:
            part.unlink(missing_ok=True)
        return {"name": name, "from": fmt, "frames": res["frames"], "warnings": res["warnings"]}


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    an = Analyse(session)
    app[OPEN_KEY] = an
    app.on_startup.append(an.start)
    app.on_cleanup.append(an.stop)
    r = app.router

    def replay_adapter() -> Any:
        ad = session.conn.connected_adapter()
        return ad if ad is not None and ad.kind == "replay" else None

    async def replay_get(_req: web.Request) -> web.Response:
        ad = replay_adapter()
        return _ok({"active": False} if ad is None else {"active": True, **ad.playback()})

    async def replay_post(req: web.Request) -> web.Response:
        body = await _body(req)
        ad = replay_adapter()
        if ad is None:
            raise BadRequest(_t("Er wordt geen opname afgespeeld."))
        try:
            state = ad.control(body.get("action"), body.get("value"), body.get("to"))
        except ValueError:
            raise BadRequest(_t("Dit kan niet bij het afspelen (controleer de getallen).")) from None
        return _ok({"active": True, **state})

    async def formats(_req: web.Request) -> web.Response:
        every = {**logfmt.FORMATS, **logfmt.READ_ONLY}
        return _ok({"formats": [{"id": k, "label": v["label"]} for k, v in every.items()],
                    "accept": ",".join("." + x for x in logfmt.EXTENSIONS)})

    async def import_(req: web.Request) -> web.Response:
        need_human(req)
        if not req.content_type.startswith("multipart/"):
            raise BadRequest(_t("Kies een bestand."))
        reader = await req.multipart()
        while (part := await reader.next()) is not None:
            if part.name != "file":
                continue
            filename = unquote(part.filename or "opname")
            with tempfile.TemporaryDirectory(dir=recorder.recordings_dir().parent) as folder:
                suffix = Path(filename).suffix.lower()
                tmp = Path(folder) / ("import" + (suffix if re.fullmatch(r"\.[a-z0-9]{1,6}", suffix) else ""))
                size = 0
                with open(tmp, "wb") as fh:
                    while chunk := await part.read_chunk(1 << 20):
                        size += len(chunk)
                        if size > MAX_IMPORT:
                            raise BadRequest(_t("Het bestand is te groot."))
                        await asyncio.to_thread(fh.write, chunk)
                return _ok(await asyncio.to_thread(an.convert_import, tmp, filename))
        raise BadRequest(_t("Kies een bestand."))

    async def open_post(req: web.Request) -> web.Response:
        body = await _body(req)
        return _ok(await an.open_recording(str(body.get("name") or "")))

    async def open_get(req: web.Request) -> web.Response:
        name = req.query.get("name", "")
        job = an.jobs.get(name)
        if job:
            return _ok(job)
        an._path(name)
        return _ok({"state": "ready" if await asyncio.to_thread(index.load, recorder.resolve(name)) else "closed", "name": name})

    async def view(req: web.Request) -> web.Response:
        name, what, q = req.match_info["name"], req.match_info["what"], req.query
        idx = await an.index(name)
        offset = max(0, int(_num(q.get("offset"), 0)))
        if what == "table":
            return _ok(await asyncio.to_thread(views.table, idx, session.dbc, offset=offset, q=q.get("q", "")))
        if what == "at":
            return _ok(await asyncio.to_thread(views.at, idx, session.dbc, _num(q.get("t"), 0.0), offset=offset,
                                              q=q.get("q", "")))
        if what == "signals":
            return _ok({"signals": views.signals_of(session.dbc, int(_num(q.get("id"), -1)), q.get("x") == "1")})
        if what == "talks":
            mode = "extended" if q.get("mode") == "extended" else "normal"
            found = await asyncio.to_thread(an.file_talks, name, idx, _ids(q.get("ids")), mode)
            return _ok({"messages": [localized(m) for m in found[offset:offset + 200]], "total": len(found), "offset": offset})
        raise NotFound(_t("Niet gevonden."))

    async def ask(req: web.Request) -> web.Response:
        body = await _body(req)
        name, what = req.match_info["name"], req.match_info["what"]
        idx = await an.index(name)
        if what == "series":
            try:
                return _ok(await asyncio.to_thread(views.series, idx, session.dbc, body.get("specs"), _num(body.get("t0")),
                                                   _num(body.get("t1")), int(_num(body.get("points"), 600))))
            except (TypeError, ValueError):
                raise BadRequest(_t("Het verzoek was niet geldig.")) from None
        if what == "xy":
            try:
                return _ok(await asyncio.to_thread(views.against, idx, session.dbc, body.get("specs"), int(body.get("a", 0)),
                                                   int(body.get("b", 1)), _num(body.get("t0")), _num(body.get("t1"))))
            except (TypeError, ValueError):
                raise BadRequest(_t("Het verzoek was niet geldig.")) from None
        if what == "crc":
            try:
                n = idx.find(int(body.get("bus", 0)), int(body.get("id", -1)), bool(body.get("x")))
            except (TypeError, ValueError):
                raise BadRequest(_t("Het verzoek was niet geldig.")) from None
            if n is None:
                raise BadRequest(_t("Dit ID komt niet voor in de opname."))
            return _ok(await asyncio.to_thread(crcfind.of_track, idx.track(n)))
        if what == "search":
            value = body.get("value")
            try:
                only = body.get("only")
                return _ok(await asyncio.to_thread(
                    views.search, idx, session.dbc, widths=list(body.get("widths") or []),
                    orders=list(body.get("orders") or []), criterion=str(body.get("criterion") or ""),
                    value=value if isinstance(value, int) else None, mark=_num(body.get("mark")),
                    window=max(0.1, min(600.0, _num(body.get("window"), 5.0))), t0=_num(body.get("t0")),
                    t1=_num(body.get("t1")),
                    only=(int(only["bus"]), int(only["id"]), bool(only["x"])) if only else None))
            except (TypeError, KeyError):
                raise BadRequest(_t("Het verzoek was niet geldig.")) from None
        raise NotFound(_t("Niet gevonden."))

    async def compare(req: web.Request) -> web.Response:
        body = await _body(req)
        sides = []
        for key in ("a", "b"):
            side = body.get(key)
            if not isinstance(side, dict):
                raise BadRequest(_t("Kies twee opnames of twee stukken."))
            sides.append((await an.index(str(side.get("name") or "")), (_num(side.get("t0")), _num(side.get("t1")))))
        (a, ra), (b, rb) = sides
        return _ok(await asyncio.to_thread(views.compare, a, ra, b, rb, session.dbc))

    async def talks_get(req: web.Request) -> web.Response:
        since = int(_num(req.query.get("since"), 0))
        return _ok({"messages": [localized(m) for m in [m for m in an.live.messages if m["seq"] > since][-200:]], "seq": an.live.seq,
                    "ids": sorted(an.live.extra), "mode": an.live.mode})

    async def talks_post(req: web.Request) -> web.Response:
        body = await _body(req)
        an.live.extra = _ids(body.get("ids"))
        an.live.mode = "extended" if body.get("mode") == "extended" else "normal"
        return _ok({"ok": True})

    async def talks_delete(req: web.Request) -> web.Response:
        need_human(req)
        an.live.messages.clear()
        return _ok({"ok": True})

    async def dbc_get(req: web.Request) -> web.Response:
        name = req.query.get("name", "")
        source, db = session.dbc.database(name)
        model = await asyncio.to_thread(dbcmodel.model_of, db, name)
        return _ok({"model": model, "source": source,
                    "save_as": await asyncio.to_thread(session.dbc.user_name, name)})

    def checked(model: Any) -> tuple[list[str], list[str], str | None]:
        errors, warnings = dbcmodel.check(model)
        base = None
        if model.get("base"):
            try:
                base = session.dbc.database(str(model["base"]))[1]
            except NotFound:
                pass
        if errors and base is not None:        # what the copied file already had (overlaps in a shipped file) must not block saving
            old = set(dbcmodel.check(dbcmodel.model_of(base, str(model["base"])))[0])
            warnings = warnings + [e for e in errors if e in old]
            errors = [e for e in errors if e not in old]
        if errors:
            return errors, warnings, None
        try:
            return errors, warnings, dbcmodel.render(model, base)
        except Exception as e:  # noqa: BLE001 - cantools raises many types
            log.warning("DBC schrijven mislukt: %s", e)
            return [_t("Deze DBC kan niet geschreven worden: {v}", v=str(e)[:200])], warnings, None

    async def dbc_check(req: web.Request) -> web.Response:
        body = await _body(req)
        errors, warnings, text = await asyncio.to_thread(checked, body.get("model"))
        return _ok({"errors": errors, "warnings": warnings, "text": text})

    async def dbc_save(req: web.Request) -> web.Response:
        body = await _body(req)
        errors, warnings, text = await asyncio.to_thread(checked, body.get("model"))
        if errors:
            raise BadRequest(errors[0])
        stem = session.dbc.user_name(str(body.get("file") or body["model"].get("name") or "eigen"))
        target = dbc_dir() / f"{stem}.dbc"
        if target.is_file():                                  # one step back stays on disk
            await asyncio.to_thread(target.with_suffix(".dbc.bak").write_bytes, await asyncio.to_thread(target.read_bytes))
        stem = await session.dbc.save_user(stem, text)
        session.agg.redecode()
        return _ok({"file": stem, "warnings": warnings})

    r.add_get(P + "replay", replay_get)
    r.add_post(P + "replay", replay_post)
    r.add_get(P + "formats", formats)
    r.add_post(P + "import", import_)
    r.add_post(P + "open", open_post)
    r.add_get(P + "open", open_get)
    r.add_get(P + "rec/{name}/{what}", view)
    r.add_post(P + "rec/{name}/{what}", ask)
    r.add_post(P + "compare", compare)
    r.add_get(P + "talks", talks_get)
    r.add_post(P + "talks", talks_post)
    r.add_delete(P + "talks", talks_delete)
    r.add_get(P + "dbc", dbc_get)
    r.add_post(P + "dbc/check", dbc_check)
    r.add_post(P + "dbc/save", dbc_save)
