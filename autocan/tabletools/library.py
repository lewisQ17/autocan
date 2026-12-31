"""Name and note per file and per table, and the version tree of the stored files."""
from __future__ import annotations

from ..i18n import t as _t
from ..session.errors import BadRequest
from . import store


def read(mgr) -> dict:
    doc = store.load(mgr.home, "library", {})
    images = doc.get("images") if isinstance(doc.get("images"), dict) else {}
    tables = doc.get("tables") if isinstance(doc.get("tables"), dict) else {}
    return {"images": images, "tables": tables}


def tree(mgr) -> list[dict]:
    """Stored files as a forest (parent before child), with depth, name and note."""
    notes = read(mgr)["images"]
    imgs = mgr.list_images()["items"]
    ids = {i["id"] for i in imgs}
    kids: dict[str | None, list[dict]] = {}
    for i in imgs:
        kids.setdefault(i["parent"] if i.get("parent") in ids else None, []).append(i)
    out: list[dict] = []
    todo = [(i, 0) for i in reversed(kids.get(None, []))]
    seen: set[str] = set()
    while todo:
        img, depth = todo.pop()
        if img["id"] in seen:
            continue
        seen.add(img["id"])
        n = notes.get(img["id"], {})
        out.append({**img, "depth": depth, "name": n.get("name") or "", "user_note": n.get("note") or ""})
        todo += [(c, depth + 1) for c in reversed(kids.get(img["id"], []))]
    return out


def set_image(mgr, image_id: str, name, note) -> dict:
    mgr._image(image_id)
    rec = {"name": store.clean(name, 80), "note": store.clean(note, 2000)}
    with store.LOCK:
        doc = read(mgr)
        if rec["name"] or rec["note"]:
            doc["images"][image_id] = rec
        else:
            doc["images"].pop(image_id, None)
        store.save(mgr.home, "library", doc)
    return rec


def set_table(mgr, def_id: str, table, note) -> dict:
    d = mgr.defs.get(def_id)
    if table not in {t.name for t in d.tables}:
        raise BadRequest(_t("Deze tabel staat niet in de definitie."))
    text = store.clean(note, 2000)
    with store.LOCK:
        doc = read(mgr)
        rec = doc["tables"].setdefault(def_id, {})
        if text:
            rec[table] = text
        else:
            rec.pop(table, None)
        store.save(mgr.home, "library", doc)
    return {"table": table, "note": text}
