"""HTTP routes of the V9 area program: everything under /api/v9/program/ (docs/V9.md).

backup[, /make, /file/{name}, /check, /pending]   everything the user made in one file, and back (every method is the human's: guard_mw)
log[, /file]                                      the log on disk and the last unexpected stop
connect                                           connect to the last adapter at start
update[, /check]                                  is there a newer version (off by default)
plugins[, /approve, /off, /{file}]                third-party decoders, each file approved by a human
notify[, /test, /{name}]                          where scripts may send a message, and what may come in
languages                                         the folders under web/i18n, and how much of each is translated
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

from aiohttp import web

from ...core.model import AdapterError, Busy
from ...i18n import coverage, languages, t as _t
from ...server.human import is_human
from ...session.errors import BadRequest
from . import backup
from .plugins import MAX_FILE, Plugins
from .startup import DataFolder
from .updates import Updates

BASE = "/api/v9/program"


async def _upload(r: web.Request, folder: Path) -> Path:
    """The raw body, written to disk as it comes in: a backup with recordings is far larger than what fits in memory."""
    folder.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(suffix=".part", dir=folder)
    path, size = Path(name), 0
    try:
        with os.fdopen(fd, "wb") as fh:
            async for chunk in r.content.iter_chunked(1 << 18):
                size += len(chunk)
                if size > backup.MAX_UPLOAD:
                    raise BadRequest(_t("Het bestand is te groot."))
                await asyncio.to_thread(fh.write, chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    """Routes of this area; changing requests are the human's (guard_mw and need_human)."""
    from ...server.app import body_json, ok
    from ...server.human import need_human

    home, R = session.home, app.router
    uploads: dict[str, Path] = {}                       # checked and waiting for the press on "klaarzetten"; gone with the program
    busy = asyncio.Lock()

    def folder_state() -> dict:
        f = DataFolder.current
        return {"restored": f.restored if f else None}

    def forget_uploads() -> None:
        while uploads:
            uploads.popitem()[1].unlink(missing_ok=True)

    # ---- backup ----
    async def h_backup(r):
        need_human(r)
        return ok({**await asyncio.to_thread(backup.overview, home), **folder_state()})

    async def h_backup_make(r):
        need_human(r)
        body = await body_json(r)
        recordings = body.get("recordings", True)
        if not isinstance(recordings, bool):
            raise BadRequest(_t("Kies aan of uit."))
        if busy.locked():
            raise Busy(_t("Er wordt al een reservekopie gemaakt of nagekeken."))

        async def run(job) -> None:
            async with busy:
                loop = asyncio.get_running_loop()
                res = await asyncio.to_thread(backup.create, home, version=session.version, recordings=recordings,
                                              progress=lambda f: loop.call_soon_threadsafe(job.update, f, _t("Gegevens bewaren…")))
            codes[job.id] = res.pop("code")
            job.result = {k: res[k] for k in ("name", "bytes", "files", "left_out", "signed")}

        return ok(session.jobs.start("program_backup", run, exclusive=False).to_json())

    codes: dict[str, str] = {}                          # job results go to every open screen: the restore code is handed out once, apart

    async def h_backup_code(r):
        need_human(r)
        return ok({"code": codes.pop(r.match_info["id"], None)})

    async def h_backup_file(r):
        need_human(r)
        p = await asyncio.to_thread(backup.file_path, home, r.match_info["name"])
        return web.FileResponse(p, headers={"Content-Disposition": f'attachment; filename="{p.name}"', "Cache-Control": "no-store"})

    async def h_backup_delete(r):
        need_human(r)
        await asyncio.to_thread(backup.delete, home, r.match_info["name"])
        return ok({"items": backup.listing(home)})

    async def h_backup_check(r):
        need_human(r)
        if busy.locked():
            raise Busy(_t("Er wordt al een reservekopie gemaakt of nagekeken."))
        async with busy:
            forget_uploads()
            path = await _upload(r, home / backup.DIR)
            try:
                m, _raw, files = await asyncio.to_thread(backup.check, path)
            except BaseException:
                path.unlink(missing_ok=True)
                raise
            key = uuid.uuid4().hex
            uploads[key] = path
        skipped = [f["path"] for f in files if backup.why_left_out(f["path"])]
        return ok({"id": key, "files": len(files) - len(skipped), "skipped": len(skipped), "bytes": sum(f["size"] for f in files),
                   "created": m.get("created"), "autocan": str(m.get("autocan") or "")[:20], "signed": len(m.get("signed") or []),
                   "left_out": m.get("left_out") if isinstance(m.get("left_out"), dict) else {}})

    async def h_backup_stage(r):
        need_human(r)
        body = await body_json(r)
        name, code = body.get("id"), body.get("code")
        if code is not None and (not isinstance(code, str) or len(code) > 60):
            raise BadRequest(_t("Dat is geen herstelcode."))
        if busy.locked():
            raise Busy(_t("Er wordt al een reservekopie gemaakt of nagekeken."))
        async with busy:
            path = uploads.get(name) if isinstance(name, str) else None
            path = path or await asyncio.to_thread(backup.file_path, home, name)
            res = await asyncio.to_thread(backup.stage, home, path, code)
            forget_uploads()
        return ok({"pending": res})

    async def h_backup_cancel(r):
        need_human(r)
        await asyncio.to_thread(backup.cancel, home)
        return ok({"pending": None})

    B = f"{BASE}/backup"
    R.add_get(B, h_backup)
    R.add_post(f"{B}/make", h_backup_make)
    R.add_get(f"{B}/code/{{id}}", h_backup_code)
    R.add_get(f"{B}/file/{{name}}", h_backup_file)
    R.add_delete(f"{B}/file/{{name}}", h_backup_delete)
    R.add_post(f"{B}/check", h_backup_check)
    R.add_post(f"{B}/pending", h_backup_stage)
    R.add_delete(f"{B}/pending", h_backup_cancel)

    # ---- log ----
    async def h_log(r):
        f = DataFolder.current
        return ok(f.log.status() if f else {"bytes": 0, "unclean": None, "where": None})

    async def h_log_file(r):
        need_human(r)
        f = DataFolder.current
        text = await asyncio.to_thread(f.log.text) if f else "\n".join(f"{x['level']} {x['msg']}" for x in session.logring.lines(2000))
        from .crashlog import scrub
        return web.Response(text=scrub(text), content_type="text/plain", charset="utf-8",
                            headers={"Content-Disposition": 'attachment; filename="autocan-logboek.txt"', "Cache-Control": "no-store"})

    R.add_get(f"{BASE}/log", h_log)
    R.add_get(f"{BASE}/log/file", h_log_file)

    # ---- connecting at start ----
    async def h_connect(r):
        return ok(session.last_connection.to_json())

    async def h_connect_put(r):
        need_human(r)
        session.last_connection.set_auto((await body_json(r)).get("auto"))
        return ok(session.last_connection.to_json())

    R.add_get(f"{BASE}/connect", h_connect)
    R.add_put(f"{BASE}/connect", h_connect_put)

    # ---- newer version ----
    updates = session.updates = Updates(home, session.version)

    async def h_update(r):
        return ok(updates.to_json())

    async def h_update_put(r):
        need_human(r)
        return ok(updates.set_auto((await body_json(r)).get("auto")))

    async def h_update_check(r):
        need_human(r)
        return ok(await updates.check())

    R.add_get(f"{BASE}/update", h_update)
    R.add_put(f"{BASE}/update", h_update_put)
    R.add_post(f"{BASE}/update/check", h_update_check)

    # ---- third-party decoders ----
    plugins = session.plugins = Plugins(session)

    async def h_plugins(r):
        return ok(await asyncio.to_thread(plugins.to_json))

    async def h_plugins_add(r):
        need_human(r)
        data = await r.content.read(MAX_FILE + 1)
        while len(data) <= MAX_FILE and (more := await r.content.read(MAX_FILE + 1 - len(data))):
            data += more
        return ok(plugins.add(r.query.get("name"), data))

    async def h_plugins_approve(r):
        need_human(r)
        body = await body_json(r)
        return ok(await plugins.approve(body.get("file"), body.get("sha256")))

    async def h_plugins_off(r):
        need_human(r)
        return ok(plugins.switch_off((await body_json(r)).get("file")))

    async def h_plugins_remove(r):
        need_human(r)
        return ok(plugins.remove(r.match_info["file"]))

    R.add_get(f"{BASE}/plugins", h_plugins)
    R.add_post(f"{BASE}/plugins", h_plugins_add)
    R.add_post(f"{BASE}/plugins/approve", h_plugins_approve)
    R.add_post(f"{BASE}/plugins/off", h_plugins_off)
    R.add_delete(f"{BASE}/plugins/{{file}}", h_plugins_remove)

    # ---- messages of scripts to a receiver, and signals from outside ----
    receivers = session.receivers
    session.extras.integrations.on_outside = session.scripts.outside

    def notify_json(r) -> dict:
        cfg, cid = session.extras.integrations._store.data["mqtt"], session.extras.integrations._car_id()
        return {**receivers.to_json(human=is_human(r)), "outside": {"on": cfg["enabled"] is True and cfg.get("listen") is True,
                                                   "topic": f"{cfg['base_topic']}/{cid}/in/", "names": session.scripts.outside_names()}}

    async def h_notify(r):
        return ok(notify_json(r))

    async def h_notify_put(r):
        need_human(r)
        await asyncio.to_thread(receivers.put, await body_json(r))
        return ok(notify_json(r))

    async def h_notify_delete(r):
        need_human(r)
        receivers.delete(r.match_info["name"])
        return ok(notify_json(r))

    async def h_notify_test(r):
        need_human(r)
        name = str((await body_json(r)).get("name") or "")
        try:
            await receivers.send(name, "info", _t("Testbericht van AutoCAN."), _t("Test"), test=True)
        except AdapterError as e:
            return ok({"ok": False, "message_nl": str(e)})
        return ok({"ok": True, "message_nl": _t("Gelukt: de ontvanger heeft het bericht aangenomen.")})

    R.add_get(f"{BASE}/notify", h_notify)
    R.add_put(f"{BASE}/notify", h_notify_put)
    R.add_post(f"{BASE}/notify/test", h_notify_test)
    R.add_delete(f"{BASE}/notify/{{name}}", h_notify_delete)

    async def h_languages(_r):
        out = [{"code": c, **x, "coverage": 100 if c in ("nl", "en") else (await asyncio.to_thread(coverage, c))["percent"]} for c, x in languages().items()]
        return ok({"languages": out})

    R.add_get(f"{BASE}/languages", h_languages)

    async def start_up(_app):
        updates.start()
        plugins.start()

    async def clean_up(_app):
        updates.stop()
        plugins.stop()
        forget_uploads()

    app.on_startup.append(start_up)
    app.on_cleanup.append(clean_up)
