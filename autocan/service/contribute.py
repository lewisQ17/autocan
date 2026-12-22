"""Help mee: send what somebody learned about a car to the maintainer of AutoCAN, so everybody's AutoCAN gets better.

Protocol: docs/CONTRIBUTIONS.md. Rules this file keeps:
- Off until a human says yes. Before that nothing is collected, queued or sent, and no identifier exists.
- "Yes" covers what happens afterwards: results of functions, part numbers of modules after a scan, AutoCAN's own errors. All of it
  waits HOLD_S in a visible list where it can be read and removed. A simulated car is never shared.
- Things somebody made (recipe, building block, idea, something still locked) go only when they press Send on what they were shown.
- Every item is rebuilt from a fixed list of fields and then redacted (community.Redactor). Key files are never offered or accepted.
- "Erase" deletes everything at the receiver and forgets the random number that linked the items.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from ..core.model import Blocked
from ..i18n import t as _t
from ..session.errors import BadRequest, NotFound
from .community import Redactor, app_version, default_names, opener

log = logging.getLogger("autocan.contribute")

# The address of the receiver (deploy/contributions). Empty = this build cannot send anything and the app says so.
RECEIVER_URL = "https://autocan.nomaddigital.company"
SCHEMA = 1
KINDS = ("result", "recipe", "car", "part", "lock", "idea", "error")
PARTS = ("setting", "script", "carpack", "dbc", "checksum", "method")
HOLD_S = 30 * 60                     # automatic items wait this long, so there is time to look and remove
TICK_S = 5 * 60
MAX_WAITING = 200
MAX_BATCH = 50
MAX_BODY = 240 * 1024                # the receiver takes 256 KiB
MAX_PART = 128 * 1024
MAX_ERRORS_PER_DAY = 5
TIMEOUT_S = 15.0
# Identification numbers that say which part this is, never which copy of it (F18C = serial, F190 = VIN).
IDENT_OK = frozenset({0xF187, 0xF188, 0xF189, 0xF18A, 0xF191, 0xF192, 0xF193, 0xF194, 0xF195, 0xF197})
_KEY_RX = re.compile(r"security_key|-----BEGIN [A-Z ]*PRIVATE KEY-----")
_NRC_RX = re.compile(r"\bNRC (?:0x)?([0-9A-Fa-f]{2})\b")
_ID_RX = re.compile(r"^[0-9a-f]{32}$")
_OUTCOME = {"gelukt": "ok", "niet_gelukt": "failed", "fout": "failed"}
NO_KEYS_NL = "Hier zit een sleutelbestand of geheime sleutel in. Die deelt AutoCAN nooit: ze blijven van jou, op jouw computer."
HUMAN_NL = "Dit kan alleen een mens, in de AutoCAN-app zelf."


class _Gone(BadRequest):
    """The receiver stopped for good (410)."""


def request(method: str, url: str, body: bytes | None, headers: dict | None = None, *, allow_test_http: bool = False) -> dict:
    """One blocking request to the receiver. HTTPS only, no redirects, small answer. (`allow_test_http`: tests only.)"""
    if urllib.parse.urlsplit(url).scheme != "https" and not allow_test_http:
        raise BadRequest(_t("De ontvanger heeft geen veilig adres (https)."))
    h = {"User-Agent": "AutoCAN", "Accept": "application/json", **(headers or {})}
    if body is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with opener().open(req, timeout=TIMEOUT_S) as resp:
            data = json.loads(resp.read(256 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 410:
            raise _Gone(_t("De ontvanger is gestopt. AutoCAN stuurt niets meer.")) from None
        raise BadRequest(_t("De ontvanger antwoordde met een fout ({code}). AutoCAN probeert het later opnieuw.", code=e.code)) from None
    except (urllib.error.URLError, OSError, ValueError):
        raise BadRequest(_t("De ontvanger is nu niet bereikbaar. AutoCAN probeert het later opnieuw.")) from None
    if not isinstance(data, dict):
        raise BadRequest(_t("De ontvanger is nu niet bereikbaar. AutoCAN probeert het later opnieuw."))
    return data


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
        ident = [{"did": f"0x{e['did']:04X}", "value": rd.text(str(e.get("value") or "")[:80])} for e in m.get("ident") or []
                 if isinstance(e, dict) and e.get("did") in IDENT_OK and e.get("value")]
        out.append({"name": rd.text(str(m.get("name") or "")[:60]), "address": str(m.get("address") or "")[:12], "ident": ident[:30]})
    return out


def _leaves(v: Any, rd: Redactor) -> Any:
    """Every text redacted; 12.0 written as 12, which is what the receiver's JSON makes of it (the checksum must survive the trip)."""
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
        raise BadRequest(_t("Dit kan AutoCAN niet insturen."))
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
        raise BadRequest(_t("Dit bestand is te groot om in te sturen."))
    if _KEY_RX.search(d["text"]) or _KEY_RX.search(str(d.get("name"))):
        raise Blocked(_t(NO_KEYS_NL))
    # Line breaks matter in a file, so it is redacted line by line.
    text = "\n".join(rd.text(line) if line.strip() else line for line in d["text"].splitlines())
    return {"what": _match(d, "what", "|".join(PARTS)), "name": _text(d, "name", 80, rd, required=True), "about": _text(d, "about", 1000, rd),
            "text": text + ("\n" if d["text"].endswith("\n") else ""), "own_work": True}


# ---- collecting, waiting, sending --------------------------------------------------------------------------------------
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
    def __init__(self, session: Any, *, url: str | None = None, allow_test_http: bool = False, clock: Callable[[], float] = time.time,
                 functions: Callable[[], Any] = lambda: None):
        self.s = session
        self._functions = functions
        self.url = (os.environ.get("AUTOCAN_CONTRIBUTE_URL", RECEIVER_URL) if url is None else url).rstrip("/")
        self._http = allow_test_http
        self._clock = clock
        self.path = Path(session.home) / "contribute.json"
        self._sending = asyncio.Lock()
        self._st = self._load()
        self._inflight: set[str] = set()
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
        return {"enabled": False, "asked": False, "closed": False, "since": 0, "contributor": None, "waiting": [], "seen": [], "sent": 0,
                "refused": 0, "last_sent": None, "last_error": None}

    def _load(self) -> dict:
        st = self._fresh()
        try:
            d = json.loads(self.path.read_text("utf-8"))
            st.update({k: d[k] for k in st if k in d and (st[k] is None or isinstance(d[k], type(st[k])))})
            st["waiting"] = [w for w in st["waiting"] if isinstance(w, dict) and isinstance(w.get("item"), dict)]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError):
            log.warning("contribute.json is niet leesbaar: insturen staat uit")
            return self._fresh()
        return st

    def _save(self) -> None:
        from ..session.durable import write_text_durable
        write_text_durable(self.path, json.dumps(self._st, ensure_ascii=False))

    def waiting(self) -> list[dict]:
        return [w["item"] for w in self._st["waiting"]]

    def status(self) -> dict:
        st = self._st
        return {"available": bool(self.url), "enabled": st["enabled"], "asked": st["asked"], "closed": st["closed"], "hold_s": HOLD_S,
                "waiting": [{**w["item"], "auto": w["auto"], "sends_at": w["at"] + HOLD_S if w["auto"] else None} for w in st["waiting"]],
                "sent": st["sent"], "refused": st["refused"], "last_sent": st["last_sent"], "last_error": st["last_error"], "known": bool(st["contributor"])}

    def set_enabled(self, value: Any) -> dict:
        if not isinstance(value, bool):
            raise BadRequest(_t("Zet insturen aan of uit."))
        if value and (not self.url or self._st["closed"]):
            raise BadRequest(_t("Insturen kan in deze versie nog niet."))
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
        """(item, what was taken out). The item is exactly what would be sent."""
        rd = Redactor(default_names())
        body = clean_data(kind, data, rd)
        import platform
        item = {"id": secrets.token_hex(16), "kind": kind, "day": time.strftime("%Y-%m-%d", time.gmtime(self._clock())),
                "app": {"version": app_version()[:30], "os": platform.system()[:30]}, "car": self._car(rd), "data": body}
        return item, dict(rd.counts)

    def _queue(self, item: dict, auto: bool) -> bool:
        if len(self._st["waiting"]) >= MAX_WAITING or len(json.dumps(item).encode()) > MAX_BODY - 1024:
            return False
        self._st["waiting"].append({"item": item, "auto": auto, "at": self._clock()})
        self._save()
        return True

    def add(self, kind: Any, data: Any, confirm: Any) -> dict:
        if not self.url or self._st["closed"]:
            raise BadRequest(_t("Insturen kan in deze versie nog niet."))
        if confirm is not True:
            raise Blocked(_t("Bekijk eerst wat er verstuurd wordt en bevestig het dan."))
        item, _ = self.build(kind, data)
        if not self._queue(item, auto=False):
            raise Blocked(_t("Er wacht al te veel, of dit is te groot. Verstuur eerst wat klaarstaat."))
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
        if item_id in self._inflight:
            raise BadRequest(_t("Dit wordt net verstuurd. Met 'Wis alles' haal je het ook bij de ontvanger weg."))
        left = [w for w in self._st["waiting"] if w["item"]["id"] != item_id]
        if not _ID_RX.match(item_id) or len(left) == len(self._st["waiting"]):
            raise NotFound(_t("Dit staat niet (meer) klaar om te versturen."))
        self._st["waiting"] = left
        self._save()
        return self.status()

    # ---- sending ----
    async def tick(self) -> None:
        self.collect()
        await self.flush(due_only=True)

    async def flush(self, due_only: bool = False) -> dict:
        """Send what waits. A failure keeps everything; what the receiver refuses for good is dropped and counted."""
        async with self._sending:
            now = self._clock()
            tried: set[str] = set()
            while self.url:
                # Looked up again for every batch: what somebody removed or switched off in the meantime does not go.
                todo = [w["item"] for w in self._st["waiting"] if w["item"]["id"] not in tried and not (due_only and w["auto"] and w["at"] + HOLD_S > now)]
                if not todo:
                    break
                batch, size = [], 0
                while todo and len(batch) < MAX_BATCH and (not batch or size + len(json.dumps(todo[0]).encode()) < MAX_BODY):
                    batch.append(todo.pop(0))
                    size += len(json.dumps(batch[-1]).encode())
                tried |= {i["id"] for i in batch}
                if not self._st["contributor"]:
                    self._st["contributor"] = secrets.token_hex(32)
                    self._save()
                body = json.dumps({"schema": SCHEMA, "contributor": self._st["contributor"], "items": batch}).encode()
                self._inflight = {i["id"] for i in batch}
                try:
                    r = await asyncio.to_thread(request, "POST", f"{self.url}/v1/contributions", body, allow_test_http=self._http)
                except _Gone as e:
                    self._st.update(enabled=False, closed=True, waiting=[], last_error=str(e))
                    self._save()
                    break
                except BadRequest as e:
                    self._st["last_error"] = str(e)
                    self._save()
                    break
                finally:
                    self._inflight = set()
                ids = {i["id"] for i in batch}
                ok = ids & {x for x in r.get("accepted") or [] if isinstance(x, str)}
                no = ids & {x.get("id") for x in r.get("rejected") or [] if isinstance(x, dict)}
                self._st["waiting"] = [w for w in self._st["waiting"] if w["item"]["id"] not in ok | no]
                self._st.update(sent=self._st["sent"] + len(ok), refused=self._st["refused"] + len(no), last_error=None)
                if ok:
                    self._st["last_sent"] = now
                self._save()
            return self.status()

    async def erase(self, confirm: Any) -> dict:
        if confirm is not True:
            raise Blocked(_t("Bevestig eerst dat alles wat je instuurde gewist mag worden."))
        async with self._sending:
            n = 0
            if self._st["contributor"] and self.url:
                r = await asyncio.to_thread(request, "DELETE", f"{self.url}/v1/contributions", None, {"X-Contributor": self._st["contributor"]}, allow_test_http=self._http)
                n = r.get("deleted") if isinstance(r.get("deleted"), int) else 0
            self._st = {**self._fresh(), "asked": True}
            self._save()
        return {**self.status(), "deleted": n}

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


def add_routes(app: Any, session: Any, *, url: str | None = None, allow_test_http: bool = False, clock: Callable[[], float] = time.time) -> Contributor:
    """/api/v7/community/contribute*: every one is the human's (also fenced by server/app.py _UI_ONLY_V7)."""
    from aiohttp import web
    from ..server.app import body_json, ok, ui_token_ok

    from ..functions.routes import FUNCTIONS_KEY
    c = Contributor(session, url=url, allow_test_http=allow_test_http, clock=clock, functions=lambda: app.get(FUNCTIONS_KEY))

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

    async def h_send(r):
        return await c.flush()

    async def h_erase(r):
        return await c.erase((await body_json(r)).get("confirm"))

    async def h_remove(r):
        return c.remove(r.match_info["id"])

    p = "/api/v7/community/contribute"
    a = app.router
    a.add_get(p, human(h_get))
    a.add_put(p, human(h_put))
    a.add_get(f"{p}/parts", human(h_parts))
    a.add_post(f"{p}/preview", human(h_preview))
    a.add_post(f"{p}/add", human(h_add))
    a.add_post(f"{p}/send", human(h_send))
    a.add_post(f"{p}/erase", human(h_erase))
    a.add_delete(f"{p}/{{id}}", human(h_remove))

    async def loop() -> None:
        while True:
            await asyncio.sleep(TICK_S)
            try:
                await c.tick()
            except Exception:  # noqa: BLE001 - helping out must never bother the car side
                log.exception("insturen faalde")

    async def ctx(_app: web.Application):
        c.open()
        task = asyncio.create_task(loop())
        yield
        task.cancel()
        c.close()

    app.cleanup_ctx.append(ctx)
    return c
