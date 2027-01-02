"""What AutoCAN owners learned together, per car: which modules answer where, where the settings block sits, what worked and what is
still locked. Built from the approved GitHub issues (scripts/contribution.py), published in this repository and
fetched only by someone who switched the community updates on. It holds counts and numbers, never who sent what.

It is information for a person. It never changes the status of a recipe, never runs or writes anything, and is checked again here
because a file from the internet is untrusted, also when it is our own.

Building blocks (a learned setting, script, car pack, DBC, checksum definition) are fetched one by one, by checksum, and then go
through the same import as a file from disk, with all its checks.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable

from ..safejson import loads as safe_loads
from ..i18n import t as _t
from ..session.errors import BadRequest, NotFound
from .community import INDEX_URL, NotThere, Settings, http_get

ROOT_URL = INDEX_URL.rsplit("/", 2)[0]                      # .../main/community
CARS_FILE, PARTS_FILE = "kennis/index.json", "onderdelen/index.json"
MORE_FILE = "onderdelen/meer.json"                          # kinds that version 1.0.0 does not know: it would refuse the whole first list
MORE = ("carfacts",)
MAX_CARS_BYTES, MAX_PARTS_BYTES, MAX_PART = 4 * 1024 * 1024, 512 * 1024, 128 * 1024
MAX_CARS, MAX_ROWS, MAX_PARTS = 5000, 400, 1000
PART_EXT = {"setting": "json", "script": "script", "carpack": "json", "dbc": "dbc", "checksum": "json", "carfacts": "json"}   # code (method) only ships in a release
OUTCOMES = ("ok", "refused", "failed", "undone")

_NAME = re.compile(r"[\w .,()+&'/-]{0,80}")                 # names of cars and modules: no markup, no address with a scheme
_WEB = re.compile(r"(?i)www\.|\.(com|net|org|io|ru|be|nl|xyz)\b|//")
_HEX = {"settings_did": r"(0x[0-9A-F]{4})?", "address": r"0x[0-9A-F]{3,8}", "lock_address": r"(0x[0-9A-F]{3,8})?", "service": r"(0x[0-9A-F]{2})?",
        "id": r"(0x[0-9A-F]{4})?", "level": r"(0x[0-9A-F]{2})?", "nrc": r"([0-9A-F]{2})?"}
_WHAT = re.compile(r"[a-z0-9_.-]{1,80}")
_PATH = re.compile(r"(setting|script|carpack|dbc|checksum|carfacts)/[a-z0-9-]{1,80}\.(json|script|dbc)")
_SHA = re.compile(r"[0-9a-f]{64}")


def name_ok(s: Any) -> bool:
    return isinstance(s, str) and _NAME.fullmatch(s) is not None and not _WEB.search(s)


def hex_ok(kind: str, s: Any) -> bool:
    return isinstance(s, str) and re.fullmatch(_HEX[kind], s) is not None


def key(s: Any) -> str:
    """Alfa Romeo, ALFA-ROMEO and alfaromeo are one make."""
    return re.sub(r"[^a-z0-9]+", "", str(s or "").casefold())


def _count(v: Any) -> bool:
    return type(v) is int and 0 <= v <= 10_000_000


def _table(raw: bytes, field: str, limit: int) -> list[dict]:
    try:
        d = json.loads(raw.decode("utf-8"))
        rows = d[field]
        if d["schema"] != 1 or not isinstance(rows, list) or len(rows) > limit or not all(isinstance(r, dict) for r in rows):
            raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise BadRequest(_t("De gedeelde kennis heeft de verkeerde vorm.")) from None
    return rows


def parse_cars(raw: bytes) -> list[dict]:
    """Only known fields in their exact form; anything else and the whole file is refused (we write it ourselves)."""
    out = []
    for c in _table(raw, "cars", MAX_CARS):
        mods, funcs, locks = (c.get(k) if isinstance(c.get(k), list) else [] for k in ("modules", "functions", "locks"))
        good = (name_ok(c.get("make")) and c["make"] and name_ok(c.get("model")) and c["model"] and _count(c.get("people"))
                and isinstance(c.get("years"), list) and all(isinstance(y, str) and re.fullmatch(r"\d{4}", y) for y in c["years"])
                and hex_ok("settings_did", c.get("settings_did"))
                and max(len(mods), len(funcs), len(locks)) <= MAX_ROWS and all(isinstance(x, dict) for x in (*mods, *funcs, *locks))
                and all(name_ok(m.get("name")) and hex_ok("address", m.get("address")) and _count(m.get("people")) for m in mods)
                and all(isinstance(f.get("what"), str) and _WHAT.fullmatch(f["what"]) and all(_count(f.get(o)) for o in OUTCOMES) for f in funcs)
                and all(name_ok(x.get("module")) and hex_ok("lock_address", x.get("address")) and _count(x.get("people"))
                        and all(hex_ok(k, x.get(k)) for k in ("service", "id", "level", "nrc")) for x in locks))
        if not good:
            raise BadRequest(_t("De gedeelde kennis heeft de verkeerde vorm."))
        out.append({"make": c["make"], "model": c["model"], "years": c["years"], "people": c["people"], "settings_did": c["settings_did"],
                    "modules": [{k: m[k] for k in ("name", "address", "people")} for m in mods],
                    "functions": [{k: f[k] for k in ("what", *OUTCOMES)} for f in funcs],
                    "locks": [{k: x[k] for k in ("module", "address", "service", "id", "level", "nrc", "people")} for x in locks]})
    return out


def parse_parts(raw: bytes) -> list[dict]:
    out = []
    for p in _table(raw, "parts", MAX_PARTS):
        if isinstance(p.get("what"), str) and _WHAT.fullmatch(p["what"]) and p["what"] not in (*PART_EXT, "method"):
            continue                                            # a kind of a later version: leave it out, keep the rest
        if not (isinstance(p.get("path"), str) and _PATH.fullmatch(p["path"]) and p.get("what") == p["path"].split("/")[0]
                and p["path"].endswith("." + PART_EXT[p["what"]]) and isinstance(p.get("sha256"), str) and _SHA.fullmatch(p["sha256"])
                and all(isinstance(p.get(k), str) and len(p[k]) <= n for k, n in (("name", 80), ("about", 1000), ("make", 80), ("model", 80)))):
            raise BadRequest(_t("De gedeelde kennis heeft de verkeerde vorm."))
        out.append({k: p[k] for k in ("what", "name", "about", "make", "model", "path", "sha256")})
    return out


class Knowledge:
    """The last fetched copy, in <home>/community_knowledge.json."""

    def __init__(self, session: Any, *, get: Callable[[str, int], bytes] | None = None):
        self.s = session
        self.path = Path(session.home) / "community_knowledge.json"
        self._get = get or http_get
        self._data: dict | None = None

    def data(self) -> dict:
        if self._data is None:
            try:
                d = safe_loads(self.path.read_text("utf-8"))
                self._data = {"cars": parse_cars(json.dumps({"schema": 1, "cars": d["cars"]}).encode()),
                              "parts": parse_parts(json.dumps({"schema": 1, "parts": d["parts"]}).encode())}
            except (OSError, ValueError, KeyError, TypeError, BadRequest):
                self._data = {"cars": [], "parts": []}
        return self._data

    def fetch(self) -> None:
        """Blocking (run it in a thread). Both files or nothing."""
        d = {"cars": parse_cars(self._get(f"{ROOT_URL}/{CARS_FILE}", MAX_CARS_BYTES)),
             "parts": parse_parts(self._get(f"{ROOT_URL}/{PARTS_FILE}", MAX_PARTS_BYTES))}
        try:
            d["parts"] += parse_parts(self._get(f"{ROOT_URL}/{MORE_FILE}", MAX_PARTS_BYTES))
        except NotThere:                                        # nobody shared one yet
            pass
        from ..session.durable import write_text_durable
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_text_durable(self.path, json.dumps(d, ensure_ascii=False))
        self._data = d

    def part(self, path: Any) -> dict:
        p = next((x for x in self.data()["parts"] if x["path"] == path), None)
        if p is None:
            raise NotFound(_t("Deze bouwsteen staat niet in de lijst."))
        raw = self._get(f"{ROOT_URL}/onderdelen/{p['path']}", MAX_PART)
        if hashlib.sha256(raw).hexdigest() != p["sha256"]:
            raise BadRequest(_t("De controlesom van dit bestand klopt niet."))
        return {"what": p["what"], "name": p["name"], "filename": p["path"].split("/")[1], "text": raw.decode("utf-8")}

    def _mine(self) -> tuple[str, str]:
        vehicles = getattr(self.s, "vehicles", None)
        f = vehicles.facts() if hasattr(vehicles, "facts") else None
        return (key(f.make), key(f.model)) if f else ("", "")

    def view(self) -> dict:
        d, (make, model) = self.data(), self._mine()
        mine = next((n for n, c in enumerate(d["cars"]) if make and model and (key(c["make"]), key(c["model"])) == (make, model)), None)
        v = getattr(self.s, "vehicle", None) or {}
        found = sorted({f"0x{e['tx_id']:X}" for e in v.get("ecus") or [] if isinstance(e, dict) and isinstance(e.get("tx_id"), int)})
        used = {f["what"] for c in d["cars"] for f in c["functions"]}
        engine = getattr(getattr(self.s, "v6", None), "engine", None)
        names = {r["id"]: r.get("name_nl") for r in engine.recipes() if r.get("id") in used} if used and engine is not None else {}
        return {"cars": d["cars"], "parts": d["parts"], "mine": mine, "found": found, "names": names}


def add_routes(app: Any, session: Any, *, get: Callable[[str, int], bytes] | None = None) -> Knowledge:
    """/api/v7/community/knowledge*: the human's, like the rest of the community screen (server/app.py _UI_ONLY_V7)."""
    from aiohttp import web
    from ..core.model import Blocked
    from ..server.app import body_json, ok, ui_token_ok

    know = Knowledge(session, get=get)
    settings = Settings(session.home)

    def guard(r: web.Request, fetches: bool = True) -> None:
        if not ui_token_ok(r) or (r.method != "GET" and r.headers.get("Origin") is None):
            raise Blocked(_t("Delen en ophalen kan alleen een mens, in de AutoCAN-app zelf."))
        if fetches and not settings.get()["community_updates"]:
            raise Blocked(_t("Ophalen wat anderen leerden staat uit. Zet het eerst aan bij Deel wat werkt."))

    async def h_view(r):
        guard(r, fetches=False)
        return ok(know.view())

    async def h_fetch(r):
        guard(r)
        await asyncio.to_thread(know.fetch)
        return ok(know.view())

    async def h_part(r):
        guard(r)
        body = await body_json(r)
        return ok(await asyncio.to_thread(know.part, body.get("path")))

    p = "/api/v7/community/knowledge"
    app.router.add_get(p, h_view)
    app.router.add_post(f"{p}/fetch", h_fetch)
    app.router.add_post(f"{p}/part", h_part)
    return know


__all__ = ["Knowledge", "add_routes", "hex_ok", "key", "name_ok", "parse_cars", "parse_parts"]
