"""HTTP routes of the checksums area (docs/V4.md; pro round). Wired by the integrator: `checksums_routes.add_routes(app,
session, mgr)`; it also calls checksums.register_all() (idempotent), so the ported plug-ins are in tune/checksum.py's registry
from then on (apply/export/flash preflight use them through the image's family).

GET  /api/tune/checksums                 plug-ins (source, licence, can_fix) + honest coverage table (read-only)
GET  /api/tune/checksums/algorithms      algorithms of the calculator (read-only)
POST /api/tune/checksums/report          {image, family?, plugin?} -> detailed report per checksum (read-only)
POST /api/tune/checksums/calc            {image, algorithm, start, end, init?} -> value over [start, end) (read-only)
POST /api/tune/checksums/fix      H      {image, family?, plugin?} -> new image (child of `image`) with corrected checksums
POST /api/tune/checksums/find     H      {image, images?: [ids], budget_s (1-300), ranges?} -> {hypotheses, signatures, complete,
                                         note_nl} (v7, tune/checksum_find.py; read-only, one search at a time)
POST /api/tune/checksums/owner    H      {image, images?, hypothesis | hypotheses, name, family?, confirm: true} -> owner row:
                                         checked against every image, saved as JSON, sha256-pinned and loaded (tune/owner.py)
H = human only (UI token + Origin), like the rest of tune/routes.py. Nothing here has been tested on a real car or ECU.
"""
from __future__ import annotations

from ...i18n import t as _t
import asyncio
from typing import Any

from aiohttp import web

from ..checksum import ChecksumError
from ..manager import TuneManager, family_of_key, image_json
from ..model import EditSet
from . import checksum_algos as ca
from . import checksums


def _int(v: Any, what: str, default: int | None = None) -> int:
    from ...session.errors import BadRequest
    if v in (None, "") and default is not None:
        return default
    if isinstance(v, bool):
        raise BadRequest(_t("{what} is ongeldig.", what=what))
    if isinstance(v, int):
        return v
    try:
        return int(str(v).strip(), 0)
    except ValueError:
        raise BadRequest(_t("{what} is geen geldig getal (decimaal of 0x...).", what=what)) from None


def _name(v: Any, what: str) -> str | None:
    from ...session.errors import BadRequest
    if v in (None, ""):
        return None
    if not isinstance(v, str) or len(v) > 64:
        raise BadRequest(_t("{what} is ongeldig.", what=what))
    return v.strip()



def _fix_target(mgr: Any, body: Any) -> tuple[Any, Any]:
    """(image, plug-in) for a checksum fix, or BadRequest. Shared by the human route and the v4.2 request kind."""
    from ...session.errors import BadRequest
    from ..image import ImageError
    b = body if isinstance(body, dict) else {}
    try:
        img = mgr._image(b.get("image"))
    except ImageError as e:
        raise BadRequest(str(e) or "Ongeldig beeld.") from None
    name = _name(b.get("plugin"), "De plug-in")
    fam = _name(b.get("family"), "De familie") or family_of_key(img.ecu_key)
    p = checksums.plugin_by_name(name) if name else None
    if p is None and not name:
        from .. import checksum as ck
        found = ck.for_family(fam)
        if found is not None and getattr(found, "verifies", False):
            p = found if hasattr(found, "report") else checksums.BuiltinReport(found)
    if p is None:
        raise BadRequest(_t("Voor deze keuze kan AutoCAN de checksum niet corrigeren (geen plug-in, of alleen controle). Laat de tool die het beeld schrijft de checksum corrigeren."))
    return img, p


def fix_preview(mgr: Any, body: Any) -> tuple[dict, dict]:
    """Read-only: (normalised params, summary) of what a fix would do. Used by the v4.2 request kind `checksum_fix`."""
    img, p = _fix_target(mgr, body)
    before = p.report(img.data)
    norm = {"image": img.id, "plugin": p.name}
    return norm, {"plugin": p.name, "already_ok": bool(before.get("ok")), "report": before}


def fix_image(mgr: Any, body: Any, *, author: str = "mens") -> dict:
    """Write a NEW image (child of the original) with corrected checksums. Callers make sure a human decided this."""
    from ...session.errors import BadRequest
    from ..image import ImageError
    img, p = _fix_target(mgr, body)
    before = p.report(img.data)
    if before.get("ok"):
        return {"unchanged": True, "image": image_json(img), "report": before}
    try:
        fixed = p.fix(img.data)
    except ChecksumError as e:
        raise BadRequest(str(e)) from None
    diff = sum(1 for a, b in zip(img.data, fixed) if a != b)
    try:
        new = mgr.store.save_edited(img.id, EditSet(edits=[], author=author,
                                                    note=f"Checksum gecorrigeerd met {p.name}"), fixed)
    except ImageError as e:
        raise BadRequest(str(e)) from None
    return {"unchanged": False, "image": image_json(new), "report": p.report(fixed), "changed_bytes": diff,
            "spans": [list(s) for s in p.output_spans(len(fixed))],
            "note": "Nieuw beeld; het origineel blijft ongewijzigd. Niet getest op een echte auto."}


_ORDER = {"be": "be", "le": "le", "big-endian": "be", "little-endian": "le"}
_ORDER_NL = {"be": "big-endian", "le": "little-endian"}
_TRANSFORM_NL = {"none": "gewoon", "not": "bitgewijs omgekeerd", "neg": "twee-complement"}
FIND_MAX_S = 300
FIND_MAX_IMAGES = 16


def hypothesis_json(h: dict) -> dict:
    """A finder hypothesis in the screen's words (labels), with the machine ids kept for saving it back."""
    return {**h, "algorithm": h.get("label") or h["algorithm"], "algorithm_id": h["algorithm"],
            "order": _ORDER_NL.get(h["order"], h["order"]), "order_id": h["order"],
            "transform": _TRANSFORM_NL.get(h["transform"], h["transform"]), "transform_id": h["transform"]}


def hypothesis_region(h: Any) -> dict:
    """Back from the screen: ids preferred, labels accepted. owner_checksum.define() re-checks everything on the images."""
    from ...session.errors import BadRequest
    from .. import checksum_find as cf
    if not isinstance(h, dict):
        raise BadRequest(_t("Kies een gevonden checksum."))
    labels = {a["label"]: a["id"] for a in cf.algorithms()}
    algo = h.get("algorithm_id") or h.get("algorithm")
    algo = labels.get(algo, algo)
    order = _ORDER.get(h.get("order_id") or h.get("order") or "be")
    tr = h.get("transform_id") or h.get("transform") or "none"
    tr = {v: k for k, v in _TRANSFORM_NL.items()}.get(tr, tr)
    out = {"algorithm": algo, "order": order, "transform": tr}
    for k in ("start", "end", "store_at"):
        v = h.get(k)
        if isinstance(v, bool) or not isinstance(v, int):
            raise BadRequest(_t("Begin, einde en plaats moeten gehele getallen zijn."))
        out[k] = v
    return out


def add_routes(app: web.Application, session: Any, mgr: TuneManager) -> None:
    from ...server.app import body_json, ok, ui_token_ok
    from ...core.model import Blocked
    from ...session.errors import BadRequest
    from ..image import ImageError
    from ..manager import HUMAN_ONLY_NL

    checksums.register_all()

    def is_human(r: web.Request) -> bool:
        if not ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    def need_human(r: web.Request, what: str) -> None:
        if not is_human(r):
            raise Blocked(f"{what}: {HUMAN_ONLY_NL}")

    def _guard_busy(r: web.Request) -> None:
        if not is_human(r):
            f = getattr(mgr, "_refuse_while_writing", None)
            if callable(f):
                f()

    def image(image_id: Any):
        try:
            return mgr._image(image_id)
        except ImageError as e:
            raise BadRequest(str(e) or "Ongeldig beeld.") from None

    async def h_list(_r):
        return ok(checksums.listing())

    async def h_algos(_r):
        return ok({"items": ca.algorithms()})

    async def h_report(r):
        body = await body_json(r)
        img = image(body.get("image"))
        fam_img = family_of_key(img.ecu_key)
        fam = _name(body.get("family"), "De familie") or fam_img
        _guard_busy(r)
        out = await asyncio.to_thread(checksums.report, img.data, fam, _name(body.get("plugin"), "De plug-in"))
        out = {**out, "image": img.id, "image_family": fam_img, "family": fam}
        out.setdefault("can_fix", out.get("plugin") not in ("none", "medc17_rapport", None))
        return ok(out)

    async def h_calc(r):
        body = await body_json(r)
        img = image(body.get("image"))
        _guard_busy(r)
        args = (img.data, str(body.get("algorithm") or ""), _int(body.get("start"), "Het begin"),
                _int(body.get("end"), "Het einde"), _int(body.get("init"), "De beginwaarde", 0))
        try:
            res = await asyncio.to_thread(ca.calculate, *args)
        except ChecksumError as e:
            raise BadRequest(str(e)) from None
        return ok({**res, "image": img.id})

    async def h_fix(r):
        need_human(r, "Checksums corrigeren")
        return ok(fix_image(mgr, await body_json(r), author="mens"))

    find_lock = asyncio.Lock()

    def images_of(body: dict) -> list:
        ids = [body.get("image")] + [x for x in (body.get("images") or []) if x != body.get("image")]
        if not isinstance(body.get("images") or [], list) or len(ids) > FIND_MAX_IMAGES:
            raise BadRequest(_t("Geef hoogstens {FIND_MAX_IMAGES} beelden.", FIND_MAX_IMAGES=FIND_MAX_IMAGES))
        return [image(x) for x in ids]

    async def h_find(r):
        need_human(r, "Checksum zoeken")
        body = await body_json(r)
        imgs = images_of(body)
        try:
            budget = float(body.get("budget_s", 30))
        except (TypeError, ValueError):
            raise BadRequest(_t("De zoektijd moet een getal zijn (seconden).")) from None
        budget = max(1.0, min(float(FIND_MAX_S), budget))
        ranges = body.get("ranges") or None
        if ranges is not None and (not isinstance(ranges, list) or len(ranges) > 64):
            raise BadRequest(_t("Geef hoogstens 64 eigen gebieden."))
        if find_lock.locked():
            from ...core.model import Busy
            raise Busy(_t("Er loopt al een checksum-zoektocht. Wacht tot die klaar is."))
        from .. import checksum_find as cf
        async with find_lock:
            try:
                res = await asyncio.to_thread(cf.find, [i.data for i in imgs], ranges=ranges, budget_s=budget)
            except ChecksumError as e:
                raise BadRequest(str(e)) from None
        return ok({"hypotheses": [hypothesis_json(h) for h in res["hypotheses"]], "total": res["total"],
                   "signatures": [{"start": s["start"], "length": s["end"] - s["start"], "text_nl": s["text"]}
                                  for s in res["signatures"]],
                   "complete": res["complete"], "tested": res["tested"], "seconds": res["seconds"],
                   "budget_s": budget, "images": [i.id for i in imgs], "note_nl": res["note"]})

    async def h_owner(r):
        from .. import owner
        from .. import owner_checksum as oc
        need_human(r, "Een eigen checksumdefinitie bewaren")
        body = await body_json(r)
        if body.get("confirm") is not True:
            raise Blocked(_t("Bevestig eerst dat je deze checksum als jouw eigen definitie wil bewaren (confirm: true)."))
        imgs = images_of(body)
        raw = body.get("hypotheses") if isinstance(body.get("hypotheses"), list) else [body.get("hypothesis")]
        regions = [hypothesis_region(h) for h in raw]
        display = owner.clean_name(body.get("name") or "Eigen definitie")
        family = _name(body.get("family"), "De familie") or family_of_key(imgs[0].ecu_key)
        if not family:
            raise BadRequest(_t("Dit beeld hoort bij geen gekende familie: geef de familie op (family)."))
        try:
            defn = oc.define(regions, family=family, name=owner.slug(display).replace("_", "-"),
                             images=[i.data for i in imgs], note=f"Uit beelden {', '.join(i.id[:12] for i in imgs)}")
            return ok(owner.save_checksum(mgr, defn, display_name=display, human=is_human(r)))
        except ChecksumError as e:
            raise BadRequest(str(e)) from None

    a = app.router
    a.add_post("/api/tune/checksums/find", h_find)
    a.add_post("/api/tune/checksums/owner", h_owner)
    a.add_get("/api/tune/checksums", h_list)
    a.add_get("/api/tune/checksums/algorithms", h_algos)
    a.add_post("/api/tune/checksums/report", h_report)
    a.add_post("/api/tune/checksums/calc", h_calc)
    a.add_post("/api/tune/checksums/fix", h_fix)
