"""Help mee: collect what somebody learned about a car and make a GitHub issue of it, so everybody's AutoCAN gets better.

Format: docs/CONTRIBUTIONS.md. Rules this file keeps:
- AutoCAN sends nothing. It makes a text; the person reads it and posts it in the public repository with their own GitHub account.
- Off until a human says yes. Before that nothing is collected.
- "Yes" covers what happens afterwards: results of functions, part numbers of modules after a scan, AutoCAN's own errors. All of it
  waits in a visible list on this computer where it can be read and removed. A simulated car is never in it.
- Every item is rebuilt from a fixed list of fields and then redacted (community.Redactor). Key files are never offered or accepted.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import time
import traceback
import urllib.parse
from pathlib import Path
from typing import Any, Callable

from ..safejson import loads as safe_loads
from ..core.model import Blocked
from ..i18n import t as _t
from ..session.errors import BadRequest, NotFound
from .community import ISSUE_BASE, MAX_URL_LEN, Redactor, _did_int, app_version, default_names

log = logging.getLogger("autocan.contribute")

SCHEMA = 2                           # 1 was the short-lived version with a receiver
KINDS = ("result", "recipe", "car", "part", "lock", "idea", "error")
PARTS = ("setting", "script", "carpack", "dbc", "checksum", "method", "carfacts")
TICK_S = 5 * 60
MAX_WAITING = 200
MAX_POST = 60_000                    # characters; GitHub takes 65536 in one issue
MAX_PART = 128 * 1024
MAX_ERRORS_PER_DAY = 5
# Identification numbers that say which part this is, never which copy of it (F18C = serial, F190 = VIN).
IDENT_OK = frozenset({0xF187, 0xF188, 0xF189, 0xF18A, 0xF191, 0xF192, 0xF193, 0xF194, 0xF195, 0xF197})
_KEY_RX = re.compile(r"security_key|-----BEGIN [A-Z ]*PRIVATE KEY-----")
LINE = 90                            # widest piece of text in the issue: GitHub cuts off a longer line on the right, and there something could hide
# On a phone even that is cut off, so no long row of spaces either, apart from ordinary indentation at the start of a text.
_OPENING_RX = re.compile(r'^ *(?:"[A-Za-z0-9_.+-]{1,40}": )?"?')
_PUSHED_RX = re.compile(r"^ {41,}|\S {20,}")
_NRC_RX = re.compile(r"\bNRC (?:0x)?([0-9A-Fa-f]{2})\b")
_ID_RX = re.compile(r"^[0-9a-f]{32}$")
_OUTCOME = {"gelukt": "ok", "niet_gelukt": "failed", "fout": "failed"}
NO_KEYS_NL = "Hier zit een sleutelbestand of geheime sleutel in. Die deelt AutoCAN nooit: ze blijven van jou, op jouw computer."
HUMAN_NL = "Dit kan alleen een mens, in de AutoCAN-app zelf."


# ---- building one item: only known fields, then redacted -------------------------------------------------------------
def _text(d: dict, key: str, limit: int, rd: Redactor, *, required: bool = False) -> str:
    v = d.get(key, "")
    if not isinstance(v, str) or len(v) > limit or (required and not v.strip()):
        raise BadRequest(_t("Het veld {key} klopt niet of is te lang.", key=key))
    return rd.text(v)


def _match(d: dict, key: str, rx: str) -> str:
    v = d.get(key, "")
    if not isinstance(v, str) or not re.fullmatch(rx, v):
        raise BadRequest(_t("Het veld {key} klopt niet of is te lang.", key=key))
    return v


def _modules(v: Any, rd: Redactor) -> list[dict]:
    if not isinstance(v, list):
        raise BadRequest(_t("Het veld {key} klopt niet of is te lang.", key="modules"))
    out = []
    for m in v[:60]:
        ident = [{"did": f"0x{_did_int(e['did']):04X}", "value": rd.text(" ".join(str(e.get("value") or "")[:80].split()))} for e in m.get("ident") or []
                 if isinstance(e, dict) and _did_int(e.get("did")) in IDENT_OK and e.get("value")]
        out.append({"name": rd.text(str(m.get("name") or "")[:60]), "address": str(m.get("address") or "")[:12], "ident": ident[:30]})
    return out


def _leaves(v: Any, rd: Redactor) -> Any:
    """Every text redacted; 12.0 written as 12, so the checksum survives any JSON reader on the way."""
    if isinstance(v, str):
        return rd.text(v)
    if isinstance(v, dict):
        return {rd.text(k): _leaves(x, rd) for k, x in v.items()}
    if isinstance(v, list):
        return [_leaves(x, rd) for x in v]
    return int(v) if isinstance(v, float) and v.is_integer() else v


_FIELDS = {"result": {"what", "outcome", "nrc", "module"}, "recipe": {"pack"}, "car": {"modules", "settings_did"},
           "part": {"what", "name", "about", "text", "own_work"}, "lock": {"module", "address", "service", "id", "level", "nrc", "want"},
           "idea": {"text"}, "error": {"where", "text"}}


def clean_data(kind: str, d: Any, rd: Redactor) -> dict:
    if kind not in KINDS or not isinstance(d, dict) or set(d) - _FIELDS[kind]:
        raise BadRequest(_t("Dit kan AutoCAN niet delen."))
    if kind == "result":
        return {"what": _match(d, "what", r"[a-z0-9_.-]{1,80}"), "outcome": _match(d, "outcome", "ok|refused|failed|undone"),
                "nrc": _match(d, "nrc", "([0-9A-F]{2})?"), "module": _text(d, "module", 60, rd)}
    if kind == "car":
        return {"modules": _modules(d.get("modules"), rd), "settings_did": _match(d, "settings_did", "(0x[0-9A-F]{4})?")}
    if kind == "lock":
        return {"module": _text(d, "module", 60, rd), "address": _match(d, "address", "[0-9A-Za-z]{0,12}"), "service": _match(d, "service", "(0x[0-9A-Fa-f]{2})?"),
                "id": _match(d, "id", "(0x[0-9A-Fa-f]{4})?"), "level": _match(d, "level", "(0x[0-9A-Fa-f]{2})?"),
                "nrc": _match(d, "nrc", "([0-9A-Fa-f]{2})?").upper(), "want": _text(d, "want", 1000, rd, required=True)}
    if kind == "idea":
        return {"text": _text(d, "text", 2000, rd, required=True)}
    if kind == "error":
        return {"where": _text(d, "where", 120, rd), "text": _text(d, "text", 4000, rd)}
    if kind == "recipe":
        from .catalog import STATUSES
        from .recipe_share import FORMAT, PACK_SCHEMA, check_pack, parse_pack, recipe_sha256
        pack = parse_pack(json.dumps(d["pack"]) if isinstance(d.get("pack"), dict) else None)
        out = []
        for it in check_pack(pack):                      # only what an import would accept, and nothing around it
            recipe = _leaves(it["recipe"], rd)
            out.append({"sha256": recipe_sha256(recipe), "status": it["pack_status"] if it["pack_status"] in STATUSES else None, "recipe": recipe})
        return {"pack": {"format": FORMAT, "schema": PACK_SCHEMA, "author": "", "created": "", "recipes": out}}
    if d.get("own_work") is not True:
        raise BadRequest(_t("Deel alleen wat je zelf maakte of mag delen, en vink dat aan."))
    if not isinstance(d.get("text"), str) or len(d["text"].encode("utf-8", "replace")) > MAX_PART:
        raise BadRequest(_t("Dit bestand is te groot om te delen."))
    if _KEY_RX.search(d["text"]) or _KEY_RX.search(str(d.get("name"))):
        raise Blocked(_t(NO_KEYS_NL))
    # Line breaks matter in a file, so it is redacted line by line.
    text = "\n".join(rd.text(line) if line.strip() else line for line in d["text"].splitlines())
    return {"what": _match(d, "what", "|".join(PARTS)), "name": _text(d, "name", 80, rd, required=True), "about": _text(d, "about", 1000, rd),
            "text": text + ("\n" if d["text"].endswith("\n") else ""), "own_work": True}


def post_text(items: list[dict]) -> str:
    """The JSON in the issue. Files are written as a list of lines so a person can read them there; hidden characters show up as \\uXXXX."""
    out = []
    for i in items:
        data = i["data"]
        if i["kind"] == "part":
            data = {**data, "text": data["text"].split("\n")}
        out.append({"kind": i["kind"], "day": i["day"], "car": i["car"], "data": data})
    return json.dumps(wrap({"autocan_contribution": SCHEMA, "app": items[0]["app"], "items": out}), indent=1)


def _width(c: str) -> int:
    return 1 if " " <= c <= "~" and c not in '"\\' else len(json.dumps(c)) - 2


def wrap(v: Any) -> Any:
    """Every text that is too wide for the page becomes {"+": [pieces]}. unwrap() puts it together again."""
    if isinstance(v, dict):
        return {k: wrap(x) for k, x in v.items()}
    if isinstance(v, list):
        return [wrap(x) for x in v]
    if not isinstance(v, str) or (len(v) <= LINE and sum(map(_width, v)) <= LINE):
        return v
    pieces, start, wide = [], 0, 0
    for n, c in enumerate(v):
        w = _width(c)
        if wide + w > LINE:
            pieces.append(v[start:n])
            start, wide = n, 0
        wide += w
    return {"+": [*pieces, v[start:]]}


def unwrap(v: Any) -> Any:
    if isinstance(v, dict):
        if set(v) == {"+"} and isinstance(v["+"], list) and all(isinstance(x, str) for x in v["+"]):
            return "".join(v["+"])
        return {k: unwrap(x) for k, x in v.items()}
    return [unwrap(x) for x in v] if isinstance(v, list) else v


def check_visible(text: str) -> None:
    """Whoever reads and approves the issue must see all of it. The same check here and in scripts/contribution.py."""
    lines = text.split("\n")
    rest = [line[_OPENING_RX.match(line).end():] for line in lines]          # without indentation and an ordinary short field name
    if any(len(r) > LINE + 2 for r in rest) or any(len(line) - len(line.lstrip(" ")) > 24 for line in lines):
        raise BadRequest(_t("Dit kan AutoCAN niet delen."))
    if any(map(_PUSHED_RX.search, rest)):
        raise BadRequest(_t("Er staan te veel spaties na elkaar in. Haal ze weg, zodat iedereen de hele regel kan nalezen."))


# ---- collecting, waiting, posting --------------------------------------------------------------------------------------
class _ErrorTap(logging.Handler):
    """AutoCAN's own unexpected errors (a log record with an exception). Ordinary warnings are not read."""

    def __init__(self, owner: "Contributor"):
        super().__init__(level=logging.ERROR)
        self.owner = owner

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if record.exc_info and record.exc_info[1] is not None and record.name != log.name:
                self.owner.internal_error(record.name, record.exc_info[1])
        except Exception:  # noqa: BLE001 - reporting an error must never cause one
            pass


class Contributor:
    def __init__(self, session: Any, *, clock: Callable[[], float] = time.time, functions: Callable[[], Any] = lambda: None):
        self.s = session
        self._functions = functions
        self._clock = clock
        self.path = Path(session.home) / "contribute.json"
        self._st = self._load()
        self._tap = _ErrorTap(self)
        coding = getattr(session, "coding", None)
        if coding is not None:
            coding.on_result = self.coding_result

    def open(self) -> None:
        logging.getLogger("autocan").addHandler(self._tap)

    def close(self) -> None:
        logging.getLogger("autocan").removeHandler(self._tap)

    # ---- state ----
    @staticmethod
    def _fresh() -> dict:
        return {"enabled": False, "asked": False, "since": 0, "waiting": [], "seen": [], "shared": 0}

    def _load(self) -> dict:
        st = self._fresh()
        try:
            d = safe_loads(self.path.read_text("utf-8"))
            st.update({k: d[k] for k in st if k in d and (st[k] is None or isinstance(d[k], type(st[k])))})
            st["waiting"] = [w for w in st["waiting"] if isinstance(w, dict) and isinstance(w.get("item"), dict)]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError):
            log.warning("contribute.json is niet leesbaar: meehelpen staat uit")
            return self._fresh()
        return st

    def _save(self) -> None:
        from ..session.durable import write_text_durable
        write_text_durable(self.path, json.dumps(self._st, ensure_ascii=False))

    def waiting(self) -> list[dict]:
        return [w["item"] for w in self._st["waiting"]]

    def status(self) -> dict:
        st = self._st
        return {"enabled": st["enabled"], "asked": st["asked"], "shared": st["shared"], "waiting": [{**w["item"], "auto": w["auto"]} for w in st["waiting"]]}

    def set_enabled(self, value: Any) -> dict:
        if not isinstance(value, bool):
            raise BadRequest(_t("Zet meehelpen aan of uit."))
        if value and not self._st["enabled"]:
            self._st["since"] = self._clock()
        if not value:
            self._st["waiting"] = [w for w in self._st["waiting"] if not w["auto"]]
        self._st.update(enabled=value, asked=True)
        self._save()
        return self.status()

    # ---- items ----
    def _car(self, rd: Redactor) -> dict:
        info = (getattr(self.s, "vehicle", None) or {}).get("vin_info") or {}
        out = {"make": info.get("manufacturer"), "model": info.get("model"), "year": info.get("model_year"), "engine": None}
        vehicles = getattr(self.s, "vehicles", None)
        if hasattr(vehicles, "facts"):                          # the model the person picked counts too
            f = vehicles.facts()
            out = {"make": f.make or out["make"], "model": f.model or out["model"], "year": f.year or out["year"], "engine": f.engine}
        return {k: rd.text(str(v or "")[:60]) for k, v in out.items()}

    def build(self, kind: Any, data: Any) -> tuple[dict, dict]:
        """(item, what was taken out). The item is exactly what would be shared."""
        rd = Redactor(default_names())
        body = clean_data(kind, data, rd)
        import platform
        item = {"id": secrets.token_hex(16), "kind": kind, "day": time.strftime("%Y-%m-%d", time.gmtime(self._clock())),
                "app": {"version": app_version()[:30], "os": platform.system()[:30]}, "car": self._car(rd), "data": body}
        check_visible(post_text([item]))
        return item, dict(rd.counts)

    def _queue(self, item: dict, auto: bool) -> bool:
        if len(self._st["waiting"]) >= MAX_WAITING or len(post_text([item])) > MAX_POST:
            return False
        self._st["waiting"].append({"item": item, "auto": auto, "at": self._clock()})
        self._save()
        return True

    def add(self, kind: Any, data: Any, confirm: Any) -> dict:
        if confirm is not True:
            raise Blocked(_t("Bekijk eerst wat er gedeeld wordt en bevestig het dan."))
        item, _ = self.build(kind, data)
        if not self._queue(item, auto=False):
            raise Blocked(_t("Er staat al te veel klaar, of dit is te groot voor een GitHub-bericht. Plaats eerst wat klaarstaat, of stuur het in als pull request."))
        return self.status()

    def _auto(self, kind: str, data: dict, seen: str | None = None) -> None:
        if not self._st["enabled"] or self.s._is_simulation() or (seen and seen in self._st["seen"]):
            return
        try:
            item, _ = self.build(kind, data)
        except (BadRequest, Blocked):
            return
        if self._queue(item, auto=True) and seen:
            self._st["seen"] = [*self._st["seen"][-499:], seen]
            self._save()

    def coding_result(self, ecu_key: str, did: int, result: dict) -> None:
        """A setting was written (or refused). Which block and what the module said; never the bytes."""
        nrc = result.get("nrc")
        ecu = next((e for e in (getattr(self.s, "vehicle", None) or {}).get("ecus") or [] if e.get("key") == ecu_key), {})
        self._auto("result", {"what": f"coding.{did:04x}", "outcome": "ok" if result.get("ok") else "refused" if nrc else "failed",
                              "nrc": f"{nrc:02X}" if nrc else "", "module": str(ecu.get("name") or "")[:60]})

    def internal_error(self, where: str, exc: BaseException) -> None:
        pkg = str(Path(__file__).resolve().parents[1])
        frames = [f"{Path(f.filename).resolve().relative_to(pkg)}:{f.lineno} {f.name}" for f in traceback.extract_tb(exc.__traceback__)
                  if str(Path(f.filename).resolve()).startswith(pkg)]          # only AutoCAN's own files, never somebody's plug-in
        text = "\n".join([*frames[-20:], type(exc).__name__])      # never the message: it can hold anything the car or the user said
        mark = hashlib.sha256(f"{where}{frames[-3:]}{type(exc).__name__}".encode()).hexdigest()[:16]
        day = time.strftime("%Y%m%d", time.gmtime(self._clock()))
        if sum(1 for s in self._st["seen"] if s.startswith(f"err:{day}:")) < MAX_ERRORS_PER_DAY and not any(s.endswith(mark) for s in self._st["seen"]):
            self._auto("error", {"where": where[:120], "text": text}, f"err:{day}:{mark}")

    def collect(self) -> None:
        """Pick up what happened since the yes: finished runs and a new scan. Reads only; the car is not asked anything."""
        if not self._st["enabled"]:
            return
        since = self._st["since"]
        for j in self.s.v6.engine.history(since=since):
            why = f"{j.get('stop_reason_nl') or ''} " + " ".join(str(st.get("detail_nl") or "") for st in j.get("steps") or [])
            m = _NRC_RX.search(why)
            out = _OUTCOME.get(j.get("state"))
            if out and not j.get("demo"):
                self._auto("result", {"what": str(j.get("recipe_id")), "outcome": "refused" if out != "ok" and m else out,
                                      "nrc": m.group(1).upper() if m and out != "ok" else "", "module": str(j.get("module_name") or "")[:60]}, str(j.get("id")))
        v = getattr(self.s, "vehicle", None) or {}
        if (v.get("scanned_at") or 0) > since and v.get("ecus"):
            mods = [{"name": e.get("name"), "address": f"0x{e['tx_id']:X}" if isinstance(e.get("tx_id"), int) else "", "ident": e.get("identification")}
                    for e in v["ecus"] if isinstance(e, dict)]
            self._auto("car", {"modules": mods, "settings_did": self._settings_did()}, f"scan:{int(v['scanned_at'])}")

    def _settings_did(self) -> str:
        """Where the settings block of this car sits, if a human confirmed it: worth gold for the next owner of the same model."""
        fm = self._functions()
        did = fm.confirmed_did() if fm is not None else None
        return f"0x{did:04X}" if isinstance(did, int) else ""

    def remove(self, item_id: str) -> dict:
        left = [w for w in self._st["waiting"] if w["item"]["id"] != item_id]
        if not _ID_RX.match(item_id) or len(left) == len(self._st["waiting"]):
            raise NotFound(_t("Dit staat niet (meer) klaar."))
        self._st["waiting"] = left
        self._save()
        return self.status()

    # ---- the GitHub issue ----
    def post(self) -> dict:
        """What waits, as the text of one issue and the address that opens GitHub's form. Nothing is sent and nothing leaves the list."""
        waiting, take = self.waiting(), []
        for item in waiting:
            if len(post_text([*take, item])) <= MAX_POST:
                take.append(item)
        if not take:
            raise BadRequest(_t("Er staat niets klaar."))
        text = post_text(take)
        car = next((c for i in take if (c := " ".join(x for x in (i["car"][k] for k in ("make", "model", "year")) if x))), "")
        form = {"template": "contribution.yml", "title": f"[Learned] {car or 'AutoCAN'}"[:100]}
        url = f"{ISSUE_BASE}?{urllib.parse.urlencode({**form, 'data': text}, quote_via=urllib.parse.quote)}"
        complete = len(url) <= MAX_URL_LEN
        if not complete:                                     # the person pastes the text into the form
            url = f"{ISSUE_BASE}?{urllib.parse.urlencode(form, quote_via=urllib.parse.quote)}"
        return {"url": url, "text": text, "complete": complete, "ids": [i["id"] for i in take], "left": len(waiting) - len(take)}

    def posted(self, ids: Any) -> dict:
        """The person says it is on GitHub: only then it leaves the list."""
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise BadRequest(_t("Dit staat niet (meer) klaar."))
        left = [w for w in self._st["waiting"] if w["item"]["id"] not in ids]
        self._st["shared"] += len(self._st["waiting"]) - len(left)
        self._st["waiting"] = left
        self._save()
        return self.status()

    # ---- building blocks somebody made in AutoCAN --------------------------------------------------------------------
    def parts(self) -> list[dict]:
        """Everything of the owner's own making that can be shared, with its text. Key files are not in here on purpose."""
        out: list[dict] = []
        home = Path(self.s.home)

        def add(what: str, name: Any, text: Any) -> None:
            if isinstance(text, str) and len(text.encode("utf-8", "replace")) <= MAX_PART and not _KEY_RX.search(text):
                out.append({"what": what, "name": str(name)[:80], "text": text})

        store = getattr(getattr(self.s, "scripts", None), "store", None)
        for x in store.all() if store is not None else []:
            add("script", x.id, x.text)
        packs = getattr(getattr(self.s, "vehicles", None), "packs", None)
        for p in packs.all() if packs is not None else []:
            add("carpack", p.get("name"), json.dumps(p, ensure_ascii=False, indent=1))
        learn = getattr(self._functions(), "learn", None)
        ex = learn.export() if learn is not None else {"recipes": []}
        for r in ex["recipes"]:                          # each in the form that "inlezen" takes, so another owner can use it as it is
            one = {k: ex[k] for k in ("format", "version")} | {"count": 1, "recipes": [r]}
            add("setting", r.get("name") or r.get("id"), json.dumps(one, ensure_ascii=False, indent=1))
        from ..v9.knowledge.carbook import CarBook
        for f in CarBook(home).own_files():
            add("carfacts", f"{f['make']} {', '.join(f['models'])}", json.dumps(f, ensure_ascii=False, indent=1))
        from ..tune.owner import _folder
        for what, folder, pattern in (("dbc", home / "dbc", "*.dbc"), ("method", _folder(home, "methods"), "*.py"),
                                      ("checksum", _folder(home, "checksum_defs"), "*.json")):
            for p in sorted(folder.glob(pattern)) if folder.is_dir() else []:
                try:
                    if p.is_file() and not p.is_symlink() and p.stat().st_size <= MAX_PART:
                        add(what, p.stem, p.read_text("utf-8"))
                except (OSError, UnicodeDecodeError):
                    continue
        return out


def add_routes(app: Any, session: Any, *, clock: Callable[[], float] = time.time) -> Contributor:
    """/api/v7/community/contribute*: every one is the human's (also fenced by server/app.py _UI_ONLY_V7)."""
    from aiohttp import web
    from ..server.app import body_json, ok, ui_token_ok

    from ..functions.routes import FUNCTIONS_KEY
    c = Contributor(session, clock=clock, functions=lambda: app.get(FUNCTIONS_KEY))

    def human(fn: Callable) -> Callable:
        async def h(r: web.Request) -> web.Response:
            if not ui_token_ok(r) or (r.method != "GET" and r.headers.get("Origin") is None):
                raise Blocked(_t(HUMAN_NL))
            return ok(await fn(r))
        return h

    async def h_get(r):
        c.collect()
        return c.status()

    async def h_put(r):
        return c.set_enabled((await body_json(r)).get("enabled"))

    async def h_parts(r):
        return {"parts": c.parts()}

    async def h_preview(r):
        b = await body_json(r)
        item, red = c.build(b.get("kind"), b.get("data"))
        return {"item": item, "redactions": red}

    async def h_add(r):
        b = await body_json(r)
        return c.add(b.get("kind"), b.get("data"), b.get("confirm"))

    async def h_post(r):
        return c.post()

    async def h_posted(r):
        return c.posted((await body_json(r)).get("ids"))

    async def h_remove(r):
        return c.remove(r.match_info["id"])

    p = "/api/v7/community/contribute"
    a = app.router
    a.add_get(p, human(h_get))
    a.add_put(p, human(h_put))
    a.add_get(f"{p}/parts", human(h_parts))
    a.add_post(f"{p}/preview", human(h_preview))
    a.add_post(f"{p}/add", human(h_add))
    a.add_post(f"{p}/post", human(h_post))
    a.add_post(f"{p}/posted", human(h_posted))
    a.add_delete(f"{p}/{{id}}", human(h_remove))

    async def loop() -> None:
        while True:
            await asyncio.sleep(TICK_S)
            try:
                c.collect()
            except Exception:  # noqa: BLE001 - helping out must never bother the car side
                log.exception("meehelpen: verzamelen faalde")

    async def ctx(_app: web.Application):
        c.open()
        task = asyncio.create_task(loop())
        yield
        task.cancel()
        c.close()

    app.cleanup_ctx.append(ctx)
    return c
