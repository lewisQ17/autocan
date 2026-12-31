"""HTTP routes for file formats (docs/V4.md; area "formats" of the pro round). Wired by the integrator:
`formats_routes.add_routes(app, session, mgr)`.

GET  /api/tune/formats                      supported formats + Dutch notes (read-only)
POST /api/tune/formats/sniff                multipart file -> {format, runs, low, high, bytes, ...} (read-only preview, nothing stored)
POST /api/tune/formats/import       H       multipart file (+ base_address, fill, size, label) -> imports HEX/S-record/bin as a CalImage
GET  /api/tune/formats/export/{id}  H       ?fmt=bin|ori|ihex|s19|s28|s37&base=&reclen= -> download of the image in that format
POST /api/tune/formats/split                {image, regions:[{name,start,size}], store?:bool (H)} -> parts (+ stored images when store)
POST /api/tune/formats/merge        H       {parts:[{image,name,start}], size?, fill?, label?} -> one image
POST /api/tune/formats/defs         H       multipart, several 'file' parts (+ rom_id, name) -> merged RomRaider/ECUFlash definition
H = human only (UI token + Origin), like the rest of tune/routes.py. Nothing here has been tested on a real ECU.
"""
from __future__ import annotations

import asyncio
from ...i18n import t as _t
from typing import Any

from aiohttp import web

from ..defs import DefError
from ..manager import TuneManager
from . import formats as fm

MAX_UPLOAD = 24 * 1024 * 1024
MAX_FILES = 20
_FIELDS = {"base_address": 40, "fill": 10, "size": 20, "label": 200, "rom_id": 120, "name": 200}

FORMATS_NL = [
    {"id": "bin", "label": "Ruw beeld (.bin / .ori)", "import": True, "export": True},
    {"id": "ihex", "label": "Intel HEX (.hex)", "import": True, "export": True},
    {"id": "s19", "label": "Motorola S-record, 16-bit adres (.s19)", "import": True, "export": True},
    {"id": "s28", "label": "Motorola S-record, 24-bit adres (.s28)", "import": True, "export": True},
    {"id": "s37", "label": "Motorola S-record, 32-bit adres (.s37)", "import": True, "export": True},
    {"id": "vbf", "label": "VBF (.vbf), niet versleuteld of ondertekend", "import": True, "export": False},
    {"id": "pdx", "label": "ODX/PDX met geheugeninhoud, niet versleuteld", "import": True, "export": False},
]
NOTES_NL = [
    "HEX- en S-record-bestanden bevatten processoradressen. Kies het basisadres (het adres van byte 0 van het beeld); zonder "
    "keuze wordt het laagste adres in het bestand gebruikt. Gaten worden opgevuld (standaard met 0xFF) en getoond.",
    "Versleutelde bestanden van tuning-tools (slave-bestanden van KESS of Autotuner) worden niet gelezen: exporteer daar een "
    "onversleuteld origineel (.bin of .ori).",
    "Niets hiervan is getest met een echte motorcomputer.",
]


async def _multipart(r: web.Request, limit: int, max_files: int) -> tuple[list[tuple[str, bytes]], dict]:
    files: list[tuple[str, bytes]] = []
    fields: dict[str, str] = {}
    total = 0
    reader = await r.multipart()
    async for part in reader:
        if part.filename is not None or part.name == "file":
            buf = bytearray()
            while True:
                chunk = await part.read_chunk(65536)
                if not chunk:
                    break
                buf += chunk
                total += len(chunk)
                if total > limit:
                    raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=total)
            if len(files) >= max_files:
                from ...session.errors import BadRequest
                raise BadRequest(_t("Maximaal {max_files} bestanden tegelijk.", max_files=max_files))
            files.append((part.filename or "", bytes(buf)))
        elif part.name in _FIELDS:
            cap = _FIELDS[part.name]
            raw = bytearray()
            while True:
                chunk = await part.read_chunk(4096)
                if not chunk:
                    break
                raw += chunk
                total += len(chunk)
                if total > limit or len(raw) > cap * 4:       # 4 bytes per character is the UTF-8 maximum
                    raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=total)
            fields[part.name] = raw.decode("utf-8", "replace")[:cap]
    return files, fields


def _int(v: Any, what: str, default: int | None = None) -> int | None:
    from ...session.errors import BadRequest
    if v in (None, ""):
        return default
    if isinstance(v, bool):
        raise BadRequest(_t("{what} is ongeldig.", what=what))
    if isinstance(v, int):
        return v
    try:
        return int(str(v).strip(), 0)
    except ValueError:
        raise BadRequest(_t("{what} is geen geldig getal (decimaal of 0x...).", what=what)) from None


def add_routes(app: web.Application, session: Any, mgr: TuneManager) -> None:
    from ...server.app import body_json, ok, ui_token_ok
    from ...core.model import Blocked
    from ...session.errors import BadRequest
    from ..image import ImageError
    from ..manager import HUMAN_ONLY_NL

    def is_human(r: web.Request) -> bool:
        if not ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    def need_human(r: web.Request, what: str) -> None:
        if not is_human(r):
            raise Blocked(f"{what}: {HUMAN_ONLY_NL}")

    def bad(e: Exception) -> BadRequest:
        return BadRequest(str(e) or "Ongeldige invoer.")

    def image_bytes(image_id: Any) -> tuple[Any, bytes]:
        try:
            img = mgr._image(image_id)
        except ImageError as e:
            raise bad(e) from None
        return img, img.data

    def stored(data: bytes, label: str) -> dict:
        return mgr.import_image(data, label)

    async def quiet(fn, *a, **k):
        """File work off the event loop, and not at all while a computer is being written: looking at a file can wait, the transfer
        can not. Asked here, after the upload arrived, because a write may have started during a slow upload."""
        mgr._refuse_while_writing()
        return await asyncio.to_thread(fn, *a, **k)

    async def h_formats(_r):
        return ok({"formats": FORMATS_NL, "notes": NOTES_NL})

    async def h_sniff(r):
        if not (r.content_type or "").startswith("multipart/"):
            raise BadRequest(_t("Stuur het bestand als multipart (veld 'file')."))
        files, _f = await _multipart(r, MAX_UPLOAD, 1)
        if not files or not files[0][1]:
            raise BadRequest(_t("Er is geen bestand meegestuurd."))
        name, data = files[0]
        try:
            fmt = await quiet(fm.sniff_image_format, data, name)
            if fmt == "bin":
                return ok({"format": "bin", "bytes": len(data), "notes": []})
            seg = await quiet(fm.parse_records, data, name)
            _img, info = await quiet(fm.to_image, seg)
        except fm.FormatError as e:
            raise bad(e) from None
        return ok({"format": fmt, "bytes": seg.total_bytes(), "runs": len(seg.runs), "low": seg.low, "high": seg.high,
                   "start": seg.start, "header": seg.header, "gap_count": info["gap_count"], "gaps": info["gaps"],
                   "filled_bytes": info["filled_bytes"], "image_size": info["size"], "notes": seg.notes})

    async def h_import(r):
        need_human(r, "Een beeld importeren")
        if not (r.content_type or "").startswith("multipart/"):
            raise BadRequest(_t("Stuur het bestand als multipart (veld 'file')."))
        files, f = await _multipart(r, MAX_UPLOAD, 1)
        if not files or not files[0][1]:
            raise BadRequest(_t("Er is geen bestand meegestuurd."))
        name, data = files[0]
        try:
            fill = _int(f.get("fill"), "De opvulwaarde", 0xFF)
            img, info = await quiet(fm.import_image_file, data, name, base=_int(f.get("base_address"), "Het basisadres"), fill=fill,
                                    size=_int(f.get("size"), "De grootte"))
        except fm.FormatError as e:
            raise bad(e) from None
        out = stored(img, f.get("label") or name)
        out["conversion"] = info
        return ok(out)

    async def h_export(r):
        need_human(r, "Een beeld exporteren")
        img, data = image_bytes(r.match_info["id"])
        try:
            body, ext = fm.export_image(data, r.query.get("fmt", "bin"), _int(r.query.get("base"), "Het basisadres", 0),
                                        _int(r.query.get("reclen"), "De recordlengte"))
        except fm.FormatError as e:
            raise bad(e) from None
        fname = f"beeld-{img.id[:12]}{ext}"
        return web.Response(body=body, content_type="application/octet-stream",
                            headers={"Content-Disposition": f'attachment; filename="{fname}"', "Cache-Control": "no-store"})

    async def h_split(r):
        body = await body_json(r)
        img, data = image_bytes(body.get("image"))
        try:
            parts = await quiet(fm.split_regions, data, body.get("regions"))
        except fm.FormatError as e:
            raise bad(e) from None
        store = body.get("store") is True
        if store:
            need_human(r, "Gebieden opslaan als beelden")
        items = []
        for p in parts:
            item = {k: p[k] for k in ("name", "start", "size", "sha256")}
            if store:
                item["image"] = stored(p["data"], f"{(img.label or img.id[:8])} - {p['name']}")
            items.append(item)
        return ok({"items": items, "stored": store})

    async def h_merge(r):
        need_human(r, "Gebieden samenvoegen")
        body = await body_json(r)
        parts_in = body.get("parts")
        if not isinstance(parts_in, list) or not 1 <= len(parts_in) <= fm.MAX_REGIONS:
            raise BadRequest(_t("Geef de te combineren delen op (lijst 'parts')."))
        parts = []
        for p in parts_in:
            if not isinstance(p, dict):
                raise BadRequest(_t("Elk deel is een object met image, name en start."))
            _img, data = image_bytes(p.get("image"))
            parts.append({"name": p.get("name"), "start": p.get("start"), "data": data})
        try:
            merged, regs = await quiet(fm.merge_regions, parts, body.get("size"), body.get("fill", 0xFF))
        except fm.FormatError as e:
            raise bad(e) from None
        out = stored(merged, str(body.get("label") or "samengevoegd beeld")[:200])
        out["regions"] = regs
        return ok(out)

    async def h_defs(r):
        need_human(r, "Een definitie importeren")
        if not (r.content_type or "").startswith("multipart/"):
            raise BadRequest(_t("Stuur de bestanden als multipart (meerdere 'file'-delen)."))
        files, f = await _multipart(r, MAX_UPLOAD, MAX_FILES)
        if not files or any(not d for _n, d in files):
            raise BadRequest(_t("Er is geen (of een leeg) bestand meegestuurd."))
        try:
            blob, d, notes = await quiet(fm.merged_def_json, files, f.get("rom_id") or None)
            meta = mgr.import_def(blob, (f.get("name") or d.name or "samengevoegd") + ".json")
        except (fm.FormatError, DefError) as e:
            raise bad(e) from None
        meta["merge_notes"] = notes
        meta["merge_warnings"] = list(d.warnings)[:200]
        meta["files"] = [n for n, _d in files]
        return ok(meta)

    a = app.router
    a.add_get("/api/tune/formats", h_formats)
    a.add_post("/api/tune/formats/sniff", h_sniff)
    a.add_post("/api/tune/formats/import", h_import)
    a.add_get("/api/tune/formats/export/{id}", h_export)
    a.add_post("/api/tune/formats/split", h_split)
    a.add_post("/api/tune/formats/merge", h_merge)
    a.add_post("/api/tune/formats/defs", h_defs)
